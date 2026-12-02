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
    bid_max: int = 0
    overlap_members: int = 0

    def __post_init__(self):
        for name in ("version", "members_min", "members_max", "stake", "due_day"):
            if type(getattr(self, name)) is not int or getattr(self, name) <= 0:
                raise ValueError("rotation parameters must be positive integers")
        if self.version != 1 or not isinstance(self.count_key, str) or not self.count_key:
            raise ValueError("unsupported rotation policy")
        if not 2 <= self.members_min <= self.members_max or self.due_day >= 7:
            raise ValueError("invalid members or due day")
        if type(self.bid_max) is not int or not 0 <= self.bid_max < self.stake:
            raise ValueError("invalid bid maximum")
        if type(self.overlap_members) is not int or not 0 <= self.overlap_members < self.members_min:
            raise ValueError("invalid overlap members")


def load_rotation_policy(kind: str = "ordinary") -> RotationPolicy:
    names = {"ordinary": "rotation.yaml", "auction": "rotation_auction.yaml", "overlap": "rotation_overlap.yaml"}
    if kind not in names:
        raise ValueError("unknown rotation policy")
    return RotationPolicy(**yaml.safe_load(files(__package__).joinpath(names[kind]).read_text(encoding="utf-8")))


@dataclass
class _Plan:
    policy: RotationPolicy
    key: str | int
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

    def __init__(self, world: BackgroundPopulation, policy: RotationPolicy | tuple[RotationPolicy, ...]):
        if world.layout is None or world.schedule.clock.now_us() != world.policy.setup_start:
            raise ValueError("rotations require composed world before advance")
        if getattr(world, "_rotation_background", None) is not None:
            raise ValueError("rotation background already installed")
        policies = policy if isinstance(policy, tuple) else (policy,)
        if not policies or not all(isinstance(p, RotationPolicy) for p in policies):
            raise ValueError("rotation policies must be non-empty")
        if len({p.count_key for p in policies}) != len(policies):
            raise ValueError("rotation count keys must be unique")
        horizon = world.policy.background_weeks + world.policy.scenario_weeks
        reserve_periods = max(p.period_weeks for p in world.policy.income_profiles)
        self.world, self.policy, self._reserve_periods = world, policies[0], reserve_periods
        self._plans: list[_Plan] = []
        # Một lượt gán cho mọi loại dây: chỉ L5 chủ động dùng chung chân/người giữ.
        ranked = sorted(world.layout.individuals, key=lambda i: world.ids.ref("rotation-assignment", i))
        offset = 0
        for item in policies:
            count = dict(world.layout.composition.groups).get(item.count_key)
            if count is None:
                raise ValueError("composition does not declare rotation count")
            if (item.members_max > horizon or item.due_day <= world.policy.inflow_jitter_days):
                raise ValueError("income cadence, stake or horizon cannot support rotations")
            shared = item.overlap_members if count else 0
            required = (1 + shared + count * (item.members_max - shared) if shared
                        else count * (item.members_max + 1))
            if offset + required > len(ranked):
                raise ValueError("not enough individuals for rotation groups")
            host = ranked[offset] if shared else None
            shared_members = tuple(ranked[offset + 1:offset + 1 + shared]) if shared else ()
            offset += 1 + shared if shared else 0
            for index in range(count):
                # Giữ nguyên thứ tự/mã L1 cũ; các loại khác có miền HMAC riêng.
                size_key = (index,) if item.count_key == "L1_hui_thuong" else (item.count_key, index)
                size = item.members_min + int(world.ids.ref("rotation-size", *size_key)[3:], 16) % (
                    item.members_max - item.members_min + 1)
                if shared:
                    members = shared_members + tuple(ranked[offset:offset + size - shared])
                    offset += size - shared
                else:
                    host, *assigned = ranked[offset:offset + size + 1]
                    members = tuple(assigned)
                    offset += size + 1
                key = index if item.count_key == "L1_hui_thuong" else f"{item.count_key}/{index}"
                self._plans.append(_Plan(item, key, host, members, horizon // size))
        self._accounts: dict[str, list[_Plan]] = {}
        for plan in self._plans:
            for i in plan.members:
                self._accounts.setdefault(world.residents[i].account, []).append(plan)
        if any(sum(p.policy.stake * min(reserve_periods, len(p.members) * p.cycles) for p in plans)
               > world.policy.income_min for plans in self._accounts.values()):
            raise ValueError("income cadence, stake or horizon cannot support rotations")
        fund = getattr(world, "_fund_background", None)
        self.groups = fund.ops if fund is not None else GroupOperations(world.ops)
        self._previous_available = world.available_balance
        world.available_balance = self.available
        world._rotation_background = self
        baseline = parse_time(world.policy.baseline_start)
        for index, plan in enumerate(self._plans):
            for cycle in range(plan.cycles):
                at = baseline + cycle * len(plan.members) * WEEK + plan.policy.due_day * DAY
                world.schedule.schedule(at, world.ids.ref("rotation-start", plan.key, cycle),
                                        lambda index=index, cycle=cycle: self._start(index, cycle))

    def available(self, account: str) -> int:
        value = min(self._previous_available(account), self.groups.available(account))
        reserve = sum(min(self._reserve_periods, p.remaining) * p.policy.stake
                      for p in self._accounts.get(account, ()))
        return max(0, value - reserve)

    def _start(self, index: int, cycle: int) -> None:
        if cycle in self._plans[index].rings:
            return
        world, plan = self.world, self._plans[index]
        plan.rings[cycle] = RotatingGroup(
            world.schedule, self.groups, key=f"rotation/{plan.key}/{cycle}", treasurer=world.residents[plan.host],
            members=tuple(world.residents[i] for i in plan.members), stake=plan.policy.stake,
            start=world.schedule.clock.now_us(), interval=WEEK, bid_max=plan.policy.bid_max)
