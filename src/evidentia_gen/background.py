"""Dân số và sinh hoạt chung trước/trong kịch bản; không gán nhãn ca hay kết luận."""

from dataclasses import dataclass, fields
from fractions import Fraction
from importlib.resources import files
from types import MappingProxyType

import yaml

from evidentia.canon import fmt_time, parse_time
from evidentia.ledger import Identity, Ledger

from .clock import EventSchedule, SimulatedClock
from .commerce import CommercePolicy
from .operations import Operations, SourcePolicy, WorldWriter
from .population import PopulationComposition, PopulationLayout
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
        if self.version != 5 or self.population < 2:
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

    def __init__(self, seed: int, ledger: Ledger, policy: BackgroundPolicy, *,
                 composition: PopulationComposition | None = None, commerce: CommercePolicy | None = None):
        if (composition is None) != (commerce is None):
            raise ValueError("composition and commerce policies must be supplied together")
        if composition is not None:
            if composition.population != policy.population or composition.individuals < 2:
                raise ValueError("composition must match population and contain at least two individuals")
            if policy.inflow_jitter_days * DAY + 2 * commerce.payout_delay_seconds * SECOND >= WEEK:
                raise ValueError("business revenue and payouts must fit inside the week")
        if not isinstance(ledger.clock, SimulatedClock) or ledger.clock.now_us() != policy.setup_start:
            raise ValueError("ledger must start with the simulated clock at policy.setup_start")
        if ledger.seed is None:
            raise ValueError("repeatable population requires a seeded synthetic ledger")
        self._seed, self.policy = seed, policy
        self.ids = SeededIds(seed)
        self.commerce = commerce
        self.layout = PopulationLayout(composition, self.ids) if composition is not None else None
        self._people = self.layout.individuals if self.layout else tuple(range(policy.population))
        self._shops = self.layout.shops if self.layout else ()
        self._startups = self.layout.startups if self.layout else ()
        self._businesses = self._shops + self._startups
        self._person_positions = {index: position for position, index in enumerate(self._people)}
        self._shop_set, self._business_set = set(self._shops), set(self._businesses)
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
        # Startup bán qua merchant từ lúc mở: doanh thu vào tài khoản thanh toán merchant rồi kết chuyển về
        # tài khoản current mỗi tuần. Startup nào cũng vậy, để tài khoản merchant không là dấu vân tay của ca.
        self.settlements = MappingProxyType({i: self.ids.ref("account", f"resident/{i}/settlement")
                                             for i in self._startups})
        self.merchants = MappingProxyType({i: self.ids.ref("merchant", f"resident/{i}") for i in self._businesses})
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
            if phase and i in self._person_positions:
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
        business = i in self._business_set
        party = self.ops.party(key, kind="organization" if business else "individual")
        kind = "merchant_settlement" if i in self._shop_set else ("current" if business else "wallet")
        account = self.ops.account(key, party, self._points[index], channel=point.channel, kind=kind)
        self.ops.verify(key, party)
        device = self.ops.bind_device(key, account, key)
        self.ops.session(f"onboarding/{i}", account, device, key)
        if business:
            commerce = self.commerce
            shop = i in self._shop_set
            if shop:
                self.ops.merchant(key, account, mcc=commerce.shop_mcc)
            profile = self.ops.business_profile(
                key, party, activity_kind=commerce.shop_activity if shop else commerce.startup_activity,
                sales_channel=commerce.shop_channel if shop else commerce.startup_channel,
                expected_monthly_volume=self._business_volume(i))
            spec, _ = self.ops.writer.ledger.cat.spec("BusinessProfileVerified")
            self.ops.verify_business_profile(
                key, profile, method="site_visit", verifier_key=f"business/{i % commerce.verifier_count}",
                fields=list(spec.fields["verified_fields"].type.args[0].args))
            if not shop:
                settlement = self.ops.account(f"{key}/settlement", party, self._points[index], channel=point.channel,
                                              kind="merchant_settlement")
                self.ops.merchant(key, settlement, mcc=commerce.startup_mcc)

    def _weekly_income(self, i: int) -> int:
        policy = self.policy
        minimum = (policy.income_min + policy.income_step - 1) // policy.income_step
        maximum = policy.income_max // policy.income_step
        return self._number("income", i, low=minimum, high=maximum) * policy.income_step

    def _plan_week(self, week: int) -> None:
        policy = self.policy
        start = parse_time(policy.baseline_start) + week * WEEK
        for i in self._people:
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
            count = min(len(self._people) - 1 + len(self._shops), self._number(
                "payment-count", i, week, low=policy.payments_min, high=policy.payments_max))
            for part, peer in enumerate(self._payment_targets(i, week, count)):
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
        if self.commerce:
            self._plan_business_week(week)

    def _payment_targets(self, i: int, week: int, count: int) -> tuple[int, ...]:
        first_peer = self._number("peer", i, week, high=len(self._people) - 2)
        position = self._person_positions[i]
        shop_start = self._number("favorite-shop", i, high=len(self._shops) - 1) if self._shops else 0
        chosen, peers, shops = [], 0, 0
        for part in range(count):
            shopping = bool(self._shops) and self._number(
                "shopping", i, week, part, high=self.commerce.shopping_denominator - 1
            ) < self.commerce.shopping_numerator
            if peers == len(self._people) - 1:
                shopping = True
            if shops == len(self._shops):
                shopping = False
            if shopping:
                chosen.append(self._shops[(shop_start + shops) % len(self._shops)])
                shops += 1
            else:
                slot = (first_peer + peers) % (len(self._people) - 1)
                chosen.append(self._people[slot if slot < position else slot + 1])
                peers += 1
        return tuple(chosen)

    def _business_volume(self, i: int) -> int:
        policy = self.commerce
        return self._number("business-volume", i,
                            low=(policy.volume_min + policy.volume_step - 1) // policy.volume_step,
                            high=policy.volume_max // policy.volume_step) * policy.volume_step

    def _plan_business_week(self, week: int) -> None:
        policy = self.commerce
        start = parse_time(self.policy.baseline_start) + week * WEEK
        for i in self._businesses:
            at = start + self._number("business-time", i, week, high=self.policy.inflow_jitter_days * DAY)
            amount = max(1, self._business_volume(i) // policy.revenue_period_weeks)
            client = self._number("business-client", i, week, high=policy.external_client_count - 1)
            self.schedule.schedule(at, self.ids.ref("business-revenue", i, week), lambda i=i, week=week,
                                   amount=amount, client=client: self._business_revenue(i, week, amount, client))
            if i in self.settlements:
                self.schedule.schedule(at + policy.payout_delay_seconds * SECOND // 2, self.ids.ref("settle", i, week),
                                       lambda i=i, week=week: self._settle(i, week))
            employee = self._people[self._number("employee", i, high=len(self._people) - 1)]
            payroll = int(amount * Fraction(policy.payroll_numerator, policy.payroll_denominator))
            self.schedule.schedule(at + policy.payout_delay_seconds * SECOND, self.ids.ref("payroll", i, week),
                                   lambda i=i, week=week, employee=employee, payroll=payroll: self._spend(
                                       f"payroll/{i}/{week}", i, self.residents[employee].account, payroll))
            supplier = self._number("supplier", i, high=policy.supplier_count - 1)
            cost = int(amount * Fraction(policy.supplier_numerator, policy.supplier_denominator))
            self.schedule.schedule(at + 2 * policy.payout_delay_seconds * SECOND, self.ids.ref("supplier", i, week),
                                   lambda i=i, week=week, supplier=supplier, cost=cost: self._pay_supplier(
                                       f"supplier/{i}/{week}", i, supplier, cost))

    def _business_revenue(self, i: int, week: int, amount: int, client: int) -> None:
        key = f"business/{i}/{week}"
        resident = self.residents[i]
        self.ops.session(key, resident.account, resident.device, f"resident/{i}")
        self.ops.deposit(key, self.settlements.get(i, resident.account), amount, clearing=self._clearing,
                         external_key=f"business/{i}/client/{client}")

    def _settle(self, i: int, week: int) -> str | None:
        """Kết chuyển cả số dư tài khoản merchant của startup về tài khoản current; số chốt ở lần thử đầu."""
        key, settlement = f"settle/{i}/{week}", self.settlements[i]
        if key not in self._expense_amounts:
            self._expense_amounts[key] = self.ops.balance(settlement)
        amount = self._expense_amounts[key]
        return self.ops.transfer(key, settlement, self.residents[i].account, amount) if amount else None

    def _pay_supplier(self, key: str, i: int, supplier: int, desired: int) -> str | None:
        """Chi ra nhà cung cấp ngoài; trả mã chuyển khoản, hoặc None khi số dư không còn gì."""
        resident = self.residents[i]
        amount = self._expense_amount(key, i, desired)
        if not amount:
            return None
        self.ops.session(key, resident.account, resident.device, f"resident/{i}")
        return self.ops.pay_external(key, resident.account, amount, clearing=self._clearing,
                                     external_key=f"supplier/{supplier}")

    def _expense_amount(self, key: str, i: int, desired: int) -> int:
        if key not in self._expense_amounts:
            self._expense_amounts[key] = min(desired, self.ops.balance(self.residents[i].account))
        return self._expense_amounts[key]

    def _spend(self, key: str, i: int, target: str, desired: int, *, rail: str = "internal") -> str | None:
        """Chuyển từ tài khoản chính của i; trả mã chuyển khoản, hoặc None khi số dư không còn gì."""
        resident = self.residents[i]
        # Chốt số tiền ở lần thử đầu; lỗi ghi rồi thử lại không tính lại theo số dư mới.
        amount = self._expense_amount(key, i, desired)
        if not amount:
            return None
        self.ops.session(key, resident.account, resident.device, f"resident/{i}")
        return self.ops.transfer(key, resident.account, target, amount, rail=rail)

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
        if type(count) is not int or not 0 <= count <= len(self._people):
            raise ValueError("member count exceeds the population")
        ranked = sorted(self._people, key=lambda i: self.ids.ref("selection", namespace, i))
        return tuple(self.residents[i] for i in ranked[:count])
