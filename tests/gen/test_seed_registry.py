"""Tests for L3 private seed registry (fictitious synthetic records only)."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import evidentia_gen.answers as answers_mod
import evidentia_gen.seed_registry as seed_registry_mod
from evidentia.ledger import Identity, Ledger
from evidentia_gen.answers import (
    DEFAULT_CODE_ROOT,
    AnswerCase,
    AnswerManifest,
    ExpectedTop,
    ProtectedPathError,
    discover_code_root,
    seal_answers,
    verify_sealed_answers,
)
from evidentia_gen.clock import SimulatedClock
from evidentia_gen.operations import Operations, SourcePolicy, WorldWriter
from evidentia_gen.seed import SeededIds
from evidentia_gen.seed_registry import (
    REGISTRY_FILENAME,
    RegistryLockError,
    SeedConflictError,
    SeedRegistry,
    SeedRegistryCorruptError,
)

_SAMPLE_HEAD_HASH = "c" * 64
_SAMPLE_PARTY_ID = "id:" + "1" * 64
_SAMPLE_ACCOUNT_ID = "id:" + "2" * 64
_UNKNOWN_ENTITY_ID = "id:" + "f" * 64
_SAMPLE_STARTED_AT = 1_767_571_200_000_000


def _build_small_world_ledger(seed: int = 17) -> tuple[Ledger, str, str, str, str]:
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
    return ledger, head_hash, party_id, account_id, device_id


def _fake_manifest(
    *,
    seed: int,
    seed_use: str,
    case_id: str = "SYNTH-REG-01",
    scenario_id: str = "K1",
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
        metadata={"cohort": "synthetic-check"},
        cases=(
            AnswerCase(
                case_id=case_id,
                scenario_id=scenario_id,
                expected_top=ExpectedTop(hypothesis_kind="typology", id="fictitious_pattern_gamma"),
                started_at=_SAMPLE_STARTED_AT,
                entity_ids=entity_ids,
                decisive_event_ids=("EVT-9001",),
                details={"window_days": 7},
            ),
        ),
    )


def _create_symlink_or_skip(link_path: Path, target_path: Path, *, is_dir: bool) -> None:
    try:
        link_path.symlink_to(target_path, target_is_directory=is_dir)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("OS symlink privilege unavailable")
        raise


def test_S6_reserve_and_idempotence_exact_bytes(tmp_path: Path) -> None:
    reg_a_path = tmp_path / "exp_a" / REGISTRY_FILENAME
    reg_b_path = tmp_path / "exp_b" / REGISTRY_FILENAME
    reg_a = SeedRegistry(reg_a_path)
    reg_b = SeedRegistry(reg_b_path)

    assert reg_a.get(42) is None
    assert reg_a.snapshot() == {}

    assert reg_a.reserve(42, "tuning") == "tuning"
    assert reg_a.reserve(7, "report") == "report"
    expected_bytes = b'{"registry_version":1,"seeds":{"42":"tuning","7":"report"}}'
    assert reg_a_path.read_bytes() == expected_bytes

    # Repeating the identical assignment is idempotent and preserves exact bytes.
    assert reg_a.reserve(42, "tuning") == "tuning"
    assert reg_a.reserve(7, "report") == "report"
    assert reg_a_path.read_bytes() == expected_bytes

    # Insertion order does not affect canonical serialized bytes.
    assert reg_b.reserve(7, "report") == "report"
    assert reg_b.reserve(42, "tuning") == "tuning"
    assert reg_b_path.read_bytes() == expected_bytes
    assert not reg_a.lock_path.exists()


def test_S6_conflicting_role_rejected_without_modifying_file(tmp_path: Path) -> None:
    reg_path = tmp_path / REGISTRY_FILENAME
    reg = SeedRegistry(reg_path)

    reg.reserve(42, "tuning")
    reg.reserve(99, "report")
    before_bytes = reg_path.read_bytes()

    with pytest.raises(SeedConflictError):
        reg.reserve(42, "report")
    assert reg_path.read_bytes() == before_bytes
    assert reg.get(42) == "tuning"

    with pytest.raises(SeedConflictError):
        reg.reserve(99, "tuning")
    assert reg_path.read_bytes() == before_bytes
    assert reg.get(99) == "report"
    assert not reg.lock_path.exists()


def test_S6_restart_load_persists_bindings(tmp_path: Path) -> None:
    reg_path = tmp_path / "private_state" / REGISTRY_FILENAME
    first_session = SeedRegistry(reg_path)
    first_session.reserve(0, "tuning")
    first_session.reserve(105, "report")

    restarted = SeedRegistry(reg_path)
    assert restarted.get(0) == "tuning"
    assert restarted.get(105) == "report"
    assert restarted.get(999) is None
    assert restarted.snapshot() == {0: "tuning", 105: "report"}
    assert restarted.reserve(0, "tuning") == "tuning"

    with pytest.raises(SeedConflictError):
        restarted.reserve(0, "report")


def test_S6_rejects_bad_argument_types_and_values(tmp_path: Path) -> None:
    reg_path = tmp_path / REGISTRY_FILENAME
    reg = SeedRegistry(reg_path)

    for bad_seed in (True, False, 1.5, 1.0, "42", None):
        with pytest.raises(TypeError):
            reg.reserve(bad_seed, "tuning")  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            reg.get(bad_seed)  # type: ignore[arg-type]

    for negative_seed in (-1, -500):
        with pytest.raises(ValueError):
            reg.reserve(negative_seed, "tuning")
        with pytest.raises(ValueError):
            reg.get(negative_seed)

    for bad_role_type in (None, 123, True, b"tuning"):
        with pytest.raises(TypeError):
            reg.reserve(1, bad_role_type)  # type: ignore[arg-type]

    for bad_role_value in ("", "   ", "eval", "TUNING", "test"):
        with pytest.raises(ValueError):
            reg.reserve(1, bad_role_value)  # type: ignore[arg-type]

    assert not reg_path.exists()


@pytest.mark.parametrize(
    "corrupt_payload",
    [
        b"",
        b"\xff\xfe\xfd",
        b"{not-json",
        b"[]",
        b'{"registry_version":1.0,"seeds":{}}',
        b'{"registry_version":true,"seeds":{}}',
        b'{"registry_version":2,"seeds":{}}',
        b'{"registry_version":1}',
        b'{"extra":1,"registry_version":1,"seeds":{}}',
        b'{"registry_version":1,"seeds":[]}',
        b'{"registry_version":1,"seeds":{"42":"tuning","42":"report"}}',
        b'{"registry_version":1,"seeds":{"-1":"tuning"}}',
        b'{"registry_version":1,"seeds":{"01":"tuning"}}',
        b'{"registry_version":1,"seeds":{"abc":"tuning"}}',
        b'{"registry_version":1,"seeds":{"":"tuning"}}',
        b'{"registry_version":1,"seeds":{" 42":"tuning"}}',
        b'{"registry_version":1,"seeds":{"42":"eval"}}',
        b'{"registry_version":1,"seeds":{"42":1.5}}',
        b'{"registry_version":1,"seeds":{"42":true}}',
    ],
)
def test_S6_rejects_corrupt_persisted_state(tmp_path: Path, corrupt_payload: bytes) -> None:
    reg_path = tmp_path / REGISTRY_FILENAME
    reg_path.write_bytes(corrupt_payload)
    reg = SeedRegistry(reg_path)

    with pytest.raises(SeedRegistryCorruptError):
        reg.get(42)
    with pytest.raises(SeedRegistryCorruptError):
        reg.snapshot()
    with pytest.raises(SeedRegistryCorruptError):
        reg.reserve(42, "tuning")

    assert reg_path.read_bytes() == corrupt_payload
    assert not reg.lock_path.exists()


def test_S6_protected_paths_and_symlinks_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert DEFAULT_CODE_ROOT is not None
    for bad_path in (
        DEFAULT_CODE_ROOT,
        DEFAULT_CODE_ROOT / REGISTRY_FILENAME,
        DEFAULT_CODE_ROOT / "src" / REGISTRY_FILENAME,
    ):
        with pytest.raises(ProtectedPathError):
            SeedRegistry(bad_path)

    fake_repo = tmp_path / "code_repo"
    fake_repo.mkdir()
    for bad_path in (fake_repo, fake_repo / REGISTRY_FILENAME, fake_repo / "nested" / REGISTRY_FILENAME):
        with pytest.raises(ProtectedPathError):
            SeedRegistry(bad_path, protected_roots=(fake_repo,))

    dir_target = tmp_path / "existing_dir"
    dir_target.mkdir()
    with pytest.raises(IsADirectoryError):
        SeedRegistry(dir_target)

    # Simulate symlinked parent resolving into protected root without OS symlink rights.
    outside_alias = tmp_path / "outside_alias"
    outside_alias.mkdir()
    real_resolve = Path.resolve

    def fake_resolve(self: Path, strict: bool = False) -> Path:
        if self == outside_alias:
            return (fake_repo / "resolved_target").resolve()
        return real_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", fake_resolve)
    with pytest.raises(ProtectedPathError):
        SeedRegistry(outside_alias / REGISTRY_FILENAME, protected_roots=(fake_repo,))
    monkeypatch.undo()

    # Reject directory symlinks into protected roots and all file/lock symlinks.
    link_dir = tmp_path / "link_to_repo"
    _create_symlink_or_skip(link_dir, fake_repo, is_dir=True)
    with pytest.raises(ProtectedPathError):
        SeedRegistry(link_dir / REGISTRY_FILENAME, protected_roots=(fake_repo,))

    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    protected_file_link = outside_dir / "into_repo.json"
    _create_symlink_or_skip(protected_file_link, fake_repo / "secret.json", is_dir=False)
    with pytest.raises(ProtectedPathError):
        SeedRegistry(protected_file_link, protected_roots=(fake_repo,))

    dangling_file_link = outside_dir / "dangling.json"
    _create_symlink_or_skip(dangling_file_link, outside_dir / "missing_target.json", is_dir=False)
    with pytest.raises(ValueError):
        SeedRegistry(dangling_file_link)

    lock_symlink_reg = outside_dir / "locked_via_symlink.json"
    lock_symlink = outside_dir / "locked_via_symlink.json.lock"
    _create_symlink_or_skip(lock_symlink, outside_dir / "other.lock", is_dir=False)
    with pytest.raises(ValueError):
        SeedRegistry(lock_symlink_reg)


def test_S6_wheel_like_environment_fails_closed_unless_explicit_protected_roots(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wheel_pkg = tmp_path / "venv" / "lib" / "python3.12" / "site-packages" / "evidentia_gen"
    wheel_pkg.mkdir(parents=True)
    wheel_answers_py = wheel_pkg / "answers.py"
    wheel_answers_py.write_text("# wheel copy\n", encoding="utf-8")

    assert discover_code_root(wheel_answers_py) is None

    # Pre-built registry created inside repo must also fail closed once wheel-like mode takes effect.
    pre_existing = tmp_path / "post_init_state" / REGISTRY_FILENAME
    pre_reg = SeedRegistry(pre_existing)

    monkeypatch.setattr(answers_mod, "__file__", str(wheel_answers_py))
    monkeypatch.setattr(answers_mod, "DEFAULT_CODE_ROOT", None)

    with pytest.raises(ProtectedPathError):
        pre_reg.get(1)
    with pytest.raises(ProtectedPathError):
        pre_reg.reserve(1, "tuning")
    assert not pre_existing.exists()

    external_reg = tmp_path / "external_state" / REGISTRY_FILENAME
    with pytest.raises(ProtectedPathError):
        SeedRegistry(external_reg)
    assert not external_reg.parent.exists()

    # Invalid protected_roots entries must fail closed as well.
    with pytest.raises(ProtectedPathError):
        SeedRegistry(external_reg, protected_roots=(tmp_path / "missing_repo",))
    with pytest.raises(ProtectedPathError):
        SeedRegistry(external_reg, protected_roots=(wheel_answers_py,))
    with pytest.raises(TypeError):
        SeedRegistry(external_reg, protected_roots=str(tmp_path))  # type: ignore[arg-type]

    fake_repo = tmp_path / "checked_out_repo"
    fake_repo.mkdir()
    with pytest.raises(ProtectedPathError):
        SeedRegistry(fake_repo / REGISTRY_FILENAME, protected_roots=(fake_repo,))

    reg = SeedRegistry(external_reg, protected_roots=(fake_repo,))
    external_out = tmp_path / "external_answers"
    ledger, head_hash, party_id, account_id, _ = _build_small_world_ledger(seed=123)
    try:
        ref = seal_answers(
            _fake_manifest(
                seed=123,
                seed_use="tuning",
                scenario_id="K2",
                profile="full",
                ledger_head_hash=head_hash,
                entity_ids=(party_id, account_id),
            ),
            external_out,
            ledger,
            protected_roots=(fake_repo,),
            seed_registry=reg,
        )
        assert reg.get(123) == "tuning"
        verified = verify_sealed_answers(
            ref.manifest_path,
            ref.sha256,
            seal_path=ref.seal_path,
            ledger=ledger,
        )
        assert verified.seed == 123
        assert verified.profile == "full"
        assert verified.cases[0].scenario_id == "K2"
        assert verified.ledger_head_hash == head_hash
        assert verified.cases[0].entity_ids == (party_id, account_id)
    finally:
        ledger.db.close()


def test_S6_lock_busy_fails_closed_and_concurrent_writers_protected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg_path = tmp_path / REGISTRY_FILENAME
    reg = SeedRegistry(reg_path)

    # Pre-existing (busy or stale) lockfile must fail closed and stay intact.
    reg.lock_path.write_text("held-by-other-writer\n", encoding="utf-8")
    with pytest.raises(RegistryLockError):
        reg.reserve(5, "tuning")
    assert not reg_path.exists()
    assert reg.lock_path.read_text(encoding="utf-8") == "held-by-other-writer\n"
    reg.lock_path.unlink()

    # Active writer holding the lock blocks a second concurrent writer cleanly.
    entered = threading.Event()
    release = threading.Event()
    real_atomic_write = seed_registry_mod._atomic_write_bytes

    def paused_atomic_write(target_path: Path, payload: bytes) -> None:
        entered.set()
        if not release.wait(timeout=5.0):
            raise TimeoutError("timed out waiting to release active writer")
        real_atomic_write(target_path, payload)

    monkeypatch.setattr(seed_registry_mod, "_atomic_write_bytes", paused_atomic_write)

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(reg.reserve, 11, "tuning")
        try:
            assert entered.wait(timeout=5.0)
            with pytest.raises(RegistryLockError):
                reg.reserve(12, "report")
        finally:
            release.set()
        assert future.result(timeout=5.0) == "tuning"

    assert reg.snapshot() == {11: "tuning"}
    monkeypatch.undo()

    # Concurrent threads racing on opposite roles never corrupt state or accept both.
    barrier = threading.Barrier(6)
    outcomes: list[tuple[str, str]] = []
    outcomes_lock = threading.Lock()

    def racer(role: str) -> None:
        barrier.wait(timeout=5.0)
        try:
            res = reg.reserve(101, role)  # type: ignore[arg-type]
            with outcomes_lock:
                outcomes.append(("ok", res))
        except SeedConflictError:
            with outcomes_lock:
                outcomes.append(("conflict", role))
        except RegistryLockError:
            with outcomes_lock:
                outcomes.append(("busy", role))

    threads = [
        threading.Thread(target=racer, args=("tuning" if i % 2 == 0 else "report",))
        for i in range(6)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5.0)

    winning_roles = {value for kind, value in outcomes if kind == "ok"}
    assert len(winning_roles) == 1
    winner = next(iter(winning_roles))
    opposite = "report" if winner == "tuning" else "tuning"

    assert reg.snapshot() == {11: "tuning", 101: winner}
    with pytest.raises(SeedConflictError):
        reg.reserve(101, opposite)  # type: ignore[arg-type]
    assert not reg.lock_path.exists()


def test_S6_seal_answers_integration_and_conflict_creates_no_artifact(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = SeedRegistry(tmp_path / "shared_experiment_registry.json")
    ledger, head_hash, party_id, account_id, _ = _build_small_world_ledger(seed=77)
    try:
        # Callers without seed_registry keep working with explicit ledger.
        legacy_out = tmp_path / "legacy_out"
        legacy_ref = seal_answers(
            _fake_manifest(
                seed=50,
                seed_use="tuning",
                ledger_head_hash=head_hash,
                entity_ids=(party_id, account_id),
            ),
            legacy_out,
            ledger,
        )
        assert legacy_ref.manifest_path.exists()
        assert reg.get(50) is None

        # Opt-in caller reserves tuning seed before sealing.
        tuning_out = tmp_path / "tuning_out"
        tuning_ref = seal_answers(
            _fake_manifest(
                seed=77,
                seed_use="tuning",
                case_id="SYNTH-REG-10",
                ledger_head_hash=head_hash,
                entity_ids=(party_id, account_id),
            ),
            tuning_out,
            ledger,
            seed_registry=reg,
        )
        assert tuning_ref.manifest_path.exists()
        assert tuning_ref.seal_path.exists()
        assert reg.get(77) == "tuning"
        verified = verify_sealed_answers(
            tuning_ref.manifest_path,
            tuning_ref.sha256,
            seal_path=tuning_ref.seal_path,
            ledger=ledger,
        )
        assert verified.cases[0].entity_ids == (party_id, account_id)
        assert verified.ledger_head_hash == head_hash

        # Opposite role for the same seed must fail before creating any answer artifact.
        conflict_out = tmp_path / "conflict_out"
        with pytest.raises(SeedConflictError):
            seal_answers(
                _fake_manifest(
                    seed=77,
                    seed_use="report",
                    case_id="SYNTH-REG-11",
                    ledger_head_hash=head_hash,
                    entity_ids=(party_id, account_id),
                ),
                conflict_out,
                ledger,
                seed_registry=reg,
            )
        assert not conflict_out.exists()
        assert not (conflict_out / "answers.json").exists()
        assert not (conflict_out / "answers.sha256").exists()
        assert reg.get(77) == "tuning"

        # Busy registry lock during seal_answers also creates no answer artifact.
        reg.lock_path.write_text("busy\n", encoding="utf-8")
        busy_out = tmp_path / "busy_out"
        try:
            with pytest.raises(RegistryLockError):
                seal_answers(
                    _fake_manifest(
                        seed=88,
                        seed_use="report",
                        case_id="SYNTH-REG-12",
                        ledger_head_hash=head_hash,
                        entity_ids=(party_id, account_id),
                    ),
                    busy_out,
                    ledger,
                    seed_registry=reg,
                )
            assert not busy_out.exists()
        finally:
            reg.lock_path.unlink(missing_ok=True)

        # Documented behavior: if reserve succeeds and artifact write fails later,
        # the registry reservation can remain in place.
        failed_write_out = tmp_path / "failed_write_out"
        real_open = Path.open

        def fail_manifest_open(self: Path, mode: str = "r", *args: object, **kwargs: object):
            if self.name == "answers.json" and "x" in mode:
                raise OSError("simulated disk write failure")
            return real_open(self, mode, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(Path, "open", fail_manifest_open)
        with pytest.raises(OSError, match="simulated disk write failure"):
            seal_answers(
                _fake_manifest(
                    seed=91,
                    seed_use="report",
                    case_id="SYNTH-REG-13",
                    ledger_head_hash=head_hash,
                    entity_ids=(party_id, account_id),
                ),
                failed_write_out,
                ledger,
                seed_registry=reg,
            )
        assert not (failed_write_out / "answers.json").exists()
        assert not (failed_write_out / "answers.sha256").exists()
        assert reg.get(91) == "report"
    finally:
        ledger.db.close()


def test_S6_seal_answers_with_registry_rejects_unknown_id_and_mismatched_ledger_without_artifacts(
    tmp_path: Path,
) -> None:
    reg = SeedRegistry(tmp_path / "shared_registry.json")
    reg.reserve(10, "tuning")
    before_bytes = reg.path.read_bytes()

    ledger, head_hash, party_id, account_id, device_id = _build_small_world_ledger(seed=17)
    other_ledger, other_head, other_party, _, _ = _build_small_world_ledger(seed=29)
    try:
        # Unknown entity ID, non-party/non-account ID (device), or ID from another ledger
        # must fail before reserving the seed or writing any answer artifact.
        for bad_id in (_UNKNOWN_ENTITY_ID, device_id, other_party):
            unknown_out = tmp_path / f"unknown_{bad_id[-8:]}"
            with pytest.raises(ValueError):
                seal_answers(
                    _fake_manifest(
                        seed=201,
                        seed_use="report",
                        case_id="SYNTH-REG-20",
                        ledger_head_hash=head_hash,
                        entity_ids=(party_id, bad_id),
                    ),
                    unknown_out,
                    ledger,
                    seed_registry=reg,
                )
            assert not unknown_out.exists()
            assert not (unknown_out / "answers.json").exists()
            assert not (unknown_out / "answers.sha256").exists()
            assert reg.get(201) is None
            assert reg.path.read_bytes() == before_bytes

        # Mismatched ledger_head_hash or wrong Ledger must fail before reserving or writing.
        mismatch_out = tmp_path / "mismatch_head_out"
        with pytest.raises(ValueError):
            seal_answers(
                _fake_manifest(
                    seed=202,
                    seed_use="report",
                    case_id="SYNTH-REG-21",
                    ledger_head_hash=other_head,
                    entity_ids=(party_id, account_id),
                ),
                mismatch_out,
                ledger,
                seed_registry=reg,
            )
        assert not mismatch_out.exists()
        assert reg.get(202) is None
        assert reg.path.read_bytes() == before_bytes

        existing_empty_out = tmp_path / "existing_empty_out"
        existing_empty_out.mkdir()
        with pytest.raises(ValueError):
            seal_answers(
                _fake_manifest(
                    seed=203,
                    seed_use="report",
                    case_id="SYNTH-REG-22",
                    ledger_head_hash=head_hash,
                    entity_ids=(party_id, account_id),
                ),
                existing_empty_out,
                other_ledger,
                seed_registry=reg,
            )
        assert list(existing_empty_out.iterdir()) == []
        assert reg.get(203) is None
        assert reg.path.read_bytes() == before_bytes

        # Invalid seed_registry must fail closed before writing artifacts.
        bad_reg_out = tmp_path / "bad_reg_out"
        with pytest.raises(TypeError):
            seal_answers(
                _fake_manifest(
                    seed=204,
                    seed_use="tuning",
                    case_id="SYNTH-REG-23",
                    ledger_head_hash=head_hash,
                    entity_ids=(party_id, account_id),
                ),
                bad_reg_out,
                ledger,
                seed_registry="not-a-registry",  # type: ignore[arg-type]
            )
        assert not bad_reg_out.exists()

        # Seed 201 was never poisoned by earlier validation failures and can seal cleanly.
        valid_out = tmp_path / "valid_after_rejection"
        ref = seal_answers(
            _fake_manifest(
                seed=201,
                seed_use="report",
                case_id="SYNTH-REG-24",
                ledger_head_hash=head_hash,
                entity_ids=(party_id, account_id),
            ),
            valid_out,
            ledger,
            seed_registry=reg,
        )
        assert reg.get(201) == "report"
        verified = verify_sealed_answers(ref.manifest_path, ref.sha256, seal_path=ref.seal_path, ledger=ledger)
        assert verified.cases[0].entity_ids == (party_id, account_id)
    finally:
        ledger.db.close()
        other_ledger.db.close()
