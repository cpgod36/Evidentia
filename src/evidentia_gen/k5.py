"""Dòng tiền K5 trên một startup có sẵn trong nền; không suy ra cảnh báo hoặc xuất đáp án.

Startup, nhà đầu tư và khách hàng đều là chủ thể đã có đời sống nền (10.S3). Mọi khoản tiền đi qua thao tác
chung của nguồn (10.S1): góp vốn, mua hàng và trả cổ tức là chuyển khoản thường, chi nhà cung cấp là chi ra
ngoài. Khách trả vào tài khoản merchant mà startup nào của nền cũng có từ lúc mở; nền kết chuyển nó về tài khoản
current mỗi tuần. Cổ tức trả từ lãi gộp đã có của kỳ trước, không từ tiền góp mới.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from importlib.resources import files
from pathlib import Path
from types import MappingProxyType

import yaml

from .background import DAY, WEEK, BackgroundPopulation


@dataclass(frozen=True)
class K5Policy:
    version: int
    investors: int
    dividend_from: int
    ticket_min: int
    ticket_max: int
    ticket_step: int
    invest_periods: int
    initial_customers: int
    customer_growth: Fraction
    price: int
    supplier_share: Fraction
    dividend_share: Fraction
    invest_day: int
    sale_day: int
    supplier_day: int
    dividend_day: int

    def __post_init__(self):
        for name in ("version", "investors", "dividend_from", "ticket_min", "ticket_max", "ticket_step", "invest_periods", "initial_customers",
                     "price", "invest_day", "sale_day", "supplier_day", "dividend_day"):
            if type(getattr(self, name)) is not int or getattr(self, name) <= 0:
                raise ValueError("K5 parameters must be positive integers")
        if self.version != 1 or self.dividend_from < 2 or self.ticket_min > self.ticket_max:
            raise ValueError("unsupported K5 policy")
        if not self.invest_day < self.sale_day < self.supplier_day < self.dividend_day < 7:
            raise ValueError("K5 days must run investment, sales, supplier, dividend inside the week")
        for name in ("customer_growth", "supplier_share", "dividend_share"):
            value = getattr(self, name)
            if not isinstance(value, Fraction) or value < 0:
                raise ValueError("K5 ratios must be non-negative Fraction values")
        if not (self.supplier_share < 1 and 0 < self.dividend_share <= 1):
            raise ValueError("K5 supplier share below one, dividend share in (0, 1]")


def load_k5_policy(specification: str | Path) -> K5Policy:
    source = yaml.safe_load(Path(specification).read_text(encoding="utf-8"))
    if not isinstance(source, dict) or type(source.get("version")) is not int or source["version"] != 1:
        raise ValueError("unsupported scenario specification")
    scenarios = source.get("scenarios")
    entry = scenarios.get("K5") if isinstance(scenarios, dict) else None
    ops = entry.get("ops") if isinstance(entry, dict) else None
    # Đặc tả dùng văn xuôi. Đọc số tại nguồn và từ chối câu đã đổi, không âm thầm dùng số cũ.
    match = re.fullmatch(r"(\d+) nhà đầu tư, khách hàng tăng dần, cổ tức từ kỳ (\d+); ngành nghề đã xác minh",
                         ops if isinstance(ops, str) else "")
    if match is None:
        raise ValueError("unsupported K5 ops; review changed specification")
    investors, dividend_from = map(int, match.groups())
    data = yaml.safe_load(files(__package__).joinpath("k5.yaml").read_text(encoding="utf-8"))
    ratios = {k: Fraction(data.pop(k)) for k in ("customer_growth", "supplier_share", "dividend_share")}
    return K5Policy(**data, **ratios, investors=investors, dividend_from=dividend_from)


@dataclass(frozen=True, slots=True)
class Holder:
    """Một chủ thể trong ca, bằng mã thật trong sổ."""

    party_id: str
    account_id: str


@dataclass(frozen=True, slots=True)
class K5SourceSnapshot:
    """Bản chụp chỉ đọc, bất biến của K5Source cho bộ xuất đáp án; mọi mã là mã thật đã ghi trong sổ.

    Startup là tổ chức có hai tài khoản: `startup.account_id` là tài khoản current nhận tiền góp và trả cổ tức,
    chi nhà cung cấp; `settlement_account_id` là tài khoản merchant nhận tiền khách. Các map chuyển khoản chỉ có
    kỳ đã thực sự có tiền chuyển; khóa trong mỗi kỳ là mã tài khoản của người góp, người mua hay người nhận.
    """

    key: str
    starts_at: int
    startup: Holder
    settlement_account_id: str
    merchant_id: str
    investors: tuple[Holder, ...]
    cohorts: tuple[tuple[Holder, ...], ...]
    investment_transfers: Mapping[int, Mapping[str, str]]
    sale_transfers: Mapping[int, Mapping[str, str]]
    supplier_transfers: Mapping[int, str]
    dividend_transfers: Mapping[int, Mapping[str, str]]


def _frozen(done: dict) -> Mapping:
    return MappingProxyType({k: MappingProxyType(dict(sorted(v.items()))) if isinstance(v, dict) else v
                             for k, v in sorted(done.items()) if v})


def shares(total: int, weights: list[int]) -> list[int]:
    """Chia `total` theo trọng số bằng số nguyên: phần nguyên, rồi mỗi phần dư một đơn vị theo phần lẻ lớn nhất,
    bằng nhau thì người đứng trước."""
    whole = sum(weights)
    if whole == 0:
        return [0] * len(weights)
    base = [total * w // whole for w in weights]
    order = sorted(range(len(weights)), key=lambda i: (-(total * weights[i] % whole), i))
    for i in order[:total - sum(base)]:
        base[i] += 1
    return base


class K5Source:
    """Gắn trước advance; cùng phiên nguồn, không phải Generator hoặc nghiệm thu K5.

    Startup được chọn HMAC trong các startup nền: hồ sơ ngành nghề của nó đã được xác minh lúc mở. Nhà đầu tư
    và khách hàng là các cá nhân khác nhau, chọn HMAC; nhà đầu tư cần thu nhập đủ tích lũy số góp. Kỳ k bắt
    đầu ở scenario_start + (k - 1) tuần, như K1.
    """

    def __init__(self, world: BackgroundPopulation, policy: K5Policy, *, key: str):
        if not isinstance(key, str) or not key:
            raise ValueError("source key must be non-empty")
        if world.schedule.clock.now_us() != world.policy.setup_start:
            raise ValueError("K5 must attach before background advance")
        if world.layout is None or not world.layout.startups:
            raise ValueError("K5 needs a composed population with a startup")
        if getattr(world, "_k5_source", None) is not None:
            raise ValueError("K5 source already installed")
        if world.policy.background_weeks < 2:
            raise ValueError("K5 requires background weeks to save the investment")
        periods = world.policy.scenario_weeks
        if periods < policy.invest_periods:
            raise ValueError("K5 investment must fit inside the scenario")
        self.world, self.policy, self._key = world, policy, key
        self.startup = min(world.layout.startups, key=lambda s: world.ids.ref("source-assignment", key, "s", s))
        ranked = sorted(world.layout.individuals, key=lambda i: world.ids.ref("source-assignment", key, i))
        eligible = [i for i in ranked if world._weekly_income(i) * (world.policy.background_weeks - 1)
                    >= self.ticket(i)]
        if len(eligible) < policy.investors:
            raise ValueError("not enough existing individuals with savings for K5")
        self.investors = tuple(eligible[:policy.investors])
        taken = set(self.investors)
        others = [i for i in ranked if i not in taken]
        counts = []
        for period in range(periods):
            value = policy.initial_customers * (1 + policy.customer_growth) ** period
            counts.append(-(-value.numerator // value.denominator))
        if len(others) < sum(counts):
            raise ValueError("not enough existing individuals to be K5 customers")
        self.cohorts: list[tuple[int, ...]] = []
        offset = 0
        for count in counts:
            self.cohorts.append(tuple(others[offset:offset + count]))
            offset += count
        self._invested: dict[int, dict[str, str]] = {}
        self._sold: dict[int, dict[str, str]] = {}
        self._supplied: dict[int, str] = {}
        self._dividends: dict[int, dict[str, str]] = {}
        world._k5_source = self
        start = world.policy.scenario_start
        for index in range(periods):
            week = start + index * WEEK
            if index < policy.invest_periods:
                world.schedule.schedule(week + policy.invest_day * DAY, world.ids.ref("source-intake", key, index),
                                        lambda index=index: self._invest(index))
            world.schedule.schedule(week + policy.sale_day * DAY, world.ids.ref("source-sale", key, index),
                                    lambda index=index: self._sell(index))
            world.schedule.schedule(week + policy.supplier_day * DAY, world.ids.ref("source-cost", key, index),
                                    lambda index=index: self._supply(index))
            if index + 1 >= policy.dividend_from:
                world.schedule.schedule(week + policy.dividend_day * DAY, world.ids.ref("source-return", key, index),
                                        lambda index=index: self._dividend(index))

    def ticket(self, investor: int) -> int:
        """What this person means to put in: a step between ticket_min and ticket_max, fixed by the seed."""
        p = self.policy
        steps = (p.ticket_max - p.ticket_min) // p.ticket_step
        digest = self.world.ids.ref("source-ticket", self._key, investor).removeprefix("id:")
        return p.ticket_min + int(digest, 16) % (steps + 1) * p.ticket_step

    # ----- what happened, read back from the amounts the source fixed -----

    def _amount(self, op: str) -> int:
        return self.world._expense_amounts.get(f"{self._key}/{op}", 0)

    def invested(self, investor: int) -> int:
        return sum(self._amount(f"invest/{p}/{investor}") for p in range(self.policy.invest_periods))

    def revenue(self, index: int) -> int:
        return sum(self._amount(f"sale/{index}/{i}") for cohort in self.cohorts[:index + 1] for i in cohort)

    def supplier_cost(self, index: int) -> int:
        return self._amount(f"cost/{index}")

    def dividend_total(self, index: int) -> int:
        """Cổ tức của kỳ index: phần chia trên lãi gộp của kỳ trước."""
        profit = self.revenue(index - 1) - self.supplier_cost(index - 1)
        return int(max(0, profit) * self.policy.dividend_share)

    # ----- the scheduled steps -----

    def _invest(self, index: int) -> None:
        world, account = self.world, self.world.residents[self.startup].account
        done = self._invested.setdefault(index, {})
        for n, i in enumerate(self.investors):
            if n % self.policy.invest_periods == index and (
                    t := world._spend(f"{self._key}/invest/{index}/{i}", i, account, self.ticket(i))):
                done[world.residents[i].account] = t

    def _sell(self, index: int) -> None:
        world, account = self.world, self.world.settlements[self.startup]
        done = self._sold.setdefault(index, {})
        for cohort in self.cohorts[:index + 1]:
            for i in cohort:
                if t := world._spend(f"{self._key}/sale/{index}/{i}", i, account, self.policy.price):
                    done[world.residents[i].account] = t

    def _supply(self, index: int) -> None:
        world = self.world
        supplier = world._number("supplier", self.startup, high=world.commerce.supplier_count - 1)
        cost = int(self.revenue(index) * self.policy.supplier_share)
        if cost and (t := world._pay_supplier(f"{self._key}/cost/{index}", self.startup, supplier, cost)):
            self._supplied[index] = t

    def _dividend(self, index: int) -> None:
        world = self.world
        done = self._dividends.setdefault(index, {})
        weights = [self.invested(i) for i in self.investors]
        for i, amount in zip(self.investors, shares(self.dividend_total(index), weights), strict=True):
            if amount and (t := world._spend(f"{self._key}/dividend/{index}/{i}", self.startup,
                                              world.residents[i].account, amount)):
                done[world.residents[i].account] = t

    def snapshot(self) -> K5SourceSnapshot:
        """Bản chụp các vai và các chuyển khoản đã thực sự ghi tới lúc gọi; không đoán trước mã nào."""
        world = self.world

        def holder(i: int) -> Holder:
            return Holder(world.residents[i].party, world.residents[i].account)

        return K5SourceSnapshot(
            key=self._key, starts_at=world.policy.scenario_start, startup=holder(self.startup),
            settlement_account_id=world.settlements[self.startup], merchant_id=world.merchants[self.startup],
            investors=tuple(holder(i) for i in self.investors),
            cohorts=tuple(tuple(holder(i) for i in cohort) for cohort in self.cohorts),
            investment_transfers=_frozen(self._invested), sale_transfers=_frozen(self._sold),
            supplier_transfers=_frozen(self._supplied), dividend_transfers=_frozen(self._dividends))
