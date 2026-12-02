"""Thao tác quỹ nội bộ dùng chung; chưa phải lịch hụi hay API thế giới (10.S1–S4).

Không tạo tiền/tài khoản, không phát sự kiện suy ra. Số dư quỹ là trạng thái nguồn
theo các khoản chuyển đã được Ledger chấp nhận; không phải tiền cộng ngoài sổ.
"""

from dataclasses import dataclass

from .operations import Operations


@dataclass
class _Pool:
    treasurer: str
    members: tuple[str, ...]
    balance: int = 0


class GroupOperations:
    """Một đối tượng cho mỗi Operations; caller phải dùng available() khi chi sinh hoạt.

    Người giữ quỹ nằm ngoài danh sách người góp. Người nhận có thể là thành viên
    (lĩnh hụi) hoặc người ngoài (chi mục đích chung). Quy tắc chọn người và lịch
    là việc của bộ dựng nhóm, không phải kết luận hợp pháp của lớp này.

    Caller mở phiên, điều khiển thời gian và giữ một GroupOperations cho mỗi
    Operations. Không hỗ trợ tự khôi phục quỹ sau refund/correction ngoài lớp
    này hoặc sau khi khởi động lại; không xuất trạng thái quỹ qua API người xem.
    """

    def __init__(self, ops: Operations):
        self.ops = ops
        self._pools: dict[str, _Pool] = {}
        self._done: dict[str, tuple[tuple, str]] = {}

    def create(self, key: str, treasurer: str, members: tuple[str, ...]) -> str:
        if not isinstance(key, str) or not key:
            raise ValueError("pool key must be non-empty")
        if (not isinstance(members, tuple) or not members or len(set(members)) != len(members)
                or treasurer in members):
            raise ValueError("unique members must exclude treasurer")
        for account in (treasurer, *members):
            self.ops.balance(account)  # Chỉ dùng tài khoản nguồn đã có.
        ref = self.ops.ids.ref("group-pool", key)
        old = self._pools.get(ref)
        if old is not None:
            if (old.treasurer, old.members) != (treasurer, members):
                raise ValueError("pool already exists with different inputs")
        else:
            self._pools[ref] = _Pool(treasurer, members)
        return ref

    def balance(self, pool: str) -> int:
        return self._pools[pool].balance

    def available(self, account: str) -> int:
        reserved = sum(p.balance for p in self._pools.values() if p.treasurer == account)
        value = self.ops.balance(account) - reserved
        if value < 0:
            raise ValueError("reserved pool funds were spent outside group operations")
        return value

    def _retry(self, key: str, values: tuple) -> tuple[str, str | None]:
        if not isinstance(key, str) or not key:
            raise ValueError("payment key must be non-empty")
        ref = self.ops.ids.ref("group-payment", key)
        if old := self._done.get(ref):
            if old[0] != values:
                raise ValueError("payment already exists with different inputs")
            return ref, old[1]
        return ref, None

    def _move(self, ref: str, values: tuple, source: str, target: str, amount: int) -> str:
        transfer = self.ops.transfer(ref, source, target, amount)
        # Không cập nhật trạng thái trước khi append đã thành công.
        self._done[ref] = (values, transfer)
        return transfer

    def contribute(self, key: str, pool: str, member: str, amount: int) -> str:
        if type(amount) is not int or amount <= 0:
            raise ValueError("amount must be a positive integer")
        state = self._pools[pool]
        if member not in state.members:
            raise ValueError("contributor is not a member")
        values = ("contribute", pool, member, amount)
        ref, old = self._retry(key, values)
        if old is not None:
            return old
        self.available(state.treasurer)
        if self.available(member) < amount:
            raise ValueError("insufficient unreserved funds")
        result = self._move(ref, values, member, state.treasurer, amount)
        state.balance += amount
        return result

    def pay(self, key: str, pool: str, recipient: str, amount: int) -> str:
        if type(amount) is not int or amount <= 0:
            raise ValueError("amount must be a positive integer")
        state = self._pools[pool]
        if recipient == state.treasurer:
            raise ValueError("recipient must differ from treasurer")
        self.ops.balance(recipient)
        values = ("pay", pool, recipient, amount)
        ref, old = self._retry(key, values)
        if old is not None:
            return old
        self.available(state.treasurer)
        if state.balance < amount:
            raise ValueError("insufficient pool funds")
        result = self._move(ref, values, state.treasurer, recipient, amount)
        state.balance -= amount
        return result
