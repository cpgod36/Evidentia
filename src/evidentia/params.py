"""Parameters of part 2 (section 9). Moves under the policy set of part 5; calibrated on tuning seeds
before any reported number."""

from __future__ import annotations

from dataclasses import dataclass

from .canon import content_hash

ALLOCATION = ("k_hops", "circ_days", "ring_cross_pct", "ring_balance_pct", "ring_deficit_pct", "ring_fee_max_pct",
              "ring_coverage_min_pct", "ring_gate_periods", "core_threshold", "extended_threshold", "reference_threshold", "network_institutions")


@dataclass(frozen=True)
class Params:
    k_hops: int = 3
    circ_days: int = 90
    depositor_min_pct: int = 10
    ring_cross_pct: int = 5
    ring_balance_pct: int = 5
    ring_deficit_pct: int = 1
    ring_fee_max_pct: int = 5
    ring_coverage_min_pct: int = 80
    ring_gate_periods: int = 2
    shared_id_max: int = 8
    onboarding_gap: int = 14
    flow_period: int = 7
    period_days: int = 7
    er_rounds: int = 10
    cluster_max: int = 200
    core_threshold: str = "0.9"
    extended_threshold: str = "0.6"
    reference_threshold: str = "0.3"
    network_institutions: frozenset[str] = frozenset()

    def allocation_policy_hash(self) -> str:
        def val(v):
            return sorted(v) if isinstance(v, frozenset) else str(v)

        return content_hash({k: val(getattr(self, k)) for k in ALLOCATION})
