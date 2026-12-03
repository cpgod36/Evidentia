"""Dòng tiền K6 "gom rồi đẩy" trên một cá nhân có sẵn trong nền; không suy ra cảnh báo hoặc xuất đáp án.

Mỗi kỳ, một số người lạ, mỗi người trả cho người gom đúng một lần; trong cùng kỳ, phần lớn số đã gom ra tiền mặt
hoặc ra ngoài mạng. Người gom và người trả đều là chủ thể đã có đời sống nền (10.S3); mọi khoản tiền đi qua thao
tác chung của nguồn (10.S1).
"""

import re
from dataclasses import dataclass
from fractions import Fraction
from importlib.resources import files
from pathlib import Path

import yaml

from .background import DAY, WEEK, BackgroundPopulation

HOUR = DAY // 24


@dataclass(frozen=True)
class K6Policy:
    version: int
    payers_min: int
    payers_max: int
    out_share: Fraction
    amount_min: int
    amount_max: int
    amount_step: int
    plan_hour: int
    collect_last_day: int
    drain_day: int
    cash_share: Fraction
    destinations: int

    def __post_init__(self):
        for name in ("version", "payers_min", "payers_max", "amount_min", "amount_max", "amount_step", "plan_hour",
                     "collect_last_day", "drain_day", "destinations"):
            if type(getattr(self, name)) is not int or getattr(self, name) <= 0:
                raise ValueError("K6 parameters must be positive integers")
        if self.version != 1 or self.payers_min > self.payers_max or self.amount_min > self.amount_max:
            raise ValueError("unsupported K6 policy")
        if not (self.plan_hour < 24 and self.collect_last_day < self.drain_day < 7):
            raise ValueError("K6 must plan, collect and drain inside the week")
        for name in ("out_share", "cash_share"):
            value = getattr(self, name)
            if not isinstance(value, Fraction) or not 0 <= value <= 1:
                raise ValueError("K6 ratios must be Fraction values in [0, 1]")


def load_k6_policy(specification: str | Path) -> K6Policy:
    source = yaml.safe_load(Path(specification).read_text(encoding="utf-8"))
    if not isinstance(source, dict) or type(source.get("version")) is not int or source["version"] != 1:
        raise ValueError("unsupported scenario specification")
    scenarios = source.get("scenarios")
    entry = scenarios.get("K6") if isinstance(scenarios, dict) else None
    ops = entry.get("ops") if isinstance(entry, dict) else None
    # Đặc tả dùng văn xuôi. Đọc số tại nguồn và từ chối câu đã đổi, không âm thầm dùng số cũ.
    match = re.fullmatch(r"(\d+)–(\d+) người lạ mỗi kỳ, trả một lần; (\d+)% ra tiền mặt hay ngoài mạng cùng kỳ",
                         ops if isinstance(ops, str) else "")
    if match is None:
        raise ValueError("unsupported K6 ops; review changed specification")
    low, high, out = map(int, match.groups())
    data = yaml.safe_load(files(__package__).joinpath("k6.yaml").read_text(encoding="utf-8"))
    data["cash_share"] = Fraction(data["cash_share"])
    return K6Policy(**data, payers_min=low, payers_max=high, out_share=Fraction(out, 100))


class K6Source:
    """Gắn trước advance; cùng phiên nguồn, không phải Generator hoặc nghiệm thu K6.

    Người gom là một cá nhân chọn HMAC. Đầu mỗi kỳ, nguồn chọn người trả của kỳ trong các cá nhân chưa trả lần
    nào và chưa từng chuyển tiền qua lại với người gom tới lúc đó ("người lạ"), theo thứ tự HMAC. Kỳ k bắt đầu ở
    scenario_start + (k - 1) tuần, như K1.
    """

    def __init__(self, world: BackgroundPopulation, policy: K6Policy, *, key: str):
        if not isinstance(key, str) or not key:
            raise ValueError("source key must be non-empty")
        if world.schedule.clock.now_us() != world.policy.setup_start:
            raise ValueError("K6 must attach before background advance")
        if world.layout is None:
            raise ValueError("K6 needs a composed population")
        if getattr(world, "_k6_source", None) is not None:
            raise ValueError("K6 source already installed")
        periods = world.policy.scenario_weeks
        ranked = sorted(world.layout.individuals, key=lambda i: world.ids.ref("source-assignment", key, i))
        if len(ranked) < 1 + policy.payers_max * periods:
            raise ValueError("not enough existing individuals for K6")
        self.world, self.policy, self._key = world, policy, key
        self.collector = ranked[0]
        self._candidates = ranked[1:]
        self.payers: list[tuple[int, ...]] = []           # by period, as chosen at the period's start
        self._paid: set[int] = set()
        world._k6_source = self
        for index in range(periods):
            week = world.policy.scenario_start + index * WEEK
            world.schedule.schedule(week + policy.plan_hour * HOUR, world.ids.ref("source-plan", key, index),
                                    lambda index=index: self._plan(index))
            world.schedule.schedule(week + policy.drain_day * DAY, world.ids.ref("source-out", key, index),
                                    lambda index=index: self._drain(index))

    # ----- what happened, read back from the amounts the source fixed -----

    def _amount(self, op: str) -> int:
        return self.world._expense_amounts.get(f"{self._key}/{op}", 0)

    def collected(self, index: int) -> int:
        return sum(self._amount(f"in/{index}/{i}") for i in self.payers[index]) if index < len(self.payers) else 0

    def drained(self, index: int) -> tuple[int, int]:
        """(cash, outside the network) that left in period index."""
        outside = sum(self._amount(f"out/{index}/{d}") for d in range(self.policy.destinations))
        return self._amount(f"cash/{index}"), outside

    def count(self, index: int) -> int:
        p = self.policy
        digest = self.world.ids.ref("source-count", self._key, index).removeprefix("id:")
        return p.payers_min + int(digest, 16) % (p.payers_max - p.payers_min + 1)

    def amount(self, payer: int) -> int:
        p = self.policy
        steps = (p.amount_max - p.amount_min) // p.amount_step
        digest = self.world.ids.ref("source-amount", self._key, payer).removeprefix("id:")
        return p.amount_min + int(digest, 16) % (steps + 1) * p.amount_step

    def _known(self) -> set[str]:
        """Accounts that moved money to or from the collector so far, in the source's own records."""
        mine = self.world.residents[self.collector].account
        out = set()
        for m in self.world.ops._movements.values():
            if m.from_ref == mine:
                out.add(m.to_ref)
            elif m.to_ref == mine:
                out.add(m.from_ref)
        return out

    # ----- the scheduled steps -----

    def _plan(self, index: int) -> None:
        if index < len(self.payers):
            return                                          # a retry after the plan was made
        world, known = self.world, self._known()
        chosen = tuple(i for i in self._candidates
                       if i not in self._paid and world.residents[i].account not in known)[:self.count(index)]
        self.payers.append(chosen)
        self._paid |= set(chosen)
        week = world.policy.scenario_start + index * WEEK
        first = week + (self.policy.plan_hour + 1) * HOUR
        span = week + (self.policy.collect_last_day + 1) * DAY - first
        to = world.residents[self.collector].account
        for i in chosen:
            digest = world.ids.ref("source-time", self._key, index, i).removeprefix("id:")
            world.schedule.schedule(first + int(digest, 16) % span, world.ids.ref("source-in", self._key, index, i),
                                    lambda index=index, i=i: world._spend(f"{self._key}/in/{index}/{i}", i, to,
                                                                          self.amount(i)))

    def _drain(self, index: int) -> None:
        world, p = self.world, self.policy
        total = int(self.collected(index) * p.out_share)
        cash = int(total * p.cash_share)
        world._spend(f"{self._key}/cash/{index}", self.collector, world._clearing, cash, rail="cash")
        rest = total - cash
        parts = [rest // p.destinations + (d < rest % p.destinations) for d in range(p.destinations)]
        resident = world.residents[self.collector]
        for d, want in enumerate(parts):
            key = f"{self._key}/out/{index}/{d}"
            amount = world._expense_amount(key, self.collector, want)
            if amount:
                world.ops.session(key, resident.account, resident.device, f"resident/{self.collector}")
                world.ops.pay_external(key, resident.account, amount, clearing=world._clearing,
                                       external_key=f"{self._key}/elsewhere/{d}")
