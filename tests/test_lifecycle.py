"""The life of a case (part 4; 4.T1-T8, T10-T19, T21-T32) and rule 1.W12."""

import itertools
import random
import re
from pathlib import Path

import pytest

from evidentia.coordinator import COORD, LifePolicy
from evidentia.ledger import Submission, WriteRejected
from evidentia.lifecycle import ACCEPTS, ANY_OPEN, MACHINE, Machine, fold

from .bank import CAT, SYS
from .lifekit import AGENT, CHALLENGER, DAY_US, Life, human

SPEC = Path(__file__).resolve().parents[1] / "docs" / "dac-ta" / "04-vong-doi-vu.md"


def rejected(code, fn, *a, **kw):
    with pytest.raises(WriteRejected) as e:
        fn(*a, **kw)
    assert e.value.code == code, e.value
    return e.value


# ---------- the machine (section 8) ----------

def test_T1_the_machine_checks_out_exactly_as_section_8_says():
    r = MACHINE.report()
    assert r == {"configs": 3849, "used": 34, "steps": 34, "stuck": 0, "cannot_close": 0, "cyclic_without_outside": False,
                 "longest_without_outside": 78, "sample_or_weak_reach_people": False, "deferred_closed_unread": False}
    enum = CAT.events["CaseStatusChanged"].fields["to_status"].type.args
    assert sorted(enum) == MACHINE.states


def test_T1_a_broken_table_is_caught(tmp_path):
    text = (Path(MACHINE_PATH()).read_text(encoding="utf-8")
            .replace('guard: "sealed_kind != \'deferred\'"', 'guard: "True"'))       # Z1 for every sealed case
    p = tmp_path / "m.yaml"
    p.write_text(text, encoding="utf-8")
    assert Machine(p).report()["deferred_closed_unread"] is True
    cut = Path(MACHINE_PATH()).read_text(encoding="utf-8").replace("  - {id: U5,", "  # - {id: U5,")
    p.write_text(cut, encoding="utf-8")
    r = Machine(p).report()
    assert r["cannot_close"] > 0 and r["used"] == 33


def MACHINE_PATH():
    from evidentia.lifecycle import MACHINE_PATH as P
    return P


# ---------- events per state (section 2.6, 1.W12) ----------

def table_2_6():
    """The table of section 2.6 as the spec writes it: state -> event types."""
    text = SPEC.read_text(encoding="utf-8")
    block = text[text.index("### 2.6"):text.index("## 3.")]
    rows = {}
    for line in block.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 2 or not cells[0].startswith(("`", "Mọi")):
            continue
        states = re.findall(r"`([a-z_]+)`", cells[0]) or ["*"]
        for st in states:
            names = set()
            for m in re.finditer(r"`([A-Z][A-Za-z]+)(?:\{[a-z_, ]+\})?`( \(chỉ `([a-z_]+)`\))?", cells[1]):
                if m.group(3) is None or m.group(3) == st:
                    names.add(m.group(1))
            rows[st] = names
    rows["sealed_scoring"] = (rows["investigating"] | rows["challenging"] | {"InvestigationDecided"}) - {"CaseBudgetExhausted"}
    return rows


def test_T2_the_table_in_code_is_the_table_of_the_spec():
    spec = table_2_6()
    mine = {"ConflictCheckPerformed"}                    # also where people are drawn (my choice, said in the PR)
    for st in ("investigating", "revising", "challenging", "sealed_scoring", "submitted", "insufficient",
               "fallback_delivered", "under_review", "monitoring", "closed"):
        always = set(ANY_OPEN) if st != "closed" else set()
        want = (spec[st] | always) - {"CaseStatusChanged"}  # moves are checked against the machine, not this table
        got = set(ACCEPTS[st]) | always
        if st in ("under_review", "sealed_scoring"):
            got -= mine
        assert got == want, st
    assert set(ANY_OPEN) == spec["*"]


WRITES = {
    "HypothesisProposed": lambda L: L.put("HypothesisProposed", {"hypothesis_id": f"hyp:x{L.n}", "case_id": L.case}, AGENT),
    "AgentStepRecorded": lambda L: L.step(),
    "CaseBudgetExhausted": lambda L: L.put("CaseBudgetExhausted", {"case_id": L.case, "open_questions": []}, SYS),
    "DossierReturned": lambda L: L.returned("V4"),
    "RecordAccessed": lambda L: L.put("RecordAccessed", {"case_id": L.case, "reader": "u:1", "purpose": "review"}, SYS),
    "EvidenceRevalidated": lambda L: L.revalidated(),
    "HypothesisChallenged": lambda L: L.challenge("pass", rnd=1),
    "CaseScopeChanged": lambda L: L.put("CaseScopeChanged", {"case_id": L.case}, AGENT),
}


def life_in(state):
    if state == "sealed_scoring":
        return Life(read_mode="sealed", trigger="random_sample")
    L = Life()
    L.hypothesis()
    path = {"investigating": [], "challenging": ["I1"], "revising": ["I1", "C2"], "submitted": ["I1", "C1"],
            "under_review": ["I1", "C1", "S1"], "monitoring": ["I1", "C1", "S1", "U3"]}[state]
    for sid in path:
        extra = {"assignees": ["u:1"], "draw_proof": {"pool_hash": "0" * 64, "seed_commitment": "0" * 64, "index": 0,
                                                      "excluded": []}} if sid == "S1" else {}
        L.co.move(L.life, sid, **extra)
    return L


@pytest.mark.parametrize("state", ["investigating", "challenging", "revising", "submitted", "under_review", "monitoring",
                                   "sealed_scoring"])
def test_T2_each_event_is_written_only_where_the_table_allows(state):
    for name, write in WRITES.items():
        L = life_in(state)
        ok = name in ACCEPTS[state] or name in ANY_OPEN
        if ok:
            write(L)
        else:
            rejected("W12", write, L)


def test_W12_moves_follow_the_machine_and_its_guards():
    L = Life()
    rejected("W12", L.co.move, L.life, "C1")                         # not challenging
    rejected("W12", L.co.move, L.life, "I2")                         # guard: not yet challenged
    p = {"case_id": L.case, "from_status": "investigating", "to_status": "closed", "reason_code": "disposition"}
    rejected("W12", L.b.led.append, [Submission("CaseStatusChanged", p, L.now(), "observed")], COORD, {L.case: L.b.led.case_head(L.case)})
    L.co.move(L.life, "I1")
    L.co.move(L.life, "C1")
    rejected("W11", L.co.move, L.life, "S1")                         # people need assignees and a draw proof


def test_W12_an_event_for_a_case_that_was_never_opened_is_refused():
    L = Life()
    rejected("unknown_ref", L.put, "HypothesisProposed", {"hypothesis_id": "hyp:z", "case_id": "case:none"}, AGENT, case="case:none")


# ---------- the straight path ----------

def test_T3_alert_investigation_challenge_review_report_close():
    L = Life(pool=("u:1", "u:2"))
    assert L.status == "investigating"
    L.step()
    L.submit()
    assert L.tick() == ["I1"]
    L.challenge("pass")
    L.dossier()
    assert L.tick() == ["C1", "S1"]
    u = min(L.life.assignees)
    L.decide(u, "suspicious_report")
    assert L.tick() == ["U4"]                                         # signed, but the report is not filed yet
    L.request("act:1", "suspicious_activity_report", produced_by="rule_fallback", who="core")
    assert L.tick() == []                                             # an action is pending: no closing
    L.sign(u, "act:1")
    assert L.tick() == []
    L.file(u, "act:1")
    assert L.tick() == ["U5"]
    assert L.history() == ["O1", "I1", "C1", "S1", "U4", "U5"]
    moves = [e for e in L.b.led.case_events(L.case) if e["type"] == "CaseStatusChanged"]
    assert [m["payload"]["reason_code"] for m in moves] == ["started", "ready_for_challenge", "challenge_passed", "assigned",
                                                              "disposed"]
    closed = L.b.led.scan(type_="CaseClosed")[-1]["payload"]
    assert closed["close_reason"] == "disposition" and closed["sealed"] is False


# ---------- challenge and returns ----------

def test_T4_fail_revise_fail_again_hands_in_without_a_second_revision():
    L = Life()
    L.submit()
    L.tick()
    L.challenge("fail")
    assert L.tick() == ["C2"]
    L.submit()
    assert L.tick() == ["R1"]
    L.challenge("fail")
    assert L.tick() == []                                             # no second revision: wait for the hand-in
    L.dossier()
    assert L.tick()[:1] == ["C3"]
    assert L.history().count("C2") == 1


def returned_once(L, overrides=("ov:1",)):
    L.submit(overrides)
    L.tick()
    L.challenge("pass")
    L.returned("V4")
    assert L.tick() == ["C6"]


def test_T5_returned_with_the_same_overrides_hands_in_straight():
    L = Life()
    returned_once(L)
    L.submit(("ov:1",))
    assert L.tick() == []
    L.dossier()
    assert L.tick()[:1] == ["I2"]
    assert L.history().count("I1") == 1


def test_T6_returned_and_an_override_dropped_is_challenged_again():
    L = Life()
    returned_once(L)
    L.submit(())
    assert L.tick() == ["I7", "I1"]
    assert L.status == "challenging"


def test_T7_three_returns_one_only_stale_data_does_not_reach_K():
    L = Life()
    returned_once(L)                                                  # 1
    L.returned("stale_data")                                          # does not count
    assert L.tick() == []
    L.returned("V7")                                                  # 2
    assert L.tick() == ["I5"]
    assert L.status == "investigating"
    L.returned("V4")                                                  # 3
    assert L.tick()[:1] == ["I6"]


# ---------- K and the safe run ----------

def test_T8_get_case_does_not_cut_a_run_of_errors_and_the_safe_run_comes_first():
    L = Life()
    L.errors(2)
    L.step(tool="get_case")
    assert L.co.needs_safe_run(L.case, "investigator") is None
    L.errors(1)
    bad = L.co.needs_safe_run(L.case, "investigator")
    assert bad is not None and bad["step_id"] == f"step:{L.case}:{L.n}"
    assert L.tick() == []                                             # not yet: the safe run has not been tried
    L.step(version="v1+safe")                                         # it worked: the run is back to zero
    assert L.co.k_state(L.life, "investigator").consec == 0
    L.errors(2)
    assert L.tick() == []


def test_T10_the_safe_run_fails_too_fallback_and_priority_stays():
    L = Life(priority="7")
    L.hypothesis()
    L.errors(3)
    L.step(status="error", error_class="semantic", version="v1+safe")
    assert L.tick()[:1] == ["I4"]
    assert L.made == ["rule_fallback"]
    d = L.b.led.scan(type_="DossierSubmitted")[-1]["payload"]
    assert d["produced_by"] == "rule_fallback"
    assert L.status == "under_review" and L.life.priority == "7" and L.history()[-2:] == ["S3", "U6"]   # 7 section 6


def test_total_K_counts_semantic_errors_and_counting_returns_over_the_whole_case():
    L = Life()
    returned_once(L)                                                  # one counting return
    for _ in range(5):
        L.errors(1)
        L.step()
    k = L.co.k_state(L.life, "investigator")
    assert (k.consec, k.total) == (0, 6) and k.hit(L.co.k)
    infra = Life()
    infra.hypothesis()
    for _ in range(4):
        infra.step(status="error", error_class="infra")
        infra.step(status="error", error_class="external_induced")
    assert infra.co.k_state(infra.life, "investigator").total == 0


def test_safe_run_happens_once_per_stay_in_a_phase():
    L = Life()
    L.hypothesis()
    L.errors(3)
    L.step(version="v1+safe")
    L.errors(3)
    assert L.co.needs_safe_run(L.case, "investigator") is None        # already used in this stay
    assert L.tick()[:1] == ["I4"]


# ---------- sessions ----------

def kill_and_resume(seed):
    """An agent script; a session dies after `cut` actions and a new session runs the script again from the ledger."""
    def script(L):
        acts = [lambda: L.hypothesis(), lambda: L.put("AgentStepRecorded", step(1), AGENT),
                lambda: L.put("AgentStepRecorded", step(2), AGENT), lambda: L.put("AgentStepRecorded", step(3, "submit_dossier"), AGENT),
                lambda: L.tick(), lambda: L.put("AgentStepRecorded", step(4, phase="challenging", who="agent:ch"), CHALLENGER),
                lambda: L.challenge("pass", rnd=1), lambda: L.dossier(version=1), lambda: L.tick()]
        return acts

    def step(i, tool="flow", phase="investigating", who="agent:inv"):
        return {"step_id": f"s:{i}", "case_id": "case:1", "phase": phase, "agent_id": who, "agent_version": "v1", "tool": tool,
                "input": {"override_ids": "[]"}, "status": "ok"}

    clean = Life()
    for a in script(clean):
        a()
    rnd = random.Random(seed)
    cut = rnd.randrange(1, len(script(clean)))
    L = Life()
    for a in script(L)[:cut]:
        a()
    for a in script(L):                                               # the new session: everything again, idempotent
        a()
    return clean, L


@pytest.mark.parametrize("seed", range(20))
def test_T11_kill_the_session_anywhere_and_nothing_is_lost_or_written_twice(seed):
    clean, L = kill_and_resume(seed)

    def shape(life):
        return [(e["type"], e["payload"]) for e in life.b.led.case_events(life.case) if e["type"] != "RecordAccessed"]

    assert shape(L) == shape(clean)
    assert L.history() == clean.history()
    assert L.co.used(L.life, "investigator").tool_calls == clean.co.used(clean.life, "investigator").tool_calls


def test_T12_two_sessions_of_one_role_one_case():
    L = Life(policy=LifePolicy(lease_minutes=10))
    assert L.co.acquire(L.case, "investigator", "sess:a")
    assert not L.co.acquire(L.case, "investigator", "sess:b")
    assert L.co.acquire(L.case, "challenger", "sess:c")                # another role is another lease
    L.b.clock.advance(seconds=11 * 60)                                # a dead session loses its lease
    assert L.co.acquire(L.case, "investigator", "sess:b")
    head = L.b.led.case_head(L.case)
    L.step()                                                          # session b writes
    sub = Submission("HypothesisProposed", {"hypothesis_id": "hyp:old", "case_id": L.case, "statement": "x",
                                            "statement_template": "t", "hypothesis_kind": "typology"}, L.now(), "inferred",
                     derived_from=[L.root])
    rejected("stale_case", L.b.led.append, [sub], AGENT, {L.case: head})   # session a wakes up with an old offset


def test_resume_tells_a_new_session_where_it_is_from_the_ledger_only():
    L = Life()
    returned_once(L)
    r = L.co.resume(L.case, "investigator")
    assert r["status"] == "investigating" and r["history"][-1] == ("C6", "returned")
    assert r["returns"] == [[{"check": "V4", "at": "x"}]] and r["hypotheses"] == [f"hyp:{L.case}:0"]
    assert "hypotheses" not in L.co.resume(L.case, "challenger")       # the challenger never inherits the investigator


# ---------- budget ----------

def test_T13_investigator_out_of_tokens_is_insufficient_and_the_challenger_keeps_its_own():
    L = Life()
    L.hypothesis()
    L.step(tool="model_call", tokens=399_999)
    assert L.co.gate(L.case, "investigator", "trace_funds") == "budget_reserved"
    assert L.co.gate(L.case, "investigator", "submit_dossier") is None
    assert L.co.gate(L.case, "challenger", "trace_funds") is None
    L.step(tool="model_call", tokens=1)
    assert L.co.gate(L.case, "investigator", "submit_dossier") == "budget_exhausted"
    assert L.tick()[:1] == ["I3"]
    assert L.made == ["insufficient"] and L.history()[-2:] == ["S2", "U6"]               # 7 section 6
    assert L.b.led.scan(type_="CaseBudgetExhausted")


def test_T14_the_challenger_runs_out_of_time_and_the_dossier_goes_in_not_run():
    L = Life()
    L.submit()
    L.tick()
    L.b.clock.advance(seconds=8 * 3600)                               # 30% of 24 hours is 7.2 hours
    assert L.tick()[:2] == ["C5", "S1"]
    d = L.b.led.scan(type_="DossierSubmitted")[-1]["payload"]
    assert d["challenge_status"] == "not_run" and L.made == ["not_run"]


def test_deadline_stops_while_people_hold_the_case():
    L = Life()
    L.to_review()
    L.b.clock.advance(seconds=40 * 3600)                              # longer than the whole budget, but with people
    assert L.co.used(L.life, "investigator").time_us < 3600 * 1_000_000


# ---------- review ----------

def test_T15_a_third_request_for_more_is_refused():
    L = Life()
    L.to_review()
    for rnd in (1, 2):
        u = min(L.life.assignees)
        L.review(u, "more_requested")
        L.put("CaseBudgetGranted", {"case_id": L.case, "granted_by": u, "round": rnd,
                                    "budget_delta": {"tool_calls": 30, "tokens": 200_000, "deadline": L.now(0.5)}}, human(u))
        assert L.tick() == ["U1"]
        L.to_review()
    u = min(L.life.assignees)
    rejected("W12", L.review, u, "more_requested")
    rejected("W11", L.put, "CaseBudgetGranted", {"case_id": L.case, "granted_by": u, "round": 3,
                                                 "budget_delta": {"tool_calls": 1, "tokens": 1, "deadline": L.now()}}, human(u))
    assert L.co.limits(L.life, "investigator").tool_calls == 60 + 30 + 30


def test_a_grant_above_half_the_opening_budget_is_refused():
    L = Life()
    L.to_review()
    u = min(L.life.assignees)
    rejected("W11", L.put, "CaseBudgetGranted", {"case_id": L.case, "granted_by": u, "round": 1,
                                                 "budget_delta": {"tool_calls": 31, "tokens": 1, "deadline": L.now()}}, human(u))


def test_T16_a_third_reviewer_picks_one_of_the_two_outcomes():
    L = Life()
    L.to_review()
    a = min(L.life.assignees)
    L.co.move(L.life, "U6", assignees=[a, "u:4" if a != "u:4" else "u:3"],
              draw_proof={"pool_hash": "0" * 64, "seed_commitment": "0" * 64, "index": 0, "excluded": []})
    b = min(L.life.assignees - {a})
    L.decide(a, "not_suspicious", need="2")
    L.decide(b, "suspicious_report", need="2")
    assert L.tick() == ["U6"]                                         # a third person is drawn
    c = min(L.life.assignees - {a, b})
    rejected("W12", L.decide, c, "monitor", need="2", until_days=30)
    L.decide(c, "suspicious_report", need="2", review=False)
    assert L.tick() == ["U4"]


def test_T17_a_new_dossier_voids_the_first_signature():
    L = Life()
    L.to_review()
    a = min(L.life.assignees)
    L.decide(a, "not_suspicious", need="2")
    L.revalidated()
    assert L.tick() == ["U2"]
    L.to_review()
    people = sorted(L.life.assignees | {a})
    b = next(u for u in ("u:1", "u:2", "u:3", "u:4") if u != a)
    L.co.move(L.life, "U6", assignees=sorted({a, b} | set(people)),
              draw_proof={"pool_hash": "0" * 64, "seed_commitment": "0" * 64, "index": 0, "excluded": []})
    L.decide(b, "not_suspicious", need="2")
    assert L.tick() == [] and L.life.disposition() is None            # a's signature was on version 1
    rejected("W11", L.decide, a, "not_suspicious", need="2", review=False)   # a must read version 2 first
    L.decide(a, "not_suspicious", need="2")
    assert L.tick()[:1] == ["U4"]


def test_T18_ten_daily_refunds_bring_the_case_back_three_times_then_a_flag():
    L = Life()
    L.to_review()
    back = []
    for _ in range(10):
        L.revalidated()
        steps = L.tick()
        if "U2" in steps:
            back.append(L.b.clock.now_us())
            L.to_review()
        L.b.clock.advance(seconds=86_400)
    assert len(back) == 3 and all(b - a >= DAY_US for a, b in itertools.pairwise(back))
    assert any(a["kind"] == "evidence_changed_flag" for a in L.co.alarms)
    assert L.co.limits(L.life, "investigator").tool_calls == 60 + 3 * 18


def test_two_changes_within_a_day_bring_the_case_back_once():
    L = Life()
    L.to_review()
    L.revalidated()
    assert L.tick() == ["U2"]
    L.to_review()
    L.revalidated()
    assert L.tick() == []


def test_T19_an_approved_report_can_still_be_filed_while_the_case_investigates_again():
    L = Life()
    L.to_review()
    u = min(L.life.assignees)
    L.request("act:1", "suspicious_activity_report", produced_by="rule_fallback", who="core")
    L.sign(u, "act:1")
    L.revalidated()
    L.tick()
    assert L.status == "investigating"
    L.file(u, "act:1")


def test_T21_no_closing_while_an_account_restriction_is_undecided():
    L = Life()
    L.to_review()
    L.request("act:r", "account_restriction", produced_by="rule_fallback", who="core")
    u = min(L.life.assignees)
    L.decide(u, "not_suspicious")
    assert L.tick() == ["U4"]
    rejected("W12", L.b.led.append, [Submission("CaseClosed", {
        "case_id": L.case, "close_reason": "disposition", "disposition_id": f"disp:{L.n}", "closed_by": "coordinator",
        "sealed": True, "key_ref": f"key:{L.case}", "retention_until": L.now(365)}, L.now(), "observed")], COORD,
        {L.case: L.b.led.case_head(L.case)})
    L.sign(u, "act:r", yes=False)
    assert L.tick() == ["U5"]


# ---------- new triggers ----------

def merge_alert(L, i):
    a = L.put("AlertRaised", {"alert_id": f"alert:m{i}", "key_ref": f"key:alert:m{i}", "subject_refs": ["acc:boss"],
                              "typology_id": "typ:x", "retention_until": L.now(400)}, SYS)
    L.put("AlertTriaged", {"alert_id": f"alert:m{i}", "triage_outcome": "merge", "case_id": L.case}, AGENT)
    return a


def test_T22_a_new_alert_merges_into_a_case_under_review_and_nothing_moves():
    L = Life()
    L.to_review()
    merge_alert(L, 1)
    assert L.tick() == [] and L.status == "under_review"
    from evidentia.ledger import Reader
    u = min(L.life.assignees)
    seen = L.b.led.read(Reader("human", u, frozenset({"investigator"}), 3))
    assert any(e["type"] == "AlertTriaged" and "payload" in e for e in seen)


def test_T23_a_new_alert_on_a_monitored_case_starts_it_again():
    L = Life()
    L.to_review()
    L.decide(min(L.life.assignees), "monitor", until_days=60)
    assert L.tick() == ["U3"]
    merge_alert(L, 1)
    assert L.tick() == ["M1"] and L.status == "investigating"


def test_monitoring_ends_by_itself_when_nothing_new_comes():
    L = Life()
    L.to_review()
    L.decide(min(L.life.assignees), "monitor", until_days=30)
    L.tick()
    L.b.clock.advance(seconds=31 * 86_400)
    assert L.tick() == ["M2"]
    closed = L.b.led.scan(type_="CaseClosed")[-1]["payload"]
    assert closed["sealed"] is False and closed["close_reason"] == "disposition"


def test_T24_an_alert_on_a_cluster_with_only_a_weak_sealed_case_opens_a_normal_case():
    L = Life(read_mode="sealed", trigger="victim_report")
    assert L.status == "sealed_scoring" and L.life.counters["sealed_kind"] == "weak"
    L.open("case:2", read_mode="open")
    assert L.b.led.life("case:2").status == "investigating"
    assert L.status == "sealed_scoring" and L.history() == ["O2"]
    rejected("W12", L.open, "case:3", read_mode="open")               # 4.Q11: one open case per cluster


# ---------- sealed cases (section 3) ----------

def decide_open(L, u, outcome):
    chk = next(e for e in L.b.led.case_events(L.case) if e["type"] == "ConflictCheckPerformed")
    L.put("InvestigationDecided", {"decision_for": [L.case], "outcome": outcome, "decided_by": u,
                                   "conflict_check_ref": chk["payload"]["check_id"]}, human(u))


def drawn(L):
    return [e["payload"]["checked_refs"][0] for e in L.b.led.case_events(L.case)
            if e["type"] == "ConflictCheckPerformed" and e["payload"]["purpose"] == "approve"]


def test_T25_sealed_above_the_line_two_yes_close_and_open_a_clean_case_in_one_batch():
    L = Life(read_mode="sealed", trigger="random_sample")
    assert L.co.scored(L.case, "above") is None
    a, b = drawn(L)
    decide_open(L, a, "approved")
    assert L.tick() == []
    decide_open(L, b, "approved")
    assert L.tick() == ["Z1"]
    closed = L.b.led.scan(type_="CaseClosed")[-1]
    opened = L.b.led.scan(type_="CaseOpened")[-1]
    assert closed["payload"]["close_reason"] == "scored_unread" and closed["recorded_at"] == opened["recorded_at"]
    assert opened["payload"]["trigger_kind"] == "sealed_escalation" and opened["payload"]["read_mode"] == "open"
    assert L.b.led.life(opened["payload"]["case_id"]).status == "investigating"


def test_T26_one_no_or_seven_silent_days_close_it_unread():
    L = Life(read_mode="sealed", trigger="random_sample")
    L.co.scored(L.case, "above")
    a, _ = drawn(L)
    decide_open(L, a, "declined")
    assert L.tick() == ["Z1"]
    M = Life(read_mode="sealed", trigger="random_sample")
    M.co.scored(M.case, "not_scored")
    M.b.clock.advance(seconds=7 * 86_400 - 60)
    assert M.tick() == []
    M.b.clock.advance(seconds=120)
    assert M.tick() == ["Z1"]
    assert M.b.led.scan(type_="InvestigationDecided")[-1]["payload"]["outcome"] == "expired"


def test_sealed_below_the_line_closes_unread():
    L = Life(read_mode="sealed", trigger="random_sample")
    assert L.co.scored(L.case, "below") == "Z1"
    assert L.b.led.scan(type_="CaseClosed")[-1]["payload"]["sealed"] is True


def test_T27_toxic_text_hits_K_in_a_sealed_case_and_counts_as_above():
    L = Life(read_mode="sealed", trigger="random_sample")
    L.errors(3)
    L.step(status="error", error_class="semantic", version="v1+safe")
    assert L.tick() == []
    assert len(drawn(L)) == 2                                         # not scored: two people decide


def test_T28_a_deferred_case_waits_for_the_next_period_and_goes_to_people_by_priority():
    L = Life(read_mode="sealed", trigger="alert", priority="3")
    assert L.co.scored(L.case, "below") is None and L.status == "sealed_scoring"
    rejected("W12", L.b.led.append, [Submission("CaseClosed", {
        "case_id": L.case, "close_reason": "scored_unread", "closed_by": "coordinator", "sealed": True,
        "key_ref": f"key:{L.case}", "retention_until": L.now(365)}, L.now(), "observed")], COORD,
        {L.case: L.b.led.case_head(L.case)})
    L.errors(2)                                                       # the sealed run spent its own budget
    assert L.co.release([L.case], slots=1) == [L.case]
    assert L.status == "investigating" and L.life.read_mode == "open"
    assert L.co.used(L.life, "investigator").tool_calls == 0          # the whole investigation budget is there


def test_T28_release_takes_the_highest_priority_first():
    L = Life(read_mode="sealed", trigger="alert", priority="3")
    L.b.people("other")
    from .casekit import record_cluster
    record_cluster(L.b, ["other"], cid="ent:T")
    L.open("case:2", read_mode="sealed", trigger="alert", cluster="ent:T", priority="9")
    assert L.co.release([L.case, "case:2"], slots=1) == ["case:2"]
    assert L.status == "sealed_scoring"


def test_a_big_deferred_case_opens_now_with_two_people():
    L = Life(read_mode="sealed", trigger="alert")
    assert L.co.scored(L.case, "above", harm=10**9 - 1) is None and not drawn(L)
    L.co.scored(L.case, "above", harm=10**9)
    a, b = drawn(L)
    decide_open(L, a, "approved")
    decide_open(L, b, "approved")
    assert L.tick() == ["Z2"] and L.status == "investigating"


# ---------- people ----------

def test_T29_one_eligible_reviewer_left_the_case_waits_and_an_alarm_goes_off():
    L = Life(pool=("u:1",))
    L.submit()
    L.tick()
    L.challenge("pass")
    L.dossier()
    assert L.tick() == ["C1"] and L.status == "submitted"
    assert L.co.alarms[-1]["kind"] == "reviewer_pool_too_small"


def test_reviewer_who_does_not_review_within_five_working_days_is_replaced():
    L = Life()
    L.to_review()
    first = set(L.life.assignees)
    L.b.clock.advance(seconds=4 * 86_400)
    assert L.tick() == []
    L.b.clock.advance(seconds=4 * 86_400)
    assert L.tick() == ["U6"] and not (L.life.assignees & first)


def test_T30_monitoring_90_plus_90_days_then_no_more():
    L = Life()
    L.to_review()
    rejected("W12", L.decide, min(L.life.assignees), "monitor", until_days=91)
    for i in range(2):
        L.decide(min(L.life.assignees), "monitor", until_days=90, review=True)
        assert L.tick() == ["U3"]
        merge_alert(L, i)
        L.tick()
        L.to_review()
    rejected("W12", L.decide, min(L.life.assignees), "monitor", until_days=1)


# ---------- opening ----------

def test_T31_the_triage_agent_cannot_open_a_case_from_a_human_request():
    L = Life()
    p = L.b.led.scan(type_="CaseOpened")[0]["payload"] | {"case_id": "case:9", "trigger_kind": "human_request",
                                                          "subject_cluster_ref": "ent:Z@1", "key_ref": "key:case:9"}
    rejected("W11", L.b.led.append, [Submission("CaseOpened", p, L.now(), "observed")], AGENT, {"case:9": 0})
    L.b.led.append([Submission("CaseOpened", p, L.now(), "observed")], COORD, {"case:9": 0})


def linked(L, src, new, cluster):
    link = Submission("CasesLinked", {"case_a": src, "case_b": new, "shared_refs": ["acc:boss"], "confidence": "0.9",
                                      "proposed_by": "agent:inv"}, L.now(), "inferred", confidence="0.9", derived_from=[L.root])
    p = L.b.led.scan(type_="CaseOpened")[0]["payload"] | {"case_id": new, "trigger_kind": "linked_case", "trigger_ref": "@1",
                                                          "subject_cluster_ref": f"{cluster}@1", "key_ref": f"key:{new}"}
    L.b.led.append([Submission("CaseOpened", p, L.now(), "observed"), link], COORD, {new: 0, src: L.b.led.case_head(src)})


def test_T32_a_case_opened_by_linked_case_does_not_open_another():
    L = Life()
    linked(L, "case:1", "case:2", "ent:T")
    rejected("W12", linked, L, "case:2", "case:3", "ent:U")
    rejected("W11", L.b.led.append, [Submission("CaseOpened", L.b.led.scan(type_="CaseOpened")[0]["payload"] | {
        "case_id": "case:4", "trigger_kind": "linked_case", "subject_cluster_ref": "ent:V@1", "key_ref": "key:case:4"},
        L.now(), "observed")], COORD, {"case:4": 0})


def test_demo_core_refuses_data_revision_and_inbound_trace():
    L = Life()
    for kind in ("data_revision", "inbound_trace"):
        p = L.b.led.scan(type_="CaseOpened")[0]["payload"] | {"case_id": "case:9", "trigger_kind": kind,
                                                              "subject_cluster_ref": "ent:Z@1", "key_ref": "key:case:9"}
        rejected("W11", L.b.led.append, [Submission("CaseOpened", p, L.now(), "observed")], COORD, {"case:9": 0})


# ---------- holes found by mutation ----------

def request(L, action_id, kind, need=None):
    L.request(action_id, kind, need, who="core", produced_by="rule_fallback")


def test_a_report_is_rejected_only_by_two_people():
    L = Life()
    L.to_review()
    request(L, "act:s", "suspicious_activity_report")
    a = min(L.life.assignees)
    L.decide(a, "not_suspicious")
    L.sign(a, "act:s", yes=False)
    assert L.tick() == ["U6", "U4"]                                   # one rejection of two: a second person
    assert L.tick() == []
    L.sign(min(L.life.assignees - {a}), "act:s", yes=False)
    assert L.tick() == ["U5"]


def test_people_read_a_case_only_while_it_waits_for_them():
    from evidentia.ledger import Reader
    L = Life()
    L.to_review()
    reader = Reader("human", min(L.life.assignees), frozenset({"investigator"}), 3)
    ev = L.b.led.scan(type_="DossierSubmitted")[-1]["id"]

    def sees():
        return any(e["id"] == ev and "payload" in e for e in L.b.led.read(reader))

    assert sees()
    L.revalidated()
    assert L.tick() == ["U2"]
    assert not sees()                                                 # back with the agent: people wait


def test_answers_to_questions_spend_their_own_ten_percent():
    L = Life()
    L.to_review()
    before = L.co.used(L.life, "investigator").tool_calls
    for _ in range(6):
        L.step()
    assert L.co.used(L.life, "investigator").tool_calls == before
    assert L.co.used(L.life, "qa").tool_calls == 6
    assert L.co.gate(L.case, "qa", "flow") == "budget_exhausted"


def test_core_and_validator_steps_spend_nothing():
    from evidentia.ledger import Identity
    L = Life()
    L.step(who=Identity("system", "core", "core"))
    L.step(who=Identity("system", "validator", "core"))
    assert L.co.used(L.life, "investigator").tool_calls == 0
    L.step()
    assert L.co.used(L.life, "investigator").tool_calls == 1


def test_the_last_three_calls_are_kept_for_handing_in():
    L = Life()
    L.hypothesis()
    for _ in range(56):
        L.step()
    assert L.co.gate(L.case, "investigator", "flow") is None
    L.step()
    assert L.co.gate(L.case, "investigator", "flow") == "budget_reserved"
    assert L.co.gate(L.case, "investigator", "submit_dossier") is None


def test_a_report_outcome_needs_a_filed_report_to_close():
    L = Life()
    L.to_review()
    L.decide(min(L.life.assignees), "suspicious_report")
    assert L.tick() == ["U4"]
    assert L.tick() == [] and L.status == "under_review"


def test_cleared_case_does_not_close_while_an_action_is_in_force():
    L = Life()
    L.to_review()
    request(L, "act:w", "user_warning")
    assert L.tick() == ["U6"]
    a, b = sorted(L.life.assignees)
    L.sign(a, "act:w")
    L.sign(b, "act:w")
    L.execute("act:w")
    L.decide(a, "not_suspicious")
    assert L.tick() == ["U4"]
    assert L.tick() == []
    L.revoke(a, "act:w")
    assert L.tick() == []                                             # the claims still hold: two people (9.Q11)
    L.revoke(b, "act:w")
    assert L.tick() == ["U5"]
    closed = L.b.led.scan(type_="CaseClosed")[-1]["payload"]
    assert closed["sealed"] is True and closed["retention_until"] == L.now(365)


def test_retention_follows_the_outcome():
    L = Life()
    L.to_review()
    L.decide(min(L.life.assignees), "monitor", until_days=10)
    L.tick()
    L.b.clock.advance(seconds=11 * 86_400)
    assert L.tick() == ["M2"]
    assert L.b.led.scan(type_="CaseClosed")[-1]["payload"]["retention_until"] == L.now(5 * 365)


def test_a_case_from_a_human_request_gets_half_the_budget():
    L = Life(trigger="human_request")
    assert L.b.led.scan(type_="CaseOpened")[-1]["payload"]["budget"]["tool_calls"] == 30
    assert Life().b.led.scan(type_="CaseOpened")[-1]["payload"]["budget"]["tool_calls"] == 60


def test_after_a_crash_the_not_run_dossier_is_not_handed_in_twice():
    L = Life()
    L.submit()
    L.tick()
    L.co._dossier(L.life, "not_run")                                  # the coordinator died right after this
    assert L.tick()[:1] == ["C5"]
    assert len([e for e in L.b.led.scan(type_="DossierSubmitted") if e["payload"]["challenge_status"] == "not_run"]) == 1


def close_cleared(L):
    L.decide(min(L.life.assignees), "not_suspicious")
    assert L.tick() == ["U4", "U5"] and L.status == "closed"


def test_W12_an_alert_opens_a_case_only_while_it_is_being_opened():
    L = Life()
    L.put("AlertRaised", {"alert_id": "alert:x", "key_ref": "key:alert:x", "subject_refs": ["acc:boss"],
                          "typology_id": "typ:x", "retention_until": L.now(400)}, SYS)
    rejected("W12", L.put, "AlertTriaged", {"alert_id": "alert:x", "triage_outcome": "open_case", "case_id": L.case},
             AGENT)
    L.put("AlertTriaged", {"alert_id": "alert:x", "triage_outcome": "merge", "case_id": L.case}, AGENT)


def test_W12_a_closed_case_is_read_only_for_audit():
    L = Life()
    L.to_review()
    close_cleared(L)
    read = {"case_id": L.case, "reader": "u:1", "refs": [], "queue_ref": None}
    rejected("W12", L.put, "RecordAccessed", read | {"purpose": "review"}, SYS)
    L.put("RecordAccessed", read | {"purpose": "audit"}, SYS)


def test_W12_a_dossier_goes_to_the_challenger_before_it_is_handed_in():
    L = Life()
    L.hypothesis()
    L.step()
    rejected("W12", L.dossier)


def test_W11_close_reason_follows_the_state_the_case_closes_from():
    L = Life()
    L.to_review()
    request(L, "act:r", "account_restriction")                       # keeps the case open after U4
    L.decide(min(L.life.assignees), "not_suspicious")
    assert L.tick() == ["U4"]
    rejected("W11", L.b.led.append, [Submission("CaseClosed", {
        "case_id": L.case, "close_reason": "scored_unread", "closed_by": "coordinator", "sealed": True,
        "key_ref": f"key:{L.case}", "retention_until": L.now(365)}, L.now(), "observed")], COORD,
        {L.case: L.b.led.case_head(L.case)})


def test_an_action_short_of_approvals_lapses_with_a_new_dossier():
    L = Life()
    L.to_review()
    request(L, "act:w", "user_warning")
    assert L.tick() == ["U6"]
    L.sign(min(L.life.assignees), "act:w")
    L.revalidated()
    assert L.tick() == ["U2"]
    L.to_review()
    L.decide(min(L.life.assignees), "not_suspicious")
    assert L.tick() == ["U4", "U5"]                                    # the old request no longer holds the case


def test_the_investigator_clock_stops_when_the_case_goes_to_the_challenger():
    L = Life()
    L.hypothesis()
    L.b.clock.advance(seconds=2 * 3600)
    L.submit()
    assert L.tick()[:1] == ["I1"]
    L.b.clock.advance(seconds=5 * 3600)
    t = L.co.used(L.life, "investigator").time_us
    assert 2 * 3600 * 1_000_000 <= t < 3 * 3600 * 1_000_000


def test_a_safe_step_that_works_takes_one_error_off_total_K():
    L = Life()
    L.hypothesis()
    L.errors(3)
    L.step(version="v1+safe")
    assert L.co.k_state(L.life, "investigator").total == 2


def test_a_reviewer_who_has_read_the_dossier_is_not_replaced_after_five_days():
    L = Life()
    L.to_review()
    before = set(L.life.assignees)
    L.review(min(before))
    L.b.clock.advance(seconds=9 * 86_400)
    assert L.tick() == [] and L.life.assignees == before


# ---------- the ledger keeps the last fold (speed only: the same life as folding from the start) ----------

def fresh(L):
    """The case folded from all its events, without the kept fold."""
    L.b.led._lives.clear()
    return L.b.led.life(L.case)


def test_a_kept_fold_gives_the_same_life_as_folding_from_the_start():
    L = Life()
    seen = []
    for step in (lambda: None, L.to_review, lambda: L.request("act:r", "account_restriction"),
                 lambda: L.review(min(L.life.assignees)), lambda: L.decide(min(L.life.assignees), "not_suspicious")):
        step()
        L.tick()
        kept = L.b.led.life(L.case)
        assert kept == fresh(L)
        seen.append(kept.status)
    assert seen[0] == "investigating" and seen[-1] == "under_review" and kept.counters["disposed"]


def test_a_kept_fold_is_not_changed_by_its_caller():
    L = Life()
    L.to_review()
    got = L.b.led.life(L.case)
    got.status, got.assignees = "closed", set()
    again = L.b.led.life(L.case)
    assert again.status == "under_review" and again.assignees and again == fresh(L)
    assert fold(L.case, []) is None


def test_a_kept_fold_is_dropped_when_what_it_folded_is_rolled_back():
    """A group of writes that never commits (a crash before its end) takes its events away; a fold kept from inside
    it must not outlive them, also when the next write lands on the same offset with another id."""
    L = Life()
    L.to_review()
    led = L.b.led
    with led.group():
        L.request("act:r", "account_restriction")
        assert "act:r" in led.life(L.case).actions                # kept, with the event of the group
        led.db.execute("ROLLBACK")                                  # the group is lost
    assert "act:r" not in led.life(L.case).actions
    led.life(L.case)
    with led.group():
        L.request("act:r", "account_restriction")
        led.life(L.case)
        led.db.execute("ROLLBACK")
    L.request("act:q", "account_restriction")                      # same offset, another event
    got = led.life(L.case)
    assert "act:q" in got.actions and "act:r" not in got.actions and got == fresh(L)


def mutables(x, path="", out=None, skip=("history[",)):
    """Every container or plain dataclass inside x, by id, except the rows of history (never changed once written)."""
    from dataclasses import fields, is_dataclass
    out = {} if out is None else out
    if any(path.startswith(f".{s}") for s in skip):
        return out
    if isinstance(x, (dict, list, set)) or (is_dataclass(x) and not x.__dataclass_params__.frozen):
        out[id(x)] = path
    items = (x.items() if isinstance(x, dict) else enumerate(x) if isinstance(x, (list, tuple)) else
             ((f.name, getattr(x, f.name)) for f in fields(x)) if is_dataclass(x) else ())
    for k, v in items:
        mutables(v, f"{path}.{k}" if is_dataclass(x) else f"{path}[{k!r}]", out)
    return out


def test_a_clone_shares_nothing_a_fold_changes():
    L = Life()
    L.to_review()
    L.request("act:r", "account_restriction")
    u = min(L.life.assignees)
    L.review(u)
    L.add_people("u:4")
    L.sign("u:4", "act:r")
    life = L.life
    assert life.actions and life.reviewed and life.history and life.accessed
    twin = life.clone()
    assert twin == life
    shared = set(mutables(twin)) & set(mutables(life))
    assert not shared, [mutables(twin)[i] for i in shared]
    twin.actions["act:r"].approvals.add("u:x")
    twin.reviewed[u].append("x")
    twin.counters["round"] = 99
    assert life == L.life                                                  # the original is as it was


# ---------- the key of HypothesisChallenged across visits (round starts again at U1, U2, M1, M3) ----------

def grant(L, rnd):
    u = min(L.life.assignees)
    L.review(u, "more_requested")
    L.put("CaseBudgetGranted", {"case_id": L.case, "granted_by": u, "round": rnd,
                                "budget_delta": {"tool_calls": 30, "tokens": 200_000, "deadline": L.now(0.5)}}, human(u))
    assert L.tick() == ["U1"]


def test_1_W5_the_same_hypothesis_is_challenged_again_after_more_was_requested():
    L = Life()
    L.to_review()
    hid = L.hyps()[-1]
    for rnd in (1, 2):
        grant(L, rnd)
        assert L.life.visit == rnd and L.life.counters["round"] == 0
        L.submit()                                                     # the latest hypothesis, not a new one
        L.tick()
        L.challenge("pass")
        L.dossier()
        L.tick()
    got = [(e["payload"]["hypothesis_id"], e["payload"]["visit"], e["payload"]["round"])
           for e in L.b.led.case_events(L.case) if e["type"] == "HypothesisChallenged"]
    assert got == [(hid, 0, 1), (hid, 1, 1), (hid, 2, 1)]


@pytest.mark.parametrize("step", ["U2", "M1", "M3", "I1"])
def test_visit_counts_the_returns_to_investigating_only(step):
    from evidentia.lifecycle import CaseLife
    life = CaseLife.__new__(CaseLife)
    life.history = [{"step": "O1"}, {"step": "U1"}, {"step": step}]
    assert life.visit == (1 if step == "I1" else 2)


def test_W11_a_challenge_of_another_visit_is_refused():
    L = Life()
    L.to_review()
    grant(L, 1)
    L.submit()
    L.tick()
    hid = L.hypothesis()
    rejected("W11", L.put, "HypothesisChallenged", {"hypothesis_id": hid, "case_id": L.case, "visit": 3, "round": 1,
                                                    "verdict": "pass", "override_verdicts": [],
                                                    "tests_run": [L.last_step()]}, CHALLENGER)
