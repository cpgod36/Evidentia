"""Thao tác chung cho mọi ca; chỉ ghi family world qua Ledger.append (10.S1, 10.S4)."""

from dataclasses import dataclass

from evidentia.canon import canonical, fmt_time, parse_time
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

    def append(self, events: list[tuple[str, dict]], *, occurred_at: str | int | None = None) -> list[dict]:
        # Danh mục của sổ được nạp từ YAML; không có bản sao danh sách sự kiện trong bộ sinh.
        batch = []
        if occurred_at is None:
            occurred_at = self.ledger.clock.now_us()
        if isinstance(occurred_at, str):
            occurred_at = parse_time(occurred_at)
        if type(occurred_at) is not int:
            raise TypeError("occurred_at must be a UTC string or integer microseconds")
        now = fmt_time(occurred_at)
        for name, payload in events:
            spec, _ = self.ledger.cat.spec(name)
            if spec.family != "world":
                raise ValueError("generator may only write world events")
            assertion = "observed" if "observed" in spec.assertions else "attested"
            batch.append(Submission(name, payload, now, assertion, schema_version=self.ledger.cat.version))
        return self.ledger.append(batch, self.sender)

    def correct(self, event_ref: str, payload: dict, *, reason_code: str,
                occurred_at: str | int | None = None) -> dict:
        """Ghi toàn bộ payload đúng; không tự sửa trạng thái tiền trong Operations."""
        original = self.ledger.get(event_ref)
        if original is None or original.get("locked"):
            raise ValueError("original event is unavailable")
        spec, correction = self.ledger.cat.spec(original["type"])
        if spec.family != "world":
            raise ValueError("generator may only correct world events")
        if correction:
            original = self.ledger.get(original["payload"]["corrects_id"])
            if original is None or original.get("locked"):
                raise ValueError("original event is unavailable")
        if not isinstance(payload, dict) or {"corrects_id", "correction_reason"} & payload.keys():
            raise ValueError("supply the complete base payload without correction metadata")
        for name in spec.key:
            if name in spec.fields and name in payload and payload[name] != original["payload"].get(name):
                raise ValueError("correction cannot change a natural-key payload field")
        if not isinstance(reason_code, str) or not reason_code:
            raise ValueError("correction requires a reason code")
        return self.append([(spec.name + "Corrected", {
            **payload, "corrects_id": original["id"], "correction_reason": reason_code,
        })], occurred_at=original["occurred_at"] if occurred_at is None else occurred_at)[0]


@dataclass
class _Account:
    internal: bool
    holder: str
    kind: str
    balance: int = 0
    sequence: int = 0


@dataclass
class _Movement:
    source: str
    target: str
    amount: int
    occurred_at: str
    from_ref: str
    to_ref: str
    rail: str
    completed: bool
    is_refund: bool = False
    refunded: int = 0


class Operations:
    """Trạng thái nguồn cho một sổ mới; chỉ cập nhật số dư sau khi cả lô ghi thành công."""

    def __init__(self, writer: WorldWriter, ids: SeededIds, policy: SourcePolicy):
        if writer.ledger.head()["ledger_offset"]:
            raise ValueError("operations require a new ledger")
        self.writer, self.ids, self.policy = writer, ids, policy
        self._accounts: dict[str, _Account] = {}
        self._party_kinds: dict[str, str] = {}
        self._movements: dict[str, _Movement] = {}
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

    def _record_event(self, kind: str, key: str, values: dict, event: tuple[str, dict]) -> str:
        result = self.writer.append([event])[0]["id"]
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

    def onboarding_point(self, key: str, *, kind: str = "digital", parent: str | None = None) -> str:
        values = {"kind": kind, "parent": parent}
        if old := self._existing("point", key, values):
            return old
        ref = self.ids.ref("point", key)
        return self._record("point", key, values, [("OnboardingPointRegistered", {
            "onboarding_point_id": ref, "point_kind": kind,
            **({"parent_point_id": parent} if parent is not None else {}),
        })], ref)

    def account(self, key: str, party: str, point: str, *, kind: str = "wallet", channel: str = "app") -> str:
        values = {"party": party, "point": point, "kind": kind, "channel": channel}
        if old := self._existing("account", key, values):
            return old
        if kind == "internal" and self._party_kinds.get(party) != "organization":
            raise ValueError("internal accounts require an organization party")
        ref = self.ids.ref("account", key)
        self._record("account", key, values, [("AccountOpened", {
            "account_id": ref, "account_type": kind, "holder_party_id": party,
            "currency": self.policy.currency, "opened_channel": channel, "onboarding_point_id": point,
        })], ref)
        self._accounts[ref] = _Account(internal=kind == "internal", holder=party, kind=kind)
        return ref

    def merchant(self, key: str, account: str, *, mcc: str) -> str:
        """Đăng ký merchant tổ chức; thanh toán vẫn dùng transfer chung, không có tiền riêng cho shop."""
        values = {"account": account, "mcc": mcc}
        if old := self._existing("merchant", key, values):
            return old
        state = self._accounts[account]
        if state.kind != "merchant_settlement" or self._party_kinds.get(state.holder) != "organization":
            raise ValueError("merchant requires an organization's merchant settlement account")
        ref = self.ids.ref("merchant", key)
        return self._record("merchant", key, values, [("MerchantOnboarded", {
            "merchant_id": ref, "mcc": mcc, "legal_name": self.ids.ref("legal-name", key),
            "settlement_account_id": account,
        })], ref)

    def business_profile(self, key: str, party: str, *, activity_kind: str, sales_channel: str,
                         description: str | None = None, expected_monthly_volume: int | None = None) -> str:
        """Hồ sơ tự khai ở nguồn; trả event_ref nội bộ để nguồn xác minh sau đó."""
        values = {"party": party, "activity_kind": activity_kind, "sales_channel": sales_channel,
                  "description": description, "expected_monthly_volume": expected_monthly_volume}
        if old := self._existing("business-profile", key, values):
            return old
        if party not in self._party_kinds:
            raise ValueError("business profile requires a registered source party")
        if expected_monthly_volume is not None and (
            type(expected_monthly_volume) is not int or expected_monthly_volume < 0
        ):
            raise ValueError("expected monthly volume must be a non-negative integer")
        payload = {"party_id": party, "activity_kind": activity_kind, "sales_channel": sales_channel}
        if description is not None:
            payload["description"] = description
        if expected_monthly_volume is not None:
            payload["expected_monthly_volume"] = expected_monthly_volume
        return self._record_event("business-profile", key, values, ("BusinessProfileDeclared", payload))

    def verify_business_profile(self, key: str, profile: str, *, method: str, verifier_key: str,
                                fields: list[str], result: str = "match") -> str:
        values = {"profile": profile, "method": method, "verifier_key": verifier_key,
                  "fields": fields, "result": result}
        if old := self._existing("business-verification", key, values):
            return old
        original = self.writer.ledger.get(profile)
        if original is None or original.get("locked") or original["type"] != "BusinessProfileDeclared":
            raise ValueError("verification requires an available original business declaration")
        party = original["payload"]["party_id"]
        if party not in self._party_kinds:
            raise ValueError("verification requires a registered source party")
        declaration, _ = self.writer.ledger.cat.spec(original["type"])
        if not isinstance(fields, list) or not fields or any(
            not isinstance(field, str) or field not in original["payload"] or field in declaration.key
            for field in fields
        ):
            raise ValueError("verified fields must be present non-key business fields")
        return self._record_event("business-verification", key, values, ("BusinessProfileVerified", {
            "party_id": party, "profile_ref": profile, "verification_method": method,
            "verified_by": self.ids.ref("verifier", verifier_key), "verified_fields": list(fields), "result": result,
        }))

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

    def _move(self, key: str, values: dict, source: str, target: str, amount: int, start: tuple[str, dict], *,
              complete: bool = True, reversal_of: str | None = None, reason_code: str | None = None) -> str:
        if type(complete) is not bool:
            raise TypeError("complete must be a boolean")
        if old := self._existing("movement", key, values):
            return old
        ref = self.ids.ref("transfer", key)
        postings = self._postings(ref, source, target, amount)
        occurred_at = fmt_time(self.writer.ledger.clock.now_us())
        events = [start]
        if complete:
            events.append(("TransferCompleted", {"transfer_id": ref, "completed_at": occurred_at}))
        events.extend(postings)
        if reversal_of is not None:
            events.append(("TransferReversed", {
                "transfer_id": reversal_of, "reversal_transfer_id": ref, "reason_code": reason_code,
            }))
        self._record("movement", key, values, events, ref)
        self._accounts[source].balance -= amount
        self._accounts[target].balance += amount
        self._accounts[source].sequence += 1
        self._accounts[target].sequence += 1
        p = start[1]
        self._movements[ref] = _Movement(
            source, target, amount, occurred_at,
            p["from_ref"] if start[0] == "TransferInitiated" else p["from_external_account"],
            p["to_ref"] if start[0] == "TransferInitiated" else p["to_account_id"],
            p.get("rail", "interbank_fast"), complete, is_refund=reversal_of is not None,
        )
        return ref

    def transfer(self, key: str, source: str, target: str, amount: int, *, rail: str = "internal",
                 complete: bool = True) -> str:
        values = {"source": source, "target": target, "amount": amount, "rail": rail, "complete": complete}
        ref = self.ids.ref("transfer", key)
        return self._move(key, values, source, target, amount, ("TransferInitiated", {
            "transfer_id": ref, "end_to_end_id": self.ids.ref("end_to_end", key),
            "rail": rail, "from_ref": source, "to_ref": target, "amount": amount, "currency": self.policy.currency,
        }), complete=complete)

    def deposit(self, key: str, account: str, amount: int, *, clearing: str, external_key: str,
                complete: bool = True) -> str:
        if not self._accounts[clearing].internal:
            raise ValueError("deposit requires an internal clearing account")
        values = {"account": account, "amount": amount, "clearing": clearing,
                  "external_key": external_key, "complete": complete}
        ref = self.ids.ref("transfer", key)
        return self._move(key, values, clearing, account, amount, ("InboundTransferReceived", {
            "transfer_id": ref, "end_to_end_id": self.ids.ref("end_to_end", key), "to_account_id": account,
            "amount": amount, "currency": self.policy.currency,
            "from_external_account": self.ids.ref("external", external_key),
            "from_institution": self.ids.ref("institution", external_key),
        }), complete=complete)

    def pay_external(self, key: str, account: str, amount: int, *, clearing: str, external_key: str) -> str:
        """Chi tới đối tác ngoài; bút toán đối ứng vẫn ở tài khoản internal của tổ chức."""
        if not self._accounts[clearing].internal:
            raise ValueError("external payment requires an internal clearing account")
        values = {"account": account, "amount": amount, "clearing": clearing, "external_key": external_key}
        ref = self.ids.ref("transfer", key)
        return self._move(key, values, account, clearing, amount, ("TransferInitiated", {
            "transfer_id": ref, "end_to_end_id": self.ids.ref("end_to_end", key), "rail": "interbank_fast",
            "from_ref": account, "to_ref": self.ids.ref("external", external_key),
            "amount": amount, "currency": self.policy.currency,
        }))

    def complete(self, transfer: str) -> str:
        """Phát sự kiện hoàn tất đã xảy ra tại nguồn, có thể nhận muộn sau nhiều bút toán khác."""
        movement = self._movements[transfer]
        if not movement.completed:
            self.writer.append([("TransferCompleted", {
                "transfer_id": transfer, "completed_at": movement.occurred_at,
            })], occurred_at=movement.occurred_at)
            movement.completed = True
        return transfer

    def refund(self, key: str, transfer: str, amount: int | None = None, *, reason_code: str) -> str:
        """Hoàn một phần hoặc toàn bộ số còn lại; giao dịch đảo và liên kết cùng một lô."""
        values = {"original": transfer, "amount": amount, "reason_code": reason_code}
        if old := self._existing("movement", key, values):
            return old
        original = self._movements[transfer]
        if not original.completed or original.is_refund:
            raise ValueError("refund requires a completed original movement, not another refund")
        if not isinstance(reason_code, str) or not reason_code:
            raise ValueError("refund requires a reason code")
        remaining = original.amount - original.refunded
        resolved = remaining if amount is None else amount
        if type(resolved) is not int or not 0 < resolved <= remaining:
            raise ValueError("refund amount must be positive and within the remaining original amount")
        ref = self.ids.ref("transfer", key)
        self._move(key, values, original.target, original.source, resolved, ("TransferInitiated", {
            "transfer_id": ref, "end_to_end_id": self.ids.ref("end_to_end", key), "rail": original.rail,
            "from_ref": original.to_ref, "to_ref": original.from_ref, "amount": resolved,
            "currency": self.policy.currency,
        }), reversal_of=transfer, reason_code=reason_code)
        original.refunded += resolved
        return ref
