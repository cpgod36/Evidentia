"""Tests for L3 answer manifest groundwork (fictitious synthetic records only)."""

from __future__ import annotations

import hashlib
from dataclasses import fields
from pathlib import Path

import pytest

from evidentia_gen.answers import (
    DEFAULT_CODE_ROOT,
    AnswerCase,
    AnswerManifest,
    AnswerTamperError,
    ProtectedPathError,
    SealedAnswerRef,
    seal_answers,
    validate_output_dir,
    verify_sealed_answers,
)


def _sample_manifest(*, seed: int = 42, seed_use: str = "tuning") -> AnswerManifest:
    return AnswerManifest(
        seed=seed,
        seed_use=seed_use,  # type: ignore[arg-type]
        generator_version="0.1.0-dev",
        metadata={"note": "baseline", "cohort": 1},
        cases=(
            AnswerCase(
                case_id="SYNTH-CASE-01",
                label="fictitious_pattern_alpha",
                entity_ids=("ENT-101", "ENT-102"),
                decisive_event_ids=("EVT-5001",),
                details={"window_days": 14, "flag": True},
            ),
        ),
    )


def test_S5_exact_known_bytes_and_sha256(tmp_path: Path) -> None:
    manifest = AnswerManifest(
        seed=42,
        seed_use="tuning",
        generator_version="0.1.0-dev",
        metadata={"note": "baseline"},
        cases=(
            AnswerCase(
                case_id="SYNTH-CASE-01",
                label="fictitious_pattern_alpha",
                entity_ids=("ENT-101", "ENT-102"),
                decisive_event_ids=("EVT-5001",),
                details={"window_days": 14},
            ),
        ),
    )
    expected_bytes = (
        b'{"cases":[{"case_id":"SYNTH-CASE-01","decisive_event_ids":["EVT-5001"],'
        b'"details":{"window_days":14},"entity_ids":["ENT-101","ENT-102"],'
        b'"label":"fictitious_pattern_alpha"}],"generator_version":"0.1.0-dev",'
        b'"manifest_version":1,"metadata":{"note":"baseline"},"seed":42,"seed_use":"tuning"}'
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
        generator_version="0.1.0-dev",
        metadata={"zeta": 2, "alpha": 1},
        cases=(
            AnswerCase(
                case_id="SYNTH-CASE-A",
                label="fictitious_pattern_beta",
                entity_ids=("ENT-A",),
                decisive_event_ids=("EVT-A",),
                details={"second": "y", "first": "x"},
            ),
        ),
    )
    m2 = AnswerManifest(
        seed=777,
        seed_use="report",
        generator_version="0.1.0-dev",
        metadata={"alpha": 1, "zeta": 2},
        cases=(
            AnswerCase(
                case_id="SYNTH-CASE-A",
                label="fictitious_pattern_beta",
                entity_ids=("ENT-A",),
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
    tampered = original.replace(b"fictitious_pattern_alpha", b"fictitious_pattern_omega")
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


def test_S5_partial_existing_seal_does_not_leave_manifest(tmp_path: Path) -> None:
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    (out_dir / "answers.sha256").write_text("stale\n", encoding="utf-8")

    with pytest.raises(FileExistsError):
        seal_answers(_sample_manifest(), out_dir)

    assert not (out_dir / "answers.json").exists()


def test_S5_output_inside_default_and_protected_code_roots_forbidden(tmp_path: Path) -> None:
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
        AnswerManifest(seed=1.5, seed_use="tuning", generator_version="0.1.0-dev")  # type: ignore[arg-type]

    with pytest.raises(TypeError):
        AnswerManifest(
            seed=1,
            seed_use="tuning",
            generator_version="0.1.0-dev",
            manifest_version=1.0,  # type: ignore[arg-type]
        )

    with pytest.raises(TypeError):
        AnswerManifest(
            seed=1,
            seed_use="tuning",
            generator_version="0.1.0-dev",
            metadata={"threshold": 0.25},
        )

    with pytest.raises(TypeError):
        AnswerCase(
            case_id="SYNTH-01",
            label="fictitious_label",
            details={"nested": [1, 2.5]},
        )

    with pytest.raises(TypeError):
        AnswerCase(
            case_id="SYNTH-01",
            label="fictitious_label",
            details={"bad": float("nan")},
        )

    float_json = (
        b'{"cases":[],"generator_version":"0.1.0-dev","manifest_version":1,'
        b'"metadata":{"ratio":0.5},"seed":1,"seed_use":"tuning"}'
    )
    bad_file = tmp_path / "float_manifest.json"
    bad_file.write_bytes(float_json)
    bad_hash = hashlib.sha256(float_json).hexdigest()

    with pytest.raises(TypeError):
        verify_sealed_answers(bad_file, bad_hash)


def test_S5_rejects_invalid_metadata_and_fields() -> None:
    with pytest.raises(TypeError):
        AnswerManifest(seed=True, seed_use="tuning", generator_version="0.1.0-dev")  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        AnswerManifest(seed=-1, seed_use="tuning", generator_version="0.1.0-dev")

    with pytest.raises(ValueError):
        AnswerManifest(seed=1, seed_use="eval", generator_version="0.1.0-dev")  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        AnswerManifest(seed=1, seed_use="tuning", generator_version="   ")

    with pytest.raises(ValueError):
        AnswerManifest(seed=1, seed_use="tuning", generator_version="0.1.0-dev", manifest_version=2)

    with pytest.raises(ValueError):
        AnswerCase(case_id="   ", label="fictitious_label")

    with pytest.raises(ValueError):
        AnswerCase(case_id="SYNTH-01", label="")

    with pytest.raises(TypeError):
        AnswerManifest(
            seed=1,
            seed_use="tuning",
            generator_version="0.1.0-dev",
            metadata={1: "non_str_key"},  # type: ignore[dict-item]
        )

    with pytest.raises(TypeError):
        AnswerCase(
            case_id="SYNTH-01",
            label="fictitious_label",
            details={"obj": object()},
        )

    with pytest.raises(ValueError):
        AnswerManifest.from_dict(
            {
                "manifest_version": 1,
                "seed": 1,
                "seed_use": "tuning",
                "generator_version": "0.1.0-dev",
                "cases": [],
                "extra": "unexpected",
            }
        )


def test_S5_rejects_duplicate_case_and_member_ids() -> None:
    c1 = AnswerCase(case_id="SYNTH-DUP", label="fictitious_a")
    c2 = AnswerCase(case_id="SYNTH-DUP", label="fictitious_b")

    with pytest.raises(ValueError):
        AnswerManifest(
            seed=10,
            seed_use="tuning",
            generator_version="0.1.0-dev",
            cases=(c1, c2),
        )

    with pytest.raises(ValueError):
        AnswerCase(case_id="SYNTH-01", label="fictitious_a", entity_ids=("ENT-1", "ENT-1"))

    with pytest.raises(ValueError):
        AnswerCase(case_id="SYNTH-01", label="fictitious_a", decisive_event_ids=("EVT-1", "EVT-1"))


def test_S6_tuning_and_report_metadata_distinct(tmp_path: Path) -> None:
    tuning = _sample_manifest(seed=100, seed_use="tuning")
    report = _sample_manifest(seed=100, seed_use="report")

    assert tuning.to_bytes() != report.to_bytes()
    assert tuning.sha256() != report.sha256()

    ref_tuning = seal_answers(tuning, tmp_path / "tuning_out")
    ref_report = seal_answers(report, tmp_path / "report_out")

    assert ref_tuning.sha256 != ref_report.sha256
    assert verify_sealed_answers(ref_tuning.manifest_path, ref_tuning.sha256).seed_use == "tuning"
    assert verify_sealed_answers(ref_report.manifest_path, ref_report.sha256).seed_use == "report"
