"""Tests for L3 answer manifest groundwork (fictitious synthetic records only)."""

from __future__ import annotations

import hashlib
from dataclasses import fields, replace
from pathlib import Path
from typing import Any, Self

import pytest
import yaml

import evidentia_gen.answers as answers_mod
from evidentia.canon import canonical
from evidentia.ledger import Identity, Ledger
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
    validate_manifest_ledger,
    validate_output_dir,
    verify_sealed_answers,
)
from evidentia_gen.background import BackgroundPopulation, load_background_policy
from evidentia_gen.clock import SimulatedClock
from evidentia_gen.operations import Operations, SourcePolicy, WorldWriter
from evidentia_gen.seed import SeededIds

_SAMPLE_HEAD_HASH = "a" * 64
_OTHER_HEAD_HASH = "b" * 64
_SAMPLE_PARTY_ID = "id:" + "1" * 64
_SAMPLE_ACCOUNT_ID = "id:" + "2" * 64
_UNKNOWN_ENTITY_ID = "id:" + "f" * 64
_SAMPLE_STARTED_AT = 1_767_571_200_000_000


def _sample_case(
    *,
    case_id: str = "SYNTH-CASE-01",
    scenario_id: str = "K1",
    hypothesis_kind: str = "typology",
    top_id: str = "ponzi",
    started_at: int = _SAMPLE_STARTED_AT,
    entity_ids: tuple[str, ...] = (_SAMPLE_PARTY_ID, _SAMPLE_ACCOUNT_ID),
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
    entity_ids: tuple[str, ...] = (_SAMPLE_PARTY_ID, _SAMPLE_ACCOUNT_ID),
) -> AnswerManifest:
    return AnswerManifest(
        seed=seed,
        seed_use=seed_use,  # type: ignore[arg-type]
        profile=profile,  # type: ignore[arg-type]
        ledger_head_hash=ledger_head_hash,
        generator_version="0.1.0-dev",
        metadata={"note": "baseline", "cohort": 1},
        cases=(_sample_case(entity_ids=entity_ids),),
    )


def _build_small_world_ledger(seed: int = 17) -> tuple[Ledger, str, str, str, str, str]:
    clock = SimulatedClock("2026-01-05T00:00:00.000000Z")
    ledger = Ledger(
        ":memory:",
        institution_id="inst:synthetic",
        ledger_kind="synthetic",
        clock=clock,
        seed=str(seed).encode("ascii"),
    )
    ops = Operations(
        WorldWriter(ledger, Identity("system", "source", "source")),
        SeededIds(seed),
        SourcePolicy(currency="VND", fx_source="unit_vnd"),
    )
    point_id = ops.onboarding_point("point-0")
    party_id = ops.party("customer-0")
    account_id = ops.account("customer-0", party_id, point_id)
    device_id = ops.bind_device("customer-0", account_id, "device-0")
    head_hash = ledger.head()["hash"]
    return ledger, head_hash, party_id, account_id, device_id, point_id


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
    ledger, head_hash, party_id, account_id, _, _ = _build_small_world_ledger(seed=17)
    try:
        assert party_id.startswith("id:") and len(party_id) == 67
        assert account_id.startswith("id:") and len(account_id) == 67

        manifest = AnswerManifest(
            seed=42,
            seed_use="tuning",
            profile="demo",
            ledger_head_hash=head_hash,
            generator_version="0.1.0-dev",
            metadata={"note": "baseline"},
            cases=(
                AnswerCase(
                    case_id="SYNTH-CASE-01",
                    scenario_id="K1",
                    expected_top=ExpectedTop(hypothesis_kind="typology", id="ponzi"),
                    started_at=_SAMPLE_STARTED_AT,
                    entity_ids=(party_id, account_id),
                    decisive_event_ids=("EVT-5001",),
                    details={"window_days": 14},
                ),
            ),
        )
        expected_bytes = (
            b'{"cases":[{"case_id":"SYNTH-CASE-01","decisive_event_ids":["EVT-5001"],'
            b'"details":{"window_days":14},"entity_ids":["'
            + party_id.encode("ascii")
            + b'","'
            + account_id.encode("ascii")
            + b'"],'
            b'"expected_top":{"hypothesis_kind":"typology","id":"ponzi"},'
            b'"scenario_id":"K1","started_at":1767571200000000}],'
            b'"generator_version":"0.1.0-dev",'
            b'"ledger_head_hash":"' + head_hash.encode("ascii") + b'",'
            b'"manifest_version":1,"metadata":{"note":"baseline"},'
            b'"profile":"demo","seed":42,"seed_use":"tuning"}'
        )
        expected_hash = hashlib.sha256(expected_bytes).hexdigest()

        assert manifest.to_bytes() == expected_bytes
        assert manifest.sha256() == expected_hash

        ref = seal_answers(manifest, tmp_path / "out", ledger)
        assert ref.sha256 == expected_hash
        assert ref.manifest_path.read_bytes() == expected_bytes
        assert ref.seal_path.read_text(encoding="utf-8") == f"{expected_hash}  answers.json\n"
    finally:
        ledger.db.close()


def test_S5_determinism_across_key_order_and_runs(tmp_path: Path) -> None:
    ledger_1, head_1, _, account_1, _, _ = _build_small_world_ledger(seed=17)
    ledger_2, head_2, _, account_2, _, _ = _build_small_world_ledger(seed=17)
    try:
        assert head_1 == head_2
        assert account_1 == account_2

        m1 = AnswerManifest(
            seed=777,
            seed_use="report",
            profile="full",
            ledger_head_hash=head_1,
            generator_version="0.1.0-dev",
            metadata={"zeta": 2, "alpha": 1},
            cases=(
                _sample_case(
                    case_id="SYNTH-CASE-A",
                    scenario_id="K3",
                    hypothesis_kind="look_alike",
                    top_id="hui",
                    entity_ids=(account_1,),
                    decisive_event_ids=("EVT-A",),
                    details={"second": "y", "first": "x"},
                ),
            ),
        )
        m2 = AnswerManifest(
            seed=777,
            seed_use="report",
            profile="full",
            ledger_head_hash=head_2,
            generator_version="0.1.0-dev",
            metadata={"alpha": 1, "zeta": 2},
            cases=(
                _sample_case(
                    case_id="SYNTH-CASE-A",
                    scenario_id="K3",
                    hypothesis_kind="look_alike",
                    top_id="hui",
                    entity_ids=(account_2,),
                    decisive_event_ids=("EVT-A",),
                    details={"first": "x", "second": "y"},
                ),
            ),
        )

        assert m1.to_bytes() == m2.to_bytes()
        assert m1.sha256() == m2.sha256()

        ref1 = seal_answers(m1, tmp_path / "run_1", ledger_1)
        ref2 = seal_answers(m2, tmp_path / "run_2", ledger_2)
        assert ref1.sha256 == ref2.sha256
        assert ref1.manifest_path.read_bytes() == ref2.manifest_path.read_bytes()
        assert ref1.seal_path.read_bytes() == ref2.seal_path.read_bytes()
    finally:
        ledger_1.db.close()
        ledger_2.db.close()


def test_S5_sealed_ref_exposes_path_and_hash_only(tmp_path: Path) -> None:
    ledger, head_hash, party_id, account_id, _, _ = _build_small_world_ledger()
    try:
        manifest = _sample_manifest(ledger_head_hash=head_hash, entity_ids=(party_id, account_id))
        ref = seal_answers(manifest, tmp_path / "private_out", ledger)

        assert isinstance(ref, SealedAnswerRef)
        assert [f.name for f in fields(ref)] == ["manifest_path", "seal_path", "sha256"]

        loaded = verify_sealed_answers(
            ref.manifest_path,
            ref.sha256,
            seal_path=ref.seal_path,
            ledger=ledger,
        )
        assert loaded == manifest
    finally:
        ledger.db.close()


def test_T6_tamper_manifest_rejected(tmp_path: Path) -> None:
    ledger, head_hash, party_id, account_id, _, _ = _build_small_world_ledger()
    try:
        manifest = _sample_manifest(ledger_head_hash=head_hash, entity_ids=(party_id, account_id))
        ref = seal_answers(manifest, tmp_path / "out", ledger)
        original = ref.manifest_path.read_bytes()
        tampered = original.replace(b'"ponzi"', b'"other"')
        ref.manifest_path.write_bytes(tampered)

        with pytest.raises(AnswerTamperError):
            verify_sealed_answers(ref.manifest_path, ref.sha256, seal_path=ref.seal_path)
    finally:
        ledger.db.close()


def test_T6_tamper_seal_file_and_expected_hash_rejected(tmp_path: Path) -> None:
    ledger, head_hash, party_id, account_id, _, _ = _build_small_world_ledger()
    try:
        manifest = _sample_manifest(ledger_head_hash=head_hash, entity_ids=(party_id, account_id))
        ref = seal_answers(manifest, tmp_path / "out", ledger)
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
    finally:
        ledger.db.close()


def test_T6_rejects_uppercase_and_nonhex_expected_sha256(tmp_path: Path) -> None:
    ledger, head_hash, party_id, account_id, _, _ = _build_small_world_ledger()
    try:
        manifest = _sample_manifest(ledger_head_hash=head_hash, entity_ids=(party_id, account_id))
        ref = seal_answers(manifest, tmp_path / "out", ledger)

        # Must fail input validation (ValueError, NOT AnswerTamperError) before digest comparison.
        for bad_expected in (
            ref.sha256.upper(),
            "g" + ref.sha256[1:],
            ref.sha256[:-1],
        ):
            with pytest.raises(ValueError) as exc_info:
                verify_sealed_answers(ref.manifest_path, bad_expected, seal_path=ref.seal_path)
            assert not isinstance(exc_info.value, AnswerTamperError)
    finally:
        ledger.db.close()


def test_T6_non_canonical_bytes_rejected_even_with_matching_hash(tmp_path: Path) -> None:
    ledger, head_hash, party_id, account_id, _, _ = _build_small_world_ledger()
    try:
        manifest = _sample_manifest(ledger_head_hash=head_hash, entity_ids=(party_id, account_id))
        ref = seal_answers(manifest, tmp_path / "out", ledger)
        pretty_bytes = ref.manifest_path.read_bytes() + b"\n"
        pretty_hash = hashlib.sha256(pretty_bytes).hexdigest()
        ref.manifest_path.write_bytes(pretty_bytes)
        ref.seal_path.write_text(f"{pretty_hash}  answers.json\n", encoding="utf-8")

        with pytest.raises(AnswerTamperError):
            verify_sealed_answers(ref.manifest_path, pretty_hash, seal_path=ref.seal_path)
    finally:
        ledger.db.close()


def test_S5_no_overwrite_existing_artifacts(tmp_path: Path) -> None:
    ledger, head_hash, party_id, account_id, _, _ = _build_small_world_ledger()
    try:
        out_dir = tmp_path / "out"
        m1 = _sample_manifest(seed=42, seed_use="tuning", ledger_head_hash=head_hash, entity_ids=(party_id, account_id))
        m2 = _sample_manifest(seed=99, seed_use="report", ledger_head_hash=head_hash, entity_ids=(party_id, account_id))

        ref = seal_answers(m1, out_dir, ledger)
        before_manifest = ref.manifest_path.read_bytes()
        before_seal = ref.seal_path.read_bytes()

        with pytest.raises(FileExistsError):
            seal_answers(m2, out_dir, ledger)

        assert ref.manifest_path.read_bytes() == before_manifest
        assert ref.seal_path.read_bytes() == before_seal
    finally:
        ledger.db.close()


def test_S5_partial_existing_artifact_preserved_and_nothing_created(tmp_path: Path) -> None:
    ledger, head_hash, party_id, account_id, _, _ = _build_small_world_ledger()
    try:
        manifest = _sample_manifest(ledger_head_hash=head_hash, entity_ids=(party_id, account_id))

        out_seal = tmp_path / "out_seal"
        out_seal.mkdir()
        (out_seal / "answers.sha256").write_text("stale\n", encoding="utf-8")

        with pytest.raises(FileExistsError):
            seal_answers(manifest, out_seal, ledger)

        assert (out_seal / "answers.sha256").read_text(encoding="utf-8") == "stale\n"
        assert not (out_seal / "answers.json").exists()

        out_manifest = tmp_path / "out_manifest"
        out_manifest.mkdir()
        (out_manifest / "answers.json").write_bytes(b"preexisting")

        with pytest.raises(FileExistsError):
            seal_answers(manifest, out_manifest, ledger)

        assert (out_manifest / "answers.json").read_bytes() == b"preexisting"
        assert not (out_manifest / "answers.sha256").exists()
    finally:
        ledger.db.close()


def test_S5_cleanup_only_created_files_on_non_file_exists_hash_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger, head_hash, party_id, account_id, _, _ = _build_small_world_ledger()
    try:
        manifest = _sample_manifest(ledger_head_hash=head_hash, entity_ids=(party_id, account_id))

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
            seal_answers(manifest, out_open_fail, ledger)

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
            seal_answers(manifest, out_write_fail, ledger)

        assert not (out_write_fail / "answers.json").exists()
        assert not (out_write_fail / "answers.sha256").exists()
        assert keep_write.read_bytes() == b"keep-me-too"
    finally:
        ledger.db.close()


def test_S5_concurrent_seal_file_preserved_when_manifest_cleaned(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger, head_hash, party_id, account_id, _, _ = _build_small_world_ledger()
    try:
        manifest = _sample_manifest(ledger_head_hash=head_hash, entity_ids=(party_id, account_id))
        out_dir = tmp_path / "out_race"
        out_dir.mkdir()
        real_open = Path.open

        def inject_concurrent_seal(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
            if self.name == "answers.sha256" and "x" in mode and not self.exists():
                self.write_text("concurrent-seal\n", encoding="utf-8")
            return real_open(self, mode, *args, **kwargs)

        monkeypatch.setattr(Path, "open", inject_concurrent_seal)

        with pytest.raises(FileExistsError):
            seal_answers(manifest, out_dir, ledger)

        assert not (out_dir / "answers.json").exists()
        assert (out_dir / "answers.sha256").read_text(encoding="utf-8") == "concurrent-seal\n"
    finally:
        ledger.db.close()


def test_S5_output_inside_default_and_protected_code_roots_forbidden(tmp_path: Path) -> None:
    assert DEFAULT_CODE_ROOT is not None
    ledger, head_hash, party_id, account_id, _, _ = _build_small_world_ledger()
    try:
        manifest = _sample_manifest(ledger_head_hash=head_hash, entity_ids=(party_id, account_id))
        for bad_path in (DEFAULT_CODE_ROOT, DEFAULT_CODE_ROOT / "answers_out", DEFAULT_CODE_ROOT / "src" / "out"):
            with pytest.raises(ProtectedPathError):
                validate_output_dir(bad_path)
            with pytest.raises(ProtectedPathError):
                seal_answers(manifest, bad_path, ledger)

        fake_repo = tmp_path / "code_repo"
        fake_repo.mkdir()
        for bad_path in (fake_repo, fake_repo / "nested"):
            with pytest.raises(ProtectedPathError):
                seal_answers(manifest, bad_path, ledger, protected_roots=(fake_repo,))
    finally:
        ledger.db.close()


def test_S5_wheel_like_environment_fails_closed_unless_explicit_protected_roots(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger, head_hash, party_id, account_id, _, _ = _build_small_world_ledger()
    try:
        manifest = _sample_manifest(ledger_head_hash=head_hash, entity_ids=(party_id, account_id))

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
            seal_answers(manifest, external_out, ledger)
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
            seal_answers(manifest, fake_repo / "out", ledger, protected_roots=(fake_repo,))

        ref = seal_answers(manifest, external_out, ledger, protected_roots=(fake_repo,))
        loaded = verify_sealed_answers(ref.manifest_path, ref.sha256, seal_path=ref.seal_path, ledger=ledger)
        assert loaded.profile == "demo"
    finally:
        ledger.db.close()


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

    ledger, head_hash, party_id, account_id, _, _ = _build_small_world_ledger()
    try:
        manifest = _sample_manifest(ledger_head_hash=head_hash, entity_ids=(party_id, account_id))
        for bad_path in (link_dir, link_dir / "answers_dir"):
            with pytest.raises(ProtectedPathError):
                seal_answers(manifest, bad_path, ledger, protected_roots=(fake_repo,))
    finally:
        ledger.db.close()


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
            entity_ids=(_SAMPLE_PARTY_ID,),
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

    # Enforce real generator id:<64 lowercase hex> format; reject empty, legacy, and wrapped prefixes.
    for bad_entities in (
        (),
        ("ENT-101",),
        ("party:syn:101",),
        ("acc:syn:102",),
        ("party:" + "1" * 64,),
        ("acc:" + "2" * 64,),
        ("id:",),
        ("id:" + "a" * 63,),
        ("id:" + "a" * 65,),
        ("id:" + "A" * 64,),
        ("id:" + "g" * 64,),
        ("id: " + "a" * 63,),
    ):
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
        _sample_case(entity_ids=(_SAMPLE_PARTY_ID, _SAMPLE_PARTY_ID))

    with pytest.raises(ValueError):
        _sample_case(decisive_event_ids=("EVT-1", "EVT-1"))


def test_S6_and_S9_tuning_report_profiles_and_ledger_head_distinct(tmp_path: Path) -> None:
    ledger_1, head_1, party_1, account_1, _, _ = _build_small_world_ledger(seed=17)
    ledger_2, head_2, party_2, account_2, _, _ = _build_small_world_ledger(seed=29)
    try:
        assert head_1 != head_2
        tuning = _sample_manifest(
            seed=100,
            seed_use="tuning",
            profile="demo",
            ledger_head_hash=head_1,
            entity_ids=(party_1, account_1),
        )
        report = _sample_manifest(
            seed=100,
            seed_use="report",
            profile="demo",
            ledger_head_hash=head_1,
            entity_ids=(party_1, account_1),
        )
        full_prof = _sample_manifest(
            seed=100,
            seed_use="tuning",
            profile="full",
            ledger_head_hash=head_1,
            entity_ids=(party_1, account_1),
        )
        other_head = _sample_manifest(
            seed=100,
            seed_use="tuning",
            profile="demo",
            ledger_head_hash=head_2,
            entity_ids=(party_2, account_2),
        )

        assert len({tuning.to_bytes(), report.to_bytes(), full_prof.to_bytes(), other_head.to_bytes()}) == 4
        assert len({tuning.sha256(), report.sha256(), full_prof.sha256(), other_head.sha256()}) == 4

        ref_tuning = seal_answers(tuning, tmp_path / "tuning_out", ledger_1)
        ref_report = seal_answers(report, tmp_path / "report_out", ledger_1)
        ref_full = seal_answers(full_prof, tmp_path / "full_out", ledger_1)
        ref_other = seal_answers(other_head, tmp_path / "other_out", ledger_2)

        loaded_tuning = verify_sealed_answers(ref_tuning.manifest_path, ref_tuning.sha256, ledger=ledger_1)
        loaded_report = verify_sealed_answers(ref_report.manifest_path, ref_report.sha256, ledger=ledger_1)
        loaded_full = verify_sealed_answers(ref_full.manifest_path, ref_full.sha256, ledger=ledger_1)
        loaded_other = verify_sealed_answers(ref_other.manifest_path, ref_other.sha256, ledger=ledger_2)
        assert loaded_tuning.seed_use == "tuning"
        assert loaded_report.seed_use == "report"
        assert loaded_full.profile == "full"
        assert loaded_full.ledger_head_hash == head_1
        assert loaded_other.ledger_head_hash == head_2
    finally:
        ledger_1.db.close()
        ledger_2.db.close()


def test_S5_background_population_ledger_seals_real_entity_ids(tmp_path: Path) -> None:
    policy = replace(load_background_policy(), population=4, background_weeks=1, scenario_weeks=1)
    clock = SimulatedClock(policy.setup_start)
    ledger = Ledger(":memory:", institution_id="inst:synthetic", ledger_kind="synthetic", clock=clock, seed=b"31")
    try:
        population = BackgroundPopulation(31, ledger, policy)
        population.advance(policy.scenario_start)

        head = ledger.head()
        party_events = ledger.scan(end=head["ledger_offset"], type_="PartyRegistered")
        account_events = ledger.scan(end=head["ledger_offset"], type_="AccountOpened")
        assert len(party_events) >= 4
        assert len(account_events) >= 4

        resident_party_id = party_events[1]["payload"]["party_id"]
        resident_account_id = account_events[1]["payload"]["account_id"]
        assert resident_party_id.startswith("id:") and len(resident_party_id) == 67
        assert resident_account_id.startswith("id:") and len(resident_account_id) == 67

        manifest = AnswerManifest(
            seed=31,
            seed_use="tuning",
            profile="demo",
            ledger_head_hash=head["hash"],
            generator_version="0.1.0-dev",
            cases=(
                _sample_case(
                    case_id="BG-REAL-01",
                    entity_ids=(resident_party_id, resident_account_id),
                ),
            ),
        )
        ref = seal_answers(manifest, tmp_path / "bg_answers", ledger)
        loaded = verify_sealed_answers(
            ref.manifest_path,
            ref.sha256,
            seal_path=ref.seal_path,
            ledger=ledger,
        )
        assert loaded == manifest
    finally:
        ledger.db.close()


def test_S5_sealing_requires_ledger_and_rejects_unknown_or_mismatched_head_before_artifacts(
    tmp_path: Path,
) -> None:
    ledger, head_hash, party_id, account_id, device_id, point_id = _build_small_world_ledger(seed=17)
    other_ledger, other_head, other_party, other_account, _, _ = _build_small_world_ledger(seed=29)
    empty_clock = SimulatedClock("2026-01-05T00:00:00.000000Z")
    empty_ledger = Ledger(
        ":memory:",
        institution_id="inst:synthetic",
        ledger_kind="synthetic",
        clock=empty_clock,
        seed=b"1",
    )
    try:
        valid_manifest = _sample_manifest(ledger_head_hash=head_hash, entity_ids=(party_id, account_id))

        # Sealing without a real Ledger fails closed before touching output_dir.
        missing_out = tmp_path / "missing_ledger"
        with pytest.raises(TypeError):
            seal_answers(valid_manifest, missing_out)  # type: ignore[call-arg]
        with pytest.raises(TypeError):
            seal_answers(valid_manifest, missing_out, None)  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            seal_answers(valid_manifest, missing_out, "not-a-ledger")  # type: ignore[arg-type]
        assert not missing_out.exists()

        # Unknown real-looking id:<64 hex> and non-party/non-account ledger IDs are rejected before artifacts.
        for non_member_id in (_UNKNOWN_ENTITY_ID, device_id, point_id, other_party):
            bad_entity_manifest = _sample_manifest(
                ledger_head_hash=head_hash,
                entity_ids=(party_id, non_member_id),
            )
            bad_out = tmp_path / f"unknown_{non_member_id[-8:]}"
            with pytest.raises(ValueError):
                seal_answers(bad_entity_manifest, bad_out, ledger)
            assert not bad_out.exists()

        existing_empty = tmp_path / "existing_empty_out"
        existing_empty.mkdir()
        with pytest.raises(ValueError):
            seal_answers(
                _sample_manifest(ledger_head_hash=head_hash, entity_ids=(_UNKNOWN_ENTITY_ID,)),
                existing_empty,
                ledger,
            )
        assert list(existing_empty.iterdir()) == []

        # Empty ledger cannot satisfy a manifest containing cases.
        empty_head = empty_ledger.head()["hash"]
        empty_out = tmp_path / "empty_ledger_out"
        with pytest.raises(ValueError):
            seal_answers(
                _sample_manifest(ledger_head_hash=empty_head, entity_ids=(party_id,)),
                empty_out,
                empty_ledger,
            )
        assert not empty_out.exists()

        # Mismatched ledger_head_hash (different ledger or stale head after new append) fails before artifacts.
        mismatch_out = tmp_path / "mismatch_head"
        with pytest.raises(ValueError):
            seal_answers(valid_manifest, mismatch_out, other_ledger)
        assert not mismatch_out.exists()

        empty_cases_mismatch = AnswerManifest(
            seed=1,
            seed_use="tuning",
            profile="demo",
            ledger_head_hash=_OTHER_HEAD_HASH,
            generator_version="0.1.0-dev",
            cases=(),
        )
        with pytest.raises(ValueError):
            seal_answers(empty_cases_mismatch, mismatch_out, ledger)
        assert not mismatch_out.exists()

        # Append a new party after head_hash was captured: stale head must now fail.
        WorldWriter(ledger, Identity("system", "source", "source")).append(
            [
                (
                    "PartyRegistered",
                    {
                        "party_id": SeededIds(17).ref("party", "customer-1"),
                        "party_kind": "individual",
                        "display_name": SeededIds(17).ref("name", "customer-1"),
                        "phone_token": SeededIds(17).ref("phone", "customer-1"),
                    },
                )
            ]
        )
        stale_out = tmp_path / "stale_head"
        with pytest.raises(ValueError):
            seal_answers(valid_manifest, stale_out, ledger)
        assert not stale_out.exists()

        # Sealing against matching ledger still works, and verifying against wrong ledger fails.
        ref = seal_answers(
            _sample_manifest(ledger_head_hash=other_head, entity_ids=(other_party, other_account)),
            tmp_path / "valid_other",
            other_ledger,
        )
        with pytest.raises(ValueError):
            verify_sealed_answers(ref.manifest_path, ref.sha256, seal_path=ref.seal_path, ledger=ledger)
        with pytest.raises(TypeError):
            validate_manifest_ledger(valid_manifest, "not-a-ledger")  # type: ignore[arg-type]
    finally:
        ledger.db.close()
        other_ledger.db.close()
        empty_ledger.db.close()
