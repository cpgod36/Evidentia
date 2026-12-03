"""Tests for L3 answer manifest groundwork (fictitious synthetic records only)."""

from __future__ import annotations

import hashlib
from dataclasses import fields
from pathlib import Path
from typing import Any, Self

import pytest
import yaml

import evidentia_gen.answers as answers_mod
from evidentia.canon import canonical
from evidentia_gen.answers import (
    DEFAULT_CODE_ROOT,
    VALID_HYPOTHESIS_KINDS,
    VALID_PROFILES,
    VALID_SCENARIO_IDS,
    AnswerCase,
    AnswerManifest,
    AnswerTamperError,
    ExpectedTop,
    ProtectedPathError,
    SealedAnswerRef,
    discover_code_root,
    load_normative_schema,
    seal_answers,
    validate_output_dir,
    verify_sealed_answers,
)

_SAMPLE_HEAD_HASH = "a" * 64
_OTHER_HEAD_HASH = "b" * 64
_SAMPLE_STARTED_AT = 1_767_571_200_000_000


def _sample_case(
    *,
    case_id: str = "SYNTH-CASE-01",
    scenario_id: str = "K1",
    hypothesis_kind: str = "typology",
    top_id: str = "ponzi",
    started_at: int = _SAMPLE_STARTED_AT,
    entity_ids: tuple[str, ...] = ("party:syn:101", "acc:syn:102"),
    decisive_event_ids: tuple[str, ...] = ("EVT-5001",),
    details: dict[str, Any] | None = None,
) -> AnswerCase:
    return AnswerCase(
        case_id=case_id,
        scenario_id=scenario_id,
        expected_top=ExpectedTop(
            hypothesis_kind=hypothesis_kind,  # type: ignore[arg-type]
            id=top_id,
        ),
        started_at=started_at,
        entity_ids=entity_ids,
        decisive_event_ids=decisive_event_ids,
        details={"window_days": 14, "flag": True} if details is None else details,
    )


def _sample_manifest(
    *,
    seed: int = 42,
    seed_use: str = "tuning",
    profile: str = "demo",
    ledger_head_hash: str = _SAMPLE_HEAD_HASH,
) -> AnswerManifest:
    return AnswerManifest(
        seed=seed,
        seed_use=seed_use,  # type: ignore[arg-type]
        profile=profile,  # type: ignore[arg-type]
        ledger_head_hash=ledger_head_hash,
        generator_version="0.1.0-dev",
        metadata={"note": "baseline", "cohort": 1},
        cases=(_sample_case(),),
    )


def test_S5_normative_yaml_alignment() -> None:
    assert DEFAULT_CODE_ROOT is not None
    catalog_path = DEFAULT_CODE_ROOT / "docs" / "dac-ta" / "danh-muc-su-kien.yaml"
    spec_path = DEFAULT_CODE_ROOT / "docs" / "dac-ta" / "kich-ban.yaml"

    kinds, scenarios, profiles = load_normative_schema(
        catalog_path=catalog_path,
        specification_path=spec_path,
    )
    assert VALID_HYPOTHESIS_KINDS == kinds
    assert VALID_SCENARIO_IDS == scenarios
    assert VALID_PROFILES == profiles

    raw_spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    assert VALID_SCENARIO_IDS == frozenset(raw_spec["scenarios"].keys())
    assert VALID_PROFILES == frozenset(raw_spec["profiles"].keys())
    assert {"typology", "look_alike", "novel_legit", "unclassified", "no_match"} == VALID_HYPOTHESIS_KINDS


def test_S5_exact_known_bytes_and_sha256(tmp_path: Path) -> None:
    manifest = AnswerManifest(
        seed=42,
        seed_use="tuning",
        profile="demo",
        ledger_head_hash=_SAMPLE_HEAD_HASH,
        generator_version="0.1.0-dev",
        metadata={"note": "baseline"},
        cases=(
            AnswerCase(
                case_id="SYNTH-CASE-01",
                scenario_id="K1",
                expected_top=ExpectedTop(hypothesis_kind="typology", id="ponzi"),
                started_at=_SAMPLE_STARTED_AT,
                entity_ids=("party:syn:101", "acc:syn:102"),
                decisive_event_ids=("EVT-5001",),
                details={"window_days": 14},
            ),
        ),
    )
    expected_bytes = (
        b'{"cases":[{"case_id":"SYNTH-CASE-01","decisive_event_ids":["EVT-5001"],'
        b'"details":{"window_days":14},"entity_ids":["party:syn:101","acc:syn:102"],'
        b'"expected_top":{"hypothesis_kind":"typology","id":"ponzi"},'
        b'"scenario_id":"K1","started_at":1767571200000000}],'
        b'"generator_version":"0.1.0-dev",'
        b'"ledger_head_hash":"' + _SAMPLE_HEAD_HASH.encode("ascii") + b'",'
        b'"manifest_version":1,"metadata":{"note":"baseline"},'
        b'"profile":"demo","seed":42,"seed_use":"tuning"}'
    )
    expected_hash = hashlib.sha256(expected_bytes).hexdigest()

    assert manifest.to_bytes() == expected_bytes
    assert manifest.sha256() == expected_hash

    ref = seal_answers(manifest, tmp_path / "out")
    assert ref.sha256 == expected_hash
    assert ref.manifest_path.read_bytes() == expected_bytes
    assert ref.seal_path.read_text(encoding="utf-8") == f"{expected_hash}  answers.json\n"


def test_S5_determinism_across_key_order_and_runs(tmp_path: Path) -> None:
    m1 = AnswerManifest(
        seed=777,
        seed_use="report",
        profile="full",
        ledger_head_hash=_SAMPLE_HEAD_HASH,
        generator_version="0.1.0-dev",
        metadata={"zeta": 2, "alpha": 1},
        cases=(
            _sample_case(
                case_id="SYNTH-CASE-A",
                scenario_id="K3",
                hypothesis_kind="look_alike",
                top_id="hui",
                entity_ids=("acc:syn:a",),
                decisive_event_ids=("EVT-A",),
                details={"second": "y", "first": "x"},
            ),
        ),
    )
    m2 = AnswerManifest(
        seed=777,
        seed_use="report",
        profile="full",
        ledger_head_hash=_SAMPLE_HEAD_HASH,
        generator_version="0.1.0-dev",
        metadata={"alpha": 1, "zeta": 2},
        cases=(
            _sample_case(
                case_id="SYNTH-CASE-A",
                scenario_id="K3",
                hypothesis_kind="look_alike",
                top_id="hui",
                entity_ids=("acc:syn:a",),
                decisive_event_ids=("EVT-A",),
                details={"first": "x", "second": "y"},
            ),
        ),
    )

    assert m1.to_bytes() == m2.to_bytes()
    assert m1.sha256() == m2.sha256()

    ref1 = seal_answers(m1, tmp_path / "run_1")
    ref2 = seal_answers(m2, tmp_path / "run_2")
    assert ref1.sha256 == ref2.sha256
    assert ref1.manifest_path.read_bytes() == ref2.manifest_path.read_bytes()
    assert ref1.seal_path.read_bytes() == ref2.seal_path.read_bytes()


def test_S5_sealed_ref_exposes_path_and_hash_only(tmp_path: Path) -> None:
    manifest = _sample_manifest()
    ref = seal_answers(manifest, tmp_path / "private_out")

    assert isinstance(ref, SealedAnswerRef)
    assert [f.name for f in fields(ref)] == ["manifest_path", "seal_path", "sha256"]

    loaded = verify_sealed_answers(ref.manifest_path, ref.sha256, seal_path=ref.seal_path)
    assert loaded == manifest


def test_T6_tamper_manifest_rejected(tmp_path: Path) -> None:
    ref = seal_answers(_sample_manifest(), tmp_path / "out")
    original = ref.manifest_path.read_bytes()
    tampered = original.replace(b'"ponzi"', b'"other"')
    ref.manifest_path.write_bytes(tampered)

    with pytest.raises(AnswerTamperError):
        verify_sealed_answers(ref.manifest_path, ref.sha256, seal_path=ref.seal_path)


def test_T6_tamper_seal_file_and_expected_hash_rejected(tmp_path: Path) -> None:
    ref = seal_answers(_sample_manifest(), tmp_path / "out")
    bad_hash = ("0" if ref.sha256[0] != "0" else "1") + ref.sha256[1:]

    with pytest.raises(AnswerTamperError):
        verify_sealed_answers(ref.manifest_path, bad_hash, seal_path=ref.seal_path)

    ref.seal_path.write_text(f"{bad_hash}  answers.json\n", encoding="utf-8")
    with pytest.raises(AnswerTamperError):
        verify_sealed_answers(ref.manifest_path, ref.sha256, seal_path=ref.seal_path)

    # Kills mutation removing `parts[1] != ANSWERS_FILENAME` in `_parse_seal_file`.
    ref.seal_path.write_text(f"{ref.sha256}  other.json\n", encoding="utf-8")
    with pytest.raises(AnswerTamperError):
        verify_sealed_answers(ref.manifest_path, ref.sha256, seal_path=ref.seal_path)

    # Kills mutation removing hex validation in `_parse_seal_file`.
    ref.seal_path.write_text(f"{ref.sha256.upper()}  answers.json\n", encoding="utf-8")
    with pytest.raises(AnswerTamperError):
        verify_sealed_answers(ref.manifest_path, ref.sha256, seal_path=ref.seal_path)


def test_T6_rejects_uppercase_and_nonhex_expected_sha256(tmp_path: Path) -> None:
    ref = seal_answers(_sample_manifest(), tmp_path / "out")

    # Must fail input validation (ValueError, NOT AnswerTamperError) before digest comparison.
    for bad_expected in (
        ref.sha256.upper(),
        "g" + ref.sha256[1:],
        ref.sha256[:-1],
    ):
        with pytest.raises(ValueError) as exc_info:
            verify_sealed_answers(ref.manifest_path, bad_expected, seal_path=ref.seal_path)
        assert not isinstance(exc_info.value, AnswerTamperError)


def test_T6_non_canonical_bytes_rejected_even_with_matching_hash(tmp_path: Path) -> None:
    ref = seal_answers(_sample_manifest(), tmp_path / "out")
    pretty_bytes = ref.manifest_path.read_bytes() + b"\n"
    pretty_hash = hashlib.sha256(pretty_bytes).hexdigest()
    ref.manifest_path.write_bytes(pretty_bytes)
    ref.seal_path.write_text(f"{pretty_hash}  answers.json\n", encoding="utf-8")

    with pytest.raises(AnswerTamperError):
        verify_sealed_answers(ref.manifest_path, pretty_hash, seal_path=ref.seal_path)


def test_S5_no_overwrite_existing_artifacts(tmp_path: Path) -> None:
    out_dir = tmp_path / "out"
    m1 = _sample_manifest(seed=42, seed_use="tuning")
    m2 = _sample_manifest(seed=99, seed_use="report")

    ref = seal_answers(m1, out_dir)
    before_manifest = ref.manifest_path.read_bytes()
    before_seal = ref.seal_path.read_bytes()

    with pytest.raises(FileExistsError):
        seal_answers(m2, out_dir)

    assert ref.manifest_path.read_bytes() == before_manifest
    assert ref.seal_path.read_bytes() == before_seal


def test_S5_partial_existing_artifact_preserved_and_nothing_created(tmp_path: Path) -> None:
    out_seal = tmp_path / "out_seal"
    out_seal.mkdir()
    (out_seal / "answers.sha256").write_text("stale\n", encoding="utf-8")

    with pytest.raises(FileExistsError):
        seal_answers(_sample_manifest(), out_seal)

    assert (out_seal / "answers.sha256").read_text(encoding="utf-8") == "stale\n"
    assert not (out_seal / "answers.json").exists()

    out_manifest = tmp_path / "out_manifest"
    out_manifest.mkdir()
    (out_manifest / "answers.json").write_bytes(b"preexisting")

    with pytest.raises(FileExistsError):
        seal_answers(_sample_manifest(), out_manifest)

    assert (out_manifest / "answers.json").read_bytes() == b"preexisting"
    assert not (out_manifest / "answers.sha256").exists()


def test_S5_cleanup_only_created_files_on_non_file_exists_hash_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out_open_fail = tmp_path / "out_open_fail"
    out_open_fail.mkdir()
    keep_open = out_open_fail / "keep.txt"
    keep_open.write_bytes(b"keep-me")

    real_open = Path.open

    def fail_seal_open(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        if self.name == "answers.sha256" and "x" in mode:
            raise OSError("simulated disk error opening seal file")
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_seal_open)

    with pytest.raises(OSError):
        seal_answers(_sample_manifest(), out_open_fail)

    assert not (out_open_fail / "answers.json").exists()
    assert not (out_open_fail / "answers.sha256").exists()
    assert keep_open.read_bytes() == b"keep-me"

    monkeypatch.undo()

    out_write_fail = tmp_path / "out_write_fail"
    out_write_fail.mkdir()
    keep_write = out_write_fail / "keep.txt"
    keep_write.write_bytes(b"keep-me-too")

    class _FailingWriteHandle:
        def __init__(self, inner: Any) -> None:
            self._inner = inner

        def write(self, data: bytes) -> int:
            self._inner.close()
            raise OSError("simulated disk full writing seal file")

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *args: object) -> None:
            self._inner.close()

    def fail_seal_write(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        handle = real_open(self, mode, *args, **kwargs)
        if self.name == "answers.sha256" and "x" in mode:
            return _FailingWriteHandle(handle)
        return handle

    monkeypatch.setattr(Path, "open", fail_seal_write)

    with pytest.raises(OSError):
        seal_answers(_sample_manifest(), out_write_fail)

    assert not (out_write_fail / "answers.json").exists()
    assert not (out_write_fail / "answers.sha256").exists()
    assert keep_write.read_bytes() == b"keep-me-too"


def test_S5_concurrent_seal_file_preserved_when_manifest_cleaned(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out_dir = tmp_path / "out_race"
    out_dir.mkdir()
    real_open = Path.open

    def inject_concurrent_seal(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        if self.name == "answers.sha256" and "x" in mode and not self.exists():
            self.write_text("concurrent-seal\n", encoding="utf-8")
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", inject_concurrent_seal)

    with pytest.raises(FileExistsError):
        seal_answers(_sample_manifest(), out_dir)

    assert not (out_dir / "answers.json").exists()
    assert (out_dir / "answers.sha256").read_text(encoding="utf-8") == "concurrent-seal\n"


def test_S5_output_inside_default_and_protected_code_roots_forbidden(tmp_path: Path) -> None:
    assert DEFAULT_CODE_ROOT is not None
    for bad_path in (DEFAULT_CODE_ROOT, DEFAULT_CODE_ROOT / "answers_out", DEFAULT_CODE_ROOT / "src" / "out"):
        with pytest.raises(ProtectedPathError):
            validate_output_dir(bad_path)
        with pytest.raises(ProtectedPathError):
            seal_answers(_sample_manifest(), bad_path)

    fake_repo = tmp_path / "code_repo"
    fake_repo.mkdir()
    for bad_path in (fake_repo, fake_repo / "nested"):
        with pytest.raises(ProtectedPathError):
            seal_answers(_sample_manifest(), bad_path, protected_roots=(fake_repo,))


def test_S5_wheel_like_environment_fails_closed_unless_explicit_protected_roots(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wheel_pkg = tmp_path / "venv" / "lib" / "python3.12" / "site-packages" / "evidentia_gen"
    wheel_pkg.mkdir(parents=True)
    wheel_answers_py = wheel_pkg / "answers.py"
    wheel_answers_py.write_text("# wheel copy\n", encoding="utf-8")

    assert discover_code_root(wheel_answers_py) is None
    monkeypatch.setattr(answers_mod, "__file__", str(wheel_answers_py))

    external_out = tmp_path / "external_answers"
    with pytest.raises(ProtectedPathError):
        validate_output_dir(external_out)
    with pytest.raises(ProtectedPathError):
        seal_answers(_sample_manifest(), external_out)
    assert not external_out.exists()

    # Non-existent or non-directory protected_roots must also fail closed.
    with pytest.raises(ProtectedPathError):
        validate_output_dir(external_out, protected_roots=(tmp_path / "does_not_exist",))
    with pytest.raises(ProtectedPathError):
        validate_output_dir(external_out, protected_roots=(wheel_answers_py,))

    # Explicit reliable protected_roots allows external output and blocks inside root.
    fake_repo = tmp_path / "checked_out_repo"
    fake_repo.mkdir()
    with pytest.raises(ProtectedPathError):
        seal_answers(_sample_manifest(), fake_repo / "out", protected_roots=(fake_repo,))

    ref = seal_answers(_sample_manifest(), external_out, protected_roots=(fake_repo,))
    assert verify_sealed_answers(ref.manifest_path, ref.sha256, seal_path=ref.seal_path).profile == "demo"


def test_S5_symlink_into_protected_root_forbidden(tmp_path: Path) -> None:
    fake_repo = tmp_path / "code_repo"
    repo_sub = fake_repo / "internal"
    repo_sub.mkdir(parents=True)
    link_dir = tmp_path / "link_to_repo"

    try:
        link_dir.symlink_to(repo_sub, target_is_directory=True)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("OS symlink privilege unavailable")
        raise

    for bad_path in (link_dir, link_dir / "answers_dir"):
        with pytest.raises(ProtectedPathError):
            seal_answers(_sample_manifest(), bad_path, protected_roots=(fake_repo,))


def test_S5_symlink_resolution_into_protected_root_forbidden_via_resolve(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_repo = tmp_path / "code_repo"
    fake_repo.mkdir()
    outside_alias = tmp_path / "alias_dir"
    outside_alias.mkdir()

    real_resolve = Path.resolve

    def fake_resolve(self: Path, strict: bool = False) -> Path:
        if self == outside_alias:
            return (fake_repo / "resolved_target").resolve()
        return real_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", fake_resolve)

    with pytest.raises(ProtectedPathError):
        validate_output_dir(outside_alias, protected_roots=(fake_repo,))


def test_S5_rejects_floats_everywhere(tmp_path: Path) -> None:
    with pytest.raises(TypeError):
        AnswerManifest(
            seed=1.5,  # type: ignore[arg-type]
            seed_use="tuning",
            profile="demo",
            ledger_head_hash=_SAMPLE_HEAD_HASH,
            generator_version="0.1.0-dev",
        )

    with pytest.raises(TypeError):
        AnswerManifest(
            seed=1,
            seed_use="tuning",
            profile="demo",
            ledger_head_hash=_SAMPLE_HEAD_HASH,
            generator_version="0.1.0-dev",
            manifest_version=1.0,  # type: ignore[arg-type]
        )

    with pytest.raises(TypeError):
        AnswerManifest(
            seed=1,
            seed_use="tuning",
            profile="demo",
            ledger_head_hash=_SAMPLE_HEAD_HASH,
            generator_version="0.1.0-dev",
            metadata={"threshold": 0.25},
        )

    with pytest.raises(TypeError):
        AnswerCase(
            case_id="SYNTH-01",
            scenario_id="K1",
            expected_top=ExpectedTop(hypothesis_kind="typology", id="ponzi"),
            started_at=1.5,  # type: ignore[arg-type]
            entity_ids=("party:syn:1",),
        )

    with pytest.raises(TypeError):
        _sample_case(details={"nested": [1, 2.5]})

    with pytest.raises(TypeError):
        _sample_case(details={"bad": float("nan")})

    float_json = (
        b'{"cases":[],"generator_version":"0.1.0-dev",'
        b'"ledger_head_hash":"' + _SAMPLE_HEAD_HASH.encode("ascii") + b'",'
        b'"manifest_version":1,"metadata":{"ratio":0.5},"profile":"demo","seed":1,"seed_use":"tuning"}'
    )
    bad_file = tmp_path / "float_manifest.json"
    bad_file.write_bytes(float_json)
    bad_hash = hashlib.sha256(float_json).hexdigest()

    with pytest.raises(TypeError):
        verify_sealed_answers(bad_file, bad_hash)


def test_S5_rejects_invalid_typed_schema_and_extra_keys(tmp_path: Path) -> None:
    with pytest.raises(TypeError):
        AnswerManifest(
            seed=True,  # type: ignore[arg-type]
            seed_use="tuning",
            profile="demo",
            ledger_head_hash=_SAMPLE_HEAD_HASH,
            generator_version="0.1.0-dev",
        )

    with pytest.raises(ValueError):
        AnswerManifest(
            seed=-1,
            seed_use="tuning",
            profile="demo",
            ledger_head_hash=_SAMPLE_HEAD_HASH,
            generator_version="0.1.0-dev",
        )

    with pytest.raises(ValueError):
        AnswerManifest(
            seed=1,
            seed_use="eval",  # type: ignore[arg-type]
            profile="demo",
            ledger_head_hash=_SAMPLE_HEAD_HASH,
            generator_version="0.1.0-dev",
        )

    with pytest.raises(ValueError):
        AnswerManifest(
            seed=1,
            seed_use="tuning",
            profile="mini",  # type: ignore[arg-type]
            ledger_head_hash=_SAMPLE_HEAD_HASH,
            generator_version="0.1.0-dev",
        )

    for bad_head in ("A" * 64, "z" * 64, "a" * 63, "   "):
        with pytest.raises(ValueError):
            AnswerManifest(
                seed=1,
                seed_use="tuning",
                profile="demo",
                ledger_head_hash=bad_head,
                generator_version="0.1.0-dev",
            )

    with pytest.raises(ValueError):
        AnswerManifest(
            seed=1,
            seed_use="tuning",
            profile="demo",
            ledger_head_hash=_SAMPLE_HEAD_HASH,
            generator_version="   ",
        )

    with pytest.raises(ValueError):
        AnswerManifest(
            seed=1,
            seed_use="tuning",
            profile="demo",
            ledger_head_hash=_SAMPLE_HEAD_HASH,
            generator_version="0.1.0-dev",
            manifest_version=2,
        )

    with pytest.raises(ValueError):
        ExpectedTop(hypothesis_kind="invalid_kind", id="ponzi")  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        ExpectedTop(hypothesis_kind="typology", id="   ")

    with pytest.raises(ValueError):
        _sample_case(case_id="   ")

    with pytest.raises(ValueError):
        _sample_case(scenario_id="K99")

    with pytest.raises(ValueError):
        _sample_case(started_at=-1)

    with pytest.raises(TypeError):
        _sample_case(started_at=True)  # type: ignore[arg-type]

    # Enforce party:/acc: ledger references and reject empty/legacy entity_ids.
    for bad_entities in ((), ("ENT-101",), ("party:",), ("acc:",), ("party: bad",), ("merchant:1",)):
        with pytest.raises(ValueError):
            _sample_case(entity_ids=bad_entities)

    with pytest.raises(TypeError):
        AnswerManifest(
            seed=1,
            seed_use="tuning",
            profile="demo",
            ledger_head_hash=_SAMPLE_HEAD_HASH,
            generator_version="0.1.0-dev",
            metadata={1: "non_str_key"},  # type: ignore[dict-item]
        )

    with pytest.raises(TypeError):
        _sample_case(details={"obj": object()})

    # Reject unknown keys at manifest, case, and expected_top levels (kills extra case key mutation).
    valid_manifest_dict = _sample_manifest().to_dict()
    with pytest.raises(ValueError):
        AnswerManifest.from_dict({**valid_manifest_dict, "extra": "unexpected"})

    valid_case_dict = _sample_case().to_dict()
    with pytest.raises(ValueError):
        AnswerCase.from_dict({**valid_case_dict, "unexpected_case_key": 123})

    with pytest.raises(ValueError):
        AnswerCase.from_dict({**valid_case_dict, "label": "legacy_shortcut"})

    with pytest.raises(ValueError):
        ExpectedTop.from_dict({"hypothesis_kind": "typology", "id": "ponzi", "extra": 1})

    # Also ensure verify_sealed_answers rejects an extra case key even when SHA-256 matches.
    tampered_dict = {**valid_manifest_dict, "cases": [{**valid_case_dict, "extra_case_key": 1}]}

    tampered_bytes = canonical(tampered_dict)
    tampered_hash = hashlib.sha256(tampered_bytes).hexdigest()
    tampered_file = tmp_path / "extra_case_key.json"
    tampered_file.write_bytes(tampered_bytes)
    with pytest.raises(ValueError):
        verify_sealed_answers(tampered_file, tampered_hash)


def test_S5_rejects_duplicate_case_and_member_ids() -> None:
    c1 = _sample_case(case_id="SYNTH-DUP", scenario_id="K1")
    c2 = _sample_case(case_id="SYNTH-DUP", scenario_id="K2")

    with pytest.raises(ValueError):
        AnswerManifest(
            seed=10,
            seed_use="tuning",
            profile="demo",
            ledger_head_hash=_SAMPLE_HEAD_HASH,
            generator_version="0.1.0-dev",
            cases=(c1, c2),
        )

    with pytest.raises(ValueError):
        _sample_case(entity_ids=("party:syn:1", "party:syn:1"))

    with pytest.raises(ValueError):
        _sample_case(decisive_event_ids=("EVT-1", "EVT-1"))


def test_S6_and_S9_tuning_report_profiles_and_ledger_head_distinct(tmp_path: Path) -> None:
    tuning = _sample_manifest(seed=100, seed_use="tuning", profile="demo", ledger_head_hash=_SAMPLE_HEAD_HASH)
    report = _sample_manifest(seed=100, seed_use="report", profile="demo", ledger_head_hash=_SAMPLE_HEAD_HASH)
    full_prof = _sample_manifest(seed=100, seed_use="tuning", profile="full", ledger_head_hash=_SAMPLE_HEAD_HASH)
    other_head = _sample_manifest(seed=100, seed_use="tuning", profile="demo", ledger_head_hash=_OTHER_HEAD_HASH)

    assert len({tuning.to_bytes(), report.to_bytes(), full_prof.to_bytes(), other_head.to_bytes()}) == 4
    assert len({tuning.sha256(), report.sha256(), full_prof.sha256(), other_head.sha256()}) == 4

    ref_tuning = seal_answers(tuning, tmp_path / "tuning_out")
    ref_report = seal_answers(report, tmp_path / "report_out")
    ref_full = seal_answers(full_prof, tmp_path / "full_out")

    assert verify_sealed_answers(ref_tuning.manifest_path, ref_tuning.sha256).seed_use == "tuning"
    assert verify_sealed_answers(ref_report.manifest_path, ref_report.sha256).seed_use == "report"
    assert verify_sealed_answers(ref_full.manifest_path, ref_full.sha256).profile == "full"
    assert verify_sealed_answers(ref_full.manifest_path, ref_full.sha256).ledger_head_hash == _SAMPLE_HEAD_HASH
