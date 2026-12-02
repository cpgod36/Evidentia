"""A small bank for tests: writes world events through the write layer, like a source system would."""

from __future__ import annotations

from evidentia.canon import fmt_time
from evidentia.catalog import load_catalog
from evidentia.ledger import Identity, Ledger, SimClock, Submission
from evidentia.network import Cluster, Network
from evidentia.params import Params
from evidentia.world import World

from .support import T0, registry_for

CAT = load_catalog()
SYS = Identity("system", "core", "core")
DAY = 86_400


class Bank:
    def __init__(self, hours: float = 1):
        self.clock = SimClock(T0)
        self.led = Ledger(":memory:", institution_id="inst:a", ledger_kind="synthetic", clock=self.clock, catalog=CAT,
                          registry=registry_for(CAT) | {"purpose_category": {"r1", "mua_hang", "bong_da", "luong"},
                                                                 "external_event_kind": {"r1", "holiday", "payday", "match"}}, seed=b"t")
        self.hours = hours
        self.bal: dict[str, int] = {}
        self.seq: dict[str, int] = {}
        self.n = 0
        self.person("bank", kind="organization")
        self.account("acc:nostro", "bank", type_="internal")
        self.account("acc:transit", "bank", type_="internal")

    # ---------- writing ----------

    def now(self):
        return fmt_time(self.clock.now_us())

    def write(self, *events):
        subs = [Submission(t, {k: v for k, v in p.items() if v is not None}, at or self.now(), a) for t, p, a, at in events]
        return self.led.append(subs, SYS)

    def ev(self, name, payload, a="observed", at=None):
        return self.write((name, payload, a, at))[0]["id"]

    def days(self, n):
        self.clock.advance(seconds=n * DAY)

    def person(self, name, kind="individual", kyc=True, phone=None, email=None):
        pid = f"party:{name}"
        evs = [("PartyRegistered", {"party_id": pid, "party_kind": kind, "display_name": name, "phone_token": phone or f"tok:{name}",
                                    "email_token": email}, "observed", None)]
        if kyc:
            evs.append(("KYCVerified", {"party_id": pid, "level": "full", "method": "nfc_chip"}, "attested", None))
        self.write(*evs)
        return pid

    def account(self, acc, name, type_="current", point="pt:1"):
        self.ev("AccountOpened", {"account_id": acc, "account_type": type_, "holder_party_id": f"party:{name}", "currency": "VND",
                                  "opened_channel": "app", "onboarding_point_id": point})
        self.bal[acc], self.seq[acc] = 0, 0

    def people(self, *names, point="pt:1", **kw):
        for n in names:
            self.person(n, **kw)
            self.account(f"acc:{n}", n, point=point)

    def company(self, name, verified=True, fields=("activity_kind",)):
        self.person(name, kind="organization")
        self.account(f"acc:{name}", name)
        if verified:
            self.verify(name, fields)

    def verify(self, name, fields=("activity_kind",), result="match"):
        self.clock.advance(seconds=1)
        ref = self.ev("BusinessProfileDeclared", {"party_id": f"party:{name}", "activity_kind": "retail", "sales_channel": "store"}, "observed")
        self.ev("BusinessProfileVerified", {"party_id": f"party:{name}", "profile_ref": ref, "verification_method": "license",
                                            "verified_by": "u:1", "verified_fields": list(fields), "result": result}, "attested")

    def device(self, dev, *names):
        return [self.ev("DeviceBound", {"account_id": f"acc:{n}", "device_id": dev, "binding_method": "otp"}) for n in names]

    def session(self, dev, name):
        self.n += 1
        self.ev("SessionStarted", {"session_id": f"ses:{self.n}", "account_id": f"acc:{name}", "device_id": dev, "ip_id": "ip:1",
                                   "auth_method": "otp"})

    def posting(self, tid, acc, direction, amount, date=None, seq=None):
        self.bal[acc] += amount if direction == "credit" else -amount
        self.seq[acc] += 1
        s = seq if seq is not None else self.seq[acc]
        return ("PostingRecorded", {
            "posting_id": f"{tid}:{acc}:{direction}", "transfer_id": tid, "account_id": acc, "direction": direction, "amount": amount,
            "currency": "VND", "amount_base": amount, "fx_source": "par", "value_date": date or self.now()[:10],
            "posting_seq": s, "balance_after": self.bal[acc]}, "observed", None)

    def pay(self, frm, to, amount, tid=None, rail="internal", e2e=None, date=None, hold=False, gap=False, purpose=None, text=None):
        """Move money. Ends without an account here are outside the bank and are balanced on the nostro account."""
        self.n += 1
        tid = tid or f"t:{self.n}"
        self.clock.advance(seconds=self.hours * 3600)
        a, b = (x if x in self.bal else "acc:nostro" for x in (frm, to))
        if frm not in self.bal and rail == "internal":
            evs = [("InboundTransferReceived", {"transfer_id": tid, "end_to_end_id": e2e or f"e:{tid}", "to_account_id": to, "amount": amount,
                                                "currency": "VND", "from_external_account": frm, "from_institution": "inst:b"},
                    "observed", None)]
        else:
            rail = rail if to in self.bal or rail != "internal" else "interbank_fast"
            evs = [("TransferInitiated", {"transfer_id": tid, "rail": rail, "from_ref": frm, "to_ref": to, "amount": amount,
                                          "currency": "VND", "end_to_end_id": e2e or (f"e:{tid}" if rail == "interbank_fast" else None),
                                          "purpose_category": purpose, "purpose_text": text},
                    "observed", None)]
            if not hold:
                evs.append(("TransferCompleted", {"transfer_id": tid, "completed_at": self.now()}, "observed", None))
        if gap:
            self.seq[a] += 1
        if a != b:
            evs += [self.posting(tid, a, "debit", amount, date), self.posting(tid, b, "credit", amount, date)]
        self.write(*evs)
        return tid

    def reverse(self, tid, frm, to, amount, rid=None):
        rid = self.pay(frm, to, amount, rid)
        self.ev("TransferReversed", {"transfer_id": tid, "reversal_transfer_id": rid, "reason_code": "r"})
        return rid

    # ---------- looking ----------

    def world(self, offset=None):
        return World(self.led, offset)

    def net(self, *core, extended=(), reference=(), params=None, scope=None, offset=None, clusters=None):
        ms = [{"ref": f"party:{x}", "c": c, "tier": t} for names, c, t in (
            (core, "0.95", "core"), (extended, "0.7", "extended"), (reference, "0.4", "reference")) for x in names]
        return Network(self.world(offset), Cluster.of("ent:S", 1, ms), clusters, params or Params(), scope)
