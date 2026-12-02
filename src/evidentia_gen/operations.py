"""Thao tác chung cho mọi ca; chỉ ghi family world qua Ledger.append (10.S1, 10.S4)."""

from dataclasses import dataclass

from evidentia.canon import canonical, fmt_time
from evidentia.ledger import Identity, Ledger, Submission

from .seed import SeededIds


@dataclass(frozen=True)
class SourcePolicy:
    currency: str
    fx_source: str


class WorldWriter:
    def __init__(self, ledger: Ledger, sender: Identity):
        if ledger.ledger_kind != "synthetic":
            raise ValueError("generator requires a synthetic ledger")
        self.ledger, self.sender = ledger, sender

    def append(self, events: list[tuple[str, dict]]) -> list[dict]:
        # Danh mục của sổ được nạp từ YAML; không có bản sao danh sách sự kiện trong bộ sinh.
        batch = []
        now = fmt_time(self.ledger.clock.now_us())
        for name, payload in events:
            spec, _ = self.ledger.cat.spec(name)
            if spec.family != "world":
                raise ValueError("generator may only write world events")
            assertion = "observed" if "observed" in spec.assertions else "attested"
            batch.append(Submission(name, payload, now, assertion, schema_version=self.ledger.cat.version))
        return self.ledger.append(batch, self.sender)


@dataclass
class _Account:
    internal: bool
    balance: int = 0
    sequence: int = 0


class Operations:
    """Trạng thái nguồn cho một sổ mới; chỉ cập nhật số dư sau khi cả lô ghi thành công."""

    def __init__(self, writer: WorldWriter, ids: SeededIds, policy: SourcePolicy):
        if writer.ledger.head()["ledger_offset"]:
            raise ValueError("operations require a new ledger")
        self.writer, self.ids, self.policy = writer, ids, policy
        self._accounts: dict[str, _Account] = {}
        self._party_kinds: dict[str, str] = {}
        self._done: dict[str, tuple[bytes, str]] = {}

    def _existing(self, kind: str, key: str, values: dict) -> str | None:
        ref = self.ids.ref(kind, key)
        previous = self._done.get(ref)
        if previous and previous[0] != canonical(values):
            raise ValueError("operation key reused with different inputs")
        return previous[1] if previous else None

    def _record(self, kind: str, key: str, values: dict, events: list[tuple[str, dict]], result: str) -> str:
        self.writer.append(events)
        self._done[self.ids.ref(kind, key)] = (canonical(values), result)
        return result

    def party(self, key: str, *, kind: str = "individual") -> str:
        values = {"kind": kind}
        if old := self._existing("party", key, values):
            return old
        ref = self.ids.ref("party", key)
        self._record("party", key, values, [("PartyRegistered", {
            "party_id": ref, "party_kind": kind, "display_name": self.ids.ref("name", key),
            "phone_token": self.ids.ref("phone", key),
        })], ref)
        self._party_kinds[ref] = kind
        return ref

    def onboarding_point(self, key: str) -> str:
        if old := self._existing("point", key, {}):
            return old
        ref = self.ids.ref("point", key)
        return self._record("point", key, {}, [("OnboardingPointRegistered", {
            "onboarding_point_id": ref, "point_kind": "digital",
        })], ref)

    def account(self, key: str, party: str, point: str, *, kind: str = "wallet") -> str:
        values = {"party": party, "point": point, "kind": kind}
        if old := self._existing("account", key, values):
            return old
        if kind == "internal" and self._party_kinds.get(party) != "organization":
            raise ValueError("internal accounts require an organization party")
        ref = self.ids.ref("account", key)
        self._record("account", key, values, [("AccountOpened", {
            "account_id": ref, "account_type": kind, "holder_party_id": party,
            "currency": self.policy.currency, "opened_channel": "app", "onboarding_point_id": point,
        })], ref)
        self._accounts[ref] = _Account(internal=kind == "internal")
        return ref

    def verify(self, key: str, party: str) -> str:
        values = {"party": party}
        if old := self._existing("kyc", key, values):
            return old
        return self._record("kyc", key, values, [("KYCVerified", {
            "party_id": party, "level": "full", "method": "ekyc",
        })], party)

    def bind_device(self, key: str, account: str, device_key: str) -> str:
        values = {"account": account, "device_key": device_key}
        if old := self._existing("binding", key, values):
            return old
        ref = self.ids.ref("device", device_key)
        return self._record("binding", key, values, [("DeviceBound", {
            "account_id": account, "device_id": ref, "binding_method": "otp",
        })], ref)

    def session(self, key: str, account: str, device: str, ip_key: str) -> str:
        values = {"account": account, "device": device, "ip_key": ip_key}
        if old := self._existing("session", key, values):
            return old
        ref = self.ids.ref("session", key)
        return self._record("session", key, values, [("SessionStarted", {
            "session_id": ref, "account_id": account, "device_id": device,
            "ip_id": self.ids.ref("ip", ip_key), "auth_method": "otp",
        })], ref)

    def balance(self, account: str) -> int:
        return self._accounts[account].balance

    def _postings(self, transfer: str, source: str, target: str, amount: int) -> list[tuple[str, dict]]:
        if type(amount) is not int or amount <= 0:
            raise ValueError("amount must be a positive integer")
        if source == target:
            raise ValueError("source and target must differ")
        payer, payee = self._accounts[source], self._accounts[target]
        if not payer.internal and payer.balance < amount:
            raise ValueError("insufficient funds")
        now = fmt_time(self.writer.ledger.clock.now_us())
        return [("PostingRecorded", {
            "posting_id": self.ids.ref("posting", transfer, account), "transfer_id": transfer,
            "account_id": account, "direction": direction, "amount": amount, "currency": self.policy.currency,
            "amount_base": amount, "fx_source": self.policy.fx_source, "value_date": now[:10],
            "posting_seq": state.sequence + 1, "balance_after": state.balance + sign * amount,
        }) for account, state, direction, sign in (
            (source, payer, "debit", -1), (target, payee, "credit", 1),
        )]

    def _move(self, key: str, values: dict, source: str, target: str, amount: int, start: tuple[str, dict]) -> str:
        if old := self._existing("movement", key, values):
            return old
        ref = self.ids.ref("transfer", key)
        postings = self._postings(ref, source, target, amount)
        self._record("movement", key, values, [start, ("TransferCompleted", {
            "transfer_id": ref, "completed_at": fmt_time(self.writer.ledger.clock.now_us()),
        }), *postings], ref)
        self._accounts[source].balance -= amount
        self._accounts[target].balance += amount
        self._accounts[source].sequence += 1
        self._accounts[target].sequence += 1
        return ref

    def transfer(self, key: str, source: str, target: str, amount: int, *, rail: str = "internal") -> str:
        values = {"source": source, "target": target, "amount": amount, "rail": rail}
        ref = self.ids.ref("transfer", key)
        return self._move(key, values, source, target, amount, ("TransferInitiated", {
            "transfer_id": ref, "end_to_end_id": self.ids.ref("end_to_end", key),
            "rail": rail, "from_ref": source, "to_ref": target, "amount": amount, "currency": self.policy.currency,
        }))

    def deposit(self, key: str, account: str, amount: int, *, clearing: str, external_key: str) -> str:
        if not self._accounts[clearing].internal:
            raise ValueError("deposit requires an internal clearing account")
        values = {"account": account, "amount": amount, "clearing": clearing, "external_key": external_key}
        ref = self.ids.ref("transfer", key)
        return self._move(key, values, clearing, account, amount, ("InboundTransferReceived", {
            "transfer_id": ref, "end_to_end_id": self.ids.ref("end_to_end", key), "to_account_id": account,
            "amount": amount, "currency": self.policy.currency,
            "from_external_account": self.ids.ref("external", external_key),
            "from_institution": self.ids.ref("institution", external_key),
        }))
