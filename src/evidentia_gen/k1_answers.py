"""Source-backed K1 answer manifest builder and sealed exporter (L3 integration)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from evidentia.canon import fmt_time
from evidentia_gen.answers import (
    AnswerCase,
    AnswerManifest,
    SealedAnswerRef,
    SeedUse,
    seal_answers,
)
from evidentia_gen.background import DAY, WEEK, BackgroundPopulation
from evidentia_gen.groups import GroupOperations
from evidentia_gen.k1 import K1Policy, K1Source
from evidentia_gen.seed_registry import SeedRegistry

EXPORTER_VERSION = 1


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


def _validate_ledger_head(raw_head: Any) -> dict[str, Any]:
    if not isinstance(raw_head, Mapping):
        raise TypeError("ledger.head() must return a mapping")
    head = _thaw_no_float(raw_head, "ledger_head")
    offset = head.get("ledger_offset")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset <= 0:
        raise ValueError("ledger_head must contain a positive integer ledger_offset")
    return head


def _validate_source_structure(
    source: K1Source,
) -> tuple[BackgroundPopulation, K1Policy, int, tuple[tuple[int, ...], ...]]:
    if not isinstance(source, K1Source):
        raise TypeError(f"source must be a K1Source, got {type(source).__name__}")

    world = getattr(source, "world", None)
    policy = getattr(source, "policy", None)
    groups = getattr(source, "groups", None)
    key = getattr(source, "_key", None)

    if not isinstance(world, BackgroundPopulation):
        raise TypeError("K1Source missing valid BackgroundPopulation world")
    if not isinstance(policy, K1Policy):
        raise TypeError("K1Source missing valid K1Policy")
    if not isinstance(groups, GroupOperations):
        raise TypeError("K1Source missing valid GroupOperations")
    if not isinstance(key, str):
        raise TypeError("K1Source key must be a str")
    if not key.strip():
        raise ValueError("K1Source key must be a non-empty string")
    if getattr(world, "_k1_source", None) is not source:
        raise ValueError("K1Source is not attached as active source on world")
    if groups.ops is not world.ops:
        raise ValueError("K1Source GroupOperations does not match world operations")

    ledger = world.ops.writer.ledger
    if ledger.ledger_kind != "synthetic" or ledger.seed is None:
        raise ValueError("K1Source requires a seeded synthetic ledger")
    if not ledger.verify_chain():
        raise ValueError("ledger chain verification failed")

    resident_count = len(world.residents)
    host_idx = _validate_int_index(getattr(source, "_host", None), "source._host", upper=resident_count)

    raw_cohorts = getattr(source, "_cohorts", None)
    expected_periods = min(policy.collapse_period - 1, world.policy.scenario_weeks)
    if not isinstance(raw_cohorts, (list, tuple)) or len(raw_cohorts) != expected_periods or expected_periods <= 0:
        raise ValueError("K1Source cohorts do not match configured policy horizon")

    seen_people: set[int] = {host_idx}
    cohorts: list[tuple[int, ...]] = []
    for period_idx, raw_cohort in enumerate(raw_cohorts):
        if not isinstance(raw_cohort, (list, tuple)) or not raw_cohort:
            raise ValueError(f"K1Source cohort[{period_idx}] must be a non-empty sequence")
        parsed_members: list[int] = []
        for pos, member_idx in enumerate(raw_cohort):
            checked = _validate_int_index(
                member_idx, f"source._cohorts[{period_idx}][{pos}]", upper=resident_count
            )
            if checked in seen_people:
                raise ValueError(f"duplicate resident index {checked} across K1 host/cohorts")
            seen_people.add(checked)
            parsed_members.append(checked)
        cohorts.append(tuple(parsed_members))

    return world, policy, host_idx, tuple(cohorts)


def _validate_period_progress(
    source: K1Source,
    world: BackgroundPopulation,
    policy: K1Policy,
    cohorts: tuple[tuple[int, ...], ...],
) -> tuple[list[int], list[int], bool, int]:
    collected = getattr(source, "_collected", None)
    paid = getattr(source, "_paid", None)
    pending = getattr(source, "_pending", None)
    pool = getattr(source, "_pool", None)
    collapsed = getattr(source, "_collapsed", None)

    if not isinstance(collected, set) or not isinstance(paid, set) or not isinstance(pending, set):
        raise TypeError("K1Source progress sets are malformed")
    if type(collapsed) is not bool:
        raise TypeError("K1Source._collapsed must be a bool")

    periods = len(cohorts)
    for name, values in (("_collected", collected), ("_paid", paid)):
        for item in values:
            if isinstance(item, bool) or not isinstance(item, int):
                raise TypeError(f"invalid period index type {type(item).__name__} in K1Source.{name}")
            if not 0 <= item < periods:
                raise ValueError(f"invalid period index {item!r} in K1Source.{name}")

    if not collected or pool is None:
        raise ValueError("K1Source has no collected periods on the ledger to export")
    if not isinstance(pool, str):
        raise TypeError("K1Source._pool must be a str")
    if not pool.strip():
        raise ValueError("K1Source._pool must be a non-empty string")

    collected_periods = sorted(collected)
    if collected_periods != list(range(len(collected_periods))):
        raise ValueError("K1Source collected periods are non-contiguous")

    if not paid <= collected:
        raise ValueError("K1Source paid periods contain uncollected period(s)")
    paid_periods = sorted(paid)
    if paid_periods != list(range(len(paid_periods))):
        raise ValueError("K1Source paid periods are non-contiguous")

    expected_pending = {
        world.residents[member_idx].account
        for period_idx, cohort in enumerate(cohorts)
        if period_idx not in collected
        for member_idx in cohort
    }
    if pending != expected_pending:
        raise ValueError("K1Source pending accounts are inconsistent with collected cohorts")

    now_us = world.schedule.clock.now_us()
    collapse_at = world.policy.scenario_start + (policy.collapse_period - 1) * WEEK
    if collapsed:
        if collapse_at > world.policy.end or now_us < collapse_at:
            raise ValueError("K1Source marked collapsed before configured collapse time")
    elif collapse_at <= world.policy.end and now_us >= collapse_at:
        raise ValueError("K1Source missed scheduled collapse event")

    for period_idx in range(periods):
        start = world.policy.scenario_start + period_idx * WEEK
        collect_at = start + policy.collect_day * DAY
        payout_at = start + policy.payout_day * DAY
        if period_idx in collected and now_us < collect_at:
            raise ValueError(f"K1Source collected period {period_idx} before scheduled collect_day")
        if period_idx not in collected and collect_at < collapse_at and now_us >= collect_at:
            raise ValueError(f"K1Source missed collection for period {period_idx}")
        if period_idx in paid and now_us < payout_at:
            raise ValueError(f"K1Source paid period {period_idx} before scheduled payout_day")
        if period_idx not in paid and payout_at < collapse_at and now_us >= payout_at:
            raise ValueError(f"K1Source missed payout for period {period_idx}")

    return collected_periods, paid_periods, collapsed, collapse_at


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
    world: BackgroundPopulation,
    pay_key: str,
    from_account: str,
    to_account: str,
    expected_amount: int,
) -> tuple[int, str]:
    group_ref = world.ids.ref("group-payment", pay_key)
    transfer_id = world.ids.ref("transfer", group_ref)
    found = transfers_by_id.get(transfer_id)
    if found is None:
        raise ValueError(f"missing observed TransferInitiated ledger event for {pay_key!r}")
    order_idx, event = found
    payload = event["payload"]
    if (
        payload.get("from_ref") != from_account
        or payload.get("to_ref") != to_account
        or payload.get("amount") != expected_amount
        or payload.get("currency") != world.policy.currency
    ):
        raise ValueError(f"ledger TransferInitiated facts mismatch K1 source for {pay_key!r}")
    return order_idx, event["id"]


def build_k1_manifest(
    source: K1Source,
    *,
    seed_use: SeedUse,
    profile: str = "custom",
    generator_version: str | None = None,
) -> AnswerManifest:
    """Build a deterministic, source-backed AnswerManifest from K1Source and ledger facts."""
    if not isinstance(seed_use, str):
        raise TypeError(f"seed_use must be a str, got {type(seed_use).__name__}")
    resolved_profile = _validate_non_empty_str(profile, "profile")

    world, policy, host_idx, cohorts = _validate_source_structure(source)
    collected_periods, paid_periods, collapsed, collapse_at = _validate_period_progress(
        source, world, policy, cohorts
    )

    if generator_version is None:
        resolved_gen_version = (
            f"evidentia-gen/k1-v{policy.version}-bg-v{world.policy.version}-exp-v{EXPORTER_VERSION}"
        )
    else:
        resolved_gen_version = _validate_non_empty_str(generator_version, "generator_version")

    ledger = world.ops.writer.ledger
    ledger_head = _validate_ledger_head(ledger.head())
    transfers_by_id = _index_ledger_transfers(ledger)

    opened_accounts = {
        event["payload"]["account_id"]
        for event in ledger.scan(type_="AccountOpened")
        if isinstance(event.get("payload"), Mapping) and isinstance(event["payload"].get("account_id"), str)
    }

    host_resident = world.residents[host_idx]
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
        for earlier_idx in range(period_idx):
            for member_idx in cohorts[earlier_idx]:
                member_resident = world.residents[member_idx]
                order_idx, event_id = _lookup_verified_transfer(
                    transfers_by_id,
                    world=world,
                    pay_key=f"{source._key}/out/{period_idx}/{member_idx}",
                    from_account=host_resident.account,
                    to_account=member_resident.account,
                    expected_amount=payout_amount,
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
        for member_idx in cohorts[period_idx]:
            member_resident = world.residents[member_idx]
            if member_resident.account not in opened_accounts:
                raise ValueError(f"K1 member account {member_resident.account!r} missing AccountOpened in ledger")
            order_idx, event_id = _lookup_verified_transfer(
                transfers_by_id,
                world=world,
                pay_key=f"{source._key}/in/{period_idx}/{member_idx}",
                from_account=member_resident.account,
                to_account=host_resident.account,
                expected_amount=policy.principal,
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

    try:
        actual_pool_balance = source.groups.balance(source._pool)  # type: ignore[arg-type]
    except KeyError as exc:
        raise ValueError("K1Source pool state missing from GroupOperations") from exc
    if actual_pool_balance != total_collected - total_paid:
        raise ValueError("K1Source pool balance disagrees with ledger-verified K1 transfers")

    observed_events.sort(key=lambda item: item[0])
    decisive_event_ids = tuple(event_id for _, event_id in observed_events)
    entity_ids = (host_resident.account, *observed_member_accounts)

    case = AnswerCase(
        case_id=f"K1:{source._key}",
        label="ponzi",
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
                "scheduled_periods": len(cohorts),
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
            "pool_ref": source._pool,
            "scenario_code": "K1",
            "source_key": source._key,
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
        "profile": resolved_profile,
        "world_dimensions": {
            "background_weeks": world.policy.background_weeks,
            "population": world.policy.population,
            "scenario_weeks": world.policy.scenario_weeks,
        },
    }

    return AnswerManifest(
        seed=world._seed,
        seed_use=seed_use,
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
    profile: str = "custom",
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
