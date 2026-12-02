"""The sealed mode: the result, the card, and alerts on a cluster under a sealed run (part 7 section 3, 7.S3)."""

import pytest

from evidentia.coordinator import Coordinator
from evidentia.intake import Intake
from evidentia.ledger import Reader, Submission, WriteRejected
from evidentia.people import Staff
from evidentia.reports import Reports, all_of
from evidentia.sealed import (
    ABOVE,
    BELOW,
    NOT_SCORED,
    card,
    card_for,
    coverage_band,
    handed_in,
    harm_band,
    result,
    size_band,
)

from .bank import SYS
from .lifekit import AGENT, Life, human
from .test_intake import SEED, fan_in, staff
from .test_intake import ask as ask_request
from .test_intake import decide as decide_request


def verdict(kind, id_="typ:x"):
    return {"top": {"hypothesis_kind": kind, "id": id_}, "ranking": [id_]}


def dossier(c1="no_match", agent="no_match", **kw):
    return {"c1_verdict": verdict(c1), "agent_verdict": verdict(agent), "produced_by": "agent",
            "challenge_status": "run", "flags": [], "overrides": [], "fallback_reason": None} | kw


# ---------- 3.2: the result ----------

def test_7_T9_the_agent_lowering_a_typology_with_novel_legit_is_above():
    d = dossier("typology", "novel_legit", overrides=[{"id": "o1"}])
    assert result(d, set()) == ABOVE


@pytest.mark.parametrize("c1,agent", [("typology", "look_alike"), ("no_match", "typology"),
                                      ("unclassified", "no_match"), ("no_match", "unclassified")])
def test_7_Q4_either_verdict_suspicious_is_above(c1, agent):
    assert result(dossier(c1, agent), set()) == ABOVE


def test_3_2_clean_on_a_condition_that_needs_a_second_person_is_above():
    assert result(dossier("no_match", "novel_legit"), set()) == ABOVE
    moved = dossier("look_alike", "no_match", overrides=[{"id": "o1"}])
    assert result(moved, {"o1"}) == ABOVE
    assert result(moved, set()) == BELOW


def test_3_2_clean_on_both_verdicts_is_below():
    assert result(dossier("no_match", "no_match"), set()) == BELOW
    assert result(dossier("look_alike", "look_alike"), set()) == BELOW


def test_3_2_a_dossier_the_checker_could_not_replay_is_not_scored():
    assert result(dossier("no_match", "no_match", produced_by="rule_fallback", fallback_reason="x"), set()) == NOT_SCORED


# ---------- the coordinator scores a handed-in sealed run ----------

ROWS = [{"typology_id": "typ:x", "indicator_id": "i1", "state": "met", "explained_by": "-", "coverage": "0.95",
         "evidence": []},
        {"typology_id": "typ:x", "indicator_id": "i2", "state": "failed", "explained_by": "-", "coverage": "0.75",
         "evidence": []},
        {"typology_id": "typ:y", "indicator_id": "j1", "state": "met", "explained_by": "-", "coverage": "0.5",
         "evidence": []}]


def hand_in(L, c1="typology", agent="typology", harm=0, challenge=True, rows=ROWS):
    L.hypothesis()
    if challenge:
        L.challenge("pass")
    p = L.dossier_payload(L.dossier_version() + 1, "run" if challenge else "not_run")
    p |= {"c1_verdict": verdict(c1), "agent_verdict": verdict(agent), "amount_at_risk": harm,
          "indicator_table": rows}
    L.put("DossierSubmitted", p, AGENT)


def approvers(L):
    return [e["payload"]["checked_refs"][0] for e in L.b.led.case_events(L.case)
            if e["type"] == "ConflictCheckPerformed" and e["payload"]["purpose"] == "approve"
            and e["payload"]["result"] == "clear"]


def test_3_2_a_sealed_run_handed_in_above_goes_to_two_people():
    L = Life(read_mode="sealed", trigger="random_sample")
    hand_in(L)
    L.tick()
    assert len(approvers(L)) == 2 and L.status == "sealed_scoring"


def test_3_2_a_sealed_run_handed_in_below_closes_unread():
    L = Life(read_mode="sealed", trigger="random_sample")
    hand_in(L, "no_match", "no_match")
    assert L.tick() == ["Z1"]
    assert L.b.led.scan(type_="CaseClosed")[-1]["payload"]["close_reason"] == "scored_unread"


def test_3_2_a_dossier_before_its_challenge_does_not_end_the_run():
    L = Life(read_mode="sealed", trigger="random_sample")
    hand_in(L, "no_match", "no_match", challenge=False)
    L.put("DossierSubmitted", L.dossier_payload(L.dossier_version() + 1, "run")
          | {"c1_verdict": verdict("no_match"), "agent_verdict": verdict("no_match")}, AGENT)
    assert handed_in(L.b.led, L.case)["challenge_status"] == "not_run"     # the earlier one said not_run
    M = Life(read_mode="sealed", trigger="random_sample")
    M.hypothesis()
    M.put("DossierSubmitted", M.dossier_payload(1, "run") | {"c1_verdict": verdict("no_match"),
                                                             "agent_verdict": verdict("no_match")}, AGENT)
    assert handed_in(M.b.led, M.case) is None
    assert M.tick() == [] and M.status == "sealed_scoring"


def test_3_2_budget_or_time_used_up_is_not_scored_and_counts_as_above():
    L = Life(read_mode="sealed", trigger="random_sample")
    L.b.clock.advance(seconds=23 * 3600)
    assert L.tick() == [] and approvers(L) == []
    L.b.clock.advance(seconds=2 * 3600)
    L.tick()
    assert len(approvers(L)) == 2


def test_3_4_a_deferred_case_below_waits_and_a_large_harm_above_goes_to_people_now():
    L = Life(read_mode="sealed", trigger="alert")
    hand_in(L, "no_match", "no_match")
    assert L.tick() == [] and L.status == "sealed_scoring" and approvers(L) == []
    M = Life(read_mode="sealed", trigger="alert")
    hand_in(M, harm=10**9 - 1)
    assert M.tick() == [] and approvers(M) == []
    N = Life(read_mode="sealed", trigger="alert")
    hand_in(N, harm=10**9)
    N.tick()
    assert len(approvers(N)) == 2


# ---------- 3.3: the card ----------

def test_7_Q11_the_card_has_codes_and_bands_only():
    L = Life(read_mode="sealed", trigger="random_sample")
    hand_in(L, harm=250_000_000)
    L.tick()
    got = card(L.b.led, L.case, ABOVE)
    assert got == {"result": "above", "cluster_size": "1", "top_kind": "typology", "typology": "typ:x",
                   "indicators": [("i1", "met", "90_up"), ("i2", "failed", "70_90")], "harm": "100m_1b"}
    text = repr(got)
    assert "acc:" not in text and "party:" not in text and "250" not in text


def test_3_3_the_card_shows_the_suspicious_checker_verdict_when_the_agent_cleared_it():
    L = Life(read_mode="sealed", trigger="random_sample")
    hand_in(L, "typology", "novel_legit")
    assert card(L.b.led, L.case, ABOVE)["top_kind"] == "typology"
    M = Life(read_mode="sealed", trigger="random_sample")
    hand_in(M, "no_match", "novel_legit")
    got = card(M.b.led, M.case, ABOVE)
    assert got["top_kind"] == "novel_legit" and "typology" not in got and "indicators" not in got


def test_3_3_a_run_not_scored_shows_the_result_and_the_size():
    L = Life(read_mode="sealed", trigger="random_sample")
    assert card(L.b.led, L.case, NOT_SCORED) == {"result": "not_scored", "cluster_size": "1"}


def test_3_3_bands():
    assert [harm_band(x) for x in (0, 9_999_999, 10_000_000, 99_999_999, 100_000_000, 999_999_999,
                                   1_000_000_000)] == ["under_10m", "under_10m", "10m_100m", "10m_100m",
                                                       "100m_1b", "100m_1b", "1b_up"]
    assert [size_band(n) for n in (1, 2, 5, 6, 20, 21)] == ["1", "2_5", "2_5", "6_20", "6_20", "over_20"]
    assert [coverage_band(c) for c in ("0.69", "0.7", "0.89", "0.9", "1")] == [
        "under_70", "70_90", "70_90", "90_up", "90_up"]


def decide_sealed(L, u, outcome):
    chk = next(e for e in L.b.led.case_events(L.case) if e["type"] == "ConflictCheckPerformed"
               and e["payload"]["checked_refs"] == [u])
    L.put("InvestigationDecided", {"decision_for": [L.case], "outcome": outcome, "decided_by": u,
                                   "conflict_check_ref": chk["payload"]["check_id"]}, human(u))


def test_7_T12_each_decides_alone_and_sees_the_other_only_when_both_have_written():
    L = Life(read_mode="sealed", trigger="random_sample")
    hand_in(L)
    L.tick()
    a, b = approvers(L)
    decide_sealed(L, a, "approved")
    assert card_for(L.b.led, L.case, a, ABOVE)["other"] is None
    assert card_for(L.b.led, L.case, b, ABOVE)["other"] is None
    assert card_for(L.b.led, L.case, a, ABOVE)["mine"] == "approved"
    decide_sealed(L, b, "declined")
    assert card_for(L.b.led, L.case, a, ABOVE)["other"] == "declined"
    assert card_for(L.b.led, L.case, b, ABOVE)["other"] == "approved"
    assert L.tick() == ["Z1"]
    assert all(e["payload"]["trigger_kind"] != "sealed_escalation" for e in L.b.led.scan(type_="CaseOpened"))


def test_7_T11_a_person_drawn_on_a_sealed_case_reads_nothing_of_it_only_the_card():
    L = Life(read_mode="sealed", trigger="random_sample")
    hand_in(L)
    L.tick()
    a, _ = approvers(L)
    seen = L.b.led.read(Reader("human", a, frozenset({"investigator"})))
    assert not any(e.get("payload", {}).get("case_id") == L.case and e["type"] == "DossierSubmitted" for e in seen)
    assert card_for(L.b.led, L.case, a, ABOVE)["card"]["result"] == "above"
    with pytest.raises(PermissionError):
        card_for(L.b.led, L.case, "u:someone", ABOVE)


# ---------- 7.S3 and 7.T13 ----------

def alert_on(cluster):
    return {"type": "AlertRaised", "ledger_offset": 1, "payload": {"subject_refs": [f"{cluster}@1"],
                                                                    "detector_id": "x", "detector_version": 1}}


def reports_on(led, people=None):
    co = Coordinator(led, staff=people or staff(), seed_key=SEED)
    return Reports(Intake(co))


def test_7_T13_an_alert_on_a_cluster_with_a_sample_sealed_case_opens_a_regular_case():
    L = Life(read_mode="sealed", trigger="random_sample")
    assert reports_on(L.b.led).alert_route(alert_on("ent:S")) == "open"


def test_3_4_an_alert_on_a_cluster_with_a_deferred_case_merges_into_it():
    L = Life(read_mode="sealed", trigger="alert")
    assert reports_on(L.b.led).alert_route(alert_on("ent:S")) == "merge"
    assert reports_on(L.b.led).alert_route(alert_on("ent:T")) == "open"


def test_7_S3_under_a_weak_sealed_case_the_alert_counts_only_without_the_requesters_links():
    b, k = fan_in()
    linked = staff(requesters=(("u:req", ("acc:req",)),))
    co = Coordinator(b.led, staff=linked, seed_key=SEED)
    it = Intake(co)
    b.led.gates["InvestigationDecided"] = it.decision_gate
    ask_request(b, it, "req:1", "u:req", k)
    it.tick("req:1")
    decide_request(b, it, "req:1")
    assert it.tick("req:1") == "sealed"
    alert = b.led.scan(1, None, "AlertRaised")[-1]
    assert reports_on(b.led, linked).alert_route(alert) == "no"
    assert reports_on(b.led, staff(requesters=(("u:req", ()),))).alert_route(alert) == "open"


def test_7_S3_the_write_layer_refuses_an_open_case_from_an_alert_that_should_merge():
    L = Life(read_mode="sealed", trigger="alert")
    rp = reports_on(L.b.led)
    L.b.led.gates["CaseOpened"] = all_of(lambda p, who, led: [], rp.alert_gate)
    alert = L.put("AlertRaised", {"alert_id": "alert:new", "key_ref": "key:alert:new", "subject_refs": ["ent:S@1"],
                                  "typology_id": "typ:x", "retention_until": L.now(400)}, SYS, case="case:2")
    p = L.b.led.scan(type_="CaseOpened")[0]["payload"] | {"case_id": "case:2", "trigger_ref": alert,
                                                          "read_mode": "open", "key_ref": "key:case:2"}
    with pytest.raises(WriteRejected, match="merges into it"):
        L.b.led.append([Submission("CaseOpened", p, L.now(), "observed")], AGENT, {"case:2": 0})
    assert rp.alert_gate(p | {"read_mode": "sealed"}, AGENT, L.b.led) == []
    assert rp.alert_gate(p | {"trigger_kind": "human_request"}, AGENT, L.b.led) == []


def test_all_of_keeps_every_gates_messages():
    g = all_of(lambda p, w, led: ["a"], lambda p, w, led: [], lambda p, w, led: ["b"])
    assert g({}, None, None) == ["a", "b"]


def test_sealed_reviewers_come_from_the_reviewer_pool():
    """The two people of a sealed case are drawn like any reviewer (5.1), from the people who may review."""
    L = Life(read_mode="sealed", trigger="random_sample", pool=("u:1", "u:2", "u:3"))
    L.co.staff.append(Staff("u:9", roles=frozenset({"approver"})))
    hand_in(L)
    L.tick()
    assert "u:9" not in approvers(L)


def test_3_4_a_deferred_case_released_to_people_takes_no_more_merges():
    L = Life(read_mode="sealed", trigger="alert")
    assert L.co.release([L.case], slots=1) == [L.case]
    assert reports_on(L.b.led).alert_route(alert_on("ent:S")) == "open"


def test_7_S3_a_closed_weak_sealed_case_holds_no_alert():
    b, k = fan_in()
    linked = staff(requesters=(("u:req", ("acc:req",)),))
    co = Coordinator(b.led, staff=linked + [Staff(f"u:v{i}") for i in range(3)], seed_key=SEED)
    it = Intake(co)
    b.led.gates["InvestigationDecided"] = it.decision_gate
    ask_request(b, it, "req:1", "u:req", k)
    it.tick("req:1")
    decide_request(b, it, "req:1")
    it.tick("req:1")
    case = b.led.scan(1, None, "CaseOpened")[-1]["payload"]["case_id"]
    co.scored(case, "below")
    assert co.life(case).closed
    assert reports_on(b.led, linked).alert_route(b.led.scan(1, None, "AlertRaised")[-1]) == "open"


def test_3_3_the_card_counts_core_and_extended_members():
    from .casekit import first_event
    L = Life(read_mode="sealed", trigger="random_sample")
    L.b.people("a", "c", "d")
    ms = [{"ref": f"party:{x}", "c": "0.9", "tier": t, "basis_families": ["identity"]}
          for x, t in (("boss", "core"), ("a", "core"), ("c", "extended"), ("d", "reference"))]
    L.b.led.append([Submission("EntityResolved", {"resolved_entity_id": "ent:S", "version": 2, "members": ms,
                                                  "confidence": "0.9"}, L.now(), "inferred", confidence="0.9",
                               derived_from=[first_event(L.b)])], SYS)
    assert card(L.b.led, L.case, NOT_SCORED)["cluster_size"] == "2_5"


def test_3_3_a_person_checked_but_not_clear_is_not_one_of_the_two():
    from evidentia.people import order

    from .test_detect import S
    L = Life(read_mode="sealed", trigger="random_sample")
    L.b.people("fan")
    L.b.pay("acc:fan", "acc:boss", S)
    first = order(L.co.seed_key, "approve", L.case, L.co.pool)[0]
    L.co.staff = [Staff(s.id, accounts=("acc:fan",)) if s.id == first else s for s in L.co.staff]
    hand_in(L)
    L.tick()
    a, b = approvers(L)
    assert first not in (a, b)
    with pytest.raises(PermissionError):
        card_for(L.b.led, L.case, first, ABOVE)
    decide_sealed(L, a, "approved")
    assert card_for(L.b.led, L.case, a, ABOVE)["other"] is None
    decide_sealed(L, b, "approved")
    assert card_for(L.b.led, L.case, a, ABOVE)["other"] == "approved"
