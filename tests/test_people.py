"""Drawing people, who is left out, the conflict check (part 7 sections 5.1–5.3) and the second person (section 6)."""

import itertools

import pytest

from evidentia.approvals import disposition_gate, required, risky_clear
from evidentia.coordinator import Coordinator
from evidentia.ledger import Identity, Submission, WriteRejected
from evidentia.network import recorded_clusters
from evidentia.people import (
    CLEAR,
    LINKED,
    UNKNOWN,
    DrawPolicy,
    Staff,
    commitment,
    conflict,
    left_out,
    order,
    pick,
    replay,
)

from .bank import Bank
from .casekit import record_cluster
from .lifekit import AGENT, Life

SEED = b"period-seed"
SIX = [f"u:{i}" for i in range(1, 7)]


# ---------- the order (5.1) ----------

def test_5_1_the_order_is_fixed_by_seed_purpose_and_job():
    a = order(SEED, "review", "case:1", SIX)
    assert a == order(SEED, "review", "case:1", list(reversed(SIX)))
    jobs = {tuple(order(SEED, "review", f"case:{k}", SIX)) for k in range(10)}
    purposes = {tuple(order(SEED, f"p{k}", "case:1", SIX)) for k in range(10)}
    assert len(jobs) > 5 and len(purposes) > 5                         # each job and purpose has its own order
    assert order(b"other", "review", "case:1", SIX) != a


def test_T29_replaying_a_draw_with_the_opened_seed_gives_the_same_people():
    chosen, proof = pick(SEED, "review", "case:1", SIX, {"u:3"}, 2)
    assert "u:3" not in chosen and proof["excluded"] == ["u:3"]
    assert proof["seed_commitment"] == commitment(SEED)
    assert replay(SEED, "review", "case:1", SIX, proof, 2) == chosen
    with pytest.raises(ValueError):
        replay(b"guess", "review", "case:1", SIX, proof, 2)
    with pytest.raises(ValueError):
        replay(SEED, "review", "case:1", SIX[:5], proof, 2)


def test_T31_fewer_than_two_eligible_waits_and_nothing_is_loosened():
    assert pick(SEED, "review", "case:1", ["u:1", "u:2"], {"u:2"}, 1) is None
    assert pick(SEED, "review", "case:1", ["u:1", "u:2"], set(), 1) is not None


def test_T31_the_case_waits_in_submitted_with_an_alarm():
    L = Life(pool=("u:1", "u:2"))
    L.co.staff = [Staff("u:1"), Staff("u:2", accounts=None)]               # u:2 has not declared: unknown
    L.hypothesis(new=True)
    L.submit()
    L.tick()
    L.challenge("pass")
    L.dossier()
    L.tick()
    assert L.status == "submitted"
    assert any(a["kind"] == "reviewer_pool_too_small" for a in L.co.alarms)


def test_5_1_the_person_drawn_is_the_first_eligible_in_the_order():
    L = Life(pool=tuple(SIX))
    L.to_review()
    assert L.life.assignees == {order(L.co.seed_key, "review", L.case, SIX)[0]}


def test_T30_a_person_who_does_not_act_is_followed_by_the_next_in_the_same_order():
    L = Life(pool=tuple(SIX))
    L.to_review()
    ranked = order(L.co.seed_key, "review", L.case, SIX)
    seen = [next(iter(L.life.assignees))]
    for _ in range(3):
        L.b.clock.advance(seconds=8 * 86_400)                              # past the review SLA, nobody reviewed
        assert L.tick() == ["U6"]
        seen.append(next(iter(L.life.assignees)))
    assert seen == ranked[:4]
    alarms = [a for a in L.co.alarms if a["kind"] == "redraw_max"]
    assert [a["redraws"] for a in alarms] == [3]                           # the third replacement on one case


def test_5_1_the_conflict_check_is_written_before_the_draw_for_every_person_examined():
    L = Life(pool=tuple(SIX))
    first = order(L.co.seed_key, "review", L.case, SIX)[0]
    L.co.staff = [Staff(u, accounts=None if u == first else ()) for u in SIX]
    L.to_review()
    checks = [e["payload"] for e in L.b.led.case_events(L.case) if e["type"] == "ConflictCheckPerformed"]
    assert [(c["checked_refs"][0], c["result"]) for c in checks][:2] == [(first, UNKNOWN), (checks[1]["checked_refs"][0],
                                                                                           CLEAR)]
    assert first not in L.life.assignees


def test_5_1_a_reviewer_holding_too_many_cases_is_not_in_the_pool():
    b = Bank()
    b.people("boss", "boss2")
    record_cluster(b, ["boss"], cid="ent:S")
    record_cluster(b, ["boss2"], cid="ent:T")
    one = Life(bank=b, pool=("u:1", "u:2", "u:3"), cluster="ent:S")
    one.co.draws = DrawPolicy(reviewer_open_max=1)
    one.to_review()
    busy = next(iter(one.life.assignees))
    two = Life(bank=b, pool=("u:1", "u:2", "u:3"), cluster="ent:T", case_id="case:2")
    two.co.draws = DrawPolicy(reviewer_open_max=1)
    two.to_review()
    assert busy not in two.life.assignees


# ---------- the conflict check (5.3) ----------

def town():
    b = Bank()
    b.person("boss", phone="tok:boss")
    b.account("acc:boss", "boss")
    b.person("ext", phone="tok:ext")
    b.account("acc:ext", "ext")
    b.person("staff1", phone="tok:boss")                                   # shares the boss's phone
    b.account("acc:s1", "staff1")
    b.person("staff2")
    b.account("acc:s2", "staff2")
    b.person("staff3", phone="tok:ext")
    b.account("acc:s3", "staff3")
    ms = [{"ref": "party:boss", "c": "0.95", "tier": "core", "basis_families": ["identity"]},
          {"ref": "party:ext", "c": "0.9", "tier": "extended", "basis_families": ["identity"]}]
    b.led.append([Submission("EntityResolved", {"resolved_entity_id": "ent:K", "version": 1, "members": ms,
                                                "confidence": "0.9"}, b.now(), "inferred", confidence="0.9",
                             derived_from=[b.led.scan(1, 1)[0]["id"]])], Identity("system", "core", "core"))
    return b


def check(b, staff):
    off = b.led.head()["ledger_offset"]
    return conflict(b.world(), staff, recorded_clusters(b.led, off)["ent:K"], b.clock.now_us(), 5)


def test_5_3_a_shared_identifier_with_a_core_or_extended_member_is_linked():
    b = town()
    assert check(b, Staff("u:1", accounts=("acc:s1",))) == (LINKED, ["party:boss"])
    assert check(b, Staff("u:3", accounts=("acc:s3",))) == (LINKED, ["party:ext"])
    assert check(b, Staff("u:2", accounts=("acc:s2",))) == (CLEAR, [])


def test_5_3_a_direct_transfer_with_a_core_member_within_a_year_is_linked():
    b = town()
    b.pay("acc:s2", "acc:boss", 100)
    assert check(b, Staff("u:2", accounts=("acc:s2",))) == (LINKED, ["party:boss"])
    b.days(366)
    assert check(b, Staff("u:2", accounts=("acc:s2",))) == (CLEAR, [])


def test_5_3_a_direct_transfer_with_an_extended_member_alone_is_not():
    b = town()
    b.pay("acc:s2", "acc:ext", 100)
    assert check(b, Staff("u:2", accounts=("acc:s2",)))[0] == CLEAR


def test_T32_staff_who_declared_no_account_here_are_clear_and_undeclared_are_unknown():
    b = town()
    assert check(b, Staff("u:9", accounts=())) == (CLEAR, [])
    assert check(b, Staff("u:9", accounts=None)) == (UNKNOWN, [])


# ---------- who is left out (5.2) ----------

def request(b, who, cluster, rid="req:1"):
    p = {"request_id": rid, "requested_by": who, "basis_kind": "suspicious_behavior", "basis_commitment": "0" * 64,
         "subject_refs": [f"{cluster}@1"], "scope": {"accounts": ["acc:boss"], "institutions": ["inst:a"], "window": {"from": b.now(), "to": b.now()}},
         "key_ref": f"key:{rid}", "retention_until": b.now()}
    b.led.append([Submission("InvestigationRequested", p, b.now(), "observed")], Identity("human", who, who))


def test_7_Q8_who_asked_about_the_cluster_is_left_out_for_180_days_even_if_no_case_came_of_it():
    L = Life(pool=tuple(SIX))
    request(L.b, "u:5", "ent:S")
    out = left_out(L.b.led, L.case, L.b.led.head()["ledger_offset"], L.b.clock.now_us())
    assert "u:5" in out
    assert "u:5" not in left_out(L.b.led, L.case, L.b.led.head()["ledger_offset"], L.b.clock.now_us() + 181 * 86_400_000_000)


def test_5_2_a_signer_on_the_case_is_left_out_of_the_next_draw():
    L = Life(pool=tuple(SIX))
    L.to_review()
    u = next(iter(L.life.assignees))
    L.decide(u, "suspicious_report")
    assert u in left_out(L.b.led, L.case, L.b.led.head()["ledger_offset"], L.b.clock.now_us())


def test_5_2_whoever_decided_the_sealed_case_is_left_out_of_its_escalation():
    L = Life(pool=tuple(SIX), read_mode="sealed", trigger="human_request")
    L.co.scored(L.case, "above")
    checks = {e["payload"]["checked_refs"][0]: e["id"] for e in L.b.led.case_events(L.case)
              if e["type"] == "ConflictCheckPerformed" and e["payload"]["result"] == CLEAR}
    approvers = order(L.co.seed_key, "approve", L.case, SIX)[:2]
    for u in approvers:
        L.put("InvestigationDecided", {"decision_for": [L.case], "outcome": "approved", "decided_by": u,
                                       "draw_proof": {"pool_hash": "0" * 64, "seed_commitment": "0" * 64,
                                                      "index": 0, "excluded": []},
                                       "conflict_check_ref": checks[u]}, Identity("human", u, u))
    L.tick()
    esc = f"{L.case}:esc"
    out = left_out(L.b.led, esc, L.b.led.head()["ledger_offset"], L.b.clock.now_us())
    assert set(approvers) <= out


# ---------- the second person (section 6) ----------

V = {"typology": {"hypothesis_kind": "typology", "id": "ponzi"},
     "look_alike": {"hypothesis_kind": "look_alike", "id": "hui"},
     "novel_legit": {"hypothesis_kind": "novel_legit", "id": "novel_legit"},
     "unclassified": {"hypothesis_kind": "unclassified", "id": "unclassified"},
     "no_match": {"hypothesis_kind": "no_match", "id": "no_match"}}


def dossier(c1, agent, produced="agent", reason=None, challenge="run", flags=(), overrides=()):
    d = {"c1_verdict": {"top": V[c1], "ranking": []}, "agent_verdict": {"top": V[agent], "ranking": []},
         "produced_by": produced, "challenge_status": challenge, "flags": list(flags),
         "overrides": [{"id": o} for o in overrides]}
    if reason:
        d["fallback_reason"] = reason
    return d


def oracle(c1, agent, produced, reason, challenge, flags, ambiguous):
    """Section 6, written out case by case."""
    suspicious = c1 == "typology"
    weak = produced == "rule_fallback" or reason == "insufficient" or challenge == "not_run" or bool(flags)
    if suspicious and weak:
        return True
    if agent != c1 and ambiguous:
        return True
    if agent == "novel_legit":
        return True
    return suspicious and agent != c1


def test_T33_every_combination_of_section_6_no_risky_clearing_passes_with_one_person():
    n_risky = 0
    for c1, agent, produced, reason, challenge, flags, amb, outcome in itertools.product(
            ["typology", "look_alike", "unclassified", "no_match"], list(V), ["agent", "rule_fallback"],
            [None, "insufficient"], ["run", "not_run"], [(), ("stale_claims_dropped",)], [False, True],
            ["not_suspicious", "monitor", "suspicious_report"]):
        d = dossier(c1, agent, produced, reason, challenge, flags, ["ov:1"] if amb else [])
        risky = risky_clear(d, {"ov:1"} if amb else set())
        assert risky == oracle(c1, agent, produced, reason, challenge, flags, amb)
        need = required(outcome, risky)
        assert need == (2 if risky and outcome != "suspicious_report" else 1)
        n_risky += risky and outcome != "suspicious_report"
    assert n_risky > 0


def test_7_Q1_monitor_needs_a_second_person_like_not_suspicious():
    d = dossier("typology", "look_alike")
    assert required("monitor", risky_clear(d, set())) == required("not_suspicious", risky_clear(d, set())) == 2


def test_section_6_an_ambiguous_override_matters_only_when_the_verdict_rests_on_it():
    assert not risky_clear(dossier("look_alike", "look_alike", overrides=["ov:1"]), {"ov:1"})
    assert risky_clear(dossier("look_alike", "unclassified", overrides=["ov:1"]), {"ov:1"})
    assert not risky_clear(dossier("look_alike", "unclassified", overrides=["ov:2"]), {"ov:1"})


def lowered_case():
    L = Life(pool=tuple(SIX))
    L.led_gate = L.b.led.gates.setdefault("DispositionRecorded", disposition_gate)
    L.hypothesis(new=True)
    L.submit()
    L.tick()
    L.challenge("pass")
    L.put("DossierSubmitted", L.dossier_payload(1) | {"c1_verdict": {"top": V["typology"], "ranking": ["ponzi"]},
                                                       "agent_verdict": {"top": V["look_alike"], "ranking": []}},
          AGENT)
    L.tick()
    assert L.status == "under_review"
    return L


def test_T34_a_disposition_that_claims_one_approval_when_two_are_needed_is_refused():
    L = lowered_case()
    u = next(iter(L.life.assignees))
    with pytest.raises(WriteRejected, match="needs 2 people"):
        L.decide(u, "not_suspicious", need="1")
    L.decide(u, "not_suspicious", need="2", review=False)


def test_section_6_a_report_needs_one_person_even_when_the_agent_lowered_the_typology():
    L = lowered_case()
    L.decide(next(iter(L.life.assignees)), "suspicious_report", need="1")


def test_section_6_without_a_dossier_the_gate_has_nothing_to_check():
    class Empty:
        @staticmethod
        def case_events(case_id):
            return []
    assert disposition_gate({"case_id": "c", "outcome": "not_suspicious", "approvals_required": "1"}, None,
                            Empty()) == []


def test_coordinator_accepts_a_plain_pool_as_people_without_accounts():
    co = Coordinator(Bank().led, pool=["u:2", "u:1"])
    assert co.pool == ["u:1", "u:2"] and all(s.accounts == () for s in co.staff)


def test_5_2_a_conflict_check_that_is_not_clear_leaves_the_person_out_of_later_draws():
    L = Life(pool=tuple(SIX))
    L.to_review()
    L.put("ConflictCheckPerformed", {"check_id": "chk:x", "purpose": "assign", "case_id": L.case,
                                     "checked_refs": ["u:4"], "result": "linked", "link_refs": ["party:boss"]},
          Identity("coordinator", "coordinator", "core"))
    assert "u:4" in left_out(L.b.led, L.case, L.b.led.head()["ledger_offset"], L.b.clock.now_us())


def test_section_6_the_gate_reads_unresolved_ambiguous_from_the_challenge():
    def events(status):
        return [{"type": "DossierSubmitted", "payload": dossier("look_alike", "unclassified", overrides=["ov:1"])},
                {"type": "HypothesisChallenged", "payload": {"override_verdicts": [{"override_id": "ov:1",
                                                                                     "status": status}]}}]

    class Led:
        def __init__(self, evs):
            self.evs = evs

        def case_events(self, case_id):
            return self.evs
    p = {"case_id": "c", "outcome": "not_suspicious", "approvals_required": "1"}
    assert disposition_gate(p, None, Led(events("unresolved_ambiguous")))
    assert disposition_gate(p, None, Led(events("stands"))) == []


def test_5_3_a_person_who_has_not_declared_is_unknown_even_when_the_cluster_is_not_recorded():
    b = Bank()
    b.people("boss")
    L = Life(bank=b, pool=tuple(SIX), cluster="ent:none")
    assert L.co._conflict(L.life, "u:1") == (CLEAR, [])
    L.co.staff = [Staff("u:1", accounts=None)]
    assert L.co._conflict(L.life, "u:1") == (UNKNOWN, [])


def test_5_3_the_coordinator_leaves_out_a_reviewer_who_paid_the_boss():
    b = Bank()
    b.people("boss")
    record_cluster(b, ["boss"], cid="ent:S")
    b.person("st")
    b.account("acc:st", "st")
    b.pay("acc:st", "acc:boss", 10)
    L = Life(bank=b, pool=tuple(SIX), cluster="ent:S")
    first = order(L.co.seed_key, "review", L.case, SIX)[0]
    L.co.staff = [Staff(u, accounts=("acc:st",) if u == first else ()) for u in SIX]
    L.to_review()
    check = next(e["payload"] for e in L.b.led.case_events(L.case) if e["type"] == "ConflictCheckPerformed")
    assert check["checked_refs"] == [first] and check["result"] == LINKED and check["link_refs"] == ["party:boss"]
    assert first not in L.life.assignees
