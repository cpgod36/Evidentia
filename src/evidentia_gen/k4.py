"""Chính sách và bộ nạp tham số có phiên bản cho kịch bản dây góp vốn nhiều kỳ."""

import re
from dataclasses import dataclass, fields
from fractions import Fraction
from importlib.resources import files
from pathlib import Path

import yaml

from .background import DAY, SECOND, WEEK, BackgroundPolicy, BackgroundPopulation, Resident

SECONDS_PER_DAY = 86400
_NUMERALS = {"một": 1, "hai": 2, "ba": 3, "bốn": 4, "năm": 5, "sáu": 6}
_RE_LEGS_PERIODS = re.compile(r"^dây\s+(\d+)\s+chân,\s*(\d+)\s+kỳ$")
_RE_OPEN_CADENCE = re.compile(r"^mở\s+mỗi\s+(?:(\d+)\s+)?kỳ$")
_RE_ADD_LEG = re.compile(r"^thêm\s+(một|hai|ba|bốn|năm|sáu|\d+)\s+chân\s+ở\s+kỳ\s+(\d+)$")
_RE_HOST_FEE = re.compile(r"^chủ\s+lấy\s+(\d+)%$")


def _require_int(value: object, name: str) -> int:
    if type(value) is not int:
        raise ValueError(f"{name} must be an integer")
    return value


@dataclass(frozen=True)
class RingOpsSpec:
    """Tham số quy phạm đọc trực tiếp từ chuỗi ops trong đặc tả."""

    strangers: bool
    initial_legs: int
    ring_periods: int
    open_every_periods: int
    added_legs: int
    add_leg_at_period: int
    host_fee_rate: Fraction

    def __post_init__(self):
        if type(self.strangers) is not bool or not self.strangers:
            raise ValueError("strangers flag must be True")
        for name in ("initial_legs", "ring_periods", "open_every_periods", "added_legs", "add_leg_at_period"):
            _require_int(getattr(self, name), name)
        if self.initial_legs < 2:
            raise ValueError("initial_legs must be at least two")
        if self.ring_periods < 2:
            raise ValueError("ring_periods must be at least two")
        if self.open_every_periods < 1:
            raise ValueError("open_every_periods must be positive")
        if self.added_legs < 1:
            raise ValueError("added_legs must be positive")
        if not 2 <= self.add_leg_at_period <= self.ring_periods:
            raise ValueError("add_leg_at_period must be between period 2 and ring_periods")
        if type(self.host_fee_rate) is not Fraction or not 0 < self.host_fee_rate < 1:
            raise ValueError("host_fee_rate must be a Fraction strictly between 0 and 1")


@dataclass(frozen=True)
class RingTimingMoneyPolicy:
    """Tham số tiền và thời gian chưa định lượng trong đặc tả, đọc từ k4.yaml."""

    version: int
    period_days: int
    contribution_amount: int
    max_income_share_numerator: int
    max_income_share_denominator: int
    first_ring_delay_seconds: int
    contribution_spacing_seconds: int
    payout_delay_seconds: int

    def __post_init__(self):
        for field in fields(self):
            _require_int(getattr(self, field.name), field.name)
        if self.version != 2:
            raise ValueError("unsupported ring policy version")
        if self.period_days < 1:
            raise ValueError("period_days must be positive")
        if self.contribution_amount <= 0:
            raise ValueError("contribution_amount must be positive")
        if (
            self.max_income_share_numerator <= 0
            or self.max_income_share_denominator <= 0
            or self.max_income_share_numerator > self.max_income_share_denominator
        ):
            raise ValueError("max_income_share must be a positive ratio at most 1")
        if self.first_ring_delay_seconds < 0:
            raise ValueError("first_ring_delay_seconds must be non-negative")
        if self.contribution_spacing_seconds <= 0 or self.payout_delay_seconds <= 0:
            raise ValueError("timing intervals must be positive")


@dataclass(frozen=True)
class K4Policy:
    """Chính sách đầy đủ ghép tham số quy phạm từ đặc tả và tham số tiền/thời gian."""

    ops: RingOpsSpec
    timing_money: RingTimingMoneyPolicy

    def __post_init__(self):
        if not isinstance(self.ops, RingOpsSpec):
            raise TypeError("ops must be a RingOpsSpec")
        if not isinstance(self.timing_money, RingTimingMoneyPolicy):
            raise TypeError("timing_money must be a RingTimingMoneyPolicy")
        if self.ops.initial_legs + self.ops.added_legs != self.ops.ring_periods:
            raise ValueError("ring_periods must equal total legs so each leg wins once")
        max_legs = self.ops.initial_legs + self.ops.added_legs
        round_duration = (max_legs - 1) * self.timing_money.contribution_spacing_seconds
        round_duration += self.timing_money.payout_delay_seconds
        period_seconds = self.timing_money.period_days * SECONDS_PER_DAY
        if self.timing_money.first_ring_delay_seconds + round_duration >= period_seconds:
            raise ValueError("ring round schedule must fit strictly inside one period")
        if (self.timing_money.contribution_amount * self.ops.host_fee_rate).denominator != 1:
            raise ValueError("contribution_amount must make host_fee_rate yield an exact integer fee")

    @property
    def strangers(self) -> bool:
        return self.ops.strangers

    @property
    def initial_legs(self) -> int:
        return self.ops.initial_legs

    @property
    def ring_periods(self) -> int:
        return self.ops.ring_periods

    @property
    def open_every_periods(self) -> int:
        return self.ops.open_every_periods

    @property
    def added_legs(self) -> int:
        return self.ops.added_legs

    @property
    def add_leg_at_period(self) -> int:
        return self.ops.add_leg_at_period

    @property
    def host_fee_rate(self) -> Fraction:
        return self.ops.host_fee_rate

    @property
    def period_days(self) -> int:
        return self.timing_money.period_days

    @property
    def contribution_amount(self) -> int:
        return self.timing_money.contribution_amount

    @property
    def max_income_share_numerator(self) -> int:
        return self.timing_money.max_income_share_numerator

    @property
    def max_income_share_denominator(self) -> int:
        return self.timing_money.max_income_share_denominator

    @property
    def max_income_share(self) -> Fraction:
        return Fraction(
            self.timing_money.max_income_share_numerator,
            self.timing_money.max_income_share_denominator,
        )

    @property
    def first_ring_delay_seconds(self) -> int:
        return self.timing_money.first_ring_delay_seconds

    @property
    def contribution_spacing_seconds(self) -> int:
        return self.timing_money.contribution_spacing_seconds

    @property
    def payout_delay_seconds(self) -> int:
        return self.timing_money.payout_delay_seconds


@dataclass(frozen=True)
class RingPlan:
    """Kế hoạch nội bộ cho một dây góp vốn nhiều kỳ; không xuất ra sổ hay giao diện."""

    index: int
    initial_members: tuple[Resident, ...]
    late_members: tuple[Resident, ...]
    winners: tuple[Resident, ...]


def parse_ring_ops(ops: str) -> RingOpsSpec:
    """Phân tích nghiêm ngặt chuỗi ops quy phạm trong đặc tả, từ chối mọi sai lệch cú pháp."""
    if not isinstance(ops, str) or not ops.strip():
        raise ValueError("ops must be a non-empty string")
    clauses = [" ".join(part.strip().split()) for part in ops.split(";")]
    if len(clauses) != 5 or any(not clause for clause in clauses):
        raise ValueError("ops must contain exactly five non-empty semicolon-separated clauses")
    if clauses[0] != "người lạ":
        raise ValueError("first ops clause must specify 'người lạ'")
    m_legs = _RE_LEGS_PERIODS.fullmatch(clauses[1])
    if m_legs is None:
        raise ValueError("second ops clause must match 'dây <N> chân, <M> kỳ'")
    m_open = _RE_OPEN_CADENCE.fullmatch(clauses[2])
    if m_open is None:
        raise ValueError("third ops clause must match 'mở mỗi [N] kỳ'")
    m_add = _RE_ADD_LEG.fullmatch(clauses[3])
    if m_add is None:
        raise ValueError("fourth ops clause must match 'thêm <N> chân ở kỳ <P>'")
    m_fee = _RE_HOST_FEE.fullmatch(clauses[4])
    if m_fee is None:
        raise ValueError("fifth ops clause must match 'chủ lấy <R>%'")
    added_token = m_add.group(1)
    added_legs = _NUMERALS[added_token] if added_token in _NUMERALS else int(added_token)
    return RingOpsSpec(
        strangers=True,
        initial_legs=int(m_legs.group(1)),
        ring_periods=int(m_legs.group(2)),
        open_every_periods=int(m_open.group(1)) if m_open.group(1) is not None else 1,
        added_legs=added_legs,
        add_leg_at_period=int(m_add.group(2)),
        host_fee_rate=Fraction(int(m_fee.group(1)), 100),
    )


def load_ring_timing_money_policy(path: str | Path | None = None) -> RingTimingMoneyPolicy:
    """Nạp tham số tiền và thời gian từ k4.yaml hoặc đường dẫn YAML tùy chọn."""
    raw = (
        Path(path).read_text(encoding="utf-8")
        if path is not None
        else files(__package__).joinpath("k4.yaml").read_text(encoding="utf-8")
    )
    data = yaml.safe_load(raw)
    if not isinstance(data, dict):
        raise TypeError("ring policy YAML must be a mapping")
    expected = {field.name for field in fields(RingTimingMoneyPolicy)}
    if set(data) != expected:
        raise ValueError("ring policy YAML must contain exactly the expected fields")
    return RingTimingMoneyPolicy(**data)


def load_k4_policy(specification: str | Path, *, timing_money_path: str | Path | None = None) -> K4Policy:
    """Nạp chính sách K4 từ đặc tả quy phạm và tệp tham số tiền/thời gian."""
    source = yaml.safe_load(Path(specification).read_text(encoding="utf-8"))
    if not isinstance(source, dict) or type(source.get("version")) is not int or source["version"] != 1:
        raise ValueError("unsupported scenario specification")
    scenarios = source.get("scenarios")
    if not isinstance(scenarios, dict) or not isinstance(scenarios.get("K4"), dict):
        raise TypeError("specification must declare scenarios.K4")
    ops_raw = scenarios["K4"].get("ops")
    if not isinstance(ops_raw, str):
        raise TypeError("scenarios.K4 must declare an ops string")
    return K4Policy(ops=parse_ring_ops(ops_raw), timing_money=load_ring_timing_money_policy(timing_money_path))


def _min_contributor_income(background: BackgroundPolicy, policy: K4Policy) -> int:
    min_weekly = ((background.income_min + background.income_step - 1) // background.income_step)
    min_weekly *= background.income_step
    max_weekly = (background.income_max // background.income_step) * background.income_step
    num = policy.max_income_share_numerator
    den = policy.max_income_share_denominator
    required_weekly = (policy.contribution_amount * den + num - 1) // num
    if required_weekly > max_weekly:
        raise ValueError("ring contribution exceeds maximum background income share")
    min_eligible = ((required_weekly + background.income_step - 1) // background.income_step) * background.income_step
    return max(min_weekly, min_eligible)


def _validate_affordable(background: BackgroundPolicy, policy: K4Policy) -> int:
    min_contributor_weekly = _min_contributor_income(background, policy)
    max_income_period = max(profile.period_weeks for profile in background.income_profiles)
    period_us = policy.period_days * DAY
    dues_in_max_window = min(policy.ring_periods, (max_income_period * WEEK + period_us - 1) // period_us)
    if dues_in_max_window > max_income_period:
        raise ValueError("ring cadence exceeds income-period protection window")
    min_pre_income = min(
        profile.period_weeks * min_contributor_weekly * (
            (background.background_weeks + profile.period_weeks - 1) // profile.period_weeks
        )
        for profile in background.income_profiles
    )
    reserved_cap = policy.contribution_amount * min(max_income_period, policy.ring_periods)
    if reserved_cap > min_pre_income:
        raise ValueError("background income before scenario cannot cover ring reserve")
    for profile in background.income_profiles:
        dues_in_profile = min(policy.ring_periods, (profile.period_weeks * WEEK + period_us - 1) // period_us)
        if dues_in_profile * policy.contribution_amount > profile.period_weeks * min_contributor_weekly:
            raise ValueError("ring contribution exceeds contributor minimum background income")
    return max_income_period


class K4Scenario:
    """Bộ dựng kịch bản dây góp vốn nhiều kỳ gắn trên BackgroundPopulation tại setup_start."""

    def __init__(self, world: BackgroundPopulation, policy: K4Policy):
        if not isinstance(world, BackgroundPopulation):
            raise TypeError("world must be a BackgroundPopulation")
        if not isinstance(policy, K4Policy):
            raise TypeError("policy must be a K4Policy")
        if world.schedule.clock.now_us() != world.policy.setup_start:
            raise ValueError("scenario must be attached at setup_start")
        if world.policy.scenario_start >= world.policy.end:
            raise ValueError("world horizon must include a scenario window")

        max_income_period = _validate_affordable(world.policy, policy)
        period_us = policy.period_days * DAY
        first_delay_us = policy.first_ring_delay_seconds * SECOND
        spacing_us = policy.contribution_spacing_seconds * SECOND
        payout_delay_us = policy.payout_delay_seconds * SECOND

        ring_count = 0
        while True:
            open_at = world.policy.scenario_start + ring_count * policy.open_every_periods * period_us
            if open_at + first_delay_us >= world.policy.end:
                break
            ring_count += 1
        if ring_count == 0:
            raise ValueError("scenario horizon cannot open any ring")

        cohort_size = policy.initial_legs + policy.added_legs
        needed_contributors = ring_count * cohort_size
        if len(world._people) < 1 + needed_contributors:
            raise ValueError("insufficient population for ring cohorts")
        ranked_people = world.select_members(len(world._people), "ring-cohort")
        resident_indices = {resident.account: index for index, resident in enumerate(world.residents)}
        host = ranked_people[0]
        num = policy.max_income_share_numerator
        den = policy.max_income_share_denominator
        eligible = [
            resident for resident in ranked_people[1:]
            if world._weekly_income(resident_indices[resident.account]) * num >= policy.contribution_amount * den
        ]
        if len(eligible) < needed_contributors:
            raise ValueError("insufficient affordable population for ring cohorts")
        selected_contributors = eligible[:needed_contributors]

        plans: list[RingPlan] = []
        scheduled_items: list[tuple[int, str, object]] = []
        remaining_dues: dict[str, int] = {}

        for ring_index in range(ring_count):
            offset = ring_index * cohort_size
            cohort = tuple(selected_contributors[offset:offset + cohort_size])
            initial = cohort[:policy.initial_legs]
            late = cohort[policy.initial_legs:]
            ordered_initial = tuple(sorted(
                initial, key=lambda res: world.ids.ref("ring-winner", ring_index, res.account),
            ))
            ordered_late = tuple(sorted(
                late, key=lambda res: world.ids.ref("ring-late-winner", ring_index, res.account),
            ))
            winners = ordered_initial + ordered_late
            plans.append(RingPlan(ring_index, initial, late, winners))
            for member in cohort:
                remaining_dues[member.account] = 0

            ring_start = world.policy.scenario_start + ring_index * policy.open_every_periods * period_us
            for period in range(1, policy.ring_periods + 1):
                round_start = ring_start + (period - 1) * period_us + first_delay_us
                active = initial if period < policy.add_leg_at_period else cohort
                payers = tuple(sorted(
                    active, key=lambda res: world.ids.ref("ring-payer", ring_index, period, res.account),
                ))
                for pos, payer in enumerate(payers):
                    pay_at = round_start + pos * spacing_us
                    if pay_at >= world.policy.end:
                        continue
                    remaining_dues[payer.account] += 1
                    sched_key = world.ids.ref("ring-schedule", "in", ring_index, period, payer.account)
                    ip_key = f"resident/{resident_indices[payer.account]}"
                    scheduled_items.append((
                        pay_at,
                        sched_key,
                        lambda r=ring_index, p=period, m=payer, ip=ip_key: self._contribute(
                            r, p, m, policy.contribution_amount, ip,
                        ),
                    ))
                payout_at = round_start + (len(payers) - 1) * spacing_us + payout_delay_us
                if payout_at < world.policy.end:
                    winner = winners[period - 1]
                    gross = len(payers) * policy.contribution_amount
                    fee = int(gross * policy.host_fee_rate)
                    net_payout = gross - fee
                    sched_key = world.ids.ref("ring-schedule", "out", ring_index, period, winner.account)
                    host_ip = f"resident/{resident_indices[host.account]}"
                    scheduled_items.append((
                        payout_at,
                        sched_key,
                        lambda r=ring_index, p=period, w=winner, g=gross, f=fee, n=net_payout, ip=host_ip: (
                            self._payout(r, p, w, g, f, n, ip)
                        ),
                    ))

        existing_keys = world.schedule._keys
        for at, sched_key, _ in scheduled_items:
            if at < world.schedule.clock.now_us() or sched_key in existing_keys:
                raise ValueError("duplicate or past ring schedule key")

        self.world = world
        self.policy = policy
        self.host = host
        self.rings = tuple(plans)
        self._max_income_period = max_income_period
        self._remaining_dues = remaining_dues
        self._pool_balances: dict[int, int] = {r: 0 for r in range(ring_count)}
        self._round_collected: dict[tuple[int, int], int] = {}
        self._host_fees: dict[int, int] = {r: 0 for r in range(ring_count)}
        self._receipts: dict[str, str] = {}
        self._base_available = world.available_balance

        world.available_balance = self.available_balance
        for at, sched_key, action in scheduled_items:
            world.schedule.schedule(at, sched_key, action)

    def pool_balance(self, ring_index: int) -> int:
        return self._pool_balances[ring_index]

    def host_fee_total(self, ring_index: int | None = None) -> int:
        if ring_index is None:
            return sum(self._host_fees.values())
        return self._host_fees[ring_index]

    def remaining_dues(self, account: str) -> int:
        return self._remaining_dues.get(account, 0)

    def available_balance(self, account: str) -> int:
        reserved = 0
        if account == self.host.account:
            reserved += sum(self._pool_balances.values())
        if dues := self._remaining_dues.get(account, 0):
            reserved += self.policy.contribution_amount * min(self._max_income_period, dues)
        return max(0, self._base_available(account) - reserved)

    def _contribute(self, ring_index: int, period: int, payer: Resident, amount: int, ip_key: str) -> str:
        op_key = f"ring-in/{ring_index}/{period}/{payer.account}"
        if cached := self._receipts.get(op_key):
            return cached
        self.world.ops.session(op_key, payer.account, payer.device, ip_key)
        transfer_id = self.world.ops.transfer(op_key, payer.account, self.host.account, amount)
        self._pool_balances[ring_index] += amount
        self._round_collected[(ring_index, period)] = self._round_collected.get((ring_index, period), 0) + amount
        self._remaining_dues[payer.account] -= 1
        self._receipts[op_key] = transfer_id
        return transfer_id

    def _payout(self, ring_index: int, period: int, winner: Resident,
                gross: int, fee: int, net_payout: int, host_ip: str) -> str:
        op_key = f"ring-out/{ring_index}/{period}/{winner.account}"
        if cached := self._receipts.get(op_key):
            return cached
        if self._pool_balances[ring_index] < gross or self._round_collected.get((ring_index, period), 0) != gross:
            raise ValueError("insufficient ring pool funds for payout")
        self.world.ops.session(op_key, self.host.account, self.host.device, host_ip)
        transfer_id = self.world.ops.transfer(op_key, self.host.account, winner.account, net_payout)
        self._pool_balances[ring_index] -= gross
        self._host_fees[ring_index] += fee
        self._receipts[op_key] = transfer_id
        return transfer_id

