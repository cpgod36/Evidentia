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
class BackgroundPolicy:
    version: int
    population: int
    background_weeks: int
    scenario_weeks: int
    baseline_start: str
    currency: str
    fx_source: str
    onboarding_points: int
    external_sources: int
    opening_min_days: int
    opening_max_days: int
    income_min: int
    income_max: int
    income_step: int
    spend_numerator: int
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
        if self.version != 1 or self.population < 2:
            raise ValueError("unsupported policy version or population smaller than two")
        if not all((self.background_weeks, self.scenario_weeks, self.onboarding_points,
                    self.external_sources, self.opening_min_days, self.income_step)):
            raise ValueError("counts, opening age and income step must be positive")
        if self.opening_max_days < self.opening_min_days:
            raise ValueError("invalid opening age range")
        if self.income_min <= 0 or self.income_max < self.income_min:
            raise ValueError("invalid income range")
        if (self.income_min + self.income_step - 1) // self.income_step > self.income_max // self.income_step:
            raise ValueError("income range has no multiple of income_step")
        for numerator, denominator in ((self.spend_numerator, self.spend_denominator),
                                        (self.cash_share_numerator, self.cash_share_denominator)):
            if not 0 < numerator < denominator:
                raise ValueError("spend and cash shares must be strictly between zero and one")
        if not 0 <= self.cash_chance_numerator <= self.cash_chance_denominator or not self.cash_chance_denominator:
            raise ValueError("invalid cash probability")
        if not 0 < self.spend_min_delay_seconds <= self.spend_max_delay_seconds:
            raise ValueError("invalid spending delay")
        if self.inflow_jitter_days * DAY + (self.spend_max_delay_seconds + self.cash_delay_seconds) * SECOND >= WEEK:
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
        self._points = tuple(self.ops.onboarding_point(f"point/{i}") for i in range(policy.onboarding_points))
        self._clearing = self.ops.account("clearing", self.ops.party("institution", kind="organization"),
                                          self._points[0], kind="internal")
        self.residents = tuple(Resident(self.ids.ref("account", f"resident/{i}"),
                                        self.ids.ref("party", f"resident/{i}"),
                                        self.ids.ref("device", f"resident/{i}")) for i in range(policy.population))
        for i in range(policy.population):
            age = self._number("age", i, low=policy.opening_min_days * DAY, high=policy.opening_max_days * DAY)
            opening = parse_time(policy.baseline_start) - age
            self.schedule.schedule(opening, self.ids.ref("onboarding", i), lambda i=i: self._onboard(i))
        for week in range(policy.background_weeks + policy.scenario_weeks):
            at = parse_time(policy.baseline_start) + week * WEEK
            self.schedule.schedule(at, self.ids.ref("week", week), lambda week=week: self._plan_week(week))

    def _number(self, domain: str, *coordinates: int, low: int = 0, high: int) -> int:
        digest = self.ids.ref(domain, *coordinates).removeprefix("id:")
        return low + int(digest, 16) % (high - low + 1)

    def _onboard(self, i: int) -> None:
        key = f"resident/{i}"
        point = self._points[self._number("point-choice", i, high=len(self._points) - 1)]
        party = self.ops.party(key)
        account = self.ops.account(key, party, point)
        self.ops.verify(key, party)
        self.ops.bind_device(key, account, key)

    def _plan_week(self, week: int) -> None:
        policy = self.policy
        start = parse_time(policy.baseline_start) + week * WEEK
        minimum = (policy.income_min + policy.income_step - 1) // policy.income_step
        maximum = policy.income_max // policy.income_step
        for i, resident in enumerate(self.residents):
            income = self._number("income", i, week, low=minimum, high=maximum) * policy.income_step
            pay = max(1, int(income * Fraction(policy.spend_numerator, policy.spend_denominator)))
            peer = (i + self._number("peer", i, week, low=1, high=policy.population - 1)) % policy.population
            funding = start + self._number("funding-time", i, week, high=policy.inflow_jitter_days * DAY)
            delay = self._number("spending-delay", i, week, low=policy.spend_min_delay_seconds,
                                 high=policy.spend_max_delay_seconds) * SECOND
            self.schedule.schedule(funding, self.ids.ref("fund", i, week),
                                   lambda i=i, week=week, income=income: self._fund(i, week, income))
            self.schedule.schedule(funding + delay, self.ids.ref("pay", i, week),
                                   lambda i=i, peer=peer, week=week, pay=pay: self.ops.transfer(
                                       f"pay/{i}/{week}", self.residents[i].account, self.residents[peer].account, pay))
            if self._number("cash-chance", i, week, high=policy.cash_chance_denominator - 1) < policy.cash_chance_numerator:
                cash = int((income - pay) * Fraction(policy.cash_share_numerator, policy.cash_share_denominator))
                if cash:
                    self.schedule.schedule(
                        funding + delay + policy.cash_delay_seconds * SECOND, self.ids.ref("cash", i, week),
                        lambda account=resident.account, i=i, week=week, cash=cash: self.ops.transfer(
                            f"cash/{i}/{week}", account, self._clearing, cash, rail="cash"))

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
