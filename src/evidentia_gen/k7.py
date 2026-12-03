"""Dòng tiền K7 "Ponzi trả lãi qua nhà cung cấp giả" trên chủ thể có sẵn trong nền; không suy ra cảnh báo hoặc
xuất đáp án.

Người nạp nạp cho người điều hành; người điều hành chuyển phần lớn số nạp tới một shop đã đăng ký; shop đó trả
lãi cho người nạp. Mọi người đều có đời sống nền (10.S3); mọi khoản tiền đi qua thao tác chung (10.S1).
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
class K7Policy:
    version: int
    supplier_share: Fraction
    initial_depositors: int
    growth: Fraction
    interest: Fraction
    deposit_min: int
    deposit_max: int
    deposit_step: int
    deposit_day: int
    forward_day: int
    payout_day: int

    def __post_init__(self):
        for name in ("version", "initial_depositors", "deposit_min", "deposit_max", "deposit_step", "deposit_day",
                     "forward_day", "payout_day"):
            if type(getattr(self, name)) is not int or getattr(self, name) <= 0:
                raise ValueError("K7 parameters must be positive integers")
        if self.version != 1 or self.deposit_min > self.deposit_max:
            raise ValueError("unsupported K7 policy")
        if not self.deposit_day < self.forward_day < self.payout_day < 7:
            raise ValueError("K7 must deposit, forward and pay out inside the week")
        for name in ("supplier_share", "growth", "interest"):
            if not isinstance(getattr(self, name), Fraction):
                raise TypeError("K7 ratios must be Fraction values")
        if not (0 < self.supplier_share <= 1 and self.growth >= 0 and 0 < self.interest < 1):
            raise ValueError("K7 supplier share in (0, 1], growth non-negative, interest in (0, 1)")


def load_k7_policy(specification: str | Path) -> K7Policy:
    source = yaml.safe_load(Path(specification).read_text(encoding="utf-8"))
    if not isinstance(source, dict) or type(source.get("version")) is not int or source["version"] != 1:
        raise ValueError("unsupported scenario specification")
    scenarios = source.get("scenarios")
    entry = scenarios.get("K7") if isinstance(scenarios, dict) else None
    ops = entry.get("ops") if isinstance(entry, dict) else None
    # Đặc tả dùng văn xuôi. Đọc số tại nguồn và từ chối câu đã đổi, không âm thầm dùng số cũ.
    match = re.fullmatch(r"(\d+)% tiền ra tới 'nhà cung cấp' có đăng ký; nhà cung cấp trả lãi cho người nạp",
                         ops if isinstance(ops, str) else "")
    if match is None:
        raise ValueError("unsupported K7 ops; review changed specification")
    data = yaml.safe_load(files(__package__).joinpath("k7.yaml").read_text(encoding="utf-8"))
    ratios = {k: Fraction(data.pop(k)) for k in ("growth", "interest")}
    return K7Policy(**data, **ratios, supplier_share=Fraction(int(match.group(1)), 100))


@dataclass(frozen=True, slots=True)
class Holder:
    """Một chủ thể trong ca, bằng mã thật trong sổ."""

    party_id: str
    account_id: str


@dataclass(frozen=True, slots=True)
class K7SourceSnapshot:
    """Bản chụp chỉ đọc, bất biến của K7Source cho bộ xuất đáp án; mọi mã là mã thật đã ghi trong sổ.

    Nhà cung cấp là tổ chức: `supplier.account_id` là tài khoản thanh toán merchant mà nó nhận tiền và trả lãi,
    `supplier_merchant_id` là merchant đã đăng ký trên tài khoản đó. Các map chuyển khoản chỉ có kỳ đã thực sự có
    tiền chuyển; khóa trong mỗi kỳ là mã tài khoản của người nạp hay người nhận lãi.
    """

    key: str
    starts_at: int
    operator: Holder
    supplier: Holder
    supplier_merchant_id: str | None          # None khi nền chưa mở merchant cho shop (chụp trước advance)
    cohorts: tuple[tuple[Holder, ...], ...]
    deposit_transfers: Mapping[int, Mapping[str, str]]
    forward_transfers: Mapping[int, str]
    interest_transfers: Mapping[int, Mapping[str, str]]


def _frozen(done: dict) -> Mapping:
    return MappingProxyType({k: MappingProxyType(dict(sorted(v.items()))) if isinstance(v, dict) else v
                             for k, v in sorted(done.items()) if v})


class K7Source:
    """Gắn trước advance; cùng phiên nguồn, không phải Generator hoặc nghiệm thu K7.

    Người điều hành là một cá nhân chọn HMAC; nhà cung cấp là một shop của nền (có merchant và hồ sơ ngành nghề đã
    xác minh lúc mở). Người nạp là các cá nhân khác, mỗi người nạp một lần, số người mới tăng dần mỗi kỳ. Từ kỳ
    sau kỳ nạp, mỗi kỳ nhà cung cấp trả lãi trên gốc cho người nạp. Kỳ k bắt đầu ở scenario_start + (k - 1) tuần,
    như K1.
    """

    def __init__(self, world: BackgroundPopulation, policy: K7Policy, *, key: str):
        if not isinstance(key, str) or not key:
            raise ValueError("source key must be non-empty")
        if world.schedule.clock.now_us() != world.policy.setup_start:
            raise ValueError("K7 must attach before background advance")
        if world.layout is None or not world.layout.shops:
            raise ValueError("K7 needs a composed population with a shop")
        if getattr(world, "_k7_source", None) is not None:
            raise ValueError("K7 source already installed")
        periods = world.policy.scenario_weeks
        self.world, self.policy, self._key = world, policy, key
        self.supplier = min(world.layout.shops, key=lambda s: world.ids.ref("source-assignment", key, "s", s))
        ranked = sorted(world.layout.individuals, key=lambda i: world.ids.ref("source-assignment", key, i))
        counts = []
        for period in range(periods):
            value = policy.initial_depositors * (1 + policy.growth) ** period
            counts.append(-(-value.numerator // value.denominator))
        if len(ranked) < 1 + sum(counts):
            raise ValueError("not enough existing individuals for K7")
        self.operator = ranked[0]
        self.cohorts: list[tuple[int, ...]] = []
        offset = 1
        for count in counts:
            self.cohorts.append(tuple(ranked[offset:offset + count]))
            offset += count
        self._deposits: dict[int, dict[str, str]] = {}
        self._forwards: dict[int, str] = {}
        self._interest: dict[int, dict[str, str]] = {}
        world._k7_source = self
        for index in range(periods):
            week = world.policy.scenario_start + index * WEEK
            for day, step, domain in ((policy.deposit_day, self._deposit, "source-intake"),
                                      (policy.forward_day, self._forward, "source-forward"),
                                      (policy.payout_day, self._payout, "source-payout")):
                world.schedule.schedule(week + day * DAY, world.ids.ref(domain, key, index),
                                        lambda index=index, step=step: step(index))

    # ----- what happened, read back from the amounts the source fixed -----

    def _amount(self, op: str) -> int:
        return self.world._expense_amounts.get(f"{self._key}/{op}", 0)

    def wanted(self, depositor: int) -> int:
        p = self.policy
        steps = (p.deposit_max - p.deposit_min) // p.deposit_step
        digest = self.world.ids.ref("source-deposit", self._key, depositor).removeprefix("id:")
        return p.deposit_min + int(digest, 16) % (steps + 1) * p.deposit_step

    def principal(self, index: int, depositor: int) -> int:
        return self._amount(f"in/{index}/{depositor}")

    def deposited(self, index: int) -> int:
        return sum(self.principal(index, i) for i in self.cohorts[index])

    def forwarded(self, index: int) -> int:
        return self._amount(f"forward/{index}")

    def interest_due(self, depositor_index: int, depositor: int) -> int:
        """Interest per period on what this depositor put in during period depositor_index."""
        return int(self.principal(depositor_index, depositor) * self.policy.interest)

    def paid(self, index: int, depositor: int) -> int:
        return self._amount(f"out/{index}/{depositor}")

    # ----- the scheduled steps -----

    def _send(self, key: str, i: int, target: str, desired: int) -> str | None:
        """Như BackgroundPopulation._spend (số chốt ở lần thử đầu, chặn ở số dư), nhưng trả mã chuyển khoản."""
        world, resident = self.world, self.world.residents[i]
        amount = world._expense_amount(key, i, desired)
        if not amount:
            return None
        world.ops.session(key, resident.account, resident.device, f"resident/{i}")
        return world.ops.transfer(key, resident.account, target, amount)

    def _deposit(self, index: int) -> None:
        world, to = self.world, self.world.residents[self.operator].account
        done = self._deposits.setdefault(index, {})
        for i in self.cohorts[index]:
            if t := self._send(f"{self._key}/in/{index}/{i}", i, to, self.wanted(i)):
                done[world.residents[i].account] = t

    def _forward(self, index: int) -> None:
        world = self.world
        want = int(self.deposited(index) * self.policy.supplier_share)
        if t := self._send(f"{self._key}/forward/{index}", self.operator, world.residents[self.supplier].account,
                           want):
            self._forwards[index] = t

    def _payout(self, index: int) -> None:
        world = self.world
        done = self._interest.setdefault(index, {})
        for k in range(index):
            for i in self.cohorts[k]:
                due = self.interest_due(k, i)
                if due and (t := self._send(f"{self._key}/out/{index}/{i}", self.supplier,
                                            world.residents[i].account, due)):
                    done[world.residents[i].account] = t

    def snapshot(self) -> K7SourceSnapshot:
        """Bản chụp các vai và các chuyển khoản đã thực sự ghi tới lúc gọi; không đoán trước mã nào."""
        world = self.world

        def holder(i: int) -> Holder:
            return Holder(world.residents[i].party, world.residents[i].account)

        supplier = holder(self.supplier)
        merchant = next((e["payload"]["merchant_id"] for e in world.ops.writer.ledger.scan(type_="MerchantOnboarded")
                         if e["payload"]["settlement_account_id"] == supplier.account_id), None)
        return K7SourceSnapshot(
            key=self._key, starts_at=world.policy.scenario_start, operator=holder(self.operator), supplier=supplier,
            supplier_merchant_id=merchant, cohorts=tuple(tuple(holder(i) for i in c) for c in self.cohorts),
            deposit_transfers=_frozen(self._deposits), forward_transfers=_frozen(self._forwards),
            interest_transfers=_frozen(self._interest))
