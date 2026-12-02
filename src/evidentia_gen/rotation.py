"""Một vòng góp đều/lĩnh luân phiên qua thao tác chung (10.S1–S4, S7–S8).

Thành phần nguồn nội bộ; chưa ghép vào dân số nền hoặc Generator. Không tạo
tài khoản, không cấp tiền, không viết nhãn ca và không gọi bộ phát hiện.
"""

from evidentia.canon import parse_time

from .background import Resident
from .clock import EventSchedule
from .groups import GroupOperations


class RotatingGroup:
    """Một vòng hữu hạn: mỗi chân góp stake mỗi kỳ và lĩnh một lần.

    Người giữ đứng ngoài các chân và không thu phí. Caller cấp các tài khoản,
    thiết bị đã có và dùng cùng GroupOperations cho mọi nhóm; ngân sách sinh
    hoạt phải tôn trọng available(). Chưa tự phục hồi sau khởi động lại.
    """

    def __init__(self, schedule: EventSchedule, groups: GroupOperations, *, key: str,
                 treasurer: Resident, members: tuple[Resident, ...], stake: int,
                 start: str | int, interval: int, bid_max: int = 0):
        if not isinstance(key, str) or not key:
            raise ValueError("rotation key must be non-empty")
        if type(stake) is not int or stake <= 0 or type(interval) is not int or interval <= 0:
            raise ValueError("stake and interval must be positive integers")
        if type(bid_max) is not int or not 0 <= bid_max < stake:
            raise ValueError("bid_max must be an integer below stake")
        at = parse_time(start) if isinstance(start, str) else start
        if type(at) is not int or at < schedule.clock.now_us():
            raise ValueError("start must not be in the past")
        if schedule.clock is not groups.ops.writer.ledger.clock:
            raise ValueError("schedule must use the ledger clock")
        if not isinstance(members, tuple) or len(members) < 2:
            raise ValueError("rotation requires at least two members")
        if not isinstance(treasurer, Resident) or not all(isinstance(m, Resident) for m in members):
            raise TypeError("participants must be existing residents")
        if any(not isinstance(r.device, str) or not r.device for r in (treasurer, *members)):
            raise ValueError("participants require devices")
        self._groups, self._host, self._key, self._stake = groups, treasurer, key, stake
        ids = groups.ops.ids
        self._members = tuple(sorted(members, key=lambda m: ids.ref("rotation-order", key, m.account)))
        self._pool = groups.create(key, treasurer.account, tuple(m.account for m in self._members))
        self._started: set[int] = set()
        self._completed = 0
        self._bid_max = bid_max
        self._received: set[str] = set()
        self._terms: dict[int, tuple[Resident, tuple[int, ...]]] = {}
        for index in range(len(members)):
            schedule.schedule(at + index * interval, ids.ref("rotation-round", key, index),
                              lambda index=index: self._round(index))

    @property
    def completed_rounds(self) -> int:
        return self._completed

    def _round(self, index: int) -> None:
        if index < self._completed:
            return
        if index != self._completed:
            raise ValueError("rounds must execute in order")
        if index not in self._terms:
            candidates = [m for m in self._members if m.account not in self._received]
            if self._bid_max and len(candidates) > 1:
                bids = {m.account: 1 + int(self._groups.ops.ids.ref(
                    "rotation-bid", self._key, index, m.account)[3:], 16) % self._bid_max for m in candidates}
                # Cùng giá thì giữ thứ tự HMAC đã có; không phụ thuộc thứ tự set.
                winner = max(candidates, key=lambda m: bids[m.account])
                discount = bids[winner.account]
            else:
                winner, discount = candidates[0], 0
            amounts = tuple(self._stake - discount if m != winner and m.account not in self._received
                            else self._stake for m in self._members)
            self._terms[index] = winner, amounts
        winner, amounts = self._terms[index]
        if index not in self._started:
            # Không ghi dù chỉ một phiên/khách góp nếu kỳ chưa đủ tiền.
            if any(self._groups.available(m.account) < amount for m, amount in zip(self._members, amounts)):
                raise ValueError("unfunded round; no borrowing or new members allowed")
            self._started.add(index)
        ops = self._groups.ops
        for member, amount in zip(self._members, amounts):
            key = f"{self._key}/in/{index}/{member.account}"
            ops.session(key, member.account, member.device, member.account)
            self._groups.contribute(key, self._pool, member.account, amount)
        key = f"{self._key}/out/{index}"
        ops.session(key, self._host.account, self._host.device, self._host.account)
        # Số tiền cố định, không lấy balance hiện tại: retry sau pay đã thành công vẫn cùng đầu vào.
        self._groups.pay(key, self._pool, winner.account, sum(amounts))
        self._received.add(winner.account)
        self._completed += 1
