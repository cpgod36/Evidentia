"""The investigator's drafts (part 3 section 2.4 `draft_action`; part 9 section 2.2, 9.A1, 9.A5, 9.A6; 3.V13) on the
Ponzi case of test_submit, whose cluster has one eligible member, party:boss, holding acc:boss."""

import pytest

from evidentia import actions as act
from evidentia import agent_drafts as ad

from .test_submit import Case, to_c5


@pytest.fixture
def c():
    c = Case()
    c.led.registry["action_kind"] = set(c.led.registry.get("action_kind", set())) | set(ad.DRAFTABLE)
    return c


def draft(c, kind, target=None, hid=None):
    params = {"action_kind": kind, "hypothesis_id": c.w.alias(hid or c.hyp())}
    if target is not None:
        params["target"] = c.w.alias(target)
    return c.turn("draft_action", **params)


def requested(c):
    return [e for e in c.events("ActionRequested")]


def challenged_in(c, *drafts):
    """The typology, a legitimate explanation, the dossier with these drafts, and a challenge that hands it in."""
    assert c.submit(draft_action_ids=[c.w.alias(t.step_id) for t in drafts]).outcome == "ok"
    c.w.run.co.tick(c.w.case)
    assert c.turn("challenge", role="challenger").outcome == "ok"
    [d] = [e for e in c.events("DossierSubmitted")]
    return d


def supports(c, hid):
    return sorted(e["payload"]["claim_id"] for e in c.events("EvidenceAttached")
                  if e["payload"]["hypothesis_id"] == hid and e["payload"]["claim"]["stance"] == "supports")


# ---------- the draft is only the agent's step (9.A1) ----------

def test_9_A1_a_draft_is_kept_as_the_agents_step_and_writes_no_action(c):
    c.propose_both()
    t = draft(c, act.SAR)
    assert t.outcome == "ok" and t.tool == "draft_action"
    assert not requested(c)
    [s] = c.w.steps("draft_action")
    assert s["agent_id"] == "agent:investigator"
    assert [x.template_id for x in c.w.rt.prompt.result(c.w.case, t.step_id)] == ["returns.draft"]


def test_9_A1_the_drafts_go_in_with_the_dossier_in_one_batch(c):
    c.propose_both()
    drafts = [draft(c, act.SAR), draft(c, act.RESTRICTION, "acc:boss"), draft(c, "contact_customer", "party:boss")]
    d = challenged_in(c, *drafts)
    reqs = requested(c)
    assert {e["ledger_offset"] for e in reqs} == {d["ledger_offset"] + 1, d["ledger_offset"] + 2,
                                                  d["ledger_offset"] + 3}            # the same batch, right after
    assert {e["recorded_at"] for e in reqs} == {d["recorded_at"]}
    got = {(e["payload"]["action_kind"], e["payload"]["target_ref"]) for e in reqs}
    cluster = d["payload"]["cluster_ref"].split("@", 1)[0]
    assert got == {(act.SAR, cluster), (act.RESTRICTION, "acc:boss"), ("contact_customer", "party:boss")}
    assert sorted(d["payload"]["draft_action_ids"]) == sorted(e["payload"]["action_id"] for e in reqs)
    for e in reqs:
        p = e["payload"]
        assert p["produced_by"] == "agent" and p["dossier_id"] == d["payload"]["dossier_id"]
        assert p["justification"] == supports(c, c.hyp())
        assert p["approvals_required"] == str(act.POLICY.approvals(p["action_kind"]))
        assert e["actor"]["kind"] == "agent"


def test_9_A2_the_core_does_not_draft_a_second_report_beside_the_agents(c):
    c.propose_both()
    challenged_in(c, draft(c, act.SAR))
    c.w.run.co.tick(c.w.case)
    assert c.status == "under_review"
    sars = [e for e in requested(c) if e["payload"]["action_kind"] == act.SAR]
    assert [e["payload"]["produced_by"] for e in sars] == ["agent"]


def test_9_A1_the_drafts_ride_with_the_dossier_the_system_hands_in_at_C5(c):
    c.propose_both()
    t = draft(c, act.SAR)
    d = to_c5(c, draft_action_ids=[c.w.alias(t.step_id)])
    [e] = requested(c)
    assert d["draft_action_ids"] == [e["payload"]["action_id"]] and e["payload"]["produced_by"] == "agent"


# ---------- what cannot be drafted (3.V13, 9.A5, 9 section 2.4) ----------

@pytest.mark.parametrize("kind,target,code", [
    ("trace_request", None, "draft_kind"),
    (act.SAR, "party:boss", "draft_target"),                       # a report is on the cluster, named by no one
    (act.RESTRICTION, "party:boss", "draft_target"),               # a restriction is on an account
    ("contact_customer", None, "draft_target"),
    ("contact_customer", "party:v0", "draft_target"),              # a payer, not a member of the cluster
    (act.WARNING, "party:boss", "draft_conditions"),               # 2.4 fails on this case (robust, harmed, loss)
])
def test_3_V13_a_draft_that_cannot_be_acted_on_is_refused(c, kind, target, code):
    c.propose_both()
    t = draft(c, kind, target)
    assert (t.outcome, t.code) == ("semantic", code)
    assert not c.w.steps("draft_action") or all(s["status"] != "ok" for s in c.w.steps("draft_action"))


def test_3_V13_a_member_below_the_threshold_is_no_target(c, monkeypatch):
    c.propose_both()
    monkeypatch.setattr(ad, "eligible", lambda m, pol: "below_threshold")
    assert draft(c, "contact_customer", "party:boss").code == "draft_target"


def test_9_A1_a_kind_the_registry_does_not_list_cannot_be_drafted(c):
    c.propose_both()
    c.led.registry["action_kind"] = {act.SAR}
    assert draft(c, "contact_customer", "party:boss").code == "draft_kind"
    assert draft(c, act.SAR).outcome == "ok"


def test_3_2_4_trace_requests_are_recorded_elsewhere_and_not_drafted_here(c):
    c.propose_both()
    c.led.registry["action_kind"] = c.led.registry["action_kind"] | {"trace_request"}
    assert draft(c, "trace_request", "party:boss").code == "draft_kind"


def test_9_A1_the_justification_is_the_supporting_claims_only(c):
    c.turn("propose_hypothesis", kind="typology", typology_id="ponzi",
           claims=[c.claim(c.total // 2), c.claim(c.total // 4, stance="contradicts")])
    c.turn("propose_hypothesis", kind="novel_legit", explains=["ponzi:I1"], claims=[c.claim(c.total // 3)])
    challenged_in(c, draft(c, act.SAR))
    [e] = requested(c)
    against = [x["payload"]["claim_id"] for x in c.events("EvidenceAttached")
               if x["payload"]["claim"]["stance"] == "contradicts"]
    assert against and e["payload"]["justification"] == supports(c, c.hyp())
    assert not set(against) & set(e["payload"]["justification"])


def test_9_A1_the_justification_is_a_suspicious_hypothesis_of_the_case(c):
    c.propose_both()
    t = draft(c, act.SAR, hid=c.hyp("novel_legit"))
    assert (t.outcome, t.code) == ("semantic", "draft_justification")


def test_9_2_4_a_warning_is_drafted_when_every_condition_holds(c, monkeypatch):
    c.propose_both()
    monkeypatch.setattr(ad, "warning_conditions", lambda f, pol: [])
    t = draft(c, act.WARNING, "party:boss")
    assert t.outcome == "ok"
    d = challenged_in(c, t)
    [e] = requested(c)
    assert (e["payload"]["action_kind"], e["payload"]["target_ref"]) == (act.WARNING, "party:boss")
    assert e["payload"]["approvals_required"] == "2" and d["payload"]["draft_action_ids"]


# ---------- checked again when the dossier goes in ----------

def test_3_V13_a_draft_not_of_the_case_is_dropped_and_shown_not_returned(c):
    c.propose_both()
    t = draft(c, act.SAR)
    got = c.writer.submit_dossier(agent_id="agent:investigator", agent_version="v1", case_id=c.w.case,
                                  params={"top_hypothesis": c.hyp(), "draft_action_ids": [t.step_id, "step:nope"]})
    assert not got["returned"]
    assert {"field": "draft_action_ids", "said": sorted([t.step_id, "step:nope"]), "set": [t.step_id]} in got["report"]


def test_9_A5_a_target_that_no_longer_qualifies_at_the_hand_in_is_left_out(c, monkeypatch):
    c.propose_both()
    keep, gone = draft(c, act.SAR), draft(c, "contact_customer", "party:boss")
    monkeypatch.setattr(ad, "eligible", lambda m, pol: "below_threshold")
    d = challenged_in(c, keep, gone)
    [e] = requested(c)
    assert e["payload"]["action_kind"] == act.SAR and d["payload"]["draft_action_ids"] == [e["payload"]["action_id"]]
    assert c.writer.left[(c.w.case, d["payload"]["version"])] == [{"draft": gone.step_id, "reason": "draft_target"}]


def test_9_A6_one_live_action_per_kind_and_target(c):
    c.propose_both()
    a, b = draft(c, "contact_customer", "party:boss"), draft(c, "reverification", "party:boss")
    again = draft(c, "contact_customer", "party:boss")
    d = challenged_in(c, a, b, again)
    kinds = sorted(e["payload"]["action_kind"] for e in requested(c))
    assert kinds == ["contact_customer", "reverification"]
    left = c.writer.left[(c.w.case, d["payload"]["version"])]
    assert [x["reason"] for x in left] == ["already_live"]


def test_9_A10_a_draft_whose_claims_went_stale_is_left_out(c, monkeypatch):
    c.propose_both()
    t = draft(c, act.SAR)
    ids = supports(c, c.hyp())
    real = c.writer._claims
    calls = {"n": 0}

    def stale_at_hand_in(case_id, offset):
        calls["n"] += 1
        fails, stale = real(case_id, offset)
        return (fails, stale + ids) if calls["n"] > 1 else (fails, stale)
    monkeypatch.setattr(c.writer, "_claims", stale_at_hand_in)
    d = challenged_in(c, t)
    assert not [e for e in requested(c) if e["payload"]["produced_by"] == "agent"]
    assert c.writer.left[(c.w.case, d["payload"]["version"])] == [{"draft": t.step_id, "reason": "stale_justification"}]
