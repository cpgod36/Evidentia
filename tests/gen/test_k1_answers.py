"""Fast synthetic tests for K1 answer exporter and CLI (custom policy, no real manifests)."""

from __future__ import annotations

import json
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest

import tests.gen.measure_k1_answers as measure_cli
from evidentia.ledger import Ledger
from evidentia_gen import SimulatedClock
from evidentia_gen.answers import (
    DEFAULT_CODE_ROOT,
    AnswerTamperError,
    ProtectedPathError,
    SealedAnswerRef,
    verify_sealed_answers,
)
from evidentia_gen.background import DAY, WEEK, BackgroundPopulation, load_background_policy
from evidentia_gen.commerce import load_commerce_policy
from evidentia_gen.k1 import K1Policy, K1Source
from evidentia_gen.k1_answers import build_k1_manifest, export_k1_answers
from evidentia_gen.population import PopulationComposition
from evidentia_gen.seed_registry import REGISTRY_FILENAME, SeedConflictError, SeedRegistry


def _build_small_k1(*, seed: int = 401, advance_to_end: bool = True) -> tuple[Ledger, BackgroundPopulation, K1Source]:
    bg_policy = replace(load_background_policy(), population=12, background_weeks=2, scenario_weeks=5)
    ledger = Ledger(
        ":memory:",
        institution_id="inst:synthetic",
        ledger_kind="synthetic",
        clock=SimulatedClock(bg_policy.setup_start),
        seed=str(seed).encode(),
    )
    world = BackgroundPopulation(
        seed,
        ledger,
        bg_policy,
        composition=PopulationComposition(12, 1, 1),
        commerce=load_commerce_policy(),
    )
    k1_policy = K1Policy(
        version=1,
        initial_payers=1,
        principal=100,
        collect_day=5,
        payout_day=6,
        interest=Fraction(3, 100),
        growth=Fraction(1),
        collapse_period=4,
    )
    source = K1Source(world, k1_policy, key="source/0")
    if advance_to_end:
        world.advance(world.policy.end)
    return ledger, world, source


def test_S5_k1_export_membership_real_refs_and_provenance(tmp_path: Path) -> None:
    ledger, world, source = _build_small_k1(seed=401)
    try:
        registry = SeedRegistry(tmp_path / REGISTRY_FILENAME)
        out_dir = tmp_path / "answers_out"

        ref = export_k1_answers(
            source,
            out_dir,
            seed_use="tuning",
            seed_registry=registry,
            profile="custom",
        )
        assert isinstance(ref, SealedAnswerRef)
        assert ref.manifest_path.exists()
        assert ref.seal_path.exists()
        assert registry.get(401) == "tuning"

        manifest = verify_sealed_answers(ref.manifest_path, ref.sha256, seal_path=ref.seal_path)
        assert manifest.seed == 401
        assert manifest.seed_use == "tuning"

        provenance = manifest.metadata["provenance"]
        assert provenance["generator_version"] == manifest.generator_version
        assert provenance["profile"] == "custom"
        assert provenance["ledger_head"] == ledger.head()
        assert provenance["world_dimensions"] == {
            "background_weeks": 2,
            "population": 12,
            "scenario_weeks": 5,
        }

        assert len(manifest.cases) == 1
        case = manifest.cases[0]
        assert case.case_id == "K1:source/0"
        assert case.label == "ponzi"

        expected_entities = (
            world.residents[source._host].account,
            *(world.residents[member_idx].account for cohort in source._cohorts for member_idx in cohort),
        )
        assert case.entity_ids == expected_entities

        predicted_transfer_ids = {
            world.ids.ref("transfer", world.ids.ref("group-payment", f"source/0/in/{period_idx}/{member_idx}"))
            for period_idx, cohort in enumerate(source._cohorts)
            for member_idx in cohort
        } | {
            world.ids.ref("transfer", world.ids.ref("group-payment", f"source/0/out/{period_idx}/{member_idx}"))
            for period_idx in range(len(source._cohorts))
            for earlier_cohort in source._cohorts[:period_idx]
            for member_idx in earlier_cohort
        }
        observed_transfers = [
            event
            for event in ledger.scan(type_="TransferInitiated")
            if event["payload"]["transfer_id"] in predicted_transfer_ids
        ]
        assert len(observed_transfers) == 11
        assert case.decisive_event_ids == tuple(event["id"] for event in observed_transfers)
        assert set(case.decisive_event_ids).isdisjoint(predicted_transfer_ids)

        assert case.details["host_account_id"] == world.residents[source._host].account
        assert case.details["ledger_totals"] == {
            "intake_transfer_count": 7,
            "net_pool_balance": 688,
            "payout_transfer_count": 4,
            "total_collected": 700,
            "total_paid": 12,
        }
        assert case.details["observation_scope"] == {
            "collapse_within_horizon": True,
            "collapsed": True,
            "horizon_end_reached": True,
            "observed_collected_periods": (0, 1, 2),
            "observed_paid_periods": (0, 1, 2),
            "scheduled_periods": 3,
        }
    finally:
        ledger.db.close()


def test_S5_k1_partial_horizon_exports_only_observed_facts(tmp_path: Path) -> None:
    ledger, world, source = _build_small_k1(seed=402, advance_to_end=False)
    try:
        world.advance(world.policy.scenario_start + 1 * WEEK + 6 * DAY)
        registry = SeedRegistry(tmp_path / REGISTRY_FILENAME)
        ref = export_k1_answers(
            source,
            tmp_path / "partial_out",
            seed_use="report",
            seed_registry=registry,
            profile="custom",
        )
        manifest = verify_sealed_answers(ref.manifest_path, ref.sha256, seal_path=ref.seal_path)
        case = manifest.cases[0]

        expected_entities = (
            world.residents[source._host].account,
            *(world.residents[idx].account for cohort in source._cohorts[:2] for idx in cohort),
        )
        assert case.entity_ids == expected_entities
        assert len(case.decisive_event_ids) == 4
        assert case.details["ledger_totals"] == {
            "intake_transfer_count": 3,
            "net_pool_balance": 297,
            "payout_transfer_count": 1,
            "total_collected": 300,
            "total_paid": 3,
        }
        assert case.details["observation_scope"] == {
            "collapse_within_horizon": True,
            "collapsed": False,
            "horizon_end_reached": False,
            "observed_collected_periods": (0, 1),
            "observed_paid_periods": (0, 1),
            "scheduled_periods": 3,
        }
    finally:
        ledger.db.close()


def test_T6_k1_hash_verification_rejects_tamper(tmp_path: Path) -> None:
    ledger, _, source = _build_small_k1(seed=403)
    try:
        registry = SeedRegistry(tmp_path / REGISTRY_FILENAME)
        ref = export_k1_answers(source, tmp_path / "out", seed_use="tuning", seed_registry=registry)

        bad_hash = ("0" if ref.sha256[0] != "0" else "1") + ref.sha256[1:]
        with pytest.raises(AnswerTamperError):
            verify_sealed_answers(ref.manifest_path, bad_hash, seal_path=ref.seal_path)

        original_bytes = ref.manifest_path.read_bytes()
        ref.manifest_path.write_bytes(original_bytes.replace(b'"ponzi"', b'"other"'))
        with pytest.raises(AnswerTamperError):
            verify_sealed_answers(ref.manifest_path, ref.sha256, seal_path=ref.seal_path)
    finally:
        ledger.db.close()


def test_S5_S6_k1_seed_conflict_no_overwrite_and_protected_path(tmp_path: Path) -> None:
    ledger, _, source = _build_small_k1(seed=404)
    try:
        with pytest.raises(TypeError):
            export_k1_answers(
                source,
                tmp_path / "missing_reg",
                seed_use="tuning",
                seed_registry=None,  # type: ignore[arg-type]
            )

        registry = SeedRegistry(tmp_path / REGISTRY_FILENAME)
        out_a = tmp_path / "out_a"
        ref_a = export_k1_answers(source, out_a, seed_use="tuning", seed_registry=registry)
        before_manifest = ref_a.manifest_path.read_bytes()
        before_seal = ref_a.seal_path.read_bytes()

        with pytest.raises(FileExistsError):
            export_k1_answers(source, out_a, seed_use="tuning", seed_registry=registry)
        assert ref_a.manifest_path.read_bytes() == before_manifest
        assert ref_a.seal_path.read_bytes() == before_seal

        out_b = tmp_path / "out_b"
        with pytest.raises(SeedConflictError):
            export_k1_answers(source, out_b, seed_use="report", seed_registry=registry)
        assert not out_b.exists()
        assert registry.get(404) == "tuning"

        with pytest.raises(ProtectedPathError):
            export_k1_answers(
                source,
                DEFAULT_CODE_ROOT / "forbidden_k1_out",
                seed_use="tuning",
                seed_registry=registry,
            )

        fake_repo = tmp_path / "fake_repo"
        fake_repo.mkdir()
        with pytest.raises(ProtectedPathError):
            export_k1_answers(
                source,
                fake_repo / "out",
                seed_use="tuning",
                seed_registry=registry,
                protected_roots=(fake_repo,),
            )
    finally:
        ledger.db.close()


def test_S8_k1_deterministic_repeat_bytes_and_hash(tmp_path: Path) -> None:
    refs: list[SealedAnswerRef] = []
    for idx in (1, 2):
        ledger, _, source = _build_small_k1(seed=405)
        try:
            registry = SeedRegistry(tmp_path / f"reg_{idx}" / REGISTRY_FILENAME)
            ref = export_k1_answers(
                source,
                tmp_path / f"run_{idx}",
                seed_use="tuning",
                seed_registry=registry,
                profile="custom",
            )
            refs.append(ref)
        finally:
            ledger.db.close()

    assert refs[0].sha256 == refs[1].sha256
    assert refs[0].manifest_path.read_bytes() == refs[1].manifest_path.read_bytes()
    assert refs[0].seal_path.read_bytes() == refs[1].seal_path.read_bytes()


def test_S5_k1_rejects_malformed_or_incomplete_source(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(TypeError):
        build_k1_manifest("not-a-source", seed_use="tuning")  # type: ignore[arg-type]

    ledger_unadvanced, _, source_unadvanced = _build_small_k1(seed=406, advance_to_end=False)
    try:
        with pytest.raises(ValueError, match="no collected periods"):
            build_k1_manifest(source_unadvanced, seed_use="tuning")
    finally:
        ledger_unadvanced.db.close()

    ledger, world, source = _build_small_k1(seed=407)
    try:
        world._k1_source = None
        with pytest.raises(ValueError, match="not attached"):
            build_k1_manifest(source, seed_use="tuning")
        world._k1_source = source

        source._collected.remove(2)
        with pytest.raises(ValueError):
            build_k1_manifest(source, seed_use="tuning")
        source._collected.add(2)

        source._pending.add("id:bogus")
        with pytest.raises(ValueError, match="pending"):
            build_k1_manifest(source, seed_use="tuning")
        source._pending.clear()

        pool = source._pool
        assert pool is not None
        source.groups._pools[pool].balance += 1
        with pytest.raises(ValueError, match="pool balance"):
            build_k1_manifest(source, seed_use="tuning")
        source.groups._pools[pool].balance -= 1

        real_scan = ledger.scan
        missing_k1_transfer_id = world.ids.ref(
            "transfer",
            world.ids.ref("group-payment", f"source/0/in/0/{source._cohorts[0][0]}"),
        )

        def missing_transfer_scan(offset: int = 1, *, type_: str | None = None):
            events = real_scan(offset, type_=type_)
            if type_ == "TransferInitiated":
                return [
                    event
                    for event in events
                    if event["payload"]["transfer_id"] != missing_k1_transfer_id
                ]
            return events

        monkeypatch.setattr(ledger, "scan", missing_transfer_scan)
        with pytest.raises(ValueError, match="missing observed TransferInitiated"):
            build_k1_manifest(source, seed_use="tuning")
        monkeypatch.undo()

        monkeypatch.setattr(ledger, "verify_chain", lambda: False)
        with pytest.raises(ValueError, match="chain"):
            build_k1_manifest(source, seed_use="tuning")
    finally:
        ledger.db.close()


def test_S5_k1_cli_non_answer_stdout_and_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    small_bg = replace(load_background_policy(), population=12, background_weeks=2, scenario_weeks=5)
    small_k1 = K1Policy(
        version=1,
        initial_payers=1,
        principal=100,
        collect_day=5,
        payout_day=6,
        interest=Fraction(3, 100),
        growth=Fraction(1),
        collapse_period=4,
    )

    def fake_build_background(seed: int, ledger: Ledger, *, specification: Path | str, profile: str = "demo"):
        return BackgroundPopulation(
            seed,
            ledger,
            small_bg,
            composition=PopulationComposition(12, 1, 1),
            commerce=load_commerce_policy(),
        )

    monkeypatch.setattr(measure_cli, "load_profile_policy", lambda spec, profile: small_bg)
    monkeypatch.setattr(measure_cli, "load_k1_policy", lambda spec: small_k1)
    monkeypatch.setattr(measure_cli, "build_background", fake_build_background)

    out_dir = tmp_path / "cli_out"
    reg_path = tmp_path / REGISTRY_FILENAME
    rc = measure_cli.main(
        [
            "--output",
            str(out_dir),
            "--registry",
            str(reg_path),
            "--seed",
            "409",
            "--seed-use",
            "tuning",
        ]
    )
    assert rc == 0

    stdout = capsys.readouterr().out
    payload = json.loads(stdout)
    assert payload["artifact_verified"] is True
    assert payload["chain_verified"] is True
    assert payload["invariants_verified"] is True
    assert payload["seed"] == 409
    assert payload["seed_use"] == "tuning"
    assert payload["population"] == 12

    manifest = verify_sealed_answers(payload["manifest_path"], payload["sha256"], seal_path=payload["seal_path"])
    case = manifest.cases[0]
    assert "ponzi" not in stdout.lower()
    assert case.case_id not in stdout
    for forbidden_ref in (*case.entity_ids, *case.decisive_event_ids):
        assert forbidden_ref not in stdout

    with pytest.raises(ProtectedPathError):
        measure_cli.main(
            [
                "--output",
                str(DEFAULT_CODE_ROOT / "bad_cli_out"),
                "--registry",
                str(reg_path),
                "--seed",
                "410",
            ]
        )
