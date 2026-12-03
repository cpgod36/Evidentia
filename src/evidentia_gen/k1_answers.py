"""Source-backed K1 answer manifest builder and sealed exporter (L3 integration)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml

from evidentia.canon import fmt_time
from evidentia_gen.answers import (
    DEFAULT_CODE_ROOT,
    VALID_ENTITY_REF_PREFIXES,
    VALID_HYPOTHESIS_KINDS,
    VALID_PROFILES,
    VALID_SCENARIO_IDS,
    AnswerCase,
    AnswerManifest,
    ExpectedTop,
    HypothesisKind,
    SealedAnswerRef,
    SeedUse,
    WorldProfile,
    seal_answers,
)
from evidentia_gen.background import DAY, WEEK, BackgroundPopulation
from evidentia_gen.groups import GroupOperations
from evidentia_gen.k1 import K1Policy, K1Source, K1SourceSnapshot
from evidentia_gen.seed_registry import SeedRegistry

EXPORTER_VERSION = 1
K1_SCENARIO_ID = "K1"
K1_EXPECTED_HYPOTHESIS_KIND: HypothesisKind = "typology"
K1_EXPECTED_TOP_ID = "ponzi"
_HEX_CHARS = frozenset("0123456789abcdef")
_HEAD_HASH_KEYS = ("head_hash", "ledger_head_hash", "hash", "event_hash")


def _validate_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a str, got {type(value).__name__}")
    if not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _validate_int_index(value: Any, name: str, *, upper: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int index, got {type(value).__name__}")
    if not 0 <= value < upper:
        raise ValueError(f"{name} index {value} out of range [0, {upper})")
    return value


def _validate_sha256_hex(value: Any, name: str) -> str:
    text = _validate_non_empty_str(value, name)
    if len(text) != 64 or any(ch not in _HEX_CHARS for ch in text):
        raise ValueError(f"{name} must be a 64-character lowercase hex SHA-256 digest")
    return text


def _thaw_no_float(value: Any, path: str) -> Any:
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, float):
        raise TypeError(f"float not allowed in {path}")
    if isinstance(value, int):
        return value
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"non-string key in {path}")
            out[key] = _thaw_no_float(item, f"{path}.{key}")
        return out
    if isinstance(value, (list, tuple)):
        return [_thaw_no_float(item, f"{path}[{idx}]") for idx, item in enumerate(value)]
    raise TypeError(f"unsupported value type in {path}: {type(value).__name__}")


def _validate_ledger_head(raw_head: Any) -> tuple[dict[str, Any], str]:
    if not isinstance(raw_head, Mapping):
        raise TypeError("ledger.head() must return a mapping")
    head = _thaw_no_float(raw_head, "ledger_head")
    offset = head.get("ledger_offset")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset <= 0:
        raise ValueError("ledger_head must contain a positive integer ledger_offset")
    for key in _HEAD_HASH_KEYS:
        if key in head:
            return head, _validate_sha256_hex(head[key], f"ledger_head.{key}")
    hash_keys = [k for k in sorted(head) if k.endswith("_hash") and k != "prev_hash"]
    if len(hash_keys) == 1:
        return head, _validate_sha256_hex(head[hash_keys[0]], f"ledger_head.{hash_keys[0]}")
    raise ValueError("ledger_head must contain a valid 64-character lowercase hex head hash")


def _resolve_k1_normative_target() -> tuple[str, ExpectedTop]:
    if K1_SCENARIO_ID not in VALID_SCENARIO_IDS:
        raise ValueError(f"normative scenario {K1_SCENARIO_ID!r} missing from specification")
    if K1_EXPECTED_HYPOTHESIS_KIND not in VALID_HYPOTHESIS_KINDS:
        raise ValueError(f"normative hypothesis_kind {K1_EXPECTED_HYPOTHESIS_KIND!r} missing from catalog")
    resolved_id = K1_EXPECTED_TOP_ID
    if DEFAULT_CODE_ROOT is not None:
        spec_path = DEFAULT_CODE_ROOT / "docs" / "dac-ta" / "kich-ban.yaml"
        if spec_path.is_file():
            spec_data = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
            scenarios = spec_data.get("scenarios") if isinstance(spec_data, Mapping) else None
            k1_entry = scenarios.get(K1_SCENARIO_ID) if isinstance(scenarios, Mapping) else None
            c1_map = k1_entry.get("c1") if isinstance(k1_entry, Mapping) else None
            if not isinstance(c1_map, Mapping):
                raise ValueError("normative K1 scenario missing c1 mapping")
            conclusions = {value for value in c1_map.values() if value is not None}
            if len(conclusions) != 1:
                raise ValueError(f"normative K1 c1 conclusions are ambiguous: {sorted(conclusions)}")
            resolved_id = _validate_non_empty_str(next(iter(conclusions)), "normative K1 c1 id")
    return K1_SCENARIO_ID, ExpectedTop(hypothesis_kind=K1_EXPECTED_HYPOTHESIS_KIND, id=resolved_id)


def _to_answer_entity_ref(account_id: str) -> str:
    checked = _validate_non_empty_str(account_id, "account_id")
    if checked.startswith(VALID_ENTITY_REF_PREFIXES):
        return checked
    return f"acc:{checked}"


def _validate_source_structure(
    source: K1Source,
) -> tuple[BackgroundPopulation, K1Policy, K1SourceSnapshot]:
    if not isinstance(source, K1Source):
        raise TypeError(f"source must be a K1Source, got {type(source).__name__}")

    world = getattr(source, "world", None)
    policy = getattr(source, "policy", None)
    groups = getattr(source, "groups", None)

    if not isinstance(world, BackgroundPopulation):
        raise TypeError("K1Source missing valid BackgroundPopulation world")
    if not isinstance(policy, K1Policy):
        raise TypeError("K1Source missing valid K1Policy")
    if not isinstance(groups, GroupOperations):
        raise TypeError("K1Source missing valid GroupOperations")
    if getattr(world, "_k1_source", None) is not source:
        raise ValueError("K1Source is not attached as active source on world")
    if groups.ops is not world.ops:
        raise ValueError("K1Source GroupOperations does not match world operations")

    snapshot = source.snapshot()
    if not isinstance(snapshot, K1SourceSnapshot):
        raise TypeError(f"K1Source.snapshot() must return K1SourceSnapshot, got {type(snapshot).__name__}")
    _validate_non_empty_str(snapshot.key, "snapshot.key")

    ledger = world.ops.writer.ledger
    if ledger.ledger_kind != "synthetic" or ledger.seed is None:
        raise ValueError("K1Source requires a seeded synthetic ledger")
    if not ledger.verify_chain():
        raise ValueError("ledger chain verification failed")

    resident_count = len(world.residents)
    host_idx = _validate_int_index(snapshot.host_index, "snapshot.host_index", upper=resident_count)

    expected_periods = min(policy.collapse_period - 1, world.policy.scenario_weeks)
    if (
        not isinstance(snapshot.cohorts, tuple)
        or len(snapshot.cohorts) != expected_periods
        or expected_periods <= 0
    ):
        raise ValueError("K1Source cohorts do not match configured policy horizon")

    seen_people: set[int] = {host_idx}
    for period_idx, cohort in enumerate(snapshot.cohorts):
        if not isinstance(cohort, tuple) or not cohort:
            raise ValueError(f"K1Source cohort[{period_idx}] must be a non-empty tuple")
        for pos, member_idx in enumerate(cohort):
            checked = _validate_int_index(
                member_idx, f"snapshot.cohorts[{period_idx}][{pos}]", upper=resident_count
            )
            if checked in seen_people:
                raise ValueError(f"duplicate resident index {checked} across K1 host/cohorts")
            seen_people.add(checked)

    return world, policy, snapshot


def _validate_period_transfers(
    raw_transfers: Any,
    *,
    name: str,
    expected_periods: list[int],
    expected_members_by_period: Mapping[int, tuple[int, ...]],
) -> None:
    if not isinstance(raw_transfers, Mapping):
        raise TypeError(f"snapshot.{name} must be a mapping")
    if set(raw_transfers.keys()) != set(expected_periods):
        raise ValueError(f"snapshot.{name} periods disagree with recorded period set")
    for period_idx in expected_periods:
        period_map = raw_transfers[period_idx]
        if not isinstance(period_map, Mapping):
            raise TypeError(f"snapshot.{name}[{period_idx}] must be a mapping")
        expected_members = set(expected_members_by_period[period_idx])
        if set(period_map.keys()) != expected_members:
            raise ValueError(f"snapshot.{name}[{period_idx}] members disagree with cohort membership")
        for member_idx in expected_members:
            _validate_non_empty_str(period_map[member_idx], f"snapshot.{name}[{period_idx}][{member_idx}]")


def _validate_period_progress(
    snapshot: K1SourceSnapshot,
    world: BackgroundPopulation,
    policy: K1Policy,
) -> tuple[list[int], list[int], bool, int]:
    cohorts = snapshot.cohorts
    if (
        not isinstance(snapshot.collected_periods, tuple)
        or not isinstance(snapshot.paid_periods, tuple)
        or not isinstance(snapshot.pending_accounts, (frozenset, set))
    ):
        raise TypeError("K1Source snapshot progress collections are malformed")
    if type(snapshot.collapsed) is not bool:
        raise TypeError("K1Source snapshot.collapsed must be a bool")

    periods = len(cohorts)
    for name, values in (("collected_periods", snapshot.collected_periods), ("paid_periods", snapshot.paid_periods)):
        seen_periods: set[int] = set()
        for item in values:
            if isinstance(item, bool) or not isinstance(item, int):
                raise TypeError(f"invalid period index type {type(item).__name__} in snapshot.{name}")
            if not 0 <= item < periods:
                raise ValueError(f"invalid period index {item!r} in snapshot.{name}")
            if item in seen_periods:
                raise ValueError(f"duplicate period index {item!r} in snapshot.{name}")
            seen_periods.add(item)

    if not snapshot.collected_periods or snapshot.pool_ref is None:
        raise ValueError("K1Source has no collected periods on the ledger to export")
    _validate_non_empty_str(snapshot.pool_ref, "snapshot.pool_ref")

    collected_periods = sorted(snapshot.collected_periods)
    if collected_periods != list(range(len(collected_periods))):
        raise ValueError("K1Source collected periods are non-contiguous")

    collected_set = set(collected_periods)
    paid_set = set(snapshot.paid_periods)
    if not paid_set <= collected_set:
        raise ValueError("K1Source paid periods contain uncollected period(s)")
    paid_periods = sorted(snapshot.paid_periods)
    if paid_periods != list(range(len(paid_periods))):
        raise ValueError("K1Source paid periods are non-contiguous")

    expected_pending = frozenset(
        world.residents[member_idx].account
        for period_idx, cohort in enumerate(cohorts)
        if period_idx not in collected_set
        for member_idx in cohort
    )
    if snapshot.pending_accounts != expected_pending:
        raise ValueError("K1Source pending accounts are inconsistent with collected cohorts")

    now_us = world.schedule.clock.now_us()
    collapse_at = world.policy.scenario_start + (policy.collapse_period - 1) * WEEK
    if snapshot.collapsed:
        if collapse_at > world.policy.end or now_us < collapse_at:
            raise ValueError("K1Source marked collapsed before configured collapse time")
    elif collapse_at <= world.policy.end and now_us >= collapse_at:
        raise ValueError("K1Source missed scheduled collapse event")

    for period_idx in range(periods):
        start = world.policy.scenario_start + period_idx * WEEK
        collect_at = start + policy.collect_day * DAY
        payout_at = start + policy.payout_day * DAY
        if period_idx in collected_set and now_us < collect_at:
            raise ValueError(f"K1Source collected period {period_idx} before scheduled collect_day")
        if period_idx not in collected_set and collect_at < collapse_at and now_us >= collect_at:
            raise ValueError(f"K1Source missed collection for period {period_idx}")
        if period_idx in paid_set and now_us < payout_at:
            raise ValueError(f"K1Source paid period {period_idx} before scheduled payout_day")
        if period_idx not in paid_set and payout_at < collapse_at and now_us >= payout_at:
            raise ValueError(f"K1Source missed payout for period {period_idx}")

    _validate_period_transfers(
        snapshot.intake_transfers,
        name="intake_transfers",
        expected_periods=collected_periods,
        expected_members_by_period={p: cohorts[p] for p in collected_periods},
    )
    _validate_period_transfers(
        snapshot.payout_transfers,
        name="payout_transfers",
        expected_periods=paid_periods,
        expected_members_by_period={
            p: tuple(m for earlier in range(p) for m in cohorts[earlier])
            for p in paid_periods
        },
    )

    return collected_periods, paid_periods, snapshot.collapsed, collapse_at


def _index_ledger_transfers(ledger: Any) -> dict[str, tuple[int, dict[str, Any]]]:
    transfers_by_id: dict[str, tuple[int, dict[str, Any]]] = {}
    for order_idx, event in enumerate(ledger.scan(type_="TransferInitiated")):
        event_id = event.get("id")
        payload = event.get("payload")
        if not isinstance(event_id, str) or not event_id.strip() or not isinstance(payload, Mapping):
            raise ValueError("malformed TransferInitiated event in ledger")
        transfer_id = payload.get("transfer_id")
        if not isinstance(transfer_id, str) or not transfer_id.strip():
            raise ValueError("TransferInitiated event missing transfer_id")
        if transfer_id in transfers_by_id:
            raise ValueError(f"duplicate transfer_id in ledger: {transfer_id!r}")
        transfers_by_id[transfer_id] = (order_idx, event)
    return transfers_by_id


def _lookup_verified_transfer(
    transfers_by_id: Mapping[str, tuple[int, dict[str, Any]]],
    *,
    transfer_id: str,
    context_label: str,
    from_account: str,
    to_account: str,
    expected_amount: int,
    expected_currency: str,
) -> tuple[int, str]:
    found = transfers_by_id.get(transfer_id)
    if found is None:
        raise ValueError(f"missing observed TransferInitiated ledger event for {context_label}")
    order_idx, event = found
    payload = event["payload"]
    if (
        payload.get("from_ref") != from_account
        or payload.get("to_ref") != to_account
        or payload.get("amount") != expected_amount
        or payload.get("currency") != expected_currency
    ):
        raise ValueError(f"ledger TransferInitiated facts mismatch K1 source for {context_label}")
    return order_idx, event["id"]


def build_k1_manifest(
    source: K1Source,
    *,
    seed_use: SeedUse,
    profile: WorldProfile = "demo",
    generator_version: str | None = None,
) -> AnswerManifest:
    """Build a deterministic, source-backed AnswerManifest from K1Source and ledger facts."""
    if not isinstance(seed_use, str):
        raise TypeError(f"seed_use must be a str, got {type(seed_use).__name__}")
    if not isinstance(profile, str):
        raise TypeError(f"profile must be a str, got {type(profile).__name__}")
    if profile not in VALID_PROFILES:
        raise ValueError(f"profile must be one of {sorted(VALID_PROFILES)}, got {profile!r}")

    world, policy, snapshot = _validate_source_structure(source)
    collected_periods, paid_periods, collapsed, collapse_at = _validate_period_progress(
        snapshot, world, policy
    )
    scenario_id, expected_top = _resolve_k1_normative_target()

    if generator_version is None:
        resolved_gen_version = (
            f"evidentia-gen/k1-v{policy.version}-bg-v{world.policy.version}-exp-v{EXPORTER_VERSION}"
        )
    else:
        resolved_gen_version = _validate_non_empty_str(generator_version, "generator_version")

    ledger = world.ops.writer.ledger
    ledger_head, ledger_head_hash = _validate_ledger_head(ledger.head())
    transfers_by_id = _index_ledger_transfers(ledger)

    opened_accounts = {
        event["payload"]["account_id"]
        for event in ledger.scan(type_="AccountOpened")
        if isinstance(event.get("payload"), Mapping) and isinstance(event["payload"].get("account_id"), str)
    }

    host_resident = world.residents[snapshot.host_index]
    if host_resident.account not in opened_accounts:
        raise ValueError("K1 host account missing AccountOpened event in ledger")

    observed_events: list[tuple[int, str]] = []
    observed_member_accounts: list[str] = []
    cohort_records: list[dict[str, Any]] = []
    intake_count = 0
    payout_count = 0
    total_collected = 0
    total_paid = 0
    payout_amount = int(policy.principal * policy.interest)

    payout_events_by_period: dict[int, list[str]] = {}
    paid_set = set(paid_periods)
    for period_idx in paid_periods:
        period_payout_ids: list[str] = []
        period_payout_transfers = snapshot.payout_transfers[period_idx]
        for earlier_idx in range(period_idx):
            for member_idx in snapshot.cohorts[earlier_idx]:
                member_resident = world.residents[member_idx]
                order_idx, event_id = _lookup_verified_transfer(
                    transfers_by_id,
                    transfer_id=period_payout_transfers[member_idx],
                    context_label=f"payout period {period_idx} member {member_idx}",
                    from_account=host_resident.account,
                    to_account=member_resident.account,
                    expected_amount=payout_amount,
                    expected_currency=world.policy.currency,
                )
                observed_events.append((order_idx, event_id))
                period_payout_ids.append(event_id)
                payout_count += 1
                total_paid += payout_amount
        payout_events_by_period[period_idx] = period_payout_ids

    for period_idx in collected_periods:
        member_accounts: list[str] = []
        member_parties: list[str] = []
        intake_ids: list[str] = []
        period_intake_transfers = snapshot.intake_transfers[period_idx]
        for member_idx in snapshot.cohorts[period_idx]:
            member_resident = world.residents[member_idx]
            if member_resident.account not in opened_accounts:
                raise ValueError(f"K1 member account {member_resident.account!r} missing AccountOpened in ledger")
            order_idx, event_id = _lookup_verified_transfer(
                transfers_by_id,
                transfer_id=period_intake_transfers[member_idx],
                context_label=f"intake period {period_idx} member {member_idx}",
                from_account=member_resident.account,
                to_account=host_resident.account,
                expected_amount=policy.principal,
                expected_currency=world.policy.currency,
            )
            observed_events.append((order_idx, event_id))
            observed_member_accounts.append(member_resident.account)
            member_accounts.append(member_resident.account)
            member_parties.append(member_resident.party)
            intake_ids.append(event_id)
            intake_count += 1
            total_collected += policy.principal

        cohort_records.append(
            {
                "intake_event_ids": intake_ids,
                "member_account_ids": member_accounts,
                "member_party_ids": member_parties,
                "paid_in_period": period_idx in paid_set,
                "payout_event_ids": payout_events_by_period.get(period_idx, []),
                "period_index": period_idx,
            }
        )

    assert snapshot.pool_ref is not None
    try:
        actual_pool_balance = source.groups.balance(snapshot.pool_ref)
    except KeyError as exc:
        raise ValueError("K1Source pool state missing from GroupOperations") from exc
    if actual_pool_balance != total_collected - total_paid:
        raise ValueError("K1Source pool balance disagrees with ledger-verified K1 transfers")

    observed_events.sort(key=lambda item: item[0])
    decisive_event_ids = tuple(event_id for _, event_id in observed_events)
    entity_ids = tuple(_to_answer_entity_ref(acc) for acc in (host_resident.account, *observed_member_accounts))

    case = AnswerCase(
        case_id=f"K1:{snapshot.key}",
        scenario_id=scenario_id,
        expected_top=expected_top,
        started_at=world.policy.scenario_start,
        entity_ids=entity_ids,
        decisive_event_ids=decisive_event_ids,
        details={
            "cohorts": cohort_records,
            "decisive_event_type": "TransferInitiated",
            "entity_id_kind": "account_id",
            "host_account_id": host_resident.account,
            "host_party_id": host_resident.party,
            "ledger_totals": {
                "intake_transfer_count": intake_count,
                "net_pool_balance": actual_pool_balance,
                "payout_transfer_count": payout_count,
                "total_collected": total_collected,
                "total_paid": total_paid,
            },
            "observation_scope": {
                "collapse_within_horizon": collapse_at <= world.policy.end,
                "collapsed": collapsed,
                "horizon_end_reached": world.schedule.clock.now_us() >= world.policy.end,
                "observed_collected_periods": collected_periods,
                "observed_paid_periods": paid_periods,
                "scheduled_periods": len(snapshot.cohorts),
            },
            "policy": {
                "collapse_period": policy.collapse_period,
                "collect_day": policy.collect_day,
                "growth": f"{policy.growth.numerator}/{policy.growth.denominator}",
                "initial_payers": policy.initial_payers,
                "interest": f"{policy.interest.numerator}/{policy.interest.denominator}",
                "payout_day": policy.payout_day,
                "payout_per_member": payout_amount,
                "principal": policy.principal,
                "version": policy.version,
            },
            "pool_ref": snapshot.pool_ref,
            "source_key": snapshot.key,
        },
    )

    provenance = {
        "background_policy_version": world.policy.version,
        "current_time": fmt_time(world.schedule.clock.now_us()),
        "exporter_version": EXPORTER_VERSION,
        "generator_version": resolved_gen_version,
        "k1_policy_version": policy.version,
        "ledger_head": ledger_head,
        "ledger_kind": ledger.ledger_kind,
        "profile": profile,
        "world_dimensions": {
            "background_weeks": world.policy.background_weeks,
            "population": world.policy.population,
            "scenario_weeks": world.policy.scenario_weeks,
        },
    }

    world_info = world.describe()
    return AnswerManifest(
        seed=world_info["seed"],
        seed_use=seed_use,
        profile=profile,
        ledger_head_hash=ledger_head_hash,
        generator_version=resolved_gen_version,
        cases=(case,),
        metadata={"provenance": provenance},
    )


def export_k1_answers(
    source: K1Source,
    output_dir: Path | str,
    *,
    seed_use: SeedUse,
    seed_registry: SeedRegistry,
    profile: WorldProfile = "demo",
    generator_version: str | None = None,
    protected_roots: Sequence[Path | str] = (),
) -> SealedAnswerRef:
    """Export and pre-seal K1 source answers into an external directory with seed registration."""
    if not isinstance(seed_registry, SeedRegistry):
        raise TypeError(f"seed_registry must be a SeedRegistry, got {type(seed_registry).__name__}")

    manifest = build_k1_manifest(
        source,
        seed_use=seed_use,
        profile=profile,
        generator_version=generator_version,
    )
    return seal_answers(
        manifest,
        output_dir,
        protected_roots=protected_roots,
        seed_registry=seed_registry,
    )
