"""Lịch quỹ nhóm chung mục đích; không phải hụi hoặc bộ dựng ca (10.S1–S4, S7–S9)."""

from dataclasses import dataclass, fields
from importlib.resources import files

import yaml

from evidentia.canon import parse_time

from .background import DAY, WEEK, BackgroundPopulation
from .groups import GroupOperations


@dataclass(frozen=True)
class FundPolicy:
    version: int
    count_key: str
    members_min: int
    members_max: int
    contribution: int
    collect_day: int
    pay_day: int
    pay_period_weeks: int

    def __post_init__(self):
        for field in fields(self):
            if field.type is int and (type(getattr(self, field.name)) is not int or getattr(self, field.name) <= 0):
                raise ValueError("fund parameters must be positive integers")
        if self.version != 1 or not isinstance(self.count_key, str) or not self.count_key:
            raise ValueError("unsupported fund policy")
        if self.members_max < self.members_min or not self.collect_day < self.pay_day < 7:
            raise ValueError("invalid member range or weekly timing")


def load_fund_policy() -> FundPolicy:
    return FundPolicy(**yaml.safe_load(files(__package__).joinpath("funds.yaml").read_text(encoding="utf-8")))


@dataclass(frozen=True)
class _Fund:
    pool: str
    host: int
    members: tuple[int, ...]
    recipient: int


class FundBackground:
    """Gắn một lần trước advance; mọi thành viên/vai chỉ là trạng thái nguồn nội bộ.

    Không thêm khách. Quỹ chi cho người thụ hưởng riêng, không phải người góp
    hoặc người giữ. Lịch hụi có người lĩnh là thành viên sẽ được làm riêng.
    """

    def __init__(self, world: BackgroundPopulation, policy: FundPolicy):
        if world.layout is None or world.schedule.clock.now_us() != world.policy.setup_start:
            raise ValueError("funds require composed world before advance")
        if getattr(world, "_fund_background", None) is not None:
            raise ValueError("fund background already installed")
        count = dict(world.layout.composition.groups).get(policy.count_key)
        if count is None:
            raise ValueError("composition does not declare fund count")
        if count and len(world.layout.individuals) < policy.members_max + 2:
            raise ValueError("not enough individuals for members, host and recipient")
        self.world, self.policy = world, policy
        self.ops = GroupOperations(world.ops)
        self._amounts: dict[str, int] = {}
        self._funds: list[_Fund] = []
        for index in range(count):
            size = policy.members_min + int(world.ids.ref("fund-size", index)[3:], 16) % (
                policy.members_max - policy.members_min + 1)
            host, recipient, *members = world.layout.select_members(size + 2, f"fund/{index}")
            # Tài khoản chưa mở tại setup_start: tạo pool ở lần góp đầu sau onboarding.
            self._funds.append(_Fund(world.ids.ref("group-pool", f"fund/{index}"), host, tuple(members), recipient))
        world.available_balance = self.ops.available
        world._fund_background = self
        baseline = parse_time(world.policy.baseline_start)
        for week in range(world.policy.background_weeks + world.policy.scenario_weeks):
            for index in range(count):
                world.schedule.schedule(baseline + week * WEEK + policy.collect_day * DAY,
                                        world.ids.ref("fund-collect", index, week),
                                        lambda index=index, week=week: self._collect(index, week))
                if (week + 1) % policy.pay_period_weeks == 0:
                    world.schedule.schedule(baseline + week * WEEK + policy.pay_day * DAY,
                                            world.ids.ref("fund-pay", index, week),
                                            lambda index=index, week=week: self._pay(index, week))

    def _collect(self, index: int, week: int) -> None:
        world, fund = self.world, self._funds[index]
        host = world.residents[fund.host]
        self.ops.create(f"fund/{index}", host.account, tuple(world.residents[i].account for i in fund.members))
        for member in fund.members:
            resident = world.residents[member]
            key = f"fund-in/{index}/{week}/{member}"
            if key not in self._amounts:
                self._amounts[key] = min(self.policy.contribution, self.ops.available(resident.account))
            amount = self._amounts[key]
            if amount:
                world.ops.session(key, resident.account, resident.device, f"resident/{member}")
                self.ops.contribute(key, fund.pool, resident.account, amount)

    def _pay(self, index: int, week: int) -> None:
        world, fund = self.world, self._funds[index]
        key = f"fund-out/{index}/{week}"
        if key not in self._amounts:
            self._amounts[key] = self.ops.balance(fund.pool)
        amount = self._amounts[key]
        if amount:
            host = world.residents[fund.host]
            world.ops.session(key, host.account, host.device, f"resident/{fund.host}")
            self.ops.pay(key, fund.pool, world.residents[fund.recipient].account, amount)
