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
    start_week: int
    collect_day: int
    pay_day: int
    pay_period_weeks: int
    recipient_orgs_min: int
    recipient_orgs_max: int
    prior_tie_numerator: int
    prior_tie_denominator: int
    prior_transfer_amount: int
    prior_transfer_rounds: int

    def __post_init__(self):
        for field in fields(self):
            if field.type is int and (type(getattr(self, field.name)) is not int or getattr(self, field.name) <= 0):
                raise ValueError("fund parameters must be positive integers")
        if self.version != 2 or not isinstance(self.count_key, str) or not self.count_key:
            raise ValueError("unsupported fund policy")
        if self.members_min < 2 or self.members_max < self.members_min or not self.collect_day < self.pay_day < 7:
            raise ValueError("invalid member range or weekly timing")
        if self.recipient_orgs_max < self.recipient_orgs_min or self.recipient_orgs_max > 3:
            raise ValueError("verified organization recipient count must be within 1..3")
        if (
            self.prior_tie_numerator > self.prior_tie_denominator
            or 2 * self.prior_tie_numerator < self.prior_tie_denominator
        ):
            raise ValueError("prior tie share must be in [0.5, 1]")
        if self.prior_transfer_rounds > self.start_week:
            raise ValueError("prior transfers must fit before fund start_week")


def load_fund_policy() -> FundPolicy:
    return FundPolicy(**yaml.safe_load(files(__package__).joinpath("funds.yaml").read_text(encoding="utf-8")))


@dataclass(frozen=True)
class _Fund:
    pool: str
    host: int
    members: tuple[int, ...]
    recipients: tuple[int, ...]
    prior_pairs: tuple[tuple[int, int], ...]


def _prior_pairs(members: tuple[int, ...], policy: FundPolicy) -> tuple[tuple[int, int], ...]:
    target = (
        len(members) * policy.prior_tie_numerator + policy.prior_tie_denominator - 1
    ) // policy.prior_tie_denominator
    target = max(min(len(members), 2), min(len(members), target))
    pairs = [(members[i], members[i + 1]) for i in range(0, target - 1, 2)]
    if target % 2 == 1:
        pairs.append((members[target - 2], members[target - 1]))
    return tuple(pairs)


class FundBackground:
    """Gắn một lần trước advance; mọi thành viên/vai chỉ là trạng thái nguồn nội bộ.

    Không thêm khách, không bịa thiết bị chung. Trước kỳ quỹ đầu, thành viên có
    chuyển tiền qua lại thật trong giai đoạn nền; quỹ chi tới 1–3 tổ chức đã
    xác minh sẵn có trong nền.
    """

    def __init__(self, world: BackgroundPopulation, policy: FundPolicy):
        if world.layout is None or world.schedule.clock.now_us() != world.policy.setup_start:
            raise ValueError("funds require composed world before advance")
        if getattr(world, "_fund_background", None) is not None:
            raise ValueError("fund background already installed")
        if world.policy.background_weeks < policy.start_week:
            raise ValueError("background weeks must cover fund start_week")
        count = dict(world.layout.composition.groups).get(policy.count_key)
        if count is None:
            raise ValueError("composition does not declare fund count")
        if count and len(world.layout.individuals) < policy.members_max + 1:
            raise ValueError("not enough individuals for members and host")
        if count and len(world._businesses) < policy.recipient_orgs_min:
            raise ValueError("not enough verified organizations for fund recipients")
        self.world, self.policy = world, policy
        self.ops = GroupOperations(world.ops)
        self._amounts: dict[str, int] = {}
        self._funds: list[_Fund] = []
        businesses = world._businesses
        for index in range(count):
            size = policy.members_min + int(world.ids.ref("fund-size", index)[3:], 16) % (
                policy.members_max - policy.members_min + 1)
            host, *members = world.layout.select_members(size + 1, f"fund/{index}")
            org_max = min(policy.recipient_orgs_max, len(businesses))
            org_min = min(policy.recipient_orgs_min, org_max)
            org_count = org_min + int(world.ids.ref("fund-org-count", index)[3:], 16) % (org_max - org_min + 1)
            recipients = tuple(sorted(businesses, key=lambda b: world.ids.ref("fund-org", index, b))[:org_count])
            members_tuple = tuple(members)
            prior_pairs = _prior_pairs(members_tuple, policy)
            # Tài khoản chưa mở tại setup_start: tạo pool ở lần góp đầu sau onboarding.
            self._funds.append(_Fund(
                world.ids.ref("group-pool", f"fund/{index}"), host, members_tuple, recipients, prior_pairs,
            ))
        world.available_balance = self.ops.available
        world._fund_background = self
        baseline = parse_time(world.policy.baseline_start)
        for index, fund in enumerate(self._funds):
            for round_idx in range(policy.prior_transfer_rounds):
                for pair_idx, (left, right) in enumerate(fund.prior_pairs):
                    for direction, (sender, target) in ((0, (left, right)), (1, (right, left))):
                        jitter = world._number("funding-time", sender, high=world.policy.inflow_jitter_days * DAY)
                        # Đặt ngay sau giờ nhận thu nhập và trước chi tiêu tuần để có số dư thật.
                        at = baseline + round_idx * WEEK + jitter + 1 + direction
                        world.schedule.schedule(
                            at,
                            world.ids.ref("fund-prior", index, round_idx, pair_idx, direction),
                            lambda index=index, round_idx=round_idx, pair_idx=pair_idx,
                            direction=direction, sender=sender, target=target: self._prior_transfer(
                                index, round_idx, pair_idx, direction, sender, target),
                        )
        for week in range(policy.start_week, world.policy.background_weeks + world.policy.scenario_weeks):
            for index in range(count):
                world.schedule.schedule(baseline + week * WEEK + policy.collect_day * DAY,
                                        world.ids.ref("fund-collect", index, week),
                                        lambda index=index, week=week: self._collect(index, week))
                if (week - policy.start_week + 1) % policy.pay_period_weeks == 0:
                    world.schedule.schedule(baseline + week * WEEK + policy.pay_day * DAY,
                                            world.ids.ref("fund-pay", index, week),
                                            lambda index=index, week=week: self._pay(index, week))

    def _prior_transfer(self, index: int, round_idx: int, pair_idx: int, direction: int,
                        sender_idx: int, target_idx: int) -> None:
        key = f"fund-prior/{index}/{round_idx}/{pair_idx}/{direction}"
        sender, target = self.world.residents[sender_idx], self.world.residents[target_idx]
        if key not in self._amounts:
            self._amounts[key] = min(self.policy.prior_transfer_amount, self.ops.available(sender.account))
        amount = self._amounts[key]
        if amount:
            self.world.ops.session(key, sender.account, sender.device, f"resident/{sender_idx}")
            self.world.ops.transfer(key, sender.account, target.account, amount)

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
        total_key = f"fund-out/{index}/{week}"
        if total_key not in self._amounts:
            total = self.ops.balance(fund.pool)
            self._amounts[total_key] = total
            org_count = len(fund.recipients)
            for slot in range(org_count):
                self._amounts[f"{total_key}/{slot}"] = total // org_count + (slot < total % org_count)
        if self._amounts[total_key]:
            host = world.residents[fund.host]
            for slot, recipient in enumerate(fund.recipients):
                key = f"{total_key}/{slot}"
                amount = self._amounts[key]
                if amount:
                    world.ops.session(key, host.account, host.device, f"resident/{fund.host}")
                    self.ops.pay(key, fund.pool, world.residents[recipient].account, amount)
