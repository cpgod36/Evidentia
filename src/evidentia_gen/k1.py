"""Dòng tiền K1 từ dân số/thu nhập nền; không suy ra cảnh báo hoặc xuất đáp án."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from importlib.resources import files
from pathlib import Path
from types import MappingProxyType

import yaml

from .background import DAY, WEEK, BackgroundPopulation
from .groups import GroupOperations


@dataclass(frozen=True)
class K1Policy:
    version: int
    initial_payers: int
    principal: int
    collect_day: int
    payout_day: int
    interest: Fraction
    growth: Fraction
    collapse_period: int

    def __post_init__(self):
        for name in ("version", "initial_payers", "principal", "collect_day", "payout_day", "collapse_period"):
            if type(getattr(self, name)) is not int or getattr(self, name) <= 0:
                raise ValueError("K1 parameters must be positive integers")
        if self.version != 1 or not self.collect_day < self.payout_day < 7 or self.collapse_period < 2:
            raise ValueError("unsupported K1 policy")
        if (not isinstance(self.interest, Fraction) or not 0 < self.interest < 1
                or not isinstance(self.growth, Fraction) or self.growth <= 0):
            raise ValueError("K1 ratios must be positive Fraction values; interest below one")
        if (self.principal * self.interest).denominator != 1:
            raise ValueError("K1 interest must be a positive whole currency unit")


def load_k1_policy(specification: str | Path) -> K1Policy:
    source = yaml.safe_load(Path(specification).read_text(encoding="utf-8"))
    if not isinstance(source, dict) or type(source.get("version")) is not int or source["version"] != 1:
        raise ValueError("unsupported scenario specification")
    scenarios = source.get("scenarios")
    entry = scenarios.get("K1") if isinstance(scenarios, dict) else None
    ops = entry.get("ops") if isinstance(entry, dict) else None
    # Đặc tả hiện dùng văn xuôi. Đọc số tại nguồn và từ chối cấu trúc lạ, không âm thầm dùng số cũ.
    match = re.fullmatch(r"lãi (\d+)%/kỳ; người nạp mới tăng (\d+)%/kỳ; sụp ở kỳ (\d+)",
                         ops if isinstance(ops, str) else "")
    if match is None:
        raise ValueError("unsupported K1 ops; review changed specification")
    interest, growth, collapse = map(int, match.groups())
    data = yaml.safe_load(files(__package__).joinpath("k1.yaml").read_text(encoding="utf-8"))
    return K1Policy(**data, interest=Fraction(interest, 100), growth=Fraction(growth, 100), collapse_period=collapse)


@dataclass(frozen=True, slots=True)
class K1SourceSnapshot:
    """Bản chụp chỉ đọc bất biến của K1Source cho bộ xuất đáp án."""

    key: str
    host_index: int
    cohorts: tuple[tuple[int, ...], ...]
    collected_periods: tuple[int, ...]
    paid_periods: tuple[int, ...]
    pending_accounts: frozenset[str]
    pool_ref: str | None
    collapsed: bool
    intake_transfers: Mapping[int, Mapping[int, str]]
    payout_transfers: Mapping[int, Mapping[int, str]]


class K1Source:
    """Gắn trước advance; cùng phiên nguồn, không phải Generator hoặc nghiệm thu K1.

    Các cohort được chọn HMAC từ cá nhân có thu nhập đủ tích lũy tiền góp và
    còn sinh hoạt nền. Góp một lần, lãi tính trên gốc ban đầu, không nhập gốc.
    Từ kỳ collapse_period ngừng nhận và trả; không giả là quỹ đã mất thanh khoản.
    Caller ghép nhóm khác phải truyền cùng GroupOperations và giữ hook ngân sách.
    """

    def __init__(self, world: BackgroundPopulation, policy: K1Policy, *, key: str,
                 groups: GroupOperations | None = None):
        if not isinstance(key, str) or not key:
            raise ValueError("source key must be non-empty")
        if world.schedule.clock.now_us() != world.policy.setup_start:
            raise ValueError("K1 must attach before background advance")
        if getattr(world, "_k1_source", None) is not None:
            raise ValueError("K1 source already installed")
        if world.policy.background_weeks < 2 or policy.collect_day <= world.policy.inflow_jitter_days:
            raise ValueError("K1 requires background savings and collection after income")
        if groups is not None and groups.ops is not world.ops:
            raise ValueError("groups must use the same source operations")
        people = world.layout.individuals if world.layout is not None else world._people
        ranked = sorted(people, key=lambda i: world.ids.ref("source-assignment", key, i))
        periods = min(policy.collapse_period - 1, world.policy.scenario_weeks)
        # Làm tròn lên tăng trưởng tích lũy, không cộng dồn sai số mỗi kỳ.
        counts = []
        for period in range(periods):
            value = policy.initial_payers * (1 + policy.growth) ** period
            counts.append(-(-value.numerator // value.denominator))
        eligible = [i for i in ranked if world._weekly_income(i) * (world.policy.background_weeks - 1)
                    >= policy.principal]
        if len(eligible) < sum(counts) + 1:
            raise ValueError("not enough existing individuals with savings for K1")
        self.world, self.policy, self._key = world, policy, key
        self.groups = groups if groups is not None else GroupOperations(world.ops)
        self._host = eligible[0]
        self._cohorts: list[tuple[int, ...]] = []
        offset = 1
        for count in counts:
            self._cohorts.append(tuple(eligible[offset:offset + count]))
            offset += count
        self._pending = {world.residents[i].account for cohort in self._cohorts for i in cohort}
        self._pool: str | None = None
        self._collected: set[int] = set()
        self._paid: set[int] = set()
        self._intake_transfers: dict[int, dict[int, str]] = {}
        self._payout_transfers: dict[int, dict[int, str]] = {}
        self._collapsed = False
        self._previous_available = world.available_balance
        world.available_balance = self.available
        world._k1_source = self
        for index in range(periods):
            start = world.policy.scenario_start + index * WEEK
            world.schedule.schedule(start + policy.collect_day * DAY, world.ids.ref("source-intake", key, index),
                                    lambda index=index: self._collect(index))
            world.schedule.schedule(start + policy.payout_day * DAY, world.ids.ref("source-payout", key, index),
                                    lambda index=index: self._payout(index))
        collapse_at = world.policy.scenario_start + (policy.collapse_period - 1) * WEEK
        if collapse_at <= world.policy.end:
            world.schedule.schedule(collapse_at, world.ids.ref("source-stop", key), self._collapse)

    def available(self, account: str) -> int:
        balance = min(self._previous_available(account), self.groups.available(account))
        return max(0, balance - (self.policy.principal if account in self._pending else 0))

    def _ensure_pool(self) -> str:
        if self._pool is None:
            self._pool = self.groups.create(self._key, self.world.residents[self._host].account,
                                            tuple(self.world.residents[i].account
                                                  for cohort in self._cohorts for i in cohort))
        return self._pool

    def _collect(self, index: int) -> None:
        if self._collapsed or index in self._collected:
            return
        world, pool = self.world, self._ensure_pool()
        period_transfers = self._intake_transfers.setdefault(index, {})
        for i in self._cohorts[index]:
            member = world.residents[i]
            key = f"{self._key}/in/{index}/{i}"
            world.ops.session(key, member.account, member.device, f"resident/{i}")
            transfer_id = self.groups.contribute(key, pool, member.account, self.policy.principal)
            period_transfers[i] = transfer_id
            self._pending.discard(member.account)
        self._collected.add(index)

    def _payout(self, index: int) -> None:
        if self._collapsed or index in self._paid:
            return
        if index not in self._collected:
            raise ValueError("K1 intake must finish before payout")
        world, pool = self.world, self._ensure_pool()
        host = world.residents[self._host]
        amount = int(self.policy.principal * self.policy.interest)
        period_transfers = self._payout_transfers.setdefault(index, {})
        for cohort in self._cohorts[:index]:
            for i in cohort:
                key = f"{self._key}/out/{index}/{i}"
                world.ops.session(key, host.account, host.device, f"resident/{self._host}")
                transfer_id = self.groups.pay(key, pool, world.residents[i].account, amount)
                period_transfers[i] = transfer_id
        self._paid.add(index)

    def _collapse(self) -> None:
        self._collapsed = True

    def snapshot(self) -> K1SourceSnapshot:
        """Trả bản chụp bất biến gồm các kỳ, cohort và mã chuyển khoản thực tế đã ghi."""
        return K1SourceSnapshot(
            key=self._key,
            host_index=self._host,
            cohorts=tuple(self._cohorts),
            collected_periods=tuple(sorted(self._collected)),
            paid_periods=tuple(sorted(self._paid)),
            pending_accounts=frozenset(self._pending),
            pool_ref=self._pool,
            collapsed=self._collapsed,
            intake_transfers=MappingProxyType(
                {
                    period_idx: MappingProxyType(dict(self._intake_transfers.get(period_idx, {})))
                    for period_idx in sorted(self._collected)
                }
            ),
            payout_transfers=MappingProxyType(
                {
                    period_idx: MappingProxyType(dict(self._payout_transfers.get(period_idx, {})))
                    for period_idx in sorted(self._paid)
                }
            ),
        )
