"""Ghép các vòng góp đều vào nền bằng thu nhập và khách đã có (10.S1–S4, S7–S9)."""

from dataclasses import dataclass, field
from importlib.resources import files

import yaml

from evidentia.canon import parse_time

from .background import DAY, WEEK, BackgroundPopulation
from .groups import GroupOperations
from .rotation import RotatingGroup


@dataclass(frozen=True)
class RotationPolicy:
    version: int
    count_key: str
    members_min: int
    members_max: int
    stake: int
    due_day: int

    def __post_init__(self):
        for name in ("version", "members_min", "members_max", "stake", "due_day"):
            if type(getattr(self, name)) is not int or getattr(self, name) <= 0:
                raise ValueError("rotation parameters must be positive integers")
        if self.version != 1 or not isinstance(self.count_key, str) or not self.count_key:
            raise ValueError("unsupported rotation policy")
        if not 2 <= self.members_min <= self.members_max or self.due_day >= 7:
            raise ValueError("invalid members or due day")


def load_rotation_policy() -> RotationPolicy:
    return RotationPolicy(**yaml.safe_load(files(__package__).joinpath("rotation.yaml").read_text(encoding="utf-8")))


@dataclass
class _Plan:
    host: int
    members: tuple[int, ...]
    cycles: int
    rings: dict[int, RotatingGroup] = field(default_factory=dict)

    @property
    def remaining(self):
        return len(self.members) * self.cycles - sum(r.completed_rounds for r in self.rings.values())


class RotationBackground:
    """Gắn trước advance, sau các thành phần quỹ đã có; không đổi khoản thu nhập.

    Dành tối đa một chu kỳ thu nhập dài nhất cho mỗi chân. Chi nền dùng tiền
    còn lại; thao tác góp được dùng chính phần đã dành. Không giữ tiền trong
    tài khoản mới và không tự nạp bù. L1 dùng các chân/người giữ rời nhau.
    """

    def __init__(self, world: BackgroundPopulation, policy: RotationPolicy):
        if world.layout is None or world.schedule.clock.now_us() != world.policy.setup_start:
            raise ValueError("rotations require composed world before advance")
        if getattr(world, "_rotation_background", None) is not None:
            raise ValueError("rotation background already installed")
        count = dict(world.layout.composition.groups).get(policy.count_key)
        if count is None:
            raise ValueError("composition does not declare rotation count")
        horizon = world.policy.background_weeks + world.policy.scenario_weeks
        reserve_periods = max(p.period_weeks for p in world.policy.income_profiles)
        if (policy.members_max > horizon or policy.stake * reserve_periods > world.policy.income_min
                or policy.due_day <= world.policy.inflow_jitter_days):
            raise ValueError("income cadence, stake or horizon cannot support rotations")
        if count * (policy.members_max + 1) > len(world.layout.individuals):
            raise ValueError("not enough individuals for disjoint rotation groups")
        self.world, self.policy, self._reserve_periods = world, policy, reserve_periods
        fund = getattr(world, "_fund_background", None)
        self.groups = fund.ops if fund is not None else GroupOperations(world.ops)
        self._previous_available = world.available_balance
        ranked = sorted(world.layout.individuals, key=lambda i: world.ids.ref("rotation-assignment", i))
        self._plans: list[_Plan] = []
        offset = 0
        for index in range(count):
            size = policy.members_min + int(world.ids.ref("rotation-size", index)[3:], 16) % (
                policy.members_max - policy.members_min + 1)
            host, *members = ranked[offset:offset + size + 1]
            offset += size + 1
            self._plans.append(_Plan(host, tuple(members), horizon // size))
        self._accounts = {world.residents[i].account: plan for plan in self._plans for i in plan.members}
        world.available_balance = self.available
        world._rotation_background = self
        baseline = parse_time(world.policy.baseline_start)
        for index, plan in enumerate(self._plans):
            for cycle in range(plan.cycles):
                at = baseline + cycle * len(plan.members) * WEEK + policy.due_day * DAY
                world.schedule.schedule(at, world.ids.ref("rotation-start", index, cycle),
                                        lambda index=index, cycle=cycle: self._start(index, cycle))

    def available(self, account: str) -> int:
        value = min(self._previous_available(account), self.groups.available(account))
        plan = self._accounts.get(account)
        reserve = min(self._reserve_periods, plan.remaining) * self.policy.stake if plan is not None else 0
        return max(0, value - reserve)

    def _start(self, index: int, cycle: int) -> None:
        if cycle in self._plans[index].rings:
            return
        world, plan = self.world, self._plans[index]
        plan.rings[cycle] = RotatingGroup(
            world.schedule, self.groups, key=f"rotation/{index}/{cycle}", treasurer=world.residents[plan.host],
            members=tuple(world.residents[i] for i in plan.members), stake=self.policy.stake,
            start=world.schedule.clock.now_us(), interval=WEEK)
