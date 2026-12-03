"""Versioned synthetic answer manifest and pre-run SHA-256 sealing (L3 groundwork)."""

from __future__ import annotations

import hmac
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from evidentia.canon import canonical, sha256_hex

SeedUse = Literal["tuning", "report"]

MANIFEST_VERSION = 1
VALID_SEED_USES = frozenset({"tuning", "report"})
ANSWERS_FILENAME = "answers.json"
SEAL_FILENAME = "answers.sha256"
DEFAULT_CODE_ROOT = Path(__file__).resolve().parents[2]
_HEX_CHARS = frozenset("0123456789abcdef")


class ProtectedPathError(ValueError):
    """Raised when an answer output path resolves inside a protected code root."""


class AnswerTamperError(ValueError):
    """Raised when a sealed answer manifest or its SHA-256 seal fails verification."""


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
    if len(text) != 64 or any(ch not in _HEX_CHARS for ch in text):
        raise ValueError(f"{name} must be a 64-character lowercase hex SHA-256 digest")
    return text


def _reject_float(token: str) -> Any:
    raise TypeError(f"float not allowed in answer manifest JSON: {token!r}")


@dataclass(frozen=True, slots=True)
class AnswerCase:
    """Validated synthetic case record inside an answer manifest."""

    case_id: str
    label: str
    entity_ids: tuple[str, ...] = ()
    decisive_event_ids: tuple[str, ...] = ()
    details: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "case_id", _validate_non_empty_str(self.case_id, "case_id"))
        object.__setattr__(self, "label", _validate_non_empty_str(self.label, "label"))
        object.__setattr__(self, "entity_ids", _validate_id_sequence(self.entity_ids, "entity_ids"))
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
            "label": self.label,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AnswerCase:
        """Build and validate an AnswerCase from a mapping."""
        if not isinstance(data, Mapping):
            raise TypeError(f"case record must be a mapping, got {type(data).__name__}")
        allowed = {"case_id", "label", "entity_ids", "decisive_event_ids", "details"}
        unknown = set(data.keys()) - allowed
        if unknown:
            raise ValueError(f"unknown keys in case record: {sorted(unknown)}")
        for required in ("case_id", "label"):
            if required not in data:
                raise ValueError(f"missing required key in case record: {required}")
        return cls(
            case_id=data["case_id"],
            label=data["label"],
            entity_ids=data.get("entity_ids", ()),
            decisive_event_ids=data.get("decisive_event_ids", ()),
            details=data.get("details", {}),
        )


@dataclass(frozen=True, slots=True)
class AnswerManifest:
    """Versioned, deterministic ground-truth manifest for one generator run."""

    seed: int
    seed_use: SeedUse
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
        object.__setattr__(self, "generator_version", gen_version)
        object.__setattr__(self, "manifest_version", manifest_ver)
        object.__setattr__(self, "cases", tuple(validated_cases))
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata, "metadata"))

    def to_dict(self) -> dict[str, Any]:
        """Return a canonical JSON-serializable dict representation."""
        return {
            "cases": [case.to_dict() for case in self.cases],
            "generator_version": self.generator_version,
            "manifest_version": self.manifest_version,
            "metadata": _thaw_json_value(self.metadata),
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
            "generator_version",
            "metadata",
            "cases",
        }
        unknown = set(data.keys()) - allowed
        if unknown:
            raise ValueError(f"unknown keys in manifest: {sorted(unknown)}")
        for required in ("manifest_version", "seed", "seed_use", "generator_version", "cases"):
            if required not in data:
                raise ValueError(f"missing required key in manifest: {required}")
        raw_cases = data["cases"]
        if isinstance(raw_cases, (str, bytes, bytearray)) or not isinstance(raw_cases, Sequence):
            raise TypeError(f"cases must be a sequence, got {type(raw_cases).__name__}")
        cases = tuple(AnswerCase.from_dict(item) for item in raw_cases)
        return cls(
            seed=data["seed"],
            seed_use=data["seed_use"],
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


def validate_output_dir(
    output_dir: Path | str,
    *,
    protected_roots: Sequence[Path | str] = (),
) -> Path:
    """Resolve output_dir and forbid any path inside protected code roots."""
    raw_path = _coerce_dir_path(output_dir, "output_dir")
    if isinstance(protected_roots, (str, bytes, bytearray)) or not isinstance(protected_roots, Sequence):
        raise TypeError("protected_roots must be a sequence of paths")

    roots = [DEFAULT_CODE_ROOT]
    for idx, item in enumerate(protected_roots):
        roots.append(_coerce_dir_path(item, f"protected_roots[{idx}]"))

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
                f"output_dir {str(raw_path)!r} resolves inside protected code root {str(root)!r}"
            )

    if resolved_out.exists() and not resolved_out.is_dir():
        raise NotADirectoryError(f"output_dir exists and is not a directory: {resolved_out}")
    return resolved_out


def seal_answers(
    manifest: AnswerManifest,
    output_dir: Path | str,
    *,
    protected_roots: Sequence[Path | str] = (),
) -> SealedAnswerRef:
    """Seal an answer manifest into an external directory without overwriting."""
    if not isinstance(manifest, AnswerManifest):
        raise TypeError(f"manifest must be an AnswerManifest, got {type(manifest).__name__}")

    target_dir = validate_output_dir(output_dir, protected_roots=protected_roots)
    payload = manifest.to_bytes()
    digest = sha256_hex(payload)
    seal_payload = f"{digest}  {ANSWERS_FILENAME}\n".encode()

    target_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = target_dir / ANSWERS_FILENAME
    seal_path = target_dir / SEAL_FILENAME

    for existing in (manifest_path, seal_path):
        if existing.exists() or existing.is_symlink():
            raise FileExistsError(f"refusing to overwrite existing answer artifact: {existing}")

    created_manifest = False
    try:
        with manifest_path.open("xb") as handle:
            handle.write(payload)
        created_manifest = True
        with seal_path.open("xb") as handle:
            handle.write(seal_payload)
    except FileExistsError:
        if created_manifest:
            manifest_path.unlink(missing_ok=True)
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
    if len(digest) != 64 or any(ch not in _HEX_CHARS for ch in digest):
        raise AnswerTamperError(f"invalid seal digest in {seal_path}")
    return digest


def verify_sealed_answers(
    manifest_path: Path | str,
    expected_sha256: str,
    *,
    seal_path: Path | str | None = None,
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
    return manifest
