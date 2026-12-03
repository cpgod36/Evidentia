"""Fast synthetic tests for K1 answer exporter and CLI (custom policy, no real manifests)."""

from __future__ import annotations

import json
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

import tests.gen.measure_k1_answers as measure_cli
from evidentia.ledger import Identity, Ledger
from evidentia_gen import SimulatedClock
from evidentia_gen.answers import (
    DEFAULT_CODE_ROOT,
    AnswerCase,
    AnswerManifest,
    AnswerTamperError,
    ExpectedTop,
    ProtectedPathError,
    SealedAnswerRef,
    seal_answers,
    verify_sealed_answers,
)
from evidentia_gen.background import DAY, WEEK, BackgroundPopulation, load_background_policy
from evidentia_gen.commerce import load_commerce_policy
from evidentia_gen.k1 import K1Policy, K1Source
from evidentia_gen.k1_answers import build_k1_manifest, export_k1_answers
from evidentia_gen.operations import WorldWriter
from evidentia_gen.population import PopulationComposition
from evidentia_gen.seed import SeededIds
from evidentia_gen.seed_registry import REGISTRY_FILENAME, SeedConflictError, SeedRegistry


def _build_small_k1(
    *,
    seed: int = 401,
    scenario_weeks: int = 5,
    advance_to_end: bool = True,
) -> tuple[Ledger, BackgroundPopulation, K1Source]:
    bg_policy = replace(load_background_policy(), population=12, background_weeks=2, scenario_weeks=scenario_weeks)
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


def test_S5_k1_export_membership_real_refs_and_provenance(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger, world, source = _build_small_k1(seed=401)
    try:
        snapshot = source.snapshot()
        # Exporter must use recorded transfer IDs from snapshot, never re-predicting via world.ids.ref.
        monkeypatch.setattr(
            world.ids,
            "ref",
            lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("exporter predicted IDs")),
        )

        registry = SeedRegistry(tmp_path / REGISTRY_FILENAME)
        out_dir = tmp_path / "answers_out"

        ref = export_k1_answers(
            source,
            out_dir,
            seed_use="tuning",
            seed_registry=registry,
            profile="demo",
        )
        assert isinstance(ref, SealedAnswerRef)
        assert ref.manifest_path.exists()
        assert ref.seal_path.exists()
        assert registry.get(401) == "tuning"

        manifest = verify_sealed_answers(
            ref.manifest_path,
            ref.sha256,
            seal_path=ref.seal_path,
            ledger=ledger,
        )
        assert manifest.seed == 401
        assert manifest.seed_use == "tuning"
        assert manifest.profile == "demo"
        assert len(manifest.ledger_head_hash) == 64
        assert manifest.ledger_head_hash == ledger.head()["hash"]

        provenance = manifest.metadata["provenance"]
        assert provenance["generator_version"] == manifest.generator_version
        assert provenance["profile"] == "demo"
        assert provenance["ledger_head"] == ledger.head()
        assert provenance["world_dimensions"] == {
            "background_weeks": 2,
            "population": 12,
            "scenario_weeks": 5,
        }

        assert len(manifest.cases) == 1
        case = manifest.cases[0]
        assert case.case_id == "K1:source/0"
        assert case.scenario_id == "K1"
        assert case.expected_top == ExpectedTop(hypothesis_kind="typology", id="ponzi")
        assert case.started_at == world.policy.scenario_start

        expected_entities = (
            world.residents[snapshot.host_index].account,
            *(world.residents[member_idx].account for cohort in snapshot.cohorts for member_idx in cohort),
        )
        assert case.entity_ids == expected_entities
        assert all(entity_id.startswith("id:") and len(entity_id) == 67 for entity_id in case.entity_ids)

        head_offset = ledger.head()["ledger_offset"]
        party_ids_on_ledger = {
            event["payload"]["party_id"]
            for event in ledger.scan(end=head_offset, type_="PartyRegistered")
        }
        account_ids_on_ledger = {
            event["payload"]["account_id"]
            for event in ledger.scan(end=head_offset, type_="AccountOpened")
        }
        assert set(case.entity_ids) <= account_ids_on_ledger
        assert case.details["host_account_id"] in account_ids_on_ledger
        assert case.details["host_party_id"] in party_ids_on_ledger
        for cohort_row in case.details["cohorts"]:
            assert set(cohort_row["member_account_ids"]) <= account_ids_on_ledger
            assert set(cohort_row["member_party_ids"]) <= party_ids_on_ledger

        recorded_transfer_ids = {
            tid
            for period_map in (*snapshot.intake_transfers.values(), *snapshot.payout_transfers.values())
            for tid in period_map.values()
        }
        assert len(recorded_transfer_ids) == 11
        observed_transfers = [
            event
            for event in ledger.scan(type_="TransferInitiated")
            if event["payload"]["transfer_id"] in recorded_transfer_ids
        ]
        assert len(observed_transfers) == 11
        assert case.decisive_event_ids == tuple(event["id"] for event in observed_transfers)
        assert set(case.decisive_event_ids).isdisjoint(recorded_transfer_ids)

        assert case.details["host_account_id"] == world.residents[snapshot.host_index].account
        assert all(cohort["paid_in_period"] is True for cohort in case.details["cohorts"])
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
        snapshot = source.snapshot()
        registry = SeedRegistry(tmp_path / REGISTRY_FILENAME)
        ref = export_k1_answers(
            source,
            tmp_path / "partial_out",
            seed_use="report",
            seed_registry=registry,
            profile="demo",
        )
        manifest = verify_sealed_answers(
            ref.manifest_path,
            ref.sha256,
            seal_path=ref.seal_path,
            ledger=ledger,
        )
        assert manifest.profile == "demo"
        case = manifest.cases[0]
        assert case.scenario_id == "K1"
        assert case.expected_top == ExpectedTop(hypothesis_kind="typology", id="ponzi")
        assert case.started_at == world.policy.scenario_start

        expected_entities = (
            world.residents[snapshot.host_index].account,
            *(world.residents[idx].account for cohort in snapshot.cohorts[:2] for idx in cohort),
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
        assert verify_sealed_answers(ref.manifest_path, ref.sha256, seal_path=ref.seal_path, ledger=ledger).seed == 403

        bad_hash = ("0" if ref.sha256[0] != "0" else "1") + ref.sha256[1:]
        with pytest.raises(AnswerTamperError):
            verify_sealed_answers(ref.manifest_path, bad_hash, seal_path=ref.seal_path, ledger=ledger)

        original_bytes = ref.manifest_path.read_bytes()
        ref.manifest_path.write_bytes(original_bytes.replace(b'"ponzi"', b'"other"'))
        with pytest.raises(AnswerTamperError):
            verify_sealed_answers(ref.manifest_path, ref.sha256, seal_path=ref.seal_path, ledger=ledger)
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
        assert (
            verify_sealed_answers(ref_a.manifest_path, ref_a.sha256, seal_path=ref_a.seal_path, ledger=ledger).seed
            == 404
        )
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


def test_S8_S9_k1_deterministic_repeat_bytes_and_profile_distinct(tmp_path: Path) -> None:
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
                profile="demo",
            )
            refs.append(ref)
        finally:
            ledger.db.close()

    assert refs[0].sha256 == refs[1].sha256
    assert refs[0].manifest_path.read_bytes() == refs[1].manifest_path.read_bytes()
    assert refs[0].seal_path.read_bytes() == refs[1].seal_path.read_bytes()

    ledger_full, _, source_full = _build_small_k1(seed=405)
    try:
        full_manifest = build_k1_manifest(source_full, seed_use="tuning", profile="full")
        assert full_manifest.profile == "full"
        assert full_manifest.sha256() != refs[0].sha256
    finally:
        ledger_full.db.close()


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
        with pytest.raises(ValueError, match="profile must be one of"):
            build_k1_manifest(source, seed_use="tuning", profile="custom")  # type: ignore[arg-type]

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

        snapshot = source.snapshot()
        pool = snapshot.pool_ref
        assert pool is not None
        source.groups._pools[pool].balance += 1
        with pytest.raises(ValueError, match="pool balance"):
            build_k1_manifest(source, seed_use="tuning")
        source.groups._pools[pool].balance -= 1

        real_scan = ledger.scan
        missing_k1_transfer_id = snapshot.intake_transfers[0][snapshot.cohorts[0][0]]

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


def _patch_single_transfer_payload(
    monkeypatch: pytest.MonkeyPatch,
    ledger: Ledger,
    target_transfer_id: str,
    overrides: dict[str, Any],
) -> None:
    real_scan = ledger.scan

    def patched_scan(offset: int = 1, *, type_: str | None = None):
        events = real_scan(offset, type_=type_)
        if type_ != "TransferInitiated":
            return events
        patched: list[dict[str, Any]] = []
        for event in events:
            if event["payload"].get("transfer_id") == target_transfer_id:
                patched.append({**event, "payload": {**event["payload"], **overrides}})
            else:
                patched.append(event)
        return patched

    monkeypatch.setattr(ledger, "scan", patched_scan)


def test_S5_k1_rejects_ledger_transfer_amount_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    ledger, _, source = _build_small_k1(seed=411)
    try:
        snap = source.snapshot()
        intake_tid = snap.intake_transfers[0][snap.cohorts[0][0]]
        _patch_single_transfer_payload(monkeypatch, ledger, intake_tid, {"amount": 101})
        with pytest.raises(ValueError, match="facts mismatch"):
            build_k1_manifest(source, seed_use="tuning")
        monkeypatch.undo()

        payout_tid = snap.payout_transfers[1][snap.cohorts[0][0]]
        _patch_single_transfer_payload(monkeypatch, ledger, payout_tid, {"amount": 4})
        with pytest.raises(ValueError, match="facts mismatch"):
            build_k1_manifest(source, seed_use="tuning")
    finally:
        ledger.db.close()


def test_S5_k1_rejects_ledger_transfer_from_ref_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    ledger, world, source = _build_small_k1(seed=412)
    try:
        snap = source.snapshot()
        member_idx = snap.cohorts[0][0]
        other_idx = snap.cohorts[1][0]
        intake_tid = snap.intake_transfers[0][member_idx]
        _patch_single_transfer_payload(
            monkeypatch,
            ledger,
            intake_tid,
            {"from_ref": world.residents[other_idx].account},
        )
        with pytest.raises(ValueError, match="facts mismatch"):
            build_k1_manifest(source, seed_use="tuning")
        monkeypatch.undo()

        payout_tid = snap.payout_transfers[1][member_idx]
        _patch_single_transfer_payload(
            monkeypatch,
            ledger,
            payout_tid,
            {"from_ref": world.residents[other_idx].account},
        )
        with pytest.raises(ValueError, match="facts mismatch"):
            build_k1_manifest(source, seed_use="tuning")
    finally:
        ledger.db.close()


def test_S5_k1_rejects_ledger_transfer_to_ref_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    ledger, world, source = _build_small_k1(seed=440)
    try:
        snap = source.snapshot()
        member_idx = snap.cohorts[0][0]
        other_idx = snap.cohorts[1][0]
        intake_tid = snap.intake_transfers[0][member_idx]
        _patch_single_transfer_payload(
            monkeypatch,
            ledger,
            intake_tid,
            {"to_ref": world.residents[other_idx].account},
        )
        with pytest.raises(ValueError, match="facts mismatch"):
            build_k1_manifest(source, seed_use="tuning")
        monkeypatch.undo()

        payout_tid = snap.payout_transfers[1][member_idx]
        _patch_single_transfer_payload(
            monkeypatch,
            ledger,
            payout_tid,
            {"to_ref": world.residents[other_idx].account},
        )
        with pytest.raises(ValueError, match="facts mismatch"):
            build_k1_manifest(source, seed_use="tuning")
    finally:
        ledger.db.close()


def test_S5_k1_rejects_ledger_transfer_currency_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    ledger, world, source = _build_small_k1(seed=441)
    try:
        snap = source.snapshot()
        other_currency = "USD" if world.policy.currency != "USD" else "EUR"
        intake_tid = snap.intake_transfers[0][snap.cohorts[0][0]]
        _patch_single_transfer_payload(
            monkeypatch,
            ledger,
            intake_tid,
            {"currency": other_currency},
        )
        with pytest.raises(ValueError, match="facts mismatch"):
            build_k1_manifest(source, seed_use="tuning")
        monkeypatch.undo()

        payout_tid = snap.payout_transfers[1][snap.cohorts[0][0]]
        _patch_single_transfer_payload(
            monkeypatch,
            ledger,
            payout_tid,
            {"currency": other_currency},
        )
        with pytest.raises(ValueError, match="facts mismatch"):
            build_k1_manifest(source, seed_use="tuning")
    finally:
        ledger.db.close()


def test_S5_k1_paid_in_period_false_when_collected_period_not_yet_paid() -> None:
    ledger, world, source = _build_small_k1(seed=413, advance_to_end=False)
    try:
        # Period 2 has collect_day=5 completed, payout_day=6 not yet reached.
        world.advance(world.policy.scenario_start + 2 * WEEK + 5 * DAY)
        manifest = build_k1_manifest(source, seed_use="tuning", profile="demo")
        case = manifest.cases[0]
        assert case.details["observation_scope"]["observed_collected_periods"] == (0, 1, 2)
        assert case.details["observation_scope"]["observed_paid_periods"] == (0, 1)

        cohorts_detail = case.details["cohorts"]
        assert [row["period_index"] for row in cohorts_detail] == [0, 1, 2]
        assert cohorts_detail[0]["paid_in_period"] is True
        assert cohorts_detail[1]["paid_in_period"] is True
        assert cohorts_detail[2]["paid_in_period"] is False
        assert cohorts_detail[2]["payout_event_ids"] == ()
    finally:
        ledger.db.close()


def test_S5_k1_rejects_missing_host_account_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    ledger, world, source = _build_small_k1(seed=414)
    try:
        host_account = world.residents[source.snapshot().host_index].account
        real_scan = ledger.scan

        def scan_without_host_open(offset: int = 1, *, type_: str | None = None):
            events = real_scan(offset, type_=type_)
            if type_ == "AccountOpened":
                return [
                    event
                    for event in events
                    if event["payload"].get("account_id") != host_account
                ]
            return events

        monkeypatch.setattr(ledger, "scan", scan_without_host_open)
        with pytest.raises(ValueError, match="host account missing AccountOpened"):
            build_k1_manifest(source, seed_use="tuning")
    finally:
        ledger.db.close()


def test_S5_k1_rejects_missing_member_account_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    ledger, world, source = _build_small_k1(seed=442)
    try:
        member_account = world.residents[source.snapshot().cohorts[0][0]].account
        real_scan = ledger.scan

        def scan_without_member_open(offset: int = 1, *, type_: str | None = None):
            events = real_scan(offset, type_=type_)
            if type_ == "AccountOpened":
                return [
                    event
                    for event in events
                    if event["payload"].get("account_id") != member_account
                ]
            return events

        monkeypatch.setattr(ledger, "scan", scan_without_member_open)
        with pytest.raises(ValueError, match="member account .* missing AccountOpened"):
            build_k1_manifest(source, seed_use="tuning")
    finally:
        ledger.db.close()


def test_S5_k1_rejects_missed_payout_even_with_consistent_pool_balance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger, world, source = _build_small_k1(seed=415, advance_to_end=False)
    try:
        original_payout = source._payout

        def skip_period_2_payout(index: int) -> None:
            if index == 2:
                return
            original_payout(index)

        monkeypatch.setattr(source, "_payout", skip_period_2_payout)
        world.advance(world.policy.end)

        snap = source.snapshot()
        assert snap.collected_periods == (0, 1, 2)
        assert snap.paid_periods == (0, 1)
        assert snap.pending_accounts == frozenset()
        assert snap.collapsed is True
        assert snap.pool_ref is not None
        assert source.groups.balance(snap.pool_ref) == 697  # 700 collected - 3 paid (period 1 only).

        with pytest.raises(ValueError, match="missed payout for period 2"):
            build_k1_manifest(source, seed_use="tuning")
    finally:
        ledger.db.close()


def test_S5_k1_rejects_premature_collapse() -> None:
    ledger, world, source = _build_small_k1(seed=416, advance_to_end=False)
    try:
        world.advance(world.policy.scenario_start + 1 * WEEK + 6 * DAY)
        assert source.snapshot().collapsed is False
        source._collapsed = True
        with pytest.raises(ValueError, match="collapsed before"):
            build_k1_manifest(source, seed_use="tuning")
    finally:
        ledger.db.close()

    ledger_short, _, source_short = _build_small_k1(seed=417, scenario_weeks=2, advance_to_end=True)
    try:
        assert source_short.snapshot().collapsed is False
        source_short._collapsed = True
        with pytest.raises(ValueError, match="collapsed before"):
            build_k1_manifest(source_short, seed_use="tuning")
    finally:
        ledger_short.db.close()


def test_S5_k1_rejects_missed_collection_even_with_consistent_pool_balance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger, world, source = _build_small_k1(seed=443, advance_to_end=False)
    try:
        original_collect = source._collect

        def skip_period_2_collect(index: int) -> None:
            if index == 2:
                return
            original_collect(index)

        monkeypatch.setattr(source, "_collect", skip_period_2_collect)
        # Advance past period 2 collect_day=5, before payout_day=6 and collapse.
        world.advance(world.policy.scenario_start + 2 * WEEK + 5 * DAY)

        snap = source.snapshot()
        assert snap.collected_periods == (0, 1)
        assert snap.paid_periods == (0, 1)
        assert snap.collapsed is False
        assert snap.pool_ref is not None
        assert source.groups.balance(snap.pool_ref) == 297  # 300 collected - 3 paid (period 1 only).

        with pytest.raises(ValueError, match="missed collection for period 2"):
            build_k1_manifest(source, seed_use="tuning")
    finally:
        ledger.db.close()


def test_S5_k1_rejects_missed_scheduled_collapse(monkeypatch: pytest.MonkeyPatch) -> None:
    ledger, _, source = _build_small_k1(seed=444, advance_to_end=True)
    try:
        real_snap = source.snapshot()
        assert real_snap.collapsed is True
        monkeypatch.setattr(source, "snapshot", lambda: replace(real_snap, collapsed=False))

        with pytest.raises(ValueError, match="missed scheduled collapse"):
            build_k1_manifest(source, seed_use="tuning")
    finally:
        ledger.db.close()


def test_S5_k1_rejects_collection_before_collect_day() -> None:
    ledger, world, source = _build_small_k1(seed=445, advance_to_end=False)
    try:
        # Advance just before period 0 collect_day=5, then record period 0 intake early.
        world.advance(world.policy.scenario_start + 5 * DAY - 1)
        source._collect(0)

        snap = source.snapshot()
        assert snap.collected_periods == (0,)
        assert snap.paid_periods == ()
        assert snap.collapsed is False
        assert snap.pool_ref is not None
        assert source.groups.balance(snap.pool_ref) == 100

        with pytest.raises(ValueError, match="collected period 0 before scheduled collect_day"):
            build_k1_manifest(source, seed_use="tuning")
    finally:
        ledger.db.close()


def test_S5_k1_rejects_payout_before_payout_day() -> None:
    ledger, world, source = _build_small_k1(seed=446, advance_to_end=False)
    try:
        # Advance to period 1 collect_day=5 (before payout_day=6), then record period 1 payout early.
        world.advance(world.policy.scenario_start + 1 * WEEK + 5 * DAY)
        source._payout(1)

        snap = source.snapshot()
        assert snap.collected_periods == (0, 1)
        assert snap.paid_periods == (0, 1)
        assert snap.collapsed is False
        assert snap.pool_ref is not None
        assert source.groups.balance(snap.pool_ref) == 297  # 300 collected - 3 paid.

        with pytest.raises(ValueError, match="paid period 1 before scheduled payout_day"):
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
    assert payload["profile"] == "demo"
    assert payload["population"] == 12

    manifest = verify_sealed_answers(payload["manifest_path"], payload["sha256"], seal_path=payload["seal_path"])
    assert manifest.profile == "demo"
    case = manifest.cases[0]
    assert case.scenario_id == "K1"
    assert case.expected_top == ExpectedTop(hypothesis_kind="typology", id="ponzi")
    assert all(entity_id.startswith("id:") and len(entity_id) == 67 for entity_id in case.entity_ids)
    assert not any(entity_id.startswith(("acc:", "party:")) for entity_id in case.entity_ids)
    assert "ponzi" not in stdout.lower()
    assert case.case_id not in stdout
    assert case.scenario_id not in stdout
    assert case.expected_top.id not in stdout.lower()
    assert str(case.started_at) not in stdout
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


def test_S5_k1_seal_binds_actual_party_and_account_ids_and_guards_head_and_membership(tmp_path: Path) -> None:
    ledger, world, _ = _build_small_k1(seed=418)
    other_ledger, _, other_source = _build_small_k1(seed=419)
    try:
        head = ledger.head()
        head_offset = head["ledger_offset"]
        other_head = other_ledger.head()

        party_events = ledger.scan(end=head_offset, type_="PartyRegistered")
        account_events = ledger.scan(end=head_offset, type_="AccountOpened")
        device_events = ledger.scan(end=head_offset, type_="DeviceBound")
        point_events = ledger.scan(end=head_offset, type_="OnboardingPointRegistered")
        other_account_events = other_ledger.scan(end=other_head["ledger_offset"], type_="AccountOpened")

        assert party_events and account_events and device_events and point_events and other_account_events

        actual_party_id = party_events[0]["payload"]["party_id"]
        actual_account_id = account_events[0]["payload"]["account_id"]
        device_id = device_events[0]["payload"]["device_id"]
        point_id = point_events[0]["payload"]["onboarding_point_id"]
        other_account_id = other_account_events[0]["payload"]["account_id"]

        reg = SeedRegistry(tmp_path / REGISTRY_FILENAME)
        direct_manifest = AnswerManifest(
            seed=418,
            seed_use="tuning",
            profile="demo",
            ledger_head_hash=head["hash"],
            generator_version="evidentia-gen/k1-test",
            cases=(
                AnswerCase(
                    case_id="K1:direct-ledger-ids",
                    scenario_id="K1",
                    expected_top=ExpectedTop(hypothesis_kind="typology", id="ponzi"),
                    started_at=world.policy.scenario_start,
                    entity_ids=(actual_party_id, actual_account_id),
                    decisive_event_ids=(),
                    details={"source": "direct_ledger_scan"},
                ),
            ),
        )
        direct_ref = seal_answers(
            direct_manifest,
            tmp_path / "direct_out",
            ledger,
            seed_registry=reg,
        )
        verified_direct = verify_sealed_answers(
            direct_ref.manifest_path,
            direct_ref.sha256,
            seal_path=direct_ref.seal_path,
            ledger=ledger,
        )
        assert verified_direct == direct_manifest
        assert verified_direct.cases[0].entity_ids == (actual_party_id, actual_account_id)
        assert reg.get(418) == "tuning"

        # Cross-ledger verification of an exported K1 manifest must fail closed.
        k1_ref = export_k1_answers(
            other_source,
            tmp_path / "k1_other_out",
            seed_use="report",
            seed_registry=reg,
            profile="demo",
        )
        assert verify_sealed_answers(
            k1_ref.manifest_path,
            k1_ref.sha256,
            seal_path=k1_ref.seal_path,
            ledger=other_ledger,
        ).seed == 419
        with pytest.raises(ValueError):
            verify_sealed_answers(
                k1_ref.manifest_path,
                k1_ref.sha256,
                seal_path=k1_ref.seal_path,
                ledger=ledger,
            )

        # Unknown id:<64 hex>, non-party/non-account ledger IDs, and IDs from another ledger
        # must fail before creating artifacts or reserving the seed.
        unknown_entity_id = "id:" + "f" * 64
        for idx, bad_entity_id in enumerate((unknown_entity_id, device_id, point_id, other_account_id)):
            bad_manifest = AnswerManifest(
                seed=420 + idx,
                seed_use="tuning",
                profile="demo",
                ledger_head_hash=head["hash"],
                generator_version="evidentia-gen/k1-test",
                cases=(
                    AnswerCase(
                        case_id=f"K1:bad-entity-{idx}",
                        scenario_id="K1",
                        expected_top=ExpectedTop(hypothesis_kind="typology", id="ponzi"),
                        started_at=world.policy.scenario_start,
                        entity_ids=(actual_party_id, bad_entity_id),
                    ),
                ),
            )
            bad_out = tmp_path / f"bad_entity_{idx}"
            with pytest.raises(ValueError):
                seal_answers(bad_manifest, bad_out, ledger, seed_registry=reg)
            assert not bad_out.exists()
            assert reg.get(420 + idx) is None

        # Mismatched ledger_head_hash must fail before creating artifacts or reserving the seed.
        wrong_head_manifest = AnswerManifest(
            seed=430,
            seed_use="report",
            profile="demo",
            ledger_head_hash=other_head["hash"],
            generator_version="evidentia-gen/k1-test",
            cases=(
                AnswerCase(
                    case_id="K1:wrong-head",
                    scenario_id="K1",
                    expected_top=ExpectedTop(hypothesis_kind="typology", id="ponzi"),
                    started_at=world.policy.scenario_start,
                    entity_ids=(actual_party_id, actual_account_id),
                ),
            ),
        )
        wrong_head_out = tmp_path / "wrong_head_out"
        with pytest.raises(ValueError):
            seal_answers(wrong_head_manifest, wrong_head_out, ledger, seed_registry=reg)
        assert not wrong_head_out.exists()
        assert reg.get(430) is None

        # Appending a new event invalidates the previously captured head_hash (stale head guard).
        extra_ids = SeededIds(418)
        WorldWriter(ledger, Identity("system", "source", "source")).append(
            [
                (
                    "PartyRegistered",
                    {
                        "party_id": extra_ids.ref("party", "late-extra"),
                        "party_kind": "individual",
                        "display_name": extra_ids.ref("name", "late-extra"),
                        "phone_token": extra_ids.ref("phone", "late-extra"),
                    },
                )
            ]
        )
        stale_manifest = AnswerManifest(
            seed=431,
            seed_use="report",
            profile="demo",
            ledger_head_hash=head["hash"],
            generator_version="evidentia-gen/k1-test",
            cases=(
                AnswerCase(
                    case_id="K1:stale-head",
                    scenario_id="K1",
                    expected_top=ExpectedTop(hypothesis_kind="typology", id="ponzi"),
                    started_at=world.policy.scenario_start,
                    entity_ids=(actual_party_id, actual_account_id),
                ),
            ),
        )
        stale_out = tmp_path / "stale_head_out"
        with pytest.raises(ValueError):
            seal_answers(stale_manifest, stale_out, ledger, seed_registry=reg)
        assert not stale_out.exists()
        assert reg.get(431) is None

        # Unpoisoned seed 420 can still be sealed against the updated ledger head.
        fresh_head = ledger.head()["hash"]
        valid_after_reject = AnswerManifest(
            seed=420,
            seed_use="tuning",
            profile="demo",
            ledger_head_hash=fresh_head,
            generator_version="evidentia-gen/k1-test",
            cases=(
                AnswerCase(
                    case_id="K1:fresh-head-after-reject",
                    scenario_id="K1",
                    expected_top=ExpectedTop(hypothesis_kind="typology", id="ponzi"),
                    started_at=world.policy.scenario_start,
                    entity_ids=(actual_party_id, actual_account_id),
                ),
            ),
        )
        fresh_ref = seal_answers(valid_after_reject, tmp_path / "fresh_out", ledger, seed_registry=reg)
        assert reg.get(420) == "tuning"
        assert (
            verify_sealed_answers(
                fresh_ref.manifest_path,
                fresh_ref.sha256,
                seal_path=fresh_ref.seal_path,
                ledger=ledger,
            )
            == valid_after_reject
        )
    finally:
        ledger.db.close()
        other_ledger.db.close()
