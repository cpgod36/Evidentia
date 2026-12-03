"""The checker (part 3, section 6) and the write tools that go through it (section 2.4).

No model runs here. Every claim is checked against a replay of the tool calls it names, on the full
result, at the offset of the call and again at the dossier offset.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from fractions import Fraction

from .canon import content_hash, fmt_time
from .claims import TRUE, Context, Evaluator, Policy, Step, claim_id, leaves, validate
from .ledger import Identity, Submission, WriteRejected
from .predicates import Registry
from .tools import SYSTEM_AGENTS, ReplayMismatch, Toolbox, ToolError

LEGIT_KINDS = ("look_alike", "novel_legit")


@dataclass
class Verdict:
    state: str | None                          # true | false | not_evaluable; None when the claim was refused
    claim_id: str | None = None
    errors: list[str] = field(default_factory=list)
    tainted: bool = False
    coverage: Fraction | None = None
    n_tried: dict[str, int] = field(default_factory=dict)
    why: list[str] = field(default_factory=list)
    scope_gap_refs: list[str] = field(default_factory=list)
    system_fault: bool = False
    shifted: list[str | None] = field(default_factory=list)   # worst staging: the window moved -1, +1 period


class Checker:
    def __init__(self, tools: Toolbox, registry: Registry | None = None, policy: Policy | None = None, stale_returns: int = 3):
        self.tools, self.reg, self.policy = tools, registry or Registry(), policy or Policy()
        self.stale_returns = stale_returns
        self.alerts: list[dict] = []                    # operations alerts, outside the ledger (3.Q7)

    # ---------- steps ----------

    def _index(self) -> dict[str, dict]:
        out = {}
        for ev in self.tools.led.scan(type_="AgentStepRecorded"):
            if not ev.get("locked"):
                out[ev["payload"]["step_id"]] = ev["payload"] | {"_id": ev["id"]}
        return out

    def _light(self, index: dict[str, dict]):
        """Who called what, without replay: enough for the schema and the claim_id."""
        def f(step_id: str) -> Step | None:
            s = index.get(step_id)
            if s is None:
                return None
            return Step(s["step_id"], s["case_id"], s["tool"], self.tools.decode(s["input"]), s["at_ledger_offset"], s["status"])
        return f

    def _replayed(self, index: dict[str, dict], at: int | None = None, change=None, worst: bool = False):
        memo: dict[str, Step] = {}

        def f(step_id: str) -> Step | None:
            if step_id not in memo:
                s = index.get(step_id)
                if s is None:
                    return None
                params = change(s, self.tools.decode(s["input"])) if change else None
                self.tools.replay(s)                    # the recorded hash must hold before anything else (6.1)
                memo[step_id] = self.tools.replay(s, offset=at, params=params, worst=worst)
            return memo[step_id]
        return f

    # ---------- one claim ----------

    def check(self, case_id: str, claim: dict, ctx: Context | None = None, at: int | None = None, change=None,
              worst: bool = False) -> Verdict:
        """3.V1, 3.V2, then the value on replay (3.V4), or at offset `at` (3.V5), or with params changed (4.3), or
        under the worst staging (part 5, 7.1 a)."""
        index = self._index()
        light = self._light(index)
        errs = validate(claim, light, self.reg, case_id, self.policy)
        if errs:
            return Verdict(None, errors=errs)
        cid = claim_id(claim, light)
        try:
            res = Evaluator(self.reg, self._replayed(index, at, change, worst), self.policy).claim(claim, ctx or Context())
        except ReplayMismatch as e:
            self.alerts.append({"kind": "replay_mismatch", "step_id": str(e), "case_id": case_id})
            return Verdict(None, cid, errors=["replay_mismatch"], system_fault=True)
        tools = sorted({light(x["tool_call_ref"]).tool for x in leaves(claim["expr"])})
        return Verdict(res.state, cid, tainted=res.tainted, coverage=res.coverage, why=res.why, scope_gap_refs=res.scope_gap_refs,
                       n_tried={t: self.tools.n_tried(case_id, t) for t in tools})

    def at_dossier(self, case_id: str, claim: dict, dossier_offset: int, ctx: Context | None = None) -> Verdict:
        """True when called and still true at the dossier offset (3.V4, 3.V5). Turned false by new data: stale_data."""
        then = self.check(case_id, claim, ctx)
        if then.state != TRUE:
            return then
        now = self.check(case_id, claim, ctx, at=dossier_offset)
        if now.state != TRUE and not now.errors:
            now.errors = ["stale_data"]
        return now

    def robustness(self, case_id: str, claim: dict, ctx: Context | None = None, standard: dict[str, dict] | None = None,
                   period_days: int = 7) -> str:
        """4.3: at the pack's standard params and with the window moved one period each way (as_of kept)."""
        base = self.check(case_id, claim, ctx)
        if base.state != TRUE:
            return "not_effective"
        if self.check(case_id, claim, ctx, change=self._standard(standard or {})).state != TRUE:
            return "not_effective"
        if any(self.check(case_id, claim, ctx, change=self._shift(d)).state != TRUE for d in (-period_days, period_days)):
            return "borderline"
        return "robust"

    def worst_staging(self, case_id: str, claim: dict, ctx: Context | None = None,
                      standard: dict[str, dict] | None = None, period_days: int = 7) -> Verdict:
        """Part 5, 7.1 (a): the claim on the broad cluster, round trips removed, linked counterparties dropped, at
        the standard params (V0) and with the window moved one period each way. The verdict at V0, with the two
        shifted states in `shifted`."""
        v0 = self.check(case_id, claim, ctx, change=self._standard(standard or {}), worst=True)
        v0.shifted = [self.check(case_id, claim, ctx, change=self._shift(d), worst=True).state
                      for d in (-period_days, period_days)]
        return v0

    @staticmethod
    def _standard(standard: dict[str, dict]):
        def f(s, p):
            return {**p, **standard.get(s["tool"], {})}
        return f

    def _shift(self, days: int):
        def f(s, p):
            case = self.tools.case(s["case_id"], s["at_ledger_offset"])
            w = p.get("window") or {}
            a = date.fromisoformat(w["from"]) if w.get("from") else case.window[0]
            b = date.fromisoformat(w["to"]) if w.get("to") else case.window[1]
            moved = {k: (d + timedelta(days=days)).isoformat() for k, d in (("from", a), ("to", b)) if d is not None}
            return {**p, "window": moved}
        return f

    # ---------- 6.4 ----------

    def stale_round(self, failed_checks: list[str], prior_stale_returns: int) -> str:
        """count: an ordinary return. free: every failure is stale_data, not counted towards K. drop: past the
        limit, stale claims are dropped and the dossier goes in with `stale_claims_dropped`."""
        if not failed_checks or any(c != "stale_data" for c in failed_checks):
            return "count"
        return "free" if prior_stale_returns < self.stale_returns else "drop"

    # ---------- 6.5: an answer to the reviewer ----------

    def answer(self, case_id: str, claims: list[dict], prose: str) -> dict:
        ids, failed = [], []
        for c in claims:
            v = self.check(case_id, c)
            if v.state != TRUE:
                failed.append(v.errors[0] if v.errors else f"V4:{v.state}")
            else:
                ids.append(v.claim_id)
        failed += [f"V6:{w}" for w in numbers_in(prose)]
        uncited = uncited_sentences(prose, ids)
        failed += ["V7:uncited"] if uncited else []
        return {"answered": bool(claims) and not failed, "failed": failed, "claim_ids": ids}

    # ---------- write tools (2.4) ----------

    def _record(self, agent_id: str, agent_version: str, case_id: str, tool: str, params: dict, result: dict, phase: str) -> dict:
        step = {"step_id": "step:" + content_hash([case_id, tool, self.tools.encode(params), self.tools.led.head()["ledger_offset"]])[:32],
                "case_id": case_id, "phase": phase, "agent_id": agent_id, "agent_version": agent_version, "tool": tool, "tool_version": 1,
                "input": self.tools.encode(params), "at_ledger_offset": self.tools.led.head()["ledger_offset"], "projection_version": 0,
                "status": "ok", "output_hash": content_hash(result), "duration_ms": 0}
        self.tools._record(step, agent_id)
        return step

    def _who(self, agent_id: str) -> Identity:
        return Identity("system", agent_id, "core") if agent_id in SYSTEM_AGENTS else Identity("agent", agent_id, "agent-runtime")

    def _last(self, case_id: str) -> int:
        return self.tools.led.db.execute("SELECT MAX(k.ledger_offset) FROM ev_case k JOIN events e ON e.ledger_offset=k.ledger_offset"
                                         " WHERE k.case_id=? AND e.type != 'RecordAccessed'", (case_id,)).fetchone()[0] or 0

    def propose_hypothesis(self, *, agent_id: str, agent_version: str, case_id: str, kind: str, claims: list[dict],
                           typology_id: str | None = None, look_alike_id: str | None = None, explains: list[str] | None = None,
                           statement_template: str = "tpl:default", phase: str = "investigating") -> dict:
        """Claims are computed now. All true: HypothesisProposed and EvidenceAttached are written. Otherwise
        nothing is written, the agent gets the verdicts back, it is not a semantic error, and the call is charged (3.Q3)."""
        verdicts = []
        for c in claims:
            clearing = kind in LEGIT_KINDS or c.get("stance") == "contradicts"
            v = self.check(case_id, c, Context(clearing=clearing, positive=clearing and c.get("stance") == "supports"))
            if v.tainted and clearing:
                v.state, v.errors = None, v.errors + ["tainted"]          # 7.2: only for a suspicious hypothesis
            verdicts.append(v)
        out = [{"claim_id": v.claim_id, "state": v.state, "errors": v.errors, "n_tried": v.n_tried} for v in verdicts]
        params = {"kind": kind, "claims": claims, "typology_id": typology_id, "look_alike_id": look_alike_id, "explains": explains}
        step = self._record(agent_id, agent_version, case_id, "propose_hypothesis", params, {"verdicts": out}, phase)
        if not claims or any(v.state != TRUE for v in verdicts):
            return {"written": False, "verdicts": out, "charged": agent_id not in SYSTEM_AGENTS, "step_id": step["step_id"]}
        hid = "hyp:" + content_hash([case_id, step["step_id"]])[:24]
        now = fmt_time(self.tools.led.clock.now_us())
        p = {"hypothesis_id": hid, "case_id": case_id, "statement_template": statement_template, "hypothesis_kind": kind}
        for k, v in (("typology_id", typology_id), ("look_alike_id", look_alike_id), ("explains", explains)):
            if v is not None:
                p[k] = v
        index = self._index()
        subs = [Submission("HypothesisProposed", p, now, "inferred", derived_from=[index[step["step_id"]]["_id"]])]
        for c, v in zip(claims, verdicts, strict=True):
            refs = sorted({x["tool_call_ref"] for x in leaves(c["expr"])})
            subs.append(Submission("EvidenceAttached", {"evidence_id": "evd:" + content_hash([hid, v.claim_id])[:24], "hypothesis_id": hid,
                                                         "case_id": case_id, "ref": refs[0], "stance": c["stance"], "claim_id": v.claim_id,
                                                         "claim": c}, now, "inferred", derived_from=[index[r]["_id"] for r in refs]))
        try:
            self.tools.led.append(subs, self._who(agent_id), {case_id: self._last(case_id)})
        except WriteRejected as e:
            raise ToolError("infra", e.code) from e
        return {"written": True, "hypothesis_id": hid, "verdicts": out, "charged": agent_id not in SYSTEM_AGENTS,
                "step_id": step["step_id"]}

    def request_scope_change(self, *, agent_id: str, agent_version: str, case_id: str, added: list[dict], reason: str,
                             phase: str = "investigating") -> dict:
        """Each account comes with one true `shared_link` (about that account) or `path_exists` (to it) claim."""
        problems = []
        for a in added:
            c = a["claim"]
            lv = leaves(c["expr"])
            ok_shape = len(lv) == 1 and lv[0]["predicate"] in ("shared_link", "path_exists")
            about = ok_shape and (
                any(f.get("column") == "ref_b" and f.get("operator") == "=" and f.get("value") == a["ref"] for f in lv[0].get("filter", []) or [])
                if lv[0]["predicate"] == "shared_link" else lv[0].get("args", {}).get("to") == a["ref"])
            v = self.check(case_id, c) if about else None
            if not about or v.state != TRUE:
                problems.append({"ref": a["ref"], "why": "claim_not_about_ref" if not about else (v.errors or [v.state])[0]})
        params = {"added": added, "reason": reason}
        self._record(agent_id, agent_version, case_id, "request_scope_change", params, {"problems": problems}, phase)
        if problems:
            return {"written": False, "problems": problems}
        before = max([e["payload"]["cumulative_added"] for e in self.tools._case_events(case_id) if e["type"] == "CaseScopeChanged"] or [0])
        p = {"case_id": case_id, "added_refs": [{"ref": a["ref"], "claim": a["claim"]} for a in added], "removed_refs": [],
             "reason": reason, "cumulative_added": before + len(added), "requested_by": agent_id}
        try:
            self.tools.led.append([Submission("CaseScopeChanged", p, fmt_time(self.tools.led.clock.now_us()), "observed")],
                                  self._who(agent_id), {case_id: self._last(case_id)})
        except WriteRejected as e:
            raise ToolError("infra", e.code) from e
        return {"written": True, "cumulative_added": p["cumulative_added"]}


# ---------- prose (3.V6, 3.V7) ----------

DIGIT_WORDS = {"hai", "bốn", "sáu", "bảy", "tám", "chín", "mười", "mươi", "mốt", "lăm", "rưỡi", "two", "three", "four", "five",
               "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "twenty", "thirty", "forty", "fifty", "hundred",
               "thousand", "million", "billion", "dozen", "percent", "trăm", "nghìn", "ngàn", "vạn", "triệu", "tỷ", "tỉ", "chục",
               "tram", "nghin", "ngan", "trieu", "ty", "chuc", "muoi"}
AMBIGUOUS = {"một", "năm", "ba", "one", "mot", "nam"}       # also an article, a year, a parent: only next to a number word
CITE = re.compile(r"\[claim:([0-9a-f]{12,64})\]")


def numbers_in(text: str) -> list[str]:
    """Digits and numbers written as words. Amounts and dates belong in fields with references (3.V6)."""
    found = [m.group(0) for m in re.finditer(r"\d+|%", CITE.sub(" ", text))]
    words = re.findall(r"[^\W\d_]+", CITE.sub(" ", text).lower())
    for i, w in enumerate(words):
        near = {words[j] for j in (i - 1, i + 1) if 0 <= j < len(words)}
        if w in DIGIT_WORDS or (w in AMBIGUOUS and near & (DIGIT_WORDS | AMBIGUOUS)):
            found.append(w)
    return found


def uncited_sentences(text: str, claim_ids: list[str]) -> list[str]:
    """Sentences that cite no claim of the dossier (3.V7). They are fenced, not returned."""
    out = []
    for s in re.split(r"(?<=[.!?])\s+|\n+", text.strip()):
        if not s.strip():
            continue
        cited = [c for c in CITE.findall(s) if any(x.startswith(c) for x in claim_ids)]
        if not cited:
            out.append(s.strip())
    return out
