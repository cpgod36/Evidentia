"""Dòng tiền kịch bản K2 (Ponzi khoác áo hụi) ở tầng nguồn `world` (10.S1–S4, 10.S7–S8)."""

import re
from dataclasses import dataclass, fields
from fractions import Fraction
from importlib.resources import files
from pathlib import Path

import yaml

from .background import DAY, SECOND, BackgroundPopulation, Resident

_OPS_PATTERN = re.compile(
    r"^mở dây mỗi (\d+) kỳ, trả trội (\d+)%;\s*biến thể mở mỗi ([0-9,\s]+) kỳ và trả trội (\d+)%$"
)


@dataclass(frozen=True)
class K2Spec:
    default_open_every_periods: int
    default_bonus_rate: Fraction
    variant_open_every_periods: tuple[int, ...]
    variant_bonus_rates: tuple[Fraction, ...]
    first_alert: int


def parse_k2_ops(specification: str | Path) -> K2Spec:
    """Đọc số định lượng K2 từ chuỗi `ops` trong tệp đặc tả `kich-ban.yaml`."""
    source = yaml.safe_load(Path(specification).read_text(encoding="utf-8"))
    if not isinstance(source, dict) or type(source.get("version")) is not int or source["version"] != 1:
        raise ValueError("unsupported scenario specification")
    scenarios = source.get("scenarios")
    if not isinstance(scenarios, dict) or not isinstance(scenarios.get("K2"), dict):
        raise TypeError("specification must declare scenarios.K2")
    k2 = scenarios["K2"]
    ops_text = k2.get("ops")
    first_alert = k2.get("first_alert")
    if not isinstance(ops_text, str) or type(first_alert) is not int:
        raise TypeError("K2 specification must declare ops string and integer first_alert")
    if first_alert <= 0:
        raise ValueError("K2 first_alert must be a positive integer")
    match = _OPS_PATTERN.fullmatch(ops_text.strip())
    if match is None:
        raise ValueError(f"cannot parse K2 ops specification: {ops_text!r}")
    default_cadence = int(match.group(1))
    default_bonus_pct = int(match.group(2))
    cadence_parts = [part.strip() for part in match.group(3).split(",") if part.strip()]
    if not cadence_parts or any(not part.isdigit() for part in cadence_parts):
        raise ValueError(f"invalid variant cadence list in K2 ops: {ops_text!r}")
    variant_cadences = tuple(int(part) for part in cadence_parts)
    variant_bonus_pct = int(match.group(4))
    if default_cadence <= 0 or any(c <= 0 for c in variant_cadences):
        raise ValueError("ring opening cadences must be positive integers")
    if default_bonus_pct <= 0 or variant_bonus_pct <= 0:
        raise ValueError("bonus percentages must be positive integers")
    return K2Spec(
        default_open_every_periods=default_cadence,
        default_bonus_rate=Fraction(default_bonus_pct, 100),
        variant_open_every_periods=variant_cadences,
        variant_bonus_rates=(Fraction(default_bonus_pct, 100), Fraction(variant_bonus_pct, 100)),
        first_alert=first_alert,
    )


@dataclass(frozen=True)
class K2Policy:
    version: int
    period_days: int
    members_per_ring: int
    contribution_amount: int
    min_member_weekly_income: int
    ring_open_offset_seconds: int
    contribution_start_offset_seconds: int
    contribution_spacing_seconds: int
    payout_delay_seconds: int
    ring_open_spacing_seconds: int

    def __post_init__(self):
        for item in fields(self):
            value = getattr(self, item.name)
            if type(value) is not int:
                raise TypeError(f"{item.name} must be an integer")
            if value <= 0:
                raise ValueError(f"{item.name} must be a positive integer")
        if self.version != 1:
            raise ValueError("unsupported K2 policy version")
        if self.members_per_ring < 2:
            raise ValueError("members_per_ring must be at least 2")
        last_event_seconds = (
            self.ring_open_offset_seconds
            + self.contribution_start_offset_seconds
            + self.members_per_ring * self.contribution_spacing_seconds
            + self.payout_delay_seconds
        )
        if last_event_seconds * SECOND >= self.period_days * DAY:
            raise ValueError("ring period events must fit inside period_days")


def load_k2_policy() -> K2Policy:
    data = yaml.safe_load(files(__package__).joinpath("k2.yaml").read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError("k2.yaml must contain a mapping")
    return K2Policy(**data)


@dataclass
class RingState:
    ring_index: int
    open_period: int
    members: tuple[Resident, ...]
    contributed: int = 0
    paid_out: int = 0


@dataclass(frozen=True)
class _PendingPayout:
    due_at: int
    ring_index: int
    payout_slot: int
    step_key: str
    recipient: str
    amount: int

    def sort_key(self) -> tuple[int, int, int]:
        return (self.due_at, self.ring_index, self.payout_slot)


class K2Scenario:
    """Dựng dòng tiền nhiều dây hụi trả trội trên dân số nền; không dừng khi thiếu quỹ.

    Khi đến hạn trả hốt mà quỹ chưa đủ, nghĩa vụ được giữ lại và thanh toán muộn theo
    thứ tự FIFO theo thời điểm đến hạn ngay khi có tiền góp mới vào quỹ; các dây mới
    vẫn tiếp tục mở đúng nhịp. Thuộc tính `collapsed` luôn là `False` để tương thích API.
    """

    def __init__(
        self,
        population: BackgroundPopulation,
        policy: K2Policy,
        *,
        open_every_periods: int = 2,
        bonus_rate: Fraction = Fraction(15, 100),
        start_at: int | None = None,
        end_at: int | None = None,
    ):
        if type(open_every_periods) is not int:
            raise TypeError("open_every_periods must be an integer")
        if open_every_periods <= 0:
            raise ValueError("open_every_periods must be a positive integer")
        if not isinstance(bonus_rate, Fraction):
            raise TypeError("bonus_rate must be a Fraction")
        if bonus_rate <= 0:
            raise ValueError("bonus_rate must be a positive Fraction")
        self.population = population
        self.policy = policy
        self.open_every_periods = open_every_periods
        self.bonus_rate = bonus_rate
        self.start_at = population.policy.scenario_start if start_at is None else start_at
        self.end_at = population.policy.end if end_at is None else end_at
        if type(self.start_at) is not int or type(self.end_at) is not int:
            raise TypeError("start_at and end_at must be integer microseconds")
        if self.start_at < population.schedule.clock.now_us():
            raise ValueError("start_at cannot be in the past")
        if self.end_at > population.policy.end or self.end_at <= self.start_at:
            raise ValueError("end_at must be within the world horizon and after start_at")

        period_us = policy.period_days * DAY
        total_periods = (self.end_at - self.start_at) // period_us
        if total_periods <= 0:
            raise ValueError("horizon must span at least one period")
        self.period_us = period_us
        self.total_periods = total_periods

        self._account_to_resident: dict[str, int] = {
            resident.account: idx for idx, resident in enumerate(population.residents)
        }
        eligible_people = [
            idx for idx in population._people
            if population._income_periods[idx] == 1 and population._weekly_income(idx) >= policy.min_member_weekly_income
        ]
        if len(eligible_people) < policy.members_per_ring + 1:
            raise ValueError("insufficient eligible individuals in population")

        ranked_operators = sorted(
            eligible_people,
            key=lambda idx: population.ids.ref("ring-operator", idx),
        )
        self.operator_index = ranked_operators[0]
        self.operator = population.residents[self.operator_index]
        self._member_pool = tuple(idx for idx in eligible_people if idx != self.operator_index)

        self._rings: list[RingState] = []
        self._active_member_count: dict[str, int] = {}
        self._contributing_ring_count: dict[str, int] = {}
        self._member_reserved: dict[tuple[int, str], int] = {}
        self._pool_cash = 0
        self._collapsed = False
        self._pending_payouts: list[_PendingPayout] = []
        self._done_steps: set[str] = set()
        self._contribution_transfers: list[tuple[int, int, str, int]] = []
        self._payout_transfers: list[tuple[int, int, str, int]] = []

        previous_available = population.available_balance
        population.available_balance = lambda account: max(
            0, previous_available(account) - self._reserved_for(account)
        )

        for period in range(total_periods):
            period_start = self.start_at + period * period_us
            open_at = period_start + policy.ring_open_offset_seconds * SECOND
            if open_at < self.end_at:
                population.schedule.schedule(
                    open_at,
                    population.ids.ref("ring-period", period),
                    lambda period=period: self._plan_period(period),
                )

    def _reserved_for(self, account: str) -> int:
        if account == self.operator.account:
            return self._pool_cash
        return sum(
            amount for (_, member_account), amount in self._member_reserved.items() if member_account == account
        )

    @property
    def rings(self) -> tuple[RingState, ...]:
        return tuple(self._rings)

    @property
    def pool_cash(self) -> int:
        return self._pool_cash

    @property
    def collapsed(self) -> bool:
        return self._collapsed

    @property
    def unpaid_payouts(self) -> tuple[tuple[int, int, str, int], ...]:
        return tuple(
            (item.ring_index, item.payout_slot, item.recipient, item.amount)
            for item in self._pending_payouts
        )

    @property
    def contribution_transfers(self) -> tuple[tuple[int, int, str, int], ...]:
        return tuple(self._contribution_transfers)

    @property
    def payout_transfers(self) -> tuple[tuple[int, int, str, int], ...]:
        return tuple(self._payout_transfers)

    def payout_amount(self) -> int:
        base = (self.policy.members_per_ring - 1) * self.policy.contribution_amount
        bonus = int(Fraction(base) * self.bonus_rate)
        return base + bonus

    def _select_ring_members(self, ring_index: int) -> tuple[Resident, ...]:
        amount = self.policy.contribution_amount
        candidates = [
            idx for idx in self._member_pool
            if self.population.available_balance(self.population.residents[idx].account) >= amount
        ]
        if len(candidates) < self.policy.members_per_ring:
            raise ValueError("insufficient eligible members with available funds for ring")

        def rank_key(idx: int) -> tuple[int, int, int, str]:
            account = self.population.residents[idx].account
            contributing = self._contributing_ring_count.get(account, 0)
            active = self._active_member_count.get(account, 0)
            avail = self.population.available_balance(account)
            weekly = self.population._weekly_income(idx)
            # Ưu tiên thành viên chưa vướng dây góp khác; khi phải ghép thêm dây, ưu tiên người
            # có thu nhập tuần hoặc số dư đủ gánh thêm dây mới để không vỡ nghĩa vụ góp.
            unsustainable = int(
                weekly < (contributing + 1) * amount and avail < self.policy.members_per_ring * amount
            )
            return (contributing, active, unsustainable, self.population.ids.ref("ring-member", ring_index, idx))

        ranked = sorted(candidates, key=rank_key)
        chosen = ranked[:self.policy.members_per_ring]
        return tuple(self.population.residents[idx] for idx in chosen)

    def _plan_period(self, period: int) -> None:
        policy = self.policy
        period_start = self.start_at + period * self.period_us
        base_time = period_start + (policy.ring_open_offset_seconds + policy.contribution_start_offset_seconds) * SECOND

        if period % self.open_every_periods == 0:
            ring_index = len(self._rings)
            members = self._select_ring_members(ring_index)
            ring = RingState(ring_index=ring_index, open_period=period, members=members)
            self._rings.append(ring)
            for member in members:
                self._active_member_count[member.account] = self._active_member_count.get(member.account, 0) + 1
                self._contributing_ring_count[member.account] = (
                    self._contributing_ring_count.get(member.account, 0) + 1
                )
                self._member_reserved[(ring_index, member.account)] = policy.contribution_amount

        for ring in self._rings:
            ring_age = period - ring.open_period
            ring_offset = ring.ring_index * policy.ring_open_spacing_seconds * SECOND
            if 0 <= ring_age < policy.members_per_ring:
                winner_slot = ring_age
                contrib_slot = 0
                for slot, member in enumerate(ring.members):
                    if slot == winner_slot:
                        continue
                    at = base_time + ring_offset + contrib_slot * policy.contribution_spacing_seconds * SECOND
                    contrib_slot += 1
                    if at >= self.end_at:
                        continue
                    step_key = f"ring-in/{ring.ring_index}/{ring_age}/{slot}"
                    self.population.schedule.schedule(
                        at,
                        self.population.ids.ref("ring-in", ring.ring_index, ring_age, slot),
                        lambda step_key=step_key, ring_index=ring.ring_index, ring_age=ring_age,
                        slot=slot, account=member.account: self._contribute(
                            step_key, ring_index, ring_age, slot, account
                        ),
                    )
            if 1 <= ring_age <= policy.members_per_ring:
                payout_slot = ring_age - 1
                recipient = ring.members[payout_slot].account
                at = (
                    base_time
                    + ring_offset
                    + (policy.members_per_ring * policy.contribution_spacing_seconds + policy.payout_delay_seconds)
                    * SECOND
                )
                if at < self.end_at:
                    step_key = f"ring-out/{ring.ring_index}/{payout_slot}"
                    self.population.schedule.schedule(
                        at,
                        self.population.ids.ref("ring-out", ring.ring_index, payout_slot),
                        lambda step_key=step_key, ring_index=ring.ring_index, payout_slot=payout_slot,
                        recipient=recipient, due_at=at: self._payout(
                            step_key, ring_index, payout_slot, recipient, due_at
                        ),
                    )

    def _has_transfer_receipt(self, step_key: str) -> bool:
        return self.population.ops.ids.ref("movement", step_key) in self.population.ops._done

    def _contribute(self, step_key: str, ring_index: int, ring_age: int, slot: int, account: str) -> None:
        if step_key not in self._done_steps:
            amount = self.policy.contribution_amount
            if not self._has_transfer_receipt(step_key) and self.population.ops.balance(account) < amount:
                raise ValueError("insufficient funds for ring contribution")
            resident_idx = self._account_to_resident[account]
            resident = self.population.residents[resident_idx]
            self.population.ops.session(step_key, resident.account, resident.device, f"resident/{resident_idx}")
            transfer_id = self.population.ops.transfer(step_key, resident.account, self.operator.account, amount)
            self._record_contribution(step_key, ring_index, ring_age, slot, account, transfer_id, amount)
        self._settle_pending_payouts()

    def _record_contribution(
        self, step_key: str, ring_index: int, ring_age: int, slot: int, account: str, transfer_id: str, amount: int
    ) -> None:
        self._pool_cash += amount
        self._rings[ring_index].contributed += amount
        self._contribution_transfers.append((ring_index, ring_age, transfer_id, amount))
        last_due_age = self.policy.members_per_ring - 2 if slot == self.policy.members_per_ring - 1 else (
            self.policy.members_per_ring - 1
        )
        if ring_age >= last_due_age and self._member_reserved.get((ring_index, account), 0) > 0:
            self._member_reserved[(ring_index, account)] = 0
            self._contributing_ring_count[account] = max(0, self._contributing_ring_count.get(account, 1) - 1)
        self._done_steps.add(step_key)

    def _can_pay_obligation(self, step_key: str, amount: int) -> bool:
        if self._has_transfer_receipt(step_key):
            return True
        return self._pool_cash >= amount and self.population.ops.balance(self.operator.account) >= amount

    def _settle_pending_payouts(self) -> None:
        while self._pending_payouts:
            obligation = self._pending_payouts[0]
            if obligation.step_key in self._done_steps:
                self._pending_payouts.pop(0)
                continue
            if not self._can_pay_obligation(obligation.step_key, obligation.amount):
                break
            self.population.ops.session(
                obligation.step_key,
                self.operator.account,
                self.operator.device,
                f"resident/{self.operator_index}",
            )
            transfer_id = self.population.ops.transfer(
                obligation.step_key,
                self.operator.account,
                obligation.recipient,
                obligation.amount,
            )
            self._record_payout(
                obligation.step_key,
                obligation.ring_index,
                obligation.payout_slot,
                transfer_id,
                obligation.amount,
            )
            self._pending_payouts.pop(0)

    def _payout(
        self, step_key: str, ring_index: int, payout_slot: int, recipient: str, due_at: int | None = None
    ) -> None:
        if step_key not in self._done_steps:
            resolved_due = self.population.schedule.clock.now_us() if due_at is None else due_at
            if all(item.step_key != step_key for item in self._pending_payouts):
                self._pending_payouts.append(
                    _PendingPayout(
                        due_at=resolved_due,
                        ring_index=ring_index,
                        payout_slot=payout_slot,
                        step_key=step_key,
                        recipient=recipient,
                        amount=self.payout_amount(),
                    )
                )
                self._pending_payouts.sort(key=_PendingPayout.sort_key)
        self._settle_pending_payouts()

    def _record_payout(
        self, step_key: str, ring_index: int, payout_slot: int, transfer_id: str, amount: int
    ) -> None:
        self._pool_cash -= amount
        self._rings[ring_index].paid_out += amount
        self._payout_transfers.append((ring_index, payout_slot, transfer_id, amount))
        if payout_slot == self.policy.members_per_ring - 1:
            for member in self._rings[ring_index].members:
                self._active_member_count[member.account] = max(
                    0, self._active_member_count.get(member.account, 1) - 1
                )
        self._done_steps.add(step_key)
