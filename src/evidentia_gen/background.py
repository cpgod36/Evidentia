"""Dân số và sinh hoạt chung trước/trong kịch bản; không gán nhãn ca hay kết luận."""

from dataclasses import dataclass, fields
from fractions import Fraction
from importlib.resources import files

import yaml

from evidentia.canon import fmt_time, parse_time
from evidentia.ledger import Identity, Ledger

from .clock import EventSchedule, SimulatedClock
from .operations import Operations, SourcePolicy, WorldWriter
from .seed import SeededIds

SECOND = 1_000_000
DAY = 86400 * SECOND
WEEK = 7 * DAY


@dataclass(frozen=True)
class OnboardingPolicy:
    kind: str
    weight: int
    channel: str
    parent: int | None = None

    def __post_init__(self):
        if type(self.weight) is not int or self.weight <= 0:
            raise ValueError("onboarding weight must be a positive integer")
        if not isinstance(self.kind, str) or not self.kind or not isinstance(self.channel, str) or not self.channel:
            raise ValueError("onboarding kind and channel must be non-empty strings")
        if self.parent is not None and (type(self.parent) is not int or self.parent < 0):
            raise ValueError("onboarding parent must be a non-negative index")


@dataclass(frozen=True)
class IncomePolicy:
    weight: int
    period_weeks: int

    def __post_init__(self):
        if any(type(value) is not int or value <= 0 for value in (self.weight, self.period_weeks)):
            raise ValueError("income weight and period must be positive integers")


@dataclass(frozen=True)
class BackgroundPolicy:
    version: int
    population: int
    background_weeks: int
    scenario_weeks: int
    baseline_start: str
    currency: str
    fx_source: str
    onboarding_points: tuple[OnboardingPolicy, ...]
    external_sources: int
    opening_min_days: int
    opening_max_days: int
    income_min: int
    income_max: int
    income_step: int
    income_profiles: tuple[IncomePolicy, ...]
    spend_min_numerator: int
    spend_max_numerator: int
    payments_min: int
    payments_max: int
    payment_spacing_seconds: int
    spend_denominator: int
    cash_chance_numerator: int
    cash_chance_denominator: int
    cash_share_numerator: int
    cash_share_denominator: int
    inflow_jitter_days: int
    spend_min_delay_seconds: int
    spend_max_delay_seconds: int
    cash_delay_seconds: int

    def __post_init__(self):
        for field in fields(self):
            value = getattr(self, field.name)
            if field.type is int and (type(value) is not int or value < 0):
                raise ValueError(f"{field.name} must be a non-negative integer")
            if field.type is str and (not isinstance(value, str) or not value):
                raise ValueError(f"{field.name} must be a non-empty string")
        parse_time(self.baseline_start)
        if self.version != 4 or self.population < 2:
            raise ValueError("unsupported policy version or population smaller than two")
        if not all((self.background_weeks, self.scenario_weeks, self.onboarding_points,
                    self.external_sources, self.opening_min_days, self.income_step)):
            raise ValueError("counts, opening age and income step must be positive")
        if not isinstance(self.onboarding_points, tuple) or not all(
            isinstance(point, OnboardingPolicy) for point in self.onboarding_points
        ):
            raise ValueError("onboarding_points must be a tuple of onboarding policies")
        if sum(point.kind == "digital" for point in self.onboarding_points) != 1:
            raise ValueError("background requires exactly one digital onboarding point")
        for i, point in enumerate(self.onboarding_points):
            if point.parent is not None and point.parent >= i:
                raise ValueError("onboarding parents must precede their children")
        if self.opening_max_days < self.opening_min_days:
            raise ValueError("invalid opening age range")
        if self.income_min <= 0 or self.income_max < self.income_min:
            raise ValueError("invalid income range")
        if (self.income_min + self.income_step - 1) // self.income_step > self.income_max // self.income_step:
            raise ValueError("income range has no multiple of income_step")
        if not isinstance(self.income_profiles, tuple) or not self.income_profiles or not all(
            isinstance(profile, IncomePolicy) for profile in self.income_profiles
        ):
            raise ValueError("income_profiles must be a non-empty tuple of income policies")
        if any(profile.period_weeks * WEEK > self.opening_min_days * DAY for profile in self.income_profiles):
            raise ValueError("income periods must fit after account opening")
        if not 0 < self.spend_min_numerator <= self.spend_max_numerator or not self.spend_denominator:
            raise ValueError("invalid spending range")
        if not 0 < self.payments_min <= self.payments_max or not self.payment_spacing_seconds:
            raise ValueError("invalid payment count or spacing")
        if not 0 < self.cash_share_numerator < self.cash_share_denominator:
            raise ValueError("cash share must be strictly between zero and one")
        if not 0 <= self.cash_chance_numerator <= self.cash_chance_denominator or not self.cash_chance_denominator:
            raise ValueError("invalid cash probability")
        if not 0 < self.spend_min_delay_seconds <= self.spend_max_delay_seconds:
            raise ValueError("invalid spending delay")
        last_payment = (self.payments_max - 1) * self.payment_spacing_seconds
        if self.inflow_jitter_days * DAY + (
            self.spend_max_delay_seconds + last_payment + self.cash_delay_seconds
        ) * SECOND >= WEEK:
            raise ValueError("weekly activity must fit inside its week")

    @property
    def setup_start(self) -> int:
        return parse_time(self.baseline_start) - self.opening_max_days * DAY

    @property
    def scenario_start(self) -> int:
        return parse_time(self.baseline_start) + self.background_weeks * WEEK

    @property
    def end(self) -> int:
        return self.scenario_start + self.scenario_weeks * WEEK


def load_background_policy() -> BackgroundPolicy:
    data = yaml.safe_load(files(__package__).joinpath("background.yaml").read_text(encoding="utf-8"))
    data["onboarding_points"] = tuple(OnboardingPolicy(**point) for point in data["onboarding_points"])
    data["income_profiles"] = tuple(IncomePolicy(**profile) for profile in data["income_profiles"])
    return BackgroundPolicy(**data)


@dataclass(frozen=True)
class Resident:
    account: str
    party: str
    device: str


class BackgroundPopulation:
    """Thành phần nội bộ L2. Chưa phải build_world hay bộ kịch bản đầy đủ của hợp đồng #7."""

    def __init__(self, seed: int, ledger: Ledger, policy: BackgroundPolicy):
        if not isinstance(ledger.clock, SimulatedClock) or ledger.clock.now_us() != policy.setup_start:
            raise ValueError("ledger must start with the simulated clock at policy.setup_start")
        if ledger.seed is None:
            raise ValueError("repeatable population requires a seeded synthetic ledger")
        self._seed, self.policy = seed, policy
        self.ids = SeededIds(seed)
        self.ops = Operations(WorldWriter(ledger, Identity("system", "source", "source")), self.ids,
                              SourcePolicy(policy.currency, policy.fx_source))
        self.schedule = EventSchedule(ledger.clock)
        points = []
        for i, point in enumerate(policy.onboarding_points):
            parent = points[point.parent] if point.parent is not None else None
            points.append(self.ops.onboarding_point(f"point/{i}", kind=point.kind, parent=parent))
        self._points = tuple(points)
        digital = next(i for i, point in enumerate(policy.onboarding_points) if point.kind == "digital")
        self._clearing = self.ops.account("clearing", self.ops.party("institution", kind="organization"),
                                          self._points[digital], kind="internal",
                                          channel=policy.onboarding_points[digital].channel)
        self.residents = tuple(Resident(self.ids.ref("account", f"resident/{i}"),
                                        self.ids.ref("party", f"resident/{i}"),
                                        self.ids.ref("device", f"resident/{i}")) for i in range(policy.population))
        self._expense_amounts: dict[str, int] = {}
        self._income_periods = tuple(policy.income_profiles[self._weighted_index(
            "income-profile", i, weights=tuple(profile.weight for profile in policy.income_profiles)
        )].period_weeks for i in range(policy.population))
        self._income_phases = tuple(self._number("income-phase", i, high=period - 1)
                                    for i, period in enumerate(self._income_periods))
        for i in range(policy.population):
            age = self._number("age", i, low=policy.opening_min_days * DAY, high=policy.opening_max_days * DAY)
            opening = parse_time(policy.baseline_start) - age
            self.schedule.schedule(opening, self.ids.ref("onboarding", i), lambda i=i: self._onboard(i))
            phase = self._income_phases[i]
            if phase:
                # Kỳ lương trước giai đoạn nền cấp số dư để sống tới kỳ nhận kế tiếp.
                at = (parse_time(policy.baseline_start) - phase * WEEK
                      + self._number("funding-time", i, high=policy.inflow_jitter_days * DAY))
                amount = self._weekly_income(i) * self._income_periods[i]
                self.schedule.schedule(at, self.ids.ref("fund", i, -phase),
                                       lambda i=i, phase=phase, amount=amount: self._fund(i, -phase, amount))
        for week in range(policy.background_weeks + policy.scenario_weeks):
            at = parse_time(policy.baseline_start) + week * WEEK
            self.schedule.schedule(at, self.ids.ref("week", week), lambda week=week: self._plan_week(week))

    def _number(self, domain: str, *coordinates: int, low: int = 0, high: int) -> int:
        digest = self.ids.ref(domain, *coordinates).removeprefix("id:")
        return low + int(digest, 16) % (high - low + 1)

    def _weighted_index(self, domain: str, *coordinates: int, weights: tuple[int, ...]) -> int:
        choice = self._number(domain, *coordinates, high=sum(weights) - 1)
        for index, weight in enumerate(weights):
            if choice < weight:
                return index
            choice -= weight
        raise AssertionError("weighted selection outside configured interval")

    def _onboard(self, i: int) -> None:
        key = f"resident/{i}"
        index = self._weighted_index("point-choice", i, weights=tuple(p.weight for p in self.policy.onboarding_points))
        point = self.policy.onboarding_points[index]
        party = self.ops.party(key)
        account = self.ops.account(key, party, self._points[index], channel=point.channel)
        self.ops.verify(key, party)
        device = self.ops.bind_device(key, account, key)
        self.ops.session(f"onboarding/{i}", account, device, key)

    def _weekly_income(self, i: int) -> int:
        policy = self.policy
        minimum = (policy.income_min + policy.income_step - 1) // policy.income_step
        maximum = policy.income_max // policy.income_step
        return self._number("income", i, low=minimum, high=maximum) * policy.income_step

    def _plan_week(self, week: int) -> None:
        policy = self.policy
        start = parse_time(policy.baseline_start) + week * WEEK
        for i in range(len(self.residents)):
            # Mức thu nhập nền ổn định theo người; chu kỳ trả và chi tiêu khác nhau.
            income = self._weekly_income(i)
            period = self._income_periods[i]
            funding = start + self._number("funding-time", i, high=policy.inflow_jitter_days * DAY)
            if (week + self._income_phases[i]) % period == 0:
                self.schedule.schedule(funding, self.ids.ref("fund", i, week),
                                       lambda i=i, week=week, amount=income * period: self._fund(i, week, amount))
            delay = self._number("spending-delay", i, week, low=policy.spend_min_delay_seconds,
                                 high=policy.spend_max_delay_seconds) * SECOND
            share = self._number("spending-share", i, week, low=policy.spend_min_numerator,
                                 high=policy.spend_max_numerator)
            budget = max(1, int(income * Fraction(share, policy.spend_denominator)))
            count = min(policy.population - 1, self._number(
                "payment-count", i, week, low=policy.payments_min, high=policy.payments_max))
            first_peer = self._number("peer", i, week, high=policy.population - 2)
            for part in range(count):
                slot = (first_peer + part) % (policy.population - 1)
                peer = slot if slot < i else slot + 1
                amount = budget // count + (part < budget % count)
                at = funding + delay + part * policy.payment_spacing_seconds * SECOND
                self.schedule.schedule(at, self.ids.ref("pay", i, week, part),
                                       lambda i=i, week=week, part=part, peer=peer, amount=amount: self._spend(
                                           f"pay/{i}/{week}/{part}", i, self.residents[peer].account, amount))
            if self._number("cash-chance", i, week, high=policy.cash_chance_denominator - 1) < policy.cash_chance_numerator:
                cash = int(income * Fraction(policy.cash_share_numerator, policy.cash_share_denominator))
                self.schedule.schedule(
                    funding + delay + ((count - 1) * policy.payment_spacing_seconds + policy.cash_delay_seconds) * SECOND,
                    self.ids.ref("cash", i, week),
                    lambda i=i, week=week, cash=cash: self._spend(
                        f"cash/{i}/{week}", i, self._clearing, cash, rail="cash"))

    def _spend(self, key: str, i: int, target: str, desired: int, *, rail: str = "internal") -> None:
        resident = self.residents[i]
        # Chốt số tiền ở lần thử đầu; lỗi ghi rồi thử lại không tính lại theo số dư mới.
        if key not in self._expense_amounts:
            self._expense_amounts[key] = min(desired, self.ops.balance(resident.account))
        amount = self._expense_amounts[key]
        if amount:
            self.ops.session(key, resident.account, resident.device, f"resident/{i}")
            self.ops.transfer(key, resident.account, target, amount, rail=rail)

    def _fund(self, i: int, week: int, amount: int) -> None:
        key = f"activity/{i}/{week}"
        resident = self.residents[i]
        self.ops.session(key, resident.account, resident.device, f"resident/{i}")
        external = self._number("external-source", i, high=self.policy.external_sources - 1)
        self.ops.deposit(key, resident.account, amount, clearing=self._clearing, external_key=f"outside/{external}")

    def advance(self, until: str | int) -> dict:
        target = parse_time(until) if isinstance(until, str) else until
        if type(target) is not int or target > self.policy.end:
            raise ValueError("time must be within the configured world horizon")
        self.schedule.advance(target)
        return self.describe()

    def describe(self) -> dict:
        return {"seed": self._seed, "population": self.policy.population,
                "background_weeks": self.policy.background_weeks, "scenario_weeks": self.policy.scenario_weeks,
                "current_time": fmt_time(self.schedule.clock.now_us()), "generator_version": self.policy.version}

    def select_members(self, count: int, namespace: str) -> tuple[Resident, ...]:
        """Lựa chọn nội bộ cho bộ dựng ca; không xuất tập thành viên hay namespace ra mô tả giao diện."""
        if type(count) is not int or not 0 <= count <= len(self.residents):
            raise ValueError("member count exceeds the population")
        ranked = sorted(enumerate(self.residents), key=lambda item: self.ids.ref("selection", namespace, item[0]))
        return tuple(resident for _, resident in ranked[:count])
