"""The dossier (part 9 section 1): a projection of the ledger at `dossier_offset`, never a stored copy (9.H1).

    build(tb, case_id, version, viewer)  ->  nine sections; the same bytes for the same offset and template
    open_dossier(tb, case_id, reader)    ->  RecordAccessed first, then the dossier; no record, no data (9.H6)
    report_draft(tb, case_id, reader)    ->  the transfers for the report writer; names cluster members only (1.4)

Every number, date and name is a cell `{"v": value, "ref": where it comes from}`; a value without a ref cannot be
built, in the core's sections and in a pack's (9.H2). A ref is an event id, a claim or step id, an entity, or the
list of transfers a sum is made of: something a person can open.

An empty section stays, with why it is empty (section 1.2): hiding it would hide where the AI did not look.
Counterparties outside the cluster are shown under a pseudonym of the viewer (9.H5); text an account holder wrote
comes in its own frame, as plain text, cut at 200 characters (9.H7). The blind mode keeps the same sections in the
same order and leaves out who produced the dossier, the verdicts, the score, the overrides and the agent's prose
(9.H3). No pack or scenario name is written here (10.N6): a pack's own section comes from its code.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from .canon import canonical, content_hash, fmt_time
from .decision import takes_effect
from .ledger import Identity, Submission
from .network import recorded_clusters
from .packapi import View
from .rows import jsonable
from .tools import Toolbox, ToolError
from .world import day_of, period_of

TEMPLATE_VERSION = 1
SECTIONS = ("front", "customer", "hypotheses", "cluster", "flows", "pack", "for_against", "actions", "log")
NOT_APPLICABLE, NO_DATA, BUDGET_OUT, HIDDEN = "not_applicable", "no_data", "budget_out", "blind"
FORBIDDEN_TERMS = ("phạm tội", "tội phạm", "lừa đảo", "thủ phạm")            # policy.forbidden_terms (9.H4)
SUSPICIOUS_MAX = 200                                                         # policy.suspicious_max (1.4)
HOLDER_MAX = 200                                                             # 9.H7
TOP = 3                                                                      # section 1.3
TOP_COUNTERPARTIES = 5
LEGIT = frozenset({"look_alike", "novel_legit"})
SYSTEM = Identity("system", "core", "core")

# Fixed texts, written by people and shipped with the core. Slots take typed values only.
TEXTS = {
    "summary": "Cụm {cluster} có {members} thành viên lõi. Dữ liệu tính đến {as_of}. {amount_label}: {amount}.",
    "at_risk": "Tiền bị đe dọa",
    "abnormal": "Dòng tiền bất thường",
    "amount": "Số tiền",
    "holder": "Do chủ tài khoản viết",
}


class BuildError(Exception):
    """The dossier cannot be built: a value without a ref (9.H2) or a fixed text with a forbidden term (9.H4)."""


def forbidden_in(text: str, terms=FORBIDDEN_TERMS) -> list[str]:
    low = text.lower()
    return [t for t in terms if t in low]


def check_texts(texts: dict[str, str], terms=FORBIDDEN_TERMS) -> None:
    """9.H4, fixed texts: a forbidden term fails the build. Checked when the module loads."""
    for key, text in texts.items():
        if forbidden_in(text, terms):
            raise BuildError(f"9.H4: the fixed text {key!r} has a forbidden term")


check_texts(TEXTS)


def cell(v, ref) -> dict:
    """9.H2: a value and where it comes from. A value without a ref is refused."""
    if v is not None and not ref:
        raise BuildError(f"9.H2: a value without a ref: {v!r}")
    return {"v": jsonable(v), "ref": ref}


def empty(reason: str) -> dict:
    return {"empty": reason}


def holder_text(text, ref: str) -> dict:
    """9.H7: what an account holder wrote, in its own labelled frame, as plain text cut at 200 characters.
    Control characters become spaces; nothing is turned into a link or markup."""
    plain = re.sub(r"[\x00-\x1f\x7f]", " ", str(text))[:HOLDER_MAX]
    return {"frame": "account_holder", "label": TEXTS["holder"], "format": "plain", "text": plain, "ref": ref}


def fence(text: str | None, ref: str, terms=FORBIDDEN_TERMS) -> list[dict]:
    """9.H4, the agent's prose: sentence by sentence; a sentence with a forbidden term is fenced, not shown."""
    out = []
    for s in (x.strip() for x in re.split(r"(?<=[.!?])\s+", text or "")):
        if s:
            out.append({"fenced": "forbidden_term", "ref": ref} if forbidden_in(s, terms) else {"text": s, "ref": ref})
    return out


def select_suspicious(per_claim: list[list[tuple[str, int]]], cap: int = SUSPICIOUS_MAX) -> dict:
    """Section 1.4, steps 2 and 3. `per_claim`: for each claim that supports and is met, its (transfer, amount).
    Claims take turns, each giving its largest transfer not taken yet, up to `cap`: ranking every transfer by amount
    would let one claim with large amounts take every place. The totals are over every transfer, with how many
    were cut."""
    queues = [sorted(c, key=lambda t: (-t[1], t[0])) for c in per_claim]
    every = {ref: amount for c in per_claim for ref, amount in c}
    taken: list[str] = []
    seen: set[str] = set()
    pos = [0] * len(queues)
    while len(taken) < cap and any(p < len(q) for p, q in zip(pos, queues, strict=True)):
        for i, q in enumerate(queues):
            while pos[i] < len(q) and q[pos[i]][0] in seen:
                pos[i] += 1
            if pos[i] < len(q) and len(taken) < cap:
                taken.append(q[pos[i]][0])
                seen.add(q[pos[i]][0])
                pos[i] += 1
    return {"refs": taken, "total_count": len(every), "total_amount": sum(every.values()),
            "cut": len(every) - len(taken)}


def suspicious_claims(decisive_refs: list[dict]) -> list[str]:
    """Section 1.4, step 1: the claims that support and are met. A claim used to clear (contradicts) does not
    give its transfers to the report list (9.T6)."""
    return [x["ref"] for x in decisive_refs if x["stance"] == "supports" and x["state"] == "met"]


@dataclass(frozen=True)
class Viewer:
    id: str
    blind: bool = False


class Builder:
    def __init__(self, tb: Toolbox, case_id: str, version: int | None = None, viewer: Viewer | None = None,
                 terms=FORBIDDEN_TERMS):
        self.tb, self.led, self.case_id = tb, tb.led, case_id
        self.viewer = viewer or Viewer("core")
        self.terms = terms
        evs = self.led.case_events(case_id)
        subs = [e for e in evs if e["type"] == "DossierSubmitted"
                and (version is None or e["payload"]["version"] == version)]
        if not subs:
            raise BuildError("no such dossier")
        self.ev = subs[-1]
        self.d = self.ev["payload"]
        self.ref = self.ev["id"]
        self.offset = self.d["dossier_offset"]
        self.events = [e for e in evs if e["ledger_offset"] <= self.ev["ledger_offset"]]
        drafts = set(self.d["draft_action_ids"])
        later = [e["ledger_offset"] for e in evs if e["type"] == "DossierSubmitted"
                 and e["payload"]["dossier_id"] == self.d["dossier_id"] and e["ledger_offset"] > self.ev["ledger_offset"]]
        until = min(later, default=float("inf"))
        # the agent's drafts came in the dossier's batch (9.A1); the core's own (9.A2, 9.A3) follow it on this version
        self.drafts = [e for e in evs if e["type"] == "ActionRequested" and e["payload"]["dossier_id"] == self.d["dossier_id"]
                       and (e["payload"]["action_id"] in drafts or (e["payload"]["produced_by"] == "rule_fallback"
                                                                    and self.ev["ledger_offset"] < e["ledger_offset"] < until))]
        self.cluster = recorded_clusters(self.led, self.offset).get(self.d["cluster_ref"].split("@", 1)[0])
        self.members = {r for r, _, _ in self.cluster.members} if self.cluster else set()

    # ---------- helpers ----------

    def at(self, field: str) -> str:
        return f"{self.ref}#{field}"

    def show(self, unit: str) -> str:
        """9.H5, 7.Q3: a counterparty outside the cluster is a pseudonym of the viewer on this case."""
        if unit in self.members or (self.cluster is not None and unit == self.cluster.id):
            return unit
        return "tg:" + self.led._mac(f"dossier|{self.viewer.id}|{self.case_id}|{unit}")[:10]

    def view(self) -> View:
        case = self.tb.case(self.case_id, self.offset)
        return View(self.tb.network(case, self.offset))

    def _override_status(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for e in self.events:
            if e["type"] == "HypothesisChallenged":
                for v in e["payload"]["override_verdicts"]:
                    out[v["override_id"]] = v["status"]
        return out

    def _effective(self) -> list[dict]:
        status = self._override_status()
        return [o for o in self.d["overrides"] if takes_effect(o["direction"], status.get(o["id"], "not_run"))]

    # ---------- the dossier ----------

    def build(self) -> dict:
        out = {"case_id": self.case_id, "dossier_id": self.d["dossier_id"], "version": self.d["version"],
               "dossier_offset": self.offset, "template_version": TEMPLATE_VERSION, "blind": self.viewer.blind,
               "sections": []}
        if not self.viewer.blind:
            out["produced_by"] = self.d["produced_by"]
        for n, name in enumerate(SECTIONS, 1):
            out["sections"].append({"n": n, "key": name, **getattr(self, f"_s_{name}")()})
        return out

    def _s_front(self) -> dict:
        d, blind = self.d, self.viewer.blind
        if blind:
            label = TEXTS["amount"]
        else:                                                                 # 1.3: no E_victim, no "at risk"
            label = TEXTS["at_risk"] if d["agent_verdict"]["top"]["hypothesis_kind"] == "typology" else TEXTS["abnormal"]
        amount = cell(d["amount_at_risk"], self.at("amount_at_risk"))
        cores = sorted(self.cluster.refs("core")) if self.cluster else []
        summary = {"template": "summary", "slots": {
            "cluster": cell(d["cluster_ref"], self.at("cluster_ref")),
            "members": cell(len(cores), d["cluster_ref"]),
            "as_of": cell(self.ev["occurred_at"], self.ref),
            "amount_label": label, "amount": amount}}
        transfers = self.tb.world(self.offset).transfers
        sus = [t for t in d["suspicious_transfer_refs"] if t in transfers]
        decisive = [cell(x["kind"], x["ref"]) for x in d["decisive_refs"]
                    if x["stance"] == "supports" and x["state"] == "met"][:TOP]
        body = {
            "summary": summary,
            "cluster": cell(d["cluster_ref"], self.at("cluster_ref")),
            "decisive": decisive or empty(NO_DATA),
            "contradictions": [cell(x, x) for x in d["top_contradictions"][:TOP]] or empty(NO_DATA),
            "amount": {"label": label, "value": amount},
            "inflow_7d": cell(d["inflow_7d"], self.at("inflow_7d")),
            "suspicious_transfers": {
                "rows": [{"transfer": cell(t, t), "amount": cell(transfers[t].amount, t)} for t in sus]
                or empty(NO_DATA),
                "count": cell(len(sus), self.at("suspicious_transfer_refs")),
                "total": cell(sum(transfers[t].amount for t in sus), sus or self.at("suspicious_transfer_refs"))},
        }
        if not blind:
            body["confidence"] = cell(d["confidence"], self.at("confidence")) if d.get("confidence") is not None \
                else empty(NOT_APPLICABLE)                                    # 5.Q10
            verdicts = {"c1": cell(d["c1_verdict"]["top"]["id"], self.at("c1_verdict")),
                        "agent": cell(d["agent_verdict"]["top"]["id"], self.at("agent_verdict"))}
            if d["c1_verdict"]["top"] != d["agent_verdict"]["top"]:               # both, with the overrides behind
                verdicts["overrides"] = cell(len(self._effective()), self.at("overrides"))
            body["verdicts"] = verdicts
        return body

    def _s_customer(self) -> dict:
        case = self.tb.case(self.case_id, self.offset)
        w = self.tb.world(self.offset)
        cat = self.led.cat.events
        rows = []
        for acc in sorted(case.accounts):
            holder = (w.accounts.get(acc) or {}).get("holder_party_id")
            entry = {"account": cell(acc, acc)}
            for ref, spec, key in ((acc, cat["AccountOpened"], "account_fields"),
                                   (holder, cat["PartyRegistered"], "holder_fields")):
                if ref is None:
                    continue
                try:
                    attrs, _, _ = self.tb.run(self.case_id, "get_entity", {"ref": ref}, self.offset)
                except ToolError:
                    continue
                entry[key] = [{"field": a["field"],
                               "value": holder_text(a["value"], ref) if spec.fields[a["field"]].author == "external"
                               else cell(a["value"], ref)} for a in attrs]
            rows.append(entry)
        past = [cell(e["payload"]["step_id"], e["id"]) for e in self.events
                if e["type"] == "AgentStepRecorded" and e["payload"]["tool"] == "customer_history"]
        return {"accounts": rows or empty(NO_DATA), "history": past or empty(NO_DATA)}

    def _s_hypotheses(self) -> dict:
        tried = []
        for e in self.events:
            if e["type"] == "HypothesisProposed":
                p = e["payload"]
                row = {"hypothesis": cell(p["hypothesis_id"], e["id"]), "kind": p["hypothesis_kind"],
                       "template": p["statement_template"]}
                if not self.viewer.blind and p.get("statement"):
                    row["statement"] = fence(p["statement"], e["id"], self.terms)
                tried.append(row)
        table = [{"typology": cell(r["typology_id"], self.at("indicator_table")),
                  "indicator": cell(r["indicator_id"], self.at("indicator_table")),
                  "state": r["state"], "evidence": [cell(x, x) for x in r.get("evidence") or []]}
                 for r in self.d["indicator_table"]]
        body = {"tried": tried or empty(NO_DATA), "indicators": table or empty(NO_DATA),
                "legit_tried": any(r["kind"] in LEGIT for r in tried),
                "unclassified_tried": any(r["kind"] == "unclassified" for r in tried)}
        if self.viewer.blind:
            body["overrides"] = empty(HIDDEN)
            return body
        status = self._override_status()
        rows = []
        for o in self.d["overrides"]:
            st = status.get(o["id"], "not_run")
            rows.append({"override": cell(o["id"], self.at("overrides")), "target_kind": o["target_kind"],
                         "target": cell(o["target_id"], self.at("overrides")), "direction": o["direction"],
                         "status": st, "effective": takes_effect(o["direction"], st),
                         "claims": cell(len(o.get("claims") or []), self.at("overrides"))})
        body["overrides"] = [r for r in rows if r["effective"]] or empty(NO_DATA)
        body["overrides_without_effect"] = [r for r in rows if not r["effective"]] or empty(NO_DATA)
        return body

    def _s_cluster(self) -> dict:
        c = self.cluster
        if c is None:
            return {"members": empty(NO_DATA), "sensitivity": empty(NO_DATA)}
        return {"cluster": cell(f"{c.id}@{c.version}", c.id),
                "members": [{"member": cell(r, r), "c": cell(conf, r), "tier": tier} for r, conf, tier in c.members],
                "sensitivity": empty(NO_DATA)}

    def _s_flows(self) -> dict:
        try:
            money = self.view().money()
        except ToolError:
            money = []
        if not money:
            return {"periods": empty(NO_DATA), "counterparties": empty(NO_DATA)}
        days = self.tb.s.params.period_days
        per: dict[int, dict] = defaultdict(lambda: {"in": 0, "out": 0, "in_refs": [], "out_refs": []})
        by_unit: dict[str, dict] = defaultdict(lambda: {"amount": 0, "refs": []})
        for m in sorted(money, key=lambda m: (m.at, m.id)):
            k = period_of(m.date, days)
            per[k][m.way] += m.amount
            per[k][f"{m.way}_refs"].append(m.id)
            by_unit[m.unit]["amount"] += m.amount
            by_unit[m.unit]["refs"].append(m.id)
        periods = [{"period": k, **{w: cell(v[w], v[f"{w}_refs"]) if v[f"{w}_refs"] else empty(NO_DATA)
                                    for w in ("in", "out")}} for k, v in sorted(per.items())]
        top = sorted(by_unit.items(), key=lambda x: (-x[1]["amount"], x[0]))[:TOP_COUNTERPARTIES]
        return {"periods": periods,
                "counterparties": [{"unit": self.show(u), "amount": cell(v["amount"], v["refs"])} for u, v in top]}

    def _s_pack(self) -> dict:
        """Section 6: the sections of the pack of agent_verdict, and of c1_verdict's when that is another pack.
        A pack writes them with `dossier(view) -> {section: [row]}`; every row carries its own ref."""
        if self.viewer.blind:
            return {"packs": empty(HIDDEN)}                                   # which pack would tell the verdict
        ids = []
        for v in ("agent_verdict", "c1_verdict"):
            top = self.d[v]["top"]
            if top["hypothesis_kind"] == "typology" and top["id"] not in ids:
                ids.append(top["id"])
        if not ids:
            return {"packs": empty(NOT_APPLICABLE)}
        versions = self.d["typology_versions"]
        out = []
        for tid in ids:
            run = self.tb.packs.get((tid, versions.get(tid)))
            names = list(((run.pack.raw.get("package") or {}).get("dossier_sections") or []) if run else [])
            if run is None or not names or not hasattr(run.code, "dossier"):
                out.append({"typology": tid, "sections": empty(NO_DATA)})
                continue
            made = run.code.dossier(self.view())
            out.append({"typology": tid, "sections": [
                {"name": name, "rows": [self._pack_row(r) for r in made[name]] if made.get(name) else empty(NO_DATA)}
                for name in names]})
        return {"packs": out}

    def _pack_row(self, row: dict) -> dict:
        """9.H2, 9.T2: every value of a pack row takes the row's ref; a row without one fails the build.
        A `unit` column is shown as the core shows counterparties (9.H5)."""
        ref = row.get("ref")
        if not ref:
            raise BuildError(f"9.H2: a pack row without a ref: {sorted(row)}")
        return {k: (self.show(v) if k == "unit" else cell(v, ref)) for k, v in sorted(row.items()) if k != "ref"}

    def _s_for_against(self) -> dict:
        d = self.d
        sup = [cell(x["kind"], x["ref"]) for x in d["decisive_refs"] if x["stance"] == "supports"]
        con = [cell(x["kind"], x["ref"]) for x in d["decisive_refs"] if x["stance"] == "contradicts"]
        missing: list = []
        objections: list = []
        for e in self.events:
            if e["type"] == "HypothesisChallenged":                   # the last challenge; its notes are not copied
                p = e["payload"]
                missing = [cell(x, e["id"]) for x in p["missing_evidence"]]
                objections = [{"objection": cell(o["id"], e["id"]), "kind": o["kind"]} for o in p["objections"]]
        body = {"supports": sup or empty(NO_DATA), "contradicts": con or empty(NO_DATA),
                "missing": missing or empty(NO_DATA), "objections": objections or empty(NO_DATA)}
        if self.viewer.blind:
            body["unresolved"] = empty(HIDDEN)
        else:
            body["unresolved"] = [cell(k, self.at("overrides")) for k, s in sorted(self._override_status().items())
                                  if s.startswith("unresolved")] or empty(NO_DATA)
        return body

    def _s_actions(self) -> dict:
        rows = []
        for e in self.drafts:
            p = e["payload"]
            rows.append({"action": cell(p["action_id"], e["id"]), "kind": p["action_kind"],
                         "target": self.show(p["target_ref"]),
                         "approvals_required": cell(int(p["approvals_required"]), e["id"]),
                         "justification": [cell(j, j) for j in p["justification"]]})
        return {"drafts": rows or empty(NO_DATA)}

    def _s_log(self) -> dict:
        steps = [{"step": cell(e["payload"]["step_id"], e["id"]), "tool": e["payload"]["tool"],
                  "phase": e["payload"]["phase"], "status": e["payload"]["status"]}
                 for e in self.events if e["type"] == "AgentStepRecorded"]
        return {"steps": steps or empty(NO_DATA)}


def build(tb: Toolbox, case_id: str, version: int | None = None, viewer: Viewer | None = None) -> dict:
    return Builder(tb, case_id, version, viewer).build()


def to_bytes(dossier: dict) -> bytes:
    return canonical(dossier)


def _accessed(tb: Toolbox, case_id: str, reader: str, refs: list[str], purpose: str) -> None:
    sub = Submission("RecordAccessed", {"case_id": case_id, "reader": reader, "refs": refs, "purpose": purpose},
                     fmt_time(tb.led.clock.now_us()), "observed")
    tb.led.append([sub], SYSTEM)


def open_dossier(tb: Toolbox, case_id: str, reader: str, version: int | None = None, blind: bool = False,
                 purpose: str = "review") -> dict:
    """9.H6: RecordAccessed is written before anything is built or returned; if it cannot be written, the write
    layer raises and nothing is returned."""
    b = Builder(tb, case_id, version, Viewer(reader, blind))
    _accessed(tb, case_id, reader, [b.ref], purpose)
    return b.build()


class RevealRefused(Exception):
    """A counterparty cannot be named: the pseudonym is not one of this viewer's on this dossier, or the case has
    named `reveal_per_case` counterparties already. Nothing is written."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def revealed(led, case_id: str) -> set[str]:
    """7 section 4.2: the counterparties named on this case so far, by anyone: a RecordAccessed with a reason code."""
    return {r for e in led.case_events(case_id) if e["type"] == "RecordAccessed"
            and e["payload"].get("reason_code") is not None for r in e["payload"]["refs"]}


def _unit(b: Builder, alias: str) -> str:
    """The counterparty the viewer of `b` sees as `alias`: one of the dossier's money units or draft targets, never
    a member of the cluster."""
    try:
        units = {m.unit for m in b.view().money()}
    except ToolError:
        units = set()
    units |= {e["payload"]["target_ref"] for e in b.drafts}
    hit = sorted(u for u in units if u not in b.members and b.show(u) == alias)
    if not hit:
        raise RevealRefused("unknown_alias")
    return hit[0]


def reveal(tb: Toolbox, case_id: str, reader: str, alias: str, reason_code: str, limit: int,
           version: int | None = None) -> dict:
    """9.H5, 7 section 4.2: name one counterparty the dossier shows under this reader's pseudonym `alias`.
    RecordAccessed{refs = [it], reason_code} is written before the name is returned; the population cap counts the
    counterparty from that record (7 section 4.1). A case names at most `limit` counterparties; naming one already
    named again does not count twice. Only what this dossier shows can be named: its counterparties and the targets
    of its drafts. Past the limit a second person approves first (`request_reveal`, `approve_reveal`)."""
    b = Builder(tb, case_id, version, Viewer(reader))
    unit = _unit(b, alias)
    done = revealed(tb.led, case_id)
    if unit not in done and len(done) >= limit:
        raise RevealRefused("reveal_limit")
    sub = Submission("RecordAccessed", {"case_id": case_id, "reader": reader, "refs": [unit], "purpose": "review",
                                        "reason_code": reason_code}, fmt_time(tb.led.clock.now_us()), "observed")
    tb.led.append([sub], SYSTEM)
    name = (tb.world(b.offset).parties.get(unit) or {}).get("display_name")
    return {"alias": alias, "ref": cell(unit, unit),
            "name": holder_text(name, unit) if name else empty(NO_DATA),
            "revealed": cell(len(done | {unit}), unit), "limit": limit}


# ---------- past the limit: a second person (7 section 6) ----------

def reveal_requests(led, case_id: str) -> list[dict]:
    """The case's RevealRequested, each with who approved it: the RecordAccessed{approved_by} that comes from it."""
    evs = led.case_events(case_id)
    by = {r: e["payload"]["approved_by"] for e in evs if e["type"] == "RecordAccessed"
          and e["payload"].get("approved_by") is not None for r in e.get("derived_from", [])}
    return [{"request_id": e["payload"]["request_id"], "event_id": e["id"], "requested_by": e["payload"]["requested_by"],
             "unit": e["payload"]["unit"], "reason_code": e["payload"]["reason_code"], "approved_by": by.get(e["id"])}
            for e in evs if e["type"] == "RevealRequested" and e.get("payload")]


def request_reveal(tb: Toolbox, case_id: str, reader: str, alias: str, reason_code: str, limit: int,
                   version: int | None = None) -> dict:
    """7 section 6: the case has named `limit` counterparties; naming one more needs a second person. The request
    is written by the reader (RevealRequested); nothing is named yet. Asking again for the same one while it waits
    gives the same request."""
    b = Builder(tb, case_id, version, Viewer(reader))
    unit = _unit(b, alias)
    done = revealed(tb.led, case_id)
    if unit in done or len(done) < limit:
        raise RevealRefused("within_limit")
    for r in reveal_requests(tb.led, case_id):
        if (r["requested_by"], r["unit"], r["approved_by"]) == (reader, unit, None):
            return {"alias": alias, "pending": True, "request_id": r["request_id"], "limit": limit}
    rid = "rv:" + content_hash({"case": case_id, "by": reader, "unit": unit,
                                "at": tb.led.head()["ledger_offset"]})[:24]
    sub = Submission("RevealRequested", {"request_id": rid, "case_id": case_id, "requested_by": reader, "unit": unit,
                                         "reason_code": reason_code}, fmt_time(tb.led.clock.now_us()), "attested")
    tb.led.append([sub], Identity("human", reader, "ui"), {case_id: tb.led.case_head(case_id)})
    return {"alias": alias, "pending": True, "request_id": rid, "limit": limit}


def approve_reveal(tb: Toolbox, case_id: str, approver: str, request_id: str) -> dict:
    """7 section 6: another person approves one request. RecordAccessed{reader = the requester, approved_by} is
    written from the request; the requester then names the counterparty as one already named. The approver gets
    no name: only their own pseudonym of the counterparty."""
    r = next((x for x in reveal_requests(tb.led, case_id) if x["request_id"] == request_id), None)
    if r is None:
        raise RevealRefused("unknown_request")
    if r["requested_by"] == approver:
        raise RevealRefused("own_request")
    b = Builder(tb, case_id, None, Viewer(approver))
    if r["approved_by"] is None:
        sub = Submission("RecordAccessed", {"case_id": case_id, "reader": r["requested_by"], "refs": [r["unit"]],
                                            "purpose": "review", "reason_code": r["reason_code"],
                                            "approved_by": approver},
                         fmt_time(tb.led.clock.now_us()), "observed", derived_from=[r["event_id"]])
        tb.led.append([sub], SYSTEM)
    return {"request_id": request_id, "approved": True, "approved_by": r["approved_by"] or approver,
            "alias": b.show(r["unit"])}


def requests_for(tb: Toolbox, case_id: str, person: str) -> list[dict]:
    """What a person on the case sees of the requests: their own, and the others' to approve, each counterparty
    under this person's own pseudonym."""
    rows = reveal_requests(tb.led, case_id)
    if not rows:
        return []
    b = Builder(tb, case_id, None, Viewer(person))
    return [{"request_id": r["request_id"], "mine": r["requested_by"] == person, "requested_by": r["requested_by"],
             "reason_code": r["reason_code"], "alias": b.show(r["unit"]),
             "state": "pending" if r["approved_by"] is None else "approved"} for r in rows]


def report_draft(tb: Toolbox, case_id: str, reader: str, version: int | None = None) -> dict:
    """Section 1.4, step 4: the transfers of the report list. Cluster members are named; a counterparty goes by
    the transfer id the legal team can look up, with its role. Naming the depositors of 200 rows would use up a
    month's population cap, so only the members (already counted with the case) go into RecordAccessed."""
    b = Builder(tb, case_id, version, Viewer(reader))
    w = tb.world(b.offset)
    rows = []
    for t in b.d["suspicious_transfer_refs"]:
        tr = w.transfers.get(t)
        if tr is None:
            continue
        frm, to = w.holder(tr.frm) or tr.frm, w.holder(tr.to) or tr.to
        member = to if to in b.members else frm if frm in b.members else None
        rows.append({"transfer": cell(t, t), "amount": cell(tr.amount, t), "date": cell(day_of(tr.at).isoformat(), t),
                     "member": cell(member, member) if member else empty(NO_DATA),
                     "counterparty_role": "depositor" if to in b.members else "receiver"})
    named = sorted({r["member"]["v"] for r in rows if "v" in r["member"]})
    _accessed(tb, case_id, reader, [b.ref, *named], "approve_action")
    return {"case_id": case_id, "dossier_id": b.d["dossier_id"], "version": b.d["version"], "rows": rows,
            "members": [{"member": cell(m, m), "name": holder_text((w.parties.get(m) or {}).get("display_name", ""), m)}
                        for m in named]}


__all__ = ["BuildError", "RevealRefused", "Viewer", "approve_reveal", "build", "check_texts", "fence", "holder_text",
           "open_dossier", "report_draft", "request_reveal", "requests_for", "reveal", "reveal_requests", "revealed",
           "select_suspicious", "suspicious_claims", "to_bytes"]
