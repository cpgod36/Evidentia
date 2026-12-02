"""Kịch bản K3: một dây hụi thật bỏ thăm có lãi từ dân số nền (10.S1–S4, S7–S9).

Dùng lại RotatingGroup(bid_max) và thao tác nguồn chung; không tạo tài khoản mới
và không nạp bù. Quan hệ người quen chưa được mô phỏng riêng do danh mục sự kiện
và thiết kế nền hiện tại chưa có trường hoặc sự kiện hợp đồng cho quan hệ này.
"""

import re
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

import yaml

from .background import DAY, WEEK, BackgroundPopulation, Resident
from .groups import GroupOperations
from .rotation import RotatingGroup

_DEFAULT_SPECIFICATION = Path(__file__).resolve().parents[2] / "docs" / "dac-ta" / "kich-ban.yaml"


@dataclass(frozen=True)
class K3Policy:
    version: int
    members_min: int
    members_max: int
    stake: int
    bid_max: int
    due_day: int

    def __post_init__(self):
        for name in ("version", "members_min", "members_max", "stake", "bid_max", "due_day"):
            if type(getattr(self, name)) is not int or getattr(self, name) <= 0:
                raise ValueError("k3 parameters must be positive integers")
        if self.version != 1:
            raise ValueError("unsupported k3 policy version")
        if not 2 <= self.members_min <= self.members_max:
            raise ValueError("invalid k3 member count range")
        if self.bid_max >= self.stake:
            raise ValueError("k3 bid_max must be below stake")
        if self.due_day >= 7:
            raise ValueError("invalid k3 due day")


def _parse_k3_ops(ops: str) -> tuple[int, int]:
    if not isinstance(ops, str) or not ops:
        raise ValueError("K3 ops specification must be a non-empty string")
    parts = [part.strip() for part in ops.split(";")]
    if len(parts) != 3:
        raise ValueError("K3 ops must declare circle count, auction and acquaintance clauses")
    match = re.fullmatch(r"một dây (\d+)[–-](\d+) chân", parts[0])
    if match is None or parts[1] != "bỏ thăm có lãi" or parts[2] != "người quen":
        raise ValueError("unsupported K3 ops specification")
    members_min, members_max = int(match.group(1)), int(match.group(2))
    if not 2 <= members_min <= members_max:
        raise ValueError("invalid K3 member count range")
    return members_min, members_max


def load_k3_policy(specification: str | Path = _DEFAULT_SPECIFICATION) -> K3Policy:
    spec = yaml.safe_load(Path(specification).read_text(encoding="utf-8"))
    if not isinstance(spec, dict) or type(spec.get("version")) is not int or spec["version"] != 1:
        raise ValueError("unsupported scenario specification")
    scenarios = spec.get("scenarios")
    if not isinstance(scenarios, dict) or not isinstance(scenarios.get("K3"), dict):
        raise TypeError("specification must declare scenarios.K3")
    members_min, members_max = _parse_k3_ops(scenarios["K3"].get("ops"))
    params = yaml.safe_load(files(__package__).joinpath("k3.yaml").read_text(encoding="utf-8"))
    expected = {"version", "stake", "bid_max", "due_day"}
    if not isinstance(params, dict) or set(params) != expected:
        raise ValueError("k3.yaml must declare exactly version, stake, bid_max and due_day")
    return K3Policy(
        version=params["version"],
        members_min=members_min,
        members_max=members_max,
        stake=params["stake"],
        bid_max=params["bid_max"],
        due_day=params["due_day"],
    )


class K3Scenario:
    """Một vòng hụi bỏ thăm có lãi trong pha kịch bản, gắn trước advance.

    Chọn người giữ đứng ngoài các chân và 10–15 chân từ cá nhân nền sẵn có
    theo HMAC; giữ tiền góp qua available hook mà không tạo khách hay nạp bù.
    Không co số chân khi horizon kịch bản ngắn hơn số chân.
    """

    def __init__(
        self,
        world: BackgroundPopulation,
        policy: K3Policy,
        *,
        groups: GroupOperations | None = None,
    ):
        if not isinstance(world, BackgroundPopulation):
            raise TypeError("k3 requires a BackgroundPopulation")
        if world.schedule.clock.now_us() != world.policy.setup_start:
            raise ValueError("k3 requires world before advance")
        if getattr(world, "_k3_scenario", None) is not None:
            raise ValueError("k3 scenario already installed")
        if not isinstance(policy, K3Policy):
            raise TypeError("policy must be a K3Policy")
        if policy.due_day <= world.policy.inflow_jitter_days:
            raise ValueError("income cadence, stake or horizon cannot support k3 rotation")
        pool = world.layout.individuals if world.layout is not None else world._people
        if len(pool) < 1 + policy.members_max:
            raise ValueError("not enough individuals for k3 rotation")
        existing = getattr(world, "_rotation_background", None) or getattr(world, "_fund_background", None)
        existing_groups = (
            existing.groups if hasattr(existing, "groups")
            else (existing.ops if hasattr(existing, "ops") else None)
        )
        if groups is not None:
            if not isinstance(groups, GroupOperations) or groups.ops is not world.ops:
                raise ValueError("groups must share world.ops")
            if existing_groups is not None and groups is not existing_groups:
                raise ValueError("groups must match existing world group operations")
            group_ops = groups
        else:
            group_ops = existing_groups if existing_groups is not None else GroupOperations(world.ops)
        size = policy.members_min + int(world.ids.ref("k3-size")[3:], 16) % (
            policy.members_max - policy.members_min + 1
        )
        ranked = sorted(pool, key=lambda i: world.ids.ref("k3-assignment", i))
        treasurer_idx = ranked[0]
        member_indices = tuple(ranked[1:1 + size])
        reserve_periods = max(p.period_weeks for p in world.policy.income_profiles)
        existing_rot = getattr(world, "_rotation_background", None)
        for idx in member_indices:
            account = world.residents[idx].account
            existing_reserve = (
                sum(p.policy.stake * min(reserve_periods, p.remaining)
                    for p in existing_rot._accounts.get(account, ()))
                if existing_rot is not None
                else 0
            )
            if existing_reserve + policy.stake * min(reserve_periods, size) > world.policy.income_min:
                raise ValueError("income cadence, stake or horizon cannot support k3 rotation")
        start_time = world.policy.scenario_start + policy.due_day * DAY
        start_key = world.ids.ref("k3-start")
        # Kiểm tra khóa lịch trước khi thay hook hay ghi trạng thái lên world.
        if start_key in world.schedule._keys:
            raise ValueError("k3 start key already scheduled")

        self.world = world
        self.policy = policy
        self.groups = group_ops
        self._reserve_periods = reserve_periods
        self.treasurer: Resident = world.residents[treasurer_idx]
        self.members: tuple[Resident, ...] = tuple(world.residents[i] for i in member_indices)
        self._member_accounts = frozenset(m.account for m in self.members)
        self.start_time = start_time
        self._ring: RotatingGroup | None = None
        self._previous_available = world.available_balance
        world.available_balance = self.available
        world._k3_scenario = self
        world.schedule.schedule(start_time, start_key, self._start)

    @property
    def ring(self) -> RotatingGroup | None:
        return self._ring

    @property
    def completed_rounds(self) -> int:
        return 0 if self._ring is None else self._ring.completed_rounds

    @property
    def remaining(self) -> int:
        return len(self.members) - self.completed_rounds

    def available(self, account: str) -> int:
        value = min(self._previous_available(account), self.groups.available(account))
        if account in self._member_accounts:
            reserve = min(self._reserve_periods, self.remaining) * self.policy.stake
            return max(0, value - reserve)
        return value

    def _start(self) -> None:
        if self._ring is not None:
            return
        self._ring = RotatingGroup(
            self.world.schedule,
            self.groups,
            key="k3/circle",
            treasurer=self.treasurer,
            members=self.members,
            stake=self.policy.stake,
            start=self.world.schedule.clock.now_us(),
            interval=WEEK,
            bid_max=self.policy.bid_max,
        )
