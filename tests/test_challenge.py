"""The challenger's write (part 5 section 7) and the hand-in after it (C1 to C4, C6)."""

import pytest

from evidentia import submit as sm
from evidentia.checker import Verdict
from evidentia.claims import FALSE
from evidentia.submit import challenge_shape
from evidentia.tools import ToolError

from .test_submit import Case


def challenged(c, **params):
    """The case through I1, then the challenger's call."""
    c.propose_both()
    assert c.submit().outcome == "ok"
    c.w.run.co.tick(c.w.case)
    assert c.status == "challenging"
    return c.turn("challenge", role="challenger", **params)


def history(c):
    return [h["step"] for h in c.led.life(c.w.case).history]


@pytest.fixture
def c():
    return Case()


def test_5_7_3_a_dossier_with_no_override_passes_and_goes_in(c):
    t = challenged(c, top_contradictions=["ponzi:I7"])
    assert t.outcome == "ok" and t.tool == "challenge"
    [hc] = [e for e in c.events("HypothesisChallenged")]
    p = hc["payload"]
    assert p["verdict"] == "pass" and p["round"] == 1 and p["override_verdicts"] == []
    assert p["hypothesis_id"] == c.hyp() and p["challenger_model"] == c.w.rt.version
    assert hc["actor"] == {"kind": "agent", "id": "agent:challenger"}
    [d] = [e["payload"] for e in c.events("DossierSubmitted")]
    assert d["challenge_status"] == "run" and d["produced_by"] == "agent" and d["top_contradictions"] == ["ponzi:I7"]
    c.w.run.co.tick(c.w.case)
    assert history(c)[1:3] == ["I1", "C1"] and c.status == "under_review"
    text = " ".join(text_of_result(c, t.step_id))
    assert "verdict pass" in text


def text_of_result(c, step_id):
    from .test_prompt import text_of
    return [text_of(c.w, c.w.rt.prompt.result(c.w.case, step_id))]


def test_5_7_2_a_contradiction_that_is_not_one_gives_way_to_the_rule(c):
    challenged(c, top_contradictions=["ponzi:I1"])                       # met: evidence for, not against
    [p] = [e["payload"] for e in c.events("HypothesisChallenged")]
    step = c.w.steps("challenge")[-1]
    assert p["top_contradictions"] != ["ponzi:I1"] and p["top_contradictions"]
    assert all(x.startswith("ponzi:I") for x in p["top_contradictions"]) and step["status"] == "ok"


def test_5_7_2_more_than_three_contradictions_give_way(c):
    challenged(c, top_contradictions=["ponzi:I7", "ponzi:I8", "ponzi:I7x", "ponzi:I9"])
    [p] = [e["payload"] for e in c.events("HypothesisChallenged")]
    assert "ponzi:I9" not in p["top_contradictions"]


def test_5_7_2_a_contradicting_claim_of_the_case_may_be_picked(c):
    c.turn("propose_hypothesis", kind="typology", typology_id="ponzi",
           claims=[c.claim(c.total // 2), c.claim(c.total // 4, stance="contradicts")])
    cid = next(e["payload"]["claim_id"] for e in c.events("EvidenceAttached") if e["payload"]["stance"] == "contradicts")
    challenged(c, top_contradictions=[cid])
    [p] = [e["payload"] for e in c.events("HypothesisChallenged")]
    assert p["top_contradictions"] == [cid]


def test_5_7_missing_evidence_keeps_only_indicators_not_evaluable(c):
    challenged(c, missing_evidence=["ponzi:I1", "nothing"])
    [p] = [e["payload"] for e in c.events("HypothesisChallenged")]
    assert p["missing_evidence"] == []


def test_5_7_the_investigator_cannot_challenge(c):
    c.propose_both()
    t = c.turn("challenge", top_contradictions=[])
    assert (t.outcome, t.code) == ("semantic", "not_allowed")


def test_5_7_nothing_to_challenge_before_a_dossier_passed(c, monkeypatch):
    with pytest.raises(ToolError):
        c.writer.challenge(agent_id="agent:challenger", agent_version="v", case_id=c.w.case, params={})


@pytest.mark.parametrize("params", [{"verdict": "pass"}, {"top_contradictions": "x"},
                                    {"missing_evidence": ["a", "a"]},
                                    {"objections": [{"override": "o", "claim": {}, "note": "prose"}]},
                                    {"objections": [{"override": "o"}]}, {"objections": {"override": "o"}}])
def test_5_7_2_the_challenger_says_no_verdict_and_writes_no_prose(params):
    with pytest.raises(ToolError):
        challenge_shape(params)


def test_C6_a_claim_that_fails_at_the_hand_in_sends_the_dossier_back(c, monkeypatch):
    c.propose_both()
    c.submit()
    c.w.run.co.tick(c.w.case)
    monkeypatch.setattr(c.writer.ck, "at_dossier", lambda case_id, claim, offset, ctx=None: Verdict(FALSE, "x"))
    c.turn("challenge", role="challenger")
    assert not c.events("DossierSubmitted")
    [r] = [e["payload"] for e in c.events("DossierReturned")]
    assert r["phase"] == "challenging" and {f["check"] for f in r["failed_checks"]} == {"v4"}
    c.w.run.co.tick(c.w.case)
    assert history(c)[-1] == "C6" and c.status == "investigating"


def test_6_4_stale_data_at_the_hand_in_is_dropped_not_returned(c, monkeypatch):
    c.propose_both()
    c.submit()
    c.w.run.co.tick(c.w.case)
    monkeypatch.setattr(c.writer.ck, "at_dossier",
                        lambda case_id, claim, offset, ctx=None: Verdict(FALSE, "x", errors=["stale_data"]))
    c.turn("challenge", role="challenger")
    [d] = [e["payload"] for e in c.events("DossierSubmitted")]
    assert "stale_claims_dropped" in d["flags"] and not c.events("DossierReturned")


def test_C2_C3_a_first_fail_revises_and_the_second_goes_in(c, monkeypatch):
    monkeypatch.setattr(sm, "challenge_verdict", lambda statuses: "fail")
    challenged(c)
    assert not c.events("DossierSubmitted")
    c.w.run.co.tick(c.w.case)
    assert history(c)[-1] == "C2" and c.status == "revising"
    c.submit()
    c.w.run.co.tick(c.w.case)
    assert history(c)[-1] == "R1" and c.status == "challenging"
    c.turn("challenge", role="challenger")
    assert [e["payload"]["round"] for e in c.events("HypothesisChallenged")] == [1, 2]
    assert len(c.events("DossierSubmitted")) == 1
    c.w.run.co.tick(c.w.case)
    assert "C3" in history(c)


def test_C4_unresolved_goes_in(c, monkeypatch):
    monkeypatch.setattr(sm, "challenge_verdict", lambda statuses: "unresolved")
    challenged(c)
    c.w.run.co.tick(c.w.case)
    assert "C4" in history(c)


def test_5_7_no_challenge_once_the_case_left_the_challenger(c):
    challenged(c)
    c.w.run.co.tick(c.w.case)
    assert c.status == "under_review"
    with pytest.raises(ToolError) as e:
        c.writer.challenge(agent_id="agent:challenger", agent_version="v", case_id=c.w.case, params={})
    assert (e.value.error_class, e.value.code) == ("semantic", "nothing_to_challenge")


def contradicting(c):
    c.turn("propose_hypothesis", kind="typology", typology_id="ponzi",
           claims=[c.claim(c.total // 2), c.claim(c.total // 4, stance="contradicts"),
                   c.claim(c.total // 5, stance="contradicts")])
    return [e["payload"]["claim_id"] for e in c.events("EvidenceAttached")]


def test_5_7_2_four_valid_contradictions_are_still_too_many(c):
    _, a, b = contradicting(c)
    challenged(c, top_contradictions=["ponzi:I7", "ponzi:I8", a, b])
    [p] = [e["payload"] for e in c.events("HypothesisChallenged")]
    assert len(p["top_contradictions"]) <= 3


def test_5_7_2_a_supporting_claim_is_no_contradiction(c):
    sup, *_ = contradicting(c)
    challenged(c, top_contradictions=[sup])
    [p] = [e["payload"] for e in c.events("HypothesisChallenged")]
    assert sup not in p["top_contradictions"]
