"""Versioned synthetic answer manifest and pre-run SHA-256 sealing (L3 groundwork)."""

from __future__ import annotations

import hmac
import json
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal

import yaml

from evidentia.canon import canonical, sha256_hex
from evidentia.ledger import Ledger

if TYPE_CHECKING:
    from evidentia_gen.seed_registry import SeedRegistry

SeedUse = Literal["tuning", "report"]
WorldProfile = Literal["full", "demo"]
HypothesisKind = Literal["typology", "look_alike", "novel_legit", "unclassified", "no_match"]
ScenarioId = str

MANIFEST_VERSION = 1
VALID_SEED_USES = frozenset({"tuning", "report"})
ENTITY_ID_PREFIX = "id:"
ANSWERS_FILENAME = "answers.json"
SEAL_FILENAME = "answers.sha256"
_HEX_CHARS = frozenset("0123456789abcdef")
_VERDICT_KIND_RE = re.compile(r"hypothesis_kind:\s*enum\(([^)]+)\)")

# Frozen v1 fallback used only when packaged in a wheel without docs/dac-ta/.
_WHEEL_FALLBACK_HYPOTHESIS_KINDS = frozenset(
    {"typology", "look_alike", "novel_legit", "unclassified", "no_match"}
)
_WHEEL_FALLBACK_PROFILES = frozenset({"full", "demo"})
_WHEEL_FALLBACK_SCENARIO_IDS = frozenset(f"K{i}" for i in range(1, 15))


class ProtectedPathError(ValueError):
    """Raised when an answer output path is unsafe or protected code roots cannot be verified."""


class AnswerTamperError(ValueError):
    """Raised when a sealed answer manifest or its SHA-256 seal fails verification."""


def discover_code_root(start: Path | None = None) -> Path | None:
    """Locate the repository root via pyproject.toml, or return None when running from a wheel."""
    anchor = Path(__file__ if start is None else start).resolve()
    search_from = anchor if anchor.is_dir() else anchor.parent
    for candidate in (search_from, *search_from.parents):
        if (candidate / "pyproject.toml").is_file():
            return candidate
    return None


def _parse_verdict_hypothesis_kinds(catalog_data: Any) -> frozenset[str]:
    if not isinstance(catalog_data, Mapping):
        raise TypeError("event catalog YAML root must be a mapping")
    types_map = catalog_data.get("types")
    if not isinstance(types_map, Mapping) or "Verdict" not in types_map:
        raise ValueError("event catalog YAML must define types.Verdict")
    verdict_spec = types_map["Verdict"]
    if not isinstance(verdict_spec, str):
        raise TypeError("types.Verdict in event catalog YAML must be a string")
    match = _VERDICT_KIND_RE.search(verdict_spec)
    if match is None:
        raise ValueError("types.Verdict does not declare hypothesis_kind enum(...)")
    kinds = frozenset(part.strip() for part in match.group(1).split(",") if part.strip())
    if not kinds:
        raise ValueError("types.Verdict hypothesis_kind enum is empty")
    return kinds


def _parse_scenario_spec(spec_data: Any) -> tuple[frozenset[str], frozenset[str]]:
    if not isinstance(spec_data, Mapping):
        raise TypeError("scenario specification YAML root must be a mapping")
    raw_profiles = spec_data.get("profiles")
    if not isinstance(raw_profiles, Mapping) or not raw_profiles:
        raise ValueError("scenario specification YAML must define non-empty profiles")
    raw_scenarios = spec_data.get("scenarios")
    if not isinstance(raw_scenarios, Mapping) or not raw_scenarios:
        raise ValueError("scenario specification YAML must define non-empty scenarios")
    profiles = frozenset(str(key) for key in raw_profiles)
    scenarios = frozenset(str(key) for key in raw_scenarios)
    return scenarios, profiles


def load_normative_schema(
    *,
    catalog_path: Path | str | None = None,
    specification_path: Path | str | None = None,
) -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    """Load Verdict hypothesis kinds, scenario IDs, and world profiles from normative YAML files."""
    repo_root = discover_code_root()
    if catalog_path is None:
        if repo_root is None:
            raise FileNotFoundError("cannot locate docs/dac-ta/danh-muc-su-kien.yaml outside source repository")
        resolved_catalog = repo_root / "docs" / "dac-ta" / "danh-muc-su-kien.yaml"
    else:
        resolved_catalog = Path(catalog_path)

    if specification_path is None:
        if repo_root is None:
            raise FileNotFoundError("cannot locate docs/dac-ta/kich-ban.yaml outside source repository")
        resolved_spec = repo_root / "docs" / "dac-ta" / "kich-ban.yaml"
    else:
        resolved_spec = Path(specification_path)

    catalog_data = yaml.safe_load(resolved_catalog.read_text(encoding="utf-8"))
    spec_data = yaml.safe_load(resolved_spec.read_text(encoding="utf-8"))
    hypothesis_kinds = _parse_verdict_hypothesis_kinds(catalog_data)
    scenario_ids, profiles = _parse_scenario_spec(spec_data)
    return hypothesis_kinds, scenario_ids, profiles


def _init_normative_constants() -> tuple[Path | None, frozenset[str], frozenset[str], frozenset[str]]:
    repo_root = discover_code_root()
    if repo_root is not None:
        catalog_file = repo_root / "docs" / "dac-ta" / "danh-muc-su-kien.yaml"
        spec_file = repo_root / "docs" / "dac-ta" / "kich-ban.yaml"
        if catalog_file.is_file() and spec_file.is_file():
            kinds, scenarios, profiles = load_normative_schema(
                catalog_path=catalog_file,
                specification_path=spec_file,
            )
            return repo_root, kinds, scenarios, profiles
    return repo_root, _WHEEL_FALLBACK_HYPOTHESIS_KINDS, _WHEEL_FALLBACK_SCENARIO_IDS, _WHEEL_FALLBACK_PROFILES


DEFAULT_CODE_ROOT, VALID_HYPOTHESIS_KINDS, VALID_SCENARIO_IDS, VALID_PROFILES = _init_normative_constants()


def _validate_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a str, got {type(value).__name__}")
    if not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _validate_int(value: Any, name: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be an int, not bool")
    if isinstance(value, float):
        raise TypeError(f"{name} must be an int, not float")
    if not isinstance(value, int):
        raise TypeError(f"{name} must be an int, got {type(value).__name__}")
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")
    return value


def _validate_id_sequence(values: Any, name: str) -> tuple[str, ...]:
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
        raise TypeError(f"{name} must be a sequence of strings, got {type(values).__name__}")
    seen: set[str] = set()
    items: list[str] = []
    for idx, item in enumerate(values):
        text = _validate_non_empty_str(item, f"{name}[{idx}]")
        if text in seen:
            raise ValueError(f"duplicate entry in {name}: {text!r}")
        seen.add(text)
        items.append(text)
    return tuple(items)


def _is_lower_hex64(value: str) -> bool:
    return len(value) == 64 and all(ch in _HEX_CHARS for ch in value)


def _validate_ledger_entity_ids(values: Any, name: str) -> tuple[str, ...]:
    items = _validate_id_sequence(values, name)
    if not items:
        raise ValueError(f"{name} must contain at least one entity ID ('id:<64 lowercase hex>')")
    for idx, item in enumerate(items):
        if not item.startswith(ENTITY_ID_PREFIX) or not _is_lower_hex64(item[len(ENTITY_ID_PREFIX) :]):
            raise ValueError(
                f"{name}[{idx}] must have format 'id:<64 lowercase hex>', got {item!r}"
            )
    return items


def _freeze_json_value(value: Any, path: str) -> Any:
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, float):
        raise TypeError(f"float not allowed at {path}; use int or a decimal string")
    if isinstance(value, int):
        return value
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"non-string key at {path}")
            out[key] = _freeze_json_value(item, f"{path}.{key}")
        return MappingProxyType(out)
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_json_value(item, f"{path}[{idx}]") for idx, item in enumerate(value))
    raise TypeError(f"unsupported value type at {path}: {type(value).__name__}")


def _thaw_json_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _thaw_json_value(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw_json_value(item) for item in value]
    return value


def _freeze_mapping(mapping: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(mapping, Mapping):
        raise TypeError(f"{name} must be a mapping, got {type(mapping).__name__}")
    out: dict[str, Any] = {}
    for key, item in mapping.items():
        if not isinstance(key, str):
            raise TypeError(f"non-string key at {name}")
        out[key] = _freeze_json_value(item, f"{name}.{key}")
    return MappingProxyType(out)


def _parse_sha256_hex(value: Any, name: str) -> str:
    text = _validate_non_empty_str(value, name)
    if not _is_lower_hex64(text):
        raise ValueError(f"{name} must be a 64-character lowercase hex SHA-256 digest")
    return text


def _reject_float(token: str) -> Any:
    raise TypeError(f"float not allowed in answer manifest JSON: {token!r}")


@dataclass(frozen=True, slots=True)
class ExpectedTop:
    """Typed Verdict.top conclusion matching danh-muc-su-kien.yaml."""

    hypothesis_kind: HypothesisKind
    id: str

    def __post_init__(self) -> None:
        if not isinstance(self.hypothesis_kind, str):
            raise TypeError(f"hypothesis_kind must be a str, got {type(self.hypothesis_kind).__name__}")
        if self.hypothesis_kind not in VALID_HYPOTHESIS_KINDS:
            raise ValueError(
                f"hypothesis_kind must be one of {sorted(VALID_HYPOTHESIS_KINDS)}, got {self.hypothesis_kind!r}"
            )
        object.__setattr__(self, "id", _validate_non_empty_str(self.id, "expected_top.id"))

    def to_dict(self) -> dict[str, str]:
        """Return a canonical JSON-serializable dict matching Verdict.top."""
        return {
            "hypothesis_kind": self.hypothesis_kind,
            "id": self.id,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ExpectedTop:
        """Build and validate an ExpectedTop from a mapping."""
        if not isinstance(data, Mapping):
            raise TypeError(f"expected_top must be a mapping, got {type(data).__name__}")
        allowed = {"hypothesis_kind", "id"}
        unknown = set(data.keys()) - allowed
        if unknown:
            raise ValueError(f"unknown keys in expected_top: {sorted(unknown)}")
        for required in ("hypothesis_kind", "id"):
            if required not in data:
                raise ValueError(f"missing required key in expected_top: {required}")
        return cls(hypothesis_kind=data["hypothesis_kind"], id=data["id"])


@dataclass(frozen=True, slots=True)
class AnswerCase:
    """Validated synthetic case record inside an answer manifest."""

    case_id: str
    scenario_id: ScenarioId
    expected_top: ExpectedTop
    started_at: int
    entity_ids: tuple[str, ...]
    decisive_event_ids: tuple[str, ...] = ()
    details: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "case_id", _validate_non_empty_str(self.case_id, "case_id"))
        if not isinstance(self.scenario_id, str):
            raise TypeError(f"scenario_id must be a str, got {type(self.scenario_id).__name__}")
        if self.scenario_id not in VALID_SCENARIO_IDS:
            raise ValueError(f"scenario_id must be one of {sorted(VALID_SCENARIO_IDS)}, got {self.scenario_id!r}")
        if not isinstance(self.expected_top, ExpectedTop):
            raise TypeError(f"expected_top must be an ExpectedTop, got {type(self.expected_top).__name__}")
        object.__setattr__(self, "started_at", _validate_int(self.started_at, "started_at", minimum=0))
        object.__setattr__(self, "entity_ids", _validate_ledger_entity_ids(self.entity_ids, "entity_ids"))
        object.__setattr__(
            self,
            "decisive_event_ids",
            _validate_id_sequence(self.decisive_event_ids, "decisive_event_ids"),
        )
        object.__setattr__(self, "details", _freeze_mapping(self.details, "details"))

    def to_dict(self) -> dict[str, Any]:
        """Return a canonical JSON-serializable dict representation."""
        return {
            "case_id": self.case_id,
            "decisive_event_ids": list(self.decisive_event_ids),
            "details": _thaw_json_value(self.details),
            "entity_ids": list(self.entity_ids),
            "expected_top": self.expected_top.to_dict(),
            "scenario_id": self.scenario_id,
            "started_at": self.started_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AnswerCase:
        """Build and validate an AnswerCase from a mapping."""
        if not isinstance(data, Mapping):
            raise TypeError(f"case record must be a mapping, got {type(data).__name__}")
        allowed = {
            "case_id",
            "scenario_id",
            "expected_top",
            "started_at",
            "entity_ids",
            "decisive_event_ids",
            "details",
        }
        unknown = set(data.keys()) - allowed
        if unknown:
            raise ValueError(f"unknown keys in case record: {sorted(unknown)}")
        for required in ("case_id", "scenario_id", "expected_top", "started_at", "entity_ids"):
            if required not in data:
                raise ValueError(f"missing required key in case record: {required}")
        return cls(
            case_id=data["case_id"],
            scenario_id=data["scenario_id"],
            expected_top=ExpectedTop.from_dict(data["expected_top"]),
            started_at=data["started_at"],
            entity_ids=data["entity_ids"],
            decisive_event_ids=data.get("decisive_event_ids", ()),
            details=data.get("details", {}),
        )


@dataclass(frozen=True, slots=True)
class AnswerManifest:
    """Versioned, deterministic ground-truth manifest bound to one generator ledger."""

    seed: int
    seed_use: SeedUse
    profile: WorldProfile
    ledger_head_hash: str
    generator_version: str
    cases: tuple[AnswerCase, ...] = ()
    manifest_version: int = MANIFEST_VERSION
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        seed = _validate_int(self.seed, "seed", minimum=0)
        if not isinstance(self.seed_use, str):
            raise TypeError(f"seed_use must be a str, got {type(self.seed_use).__name__}")
        if self.seed_use not in VALID_SEED_USES:
            raise ValueError(f"seed_use must be one of {sorted(VALID_SEED_USES)}, got {self.seed_use!r}")
        if not isinstance(self.profile, str):
            raise TypeError(f"profile must be a str, got {type(self.profile).__name__}")
        if self.profile not in VALID_PROFILES:
            raise ValueError(f"profile must be one of {sorted(VALID_PROFILES)}, got {self.profile!r}")
        ledger_head = _parse_sha256_hex(self.ledger_head_hash, "ledger_head_hash")
        gen_version = _validate_non_empty_str(self.generator_version, "generator_version")
        manifest_ver = _validate_int(self.manifest_version, "manifest_version", minimum=1)
        if manifest_ver != MANIFEST_VERSION:
            raise ValueError(f"unsupported manifest_version: {manifest_ver}")

        if isinstance(self.cases, (str, bytes, bytearray)) or not isinstance(self.cases, Sequence):
            raise TypeError(f"cases must be a sequence of AnswerCase, got {type(self.cases).__name__}")
        seen_ids: set[str] = set()
        validated_cases: list[AnswerCase] = []
        for idx, item in enumerate(self.cases):
            if not isinstance(item, AnswerCase):
                raise TypeError(f"cases[{idx}] must be an AnswerCase, got {type(item).__name__}")
            if item.case_id in seen_ids:
                raise ValueError(f"duplicate case_id in manifest: {item.case_id!r}")
            seen_ids.add(item.case_id)
            validated_cases.append(item)

        object.__setattr__(self, "seed", seed)
        object.__setattr__(self, "ledger_head_hash", ledger_head)
        object.__setattr__(self, "generator_version", gen_version)
        object.__setattr__(self, "manifest_version", manifest_ver)
        object.__setattr__(self, "cases", tuple(validated_cases))
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata, "metadata"))

    def to_dict(self) -> dict[str, Any]:
        """Return a canonical JSON-serializable dict representation."""
        return {
            "cases": [case.to_dict() for case in self.cases],
            "generator_version": self.generator_version,
            "ledger_head_hash": self.ledger_head_hash,
            "manifest_version": self.manifest_version,
            "metadata": _thaw_json_value(self.metadata),
            "profile": self.profile,
            "seed": self.seed,
            "seed_use": self.seed_use,
        }

    def to_bytes(self) -> bytes:
        """Encode the manifest to deterministic canonical UTF-8 JSON bytes."""
        return canonical(self.to_dict())

    def sha256(self) -> str:
        """Return the SHA-256 hex digest of the canonical manifest bytes."""
        return sha256_hex(self.to_bytes())

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AnswerManifest:
        """Build and validate an AnswerManifest from a mapping."""
        if not isinstance(data, Mapping):
            raise TypeError(f"manifest must be a mapping, got {type(data).__name__}")
        allowed = {
            "manifest_version",
            "seed",
            "seed_use",
            "profile",
            "ledger_head_hash",
            "generator_version",
            "metadata",
            "cases",
        }
        unknown = set(data.keys()) - allowed
        if unknown:
            raise ValueError(f"unknown keys in manifest: {sorted(unknown)}")
        required_keys = (
            "manifest_version",
            "seed",
            "seed_use",
            "profile",
            "ledger_head_hash",
            "generator_version",
            "cases",
        )
        for required in required_keys:
            if required not in data:
                raise ValueError(f"missing required key in manifest: {required}")
        raw_cases = data["cases"]
        if isinstance(raw_cases, (str, bytes, bytearray)) or not isinstance(raw_cases, Sequence):
            raise TypeError(f"cases must be a sequence, got {type(raw_cases).__name__}")
        cases = tuple(AnswerCase.from_dict(item) for item in raw_cases)
        return cls(
            seed=data["seed"],
            seed_use=data["seed_use"],
            profile=data["profile"],
            ledger_head_hash=data["ledger_head_hash"],
            generator_version=data["generator_version"],
            cases=cases,
            manifest_version=data["manifest_version"],
            metadata=data.get("metadata", {}),
        )


@dataclass(frozen=True, slots=True)
class SealedAnswerRef:
    """Private-caller reference to a sealed answer artifact (paths and hash only)."""

    manifest_path: Path
    seal_path: Path
    sha256: str


def _coerce_dir_path(value: Path | str, name: str) -> Path:
    if isinstance(value, str):
        if not value.strip():
            raise ValueError(f"{name} must be a non-empty path")
        return Path(value)
    if isinstance(value, os.PathLike):
        text = str(os.fspath(value))
        if not text.strip():
            raise ValueError(f"{name} must be a non-empty path")
        return Path(value)
    raise TypeError(f"{name} must be a Path or str, got {type(value).__name__}")


def _resolve_protected_roots(protected_roots: Sequence[Path | str]) -> list[Path]:
    if isinstance(protected_roots, (str, bytes, bytearray)) or not isinstance(protected_roots, Sequence):
        raise TypeError("protected_roots must be a sequence of paths")

    roots: list[Path] = []
    discovered = discover_code_root()
    if discovered is not None:
        roots.append(discovered)

    for idx, item in enumerate(protected_roots):
        candidate = _coerce_dir_path(item, f"protected_roots[{idx}]")
        resolved_candidate = candidate.resolve()
        if not resolved_candidate.exists() or not resolved_candidate.is_dir():
            raise ProtectedPathError(
                f"protected_roots[{idx}] must be an existing directory: {str(candidate)!r}"
            )
        roots.append(candidate)

    if not roots:
        raise ProtectedPathError(
            "cannot determine protected code root outside a repository with pyproject.toml; "
            "pass explicit protected_roots"
        )
    return roots


def _ensure_outside_protected_roots(
    raw_path: Path,
    protected_roots: Sequence[Path | str],
    *,
    path_label: str,
) -> Path:
    roots = _resolve_protected_roots(protected_roots)

    lexical_out = Path(os.path.abspath(raw_path))
    resolved_out = raw_path.resolve()

    for root in roots:
        lexical_root = Path(os.path.abspath(root))
        resolved_root = root.resolve()
        if (
            resolved_out.is_relative_to(resolved_root)
            or lexical_out.is_relative_to(lexical_root)
            or resolved_out.is_relative_to(lexical_root)
            or lexical_out.is_relative_to(resolved_root)
        ):
            raise ProtectedPathError(
                f"{path_label} {str(raw_path)!r} resolves inside protected code root {str(root)!r}"
            )
    return resolved_out


def validate_output_dir(
    output_dir: Path | str,
    *,
    protected_roots: Sequence[Path | str] = (),
) -> Path:
    """Resolve output_dir and forbid any path inside protected code roots (fail-closed)."""
    raw_path = _coerce_dir_path(output_dir, "output_dir")
    resolved_out = _ensure_outside_protected_roots(raw_path, protected_roots, path_label="output_dir")

    if resolved_out.exists() and not resolved_out.is_dir():
        raise NotADirectoryError(f"output_dir exists and is not a directory: {resolved_out}")
    return resolved_out


def validate_manifest_ledger(manifest: AnswerManifest, ledger: Ledger) -> None:
    """Verify manifest.ledger_head_hash and every case entity_id against an actual Ledger."""
    if not isinstance(manifest, AnswerManifest):
        raise TypeError(f"manifest must be an AnswerManifest, got {type(manifest).__name__}")
    if not isinstance(ledger, Ledger):
        raise TypeError(f"ledger must be an evidentia.ledger.Ledger, got {type(ledger).__name__}")

    head = ledger.head()
    if not isinstance(head, Mapping) or "hash" not in head or "ledger_offset" not in head:
        raise ValueError("ledger.head() must return a mapping with 'hash' and 'ledger_offset'")
    actual_head_hash = _parse_sha256_hex(head["hash"], "ledger.head()['hash']")
    if not hmac.compare_digest(actual_head_hash, manifest.ledger_head_hash):
        raise ValueError(
            f"manifest ledger_head_hash {manifest.ledger_head_hash} does not match "
            f"ledger head {actual_head_hash}"
        )

    head_offset = _validate_int(head["ledger_offset"], "ledger.head()['ledger_offset']", minimum=0)
    if not manifest.cases:
        return
    if head_offset == 0:
        raise ValueError("cannot bind manifest cases to an empty ledger (ledger_offset=0)")

    events = ledger.scan(end=head_offset, type_=("PartyRegistered", "AccountOpened"))
    known_entity_ids: set[str] = set()
    for event in events:
        if not isinstance(event, Mapping):
            continue
        payload = event.get("payload")
        if not isinstance(payload, Mapping):
            continue
        event_type = event.get("type")
        if event_type == "PartyRegistered":
            entity_id = payload.get("party_id")
        elif event_type == "AccountOpened":
            entity_id = payload.get("account_id")
        else:
            continue
        if isinstance(entity_id, str):
            known_entity_ids.add(entity_id)

    for case in manifest.cases:
        for entity_id in case.entity_ids:
            if entity_id not in known_entity_ids:
                raise ValueError(
                    f"case {case.case_id!r} references unknown entity_id {entity_id!r} "
                    f"not present in PartyRegistered/AccountOpened up to offset {head_offset}"
                )


def seal_answers(
    manifest: AnswerManifest,
    output_dir: Path | str,
    ledger: Ledger,
    *,
    protected_roots: Sequence[Path | str] = (),
    seed_registry: SeedRegistry | None = None,
) -> SealedAnswerRef:
    """Seal an answer manifest after binding it to its ledger, without overwriting.

    When the opt-in ``seed_registry`` is provided, ``seed_registry.reserve``
    is called before creating or writing ``answers.json`` and
    ``answers.sha256``. If reservation succeeds and a subsequent artifact write
    fails, the reservation can remain in ``seed_registry``.
    """
    if not isinstance(manifest, AnswerManifest):
        raise TypeError(f"manifest must be an AnswerManifest, got {type(manifest).__name__}")
    if not isinstance(ledger, Ledger):
        raise TypeError(f"ledger must be an evidentia.ledger.Ledger, got {type(ledger).__name__}")

    reserve_fn = None
    if seed_registry is not None:
        reserve_fn = getattr(seed_registry, "reserve", None)
        if not callable(reserve_fn):
            raise TypeError(
                "seed_registry must provide a callable reserve(seed, seed_use), "
                f"got {type(seed_registry).__name__}"
            )

    target_dir = validate_output_dir(output_dir, protected_roots=protected_roots)
    validate_manifest_ledger(manifest, ledger)
    payload = manifest.to_bytes()
    digest = sha256_hex(payload)
    seal_payload = f"{digest}  {ANSWERS_FILENAME}\n".encode()

    manifest_path = target_dir / ANSWERS_FILENAME
    seal_path = target_dir / SEAL_FILENAME

    if target_dir.exists():
        for existing in (manifest_path, seal_path):
            if existing.exists() or existing.is_symlink():
                raise FileExistsError(f"refusing to overwrite existing answer artifact: {existing}")

    if reserve_fn is not None:
        reserve_fn(manifest.seed, manifest.seed_use)

    target_dir.mkdir(parents=True, exist_ok=True)
    for existing in (manifest_path, seal_path):
        if existing.exists() or existing.is_symlink():
            raise FileExistsError(f"refusing to overwrite existing answer artifact: {existing}")

    created_manifest = False
    created_seal = False
    try:
        with manifest_path.open("xb") as handle:
            created_manifest = True
            handle.write(payload)
        with seal_path.open("xb") as handle:
            created_seal = True
            handle.write(seal_payload)
    except BaseException:
        if created_seal:
            try:
                seal_path.unlink(missing_ok=True)
            except OSError:
                pass
        if created_manifest:
            try:
                manifest_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise

    return SealedAnswerRef(
        manifest_path=manifest_path.resolve(),
        seal_path=seal_path.resolve(),
        sha256=digest,
    )


def _parse_seal_file(seal_path: Path) -> str:
    raw = seal_path.read_text(encoding="utf-8")
    lines = raw.splitlines()
    if len(lines) != 1:
        raise AnswerTamperError(f"invalid seal file format in {seal_path}")
    parts = lines[0].split("  ")
    if len(parts) != 2 or parts[1] != ANSWERS_FILENAME:
        raise AnswerTamperError(f"invalid seal entry in {seal_path}")
    digest = parts[0]
    if not _is_lower_hex64(digest):
        raise AnswerTamperError(f"invalid seal digest in {seal_path}")
    return digest


def verify_sealed_answers(
    manifest_path: Path | str,
    expected_sha256: str,
    *,
    seal_path: Path | str | None = None,
    ledger: Ledger | None = None,
) -> AnswerManifest:
    """Verify a sealed answer artifact against a pre-run SHA-256 digest and load it."""
    expected = _parse_sha256_hex(expected_sha256, "expected_sha256")
    raw_bytes = Path(manifest_path).read_bytes()
    actual = sha256_hex(raw_bytes)
    if not hmac.compare_digest(actual, expected):
        raise AnswerTamperError(f"answer manifest SHA-256 mismatch: expected {expected}, got {actual}")

    if seal_path is not None:
        seal_digest = _parse_seal_file(Path(seal_path))
        if not hmac.compare_digest(seal_digest, expected):
            raise AnswerTamperError(f"seal file SHA-256 mismatch: expected {expected}, got {seal_digest}")

    try:
        decoded = json.loads(raw_bytes.decode("utf-8"), parse_float=_reject_float)
    except UnicodeDecodeError as exc:
        raise AnswerTamperError("answer manifest is not valid UTF-8") from exc
    except json.JSONDecodeError as exc:
        raise AnswerTamperError("answer manifest is not valid JSON") from exc

    manifest = AnswerManifest.from_dict(decoded)
    if manifest.to_bytes() != raw_bytes:
        raise AnswerTamperError("answer manifest is not in canonical byte form")
    if ledger is not None:
        validate_manifest_ledger(manifest, ledger)
    return manifest
