"""Part 9 section 2.2 and 2.4: the drafts the core writes by itself (9.A2, 9.A3, 9.A5, 9.A6)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from evidentia import actions as act
from evidentia import dossier as ds
from evidentia.coordinator import Coordinator
from evidentia.drafting import (
    W_FLOW,
    W_HARMED,
    W_LOOK_ALIKE,
    W_LOSS,
    W_PACK,
    W_ROBUST,
    W_TOOLS,
    Drafter,
    DraftPolicy,
    WarningFacts,
    core_drafts,
    eligible,
    look_alike_blocks,
    two_tools,
    warning_conditions,
    warning_facts,
)
from evidentia.ledger import WriteRejected
from evidentia.tools import Toolbox

from .test_dossier import Case
from .test_ponzi_predicates import ponzi
from .test_score_typology import FULL, PACKS, world

CLAIM = "a" * 64
TYPOLOGY = {"top": {"hypothesis_kind": "typology", "id": "ponzi"}, "ranking": ["ponzi"]}
HUI = {"top": {"hypothesis_kind": "look_alike", "id": "hui"}, "ranking": ["hui"]}
UNCLASSIFIED = {"top": {"hypothesis_kind": "unclassified", "id": "unclassified"}, "ranking": ["unclassified"]}
NONE = {"top": {"hypothesis_kind": "no_match", "id": "no_match"}, "ranking": []}
DECISIVE = [{"ref": CLAIM, "kind": "claim", "stance": "supports", "state": "met"},
            {"ref": "b" * 64, "kind": "claim", "stance": "contradicts", "state": "met"},
            {"ref": "claim:not-a-hash", "kind": "claim", "stance": "supports", "state": "met"}]
GOOD = WarningFacts(met=(("I1", ("counterparty_net_position", "source_of_funds")), ("I5", ("growth_curve",))),
                    robust=True, look_alikes=(("hui", ("met", "failed", "met")),), harmed=40, loss=300_000_000,
                    pack_checks=(("cores_met", True), ("funded_by_every_method", True)), flow_evidence=True)
AGENT_RUN = {"agent_verdict": TYPOLOGY, "c1_verdict": TYPOLOGY, "typology_versions": {"ponzi": 1},
             "challenge_status": "run", "decisive_refs": DECISIVE}


def drafted(facts=GOOD, **over):
    """A case under review with dossier 1, then the core's drafts."""
    c = Case(**over)
    c.life.co.drafter = Drafter(c.tb, facts=lambda *a, **k: facts)
    assert c.life.tick()[:1] == ["draft"] or not requested(c)
    return c


def requested(c):
    return [e["payload"] for e in c.b.led.case_events("case:1") if e["type"] == "ActionRequested"]


def kinds(c):
    return sorted((p["action_kind"], p["target_ref"]) for p in requested(c))


# ---------- 9.A2, 9.T9: a report whenever a verdict is suspicious ----------

def test_T9_the_agent_lowers_to_a_look_alike_and_drafts_nothing():
    c = drafted(agent_verdict=HUI, c1_verdict=TYPOLOGY, typology_versions={"ponzi": 1}, decisive_refs=DECISIVE)
    [p] = requested(c)
    assert p["action_kind"] == act.SAR and p["target_ref"] == "ent:S" and p["produced_by"] == "rule_fallback"
    assert p["justification"] == [CLAIM]                       # claims that support and are met, nothing else
    assert p["approvals_required"] == "1"
    life = c.life.life
    assert act.reject_need(act.SAR, life.verdicts) == 2         # rejecting it takes two people (7.Q2)
    aid = p["action_id"]
    c.life.add_people("u:2")
    c.life.sign("u:1", aid, yes=False)
    assert c.life.life.action_state(aid, c.b.clock.now_us()) == act.PENDING
    c.life.sign("u:2", aid, yes=False)
    assert c.life.life.action_state(aid, c.b.clock.now_us()) == act.REJECTED


@pytest.mark.parametrize("c1, agent", [(UNCLASSIFIED, UNCLASSIFIED), (TYPOLOGY, NONE), (NONE, UNCLASSIFIED)])
def test_A2_either_verdict_suspicious_or_unclassified_drafts_a_report(c1, agent):
    c = drafted(c1_verdict=c1, agent_verdict=agent, typology_versions={"ponzi": 1})
    assert kinds(c) == [(act.SAR, "ent:S")]


@pytest.mark.parametrize("c1, agent", [(HUI, HUI), (NONE, NONE), (HUI, NONE)])
def test_A2_no_report_when_both_verdicts_are_legitimate(c1, agent):
    assert requested(drafted(c1_verdict=c1, agent_verdict=agent)) == []


# ---------- 9.A6: nothing twice ----------

def test_A6_drafting_again_writes_nothing():
    c = drafted(agent_verdict=UNCLASSIFIED, c1_verdict=UNCLASSIFIED)
    again = Coordinator(c.b.led, pool=["u:1", "u:2"], drafter=Drafter(c.tb, facts=lambda *a, **k: GOOD))
    again.tick("case:1")                                         # a coordinator that has forgotten everything
    assert len(requested(c)) == 1


def test_A6_a_report_rejected_on_this_dossier_is_not_drafted_again():
    c = drafted(agent_verdict=UNCLASSIFIED, c1_verdict=UNCLASSIFIED)
    aid = requested(c)[0]["action_id"]
    c.life.add_people("u:2")
    c.life.sign("u:1", aid, yes=False)
    c.life.sign("u:2", aid, yes=False)
    assert Drafter(c.tb, facts=lambda *a, **k: GOOD)(c.life.life, c.b.clock.now_us()) == []


def test_A6_no_report_once_one_was_filed():
    c = drafted(agent_verdict=UNCLASSIFIED, c1_verdict=UNCLASSIFIED)
    aid = requested(c)[0]["action_id"]
    c.life.sign("u:1", aid)
    c.life.file("u:1", aid)
    life = c.life.life
    d = dict(next(e["payload"] for e in c.b.led.case_events("case:1") if e["type"] == "DossierSubmitted"))
    d["version"] = 2                                             # the next dossier: no report, a flag instead
    out, _ = core_drafts(life, d, {}, [], c.b.clock.now_us(), lambda t: GOOD, DraftPolicy())
    assert out == []


def test_A6_report_followup_only_after_a_filed_report():
    with pytest.raises(WriteRejected, match="W11"):
        Case(flags=["report_followup"])
    Case(flags=[])


# ---------- 9.A3: a warning only on an agent dossier, challenged, both verdicts the same typology ----------

def test_A3_a_warning_per_eligible_member():
    c = drafted(**AGENT_RUN)
    assert kinds(c) == [(act.SAR, "ent:S"), (act.WARNING, "party:boss")]
    w = next(p for p in requested(c) if p["action_kind"] == act.WARNING)
    assert w["approvals_required"] == "2" and w["produced_by"] == "rule_fallback" and w["justification"] == [CLAIM]


def test_T43_a_fallback_dossier_gets_no_warning():
    c = drafted(**AGENT_RUN | {"challenge_status": "not_run"}, fallback=True)
    assert kinds(c) == [(act.SAR, "ent:S")]


def test_T44_seven_conditions_but_not_challenged_no_warning():
    assert kinds(drafted(**AGENT_RUN | {"challenge_status": "not_run"})) == [(act.SAR, "ent:S")]


def test_A3_the_two_verdicts_must_be_the_same_typology():
    c = drafted(**AGENT_RUN | {"agent_verdict": UNCLASSIFIED})
    assert kinds(c) == [(act.SAR, "ent:S")]


def test_A3_a_standing_down_flip_stops_the_warning():
    o = {"id": "0" * 64, "target_kind": "indicator", "target_id": "ponzi:I3", "direction": "down",
         "explains": ["x"], "claims": []}
    life = Case(**AGENT_RUN | {"overrides": [o]}).life.life
    d = {**AGENT_RUN, "dossier_id": "dos:case:1", "version": 1, "cluster_ref": "ent:S@1", "produced_by": "agent",
         "overrides": [o]}
    member = {"ref": "party:boss", "c": "0.95", "tier": "core", "basis_families": ["identity"]}
    now = 1 << 60
    standing, _ = core_drafts(life, d, {o["id"]: "stands"}, [member], now, lambda t: GOOD, DraftPolicy())
    refuted, _ = core_drafts(life, d, {o["id"]: "refuted"}, [member], now, lambda t: GOOD, DraftPolicy())
    assert act.WARNING not in [p["action_kind"] for p in standing]
    assert act.WARNING in [p["action_kind"] for p in refuted]


def test_A3_a_failing_condition_stops_the_warning():
    c = drafted(**AGENT_RUN, facts=replace(GOOD, harmed=19))
    assert kinds(c) == [(act.SAR, "ent:S")]


# ---------- 9.A5: targets ----------

def test_A5_targets_below_the_member_threshold_are_left_out_with_a_reason():
    pol = DraftPolicy()
    base = {"ref": "party:x", "c": "0.95", "tier": "core", "basis_families": ["identity", "coordinated_flow"]}
    assert eligible(base, pol) is None
    assert eligible(base | {"tier": "extended"}, pol) == "not_core"
    assert eligible(base | {"c": "0.89"}, pol) == "below_threshold"
    assert eligible(base | {"basis_families": ["coordinated_flow"]}, pol) == "core_only_by_flow"
    life = Case(**AGENT_RUN).life.life
    d = {**AGENT_RUN, "dossier_id": "dos:case:1", "version": 1, "cluster_ref": "ent:S@1", "produced_by": "agent",
         "overrides": []}
    out, left = core_drafts(life, d, {}, [base, base | {"ref": "party:y", "c": "0.5"}], 1 << 60, lambda t: GOOD, pol)
    assert [p["target_ref"] for p in out if p["action_kind"] == act.WARNING] == ["party:x"]
    assert left == [{"kind": act.WARNING, "target": "party:y", "reason": "below_threshold"}]


# ---------- section 2.4: the seven conditions ----------

@pytest.mark.parametrize("change, code", [
    ({"met": (("I1", ("a", "b")),)}, W_TOOLS),
    ({"met": (("I3", ("a",)), ("I6", ("a",)))}, W_TOOLS),
    ({"robust": None}, W_ROBUST),
    ({"robust": False}, W_ROBUST),
    ({"look_alikes": (("goi_von", ("met", "met")),)}, W_LOOK_ALIKE),               # 9.T25: a real raise
    ({"harmed": 19}, W_HARMED),                                                       # 9.T21
    ({"pack_checks": (("cores_met", True), ("funded_by_every_method", False))}, W_PACK),   # 9.T22
    ({"pack_checks": (("cores_met", False),)}, W_PACK),                               # 9.T23
    ({"flow_evidence": False}, W_FLOW),
    ({"loss": 199_999_999}, W_LOSS),
])
def test_24_each_condition_must_hold(change, code):
    assert warning_conditions(GOOD, DraftPolicy()) == []
    assert warning_conditions(replace(GOOD, **change), DraftPolicy()) == [code]


def test_24_two_met_indicators_from_different_tools():
    assert two_tools((("I1", ("a", "b")), ("I3", ("a",))))
    assert not two_tools((("I3", ("a",)), ("I6", ("a",))))
    assert not two_tools((("I1", ("a", "b")),))


@pytest.mark.parametrize("states, blocks", [
    (("met", "met", "met"), True),
    (("not_evaluable", "met", "met"), True),                  # every other separating test is met
    (("not_evaluable", "failed", "met"), False),              # 9.T24: one other test failed
    (("not_evaluable", "not_evaluable", "met"), False),
    (("met", "failed"), False),
    ((), False),
])
def test_T24_a_look_alike_that_cannot_be_evaluated_blocks_only_when_the_rest_matches(states, blocks):
    assert look_alike_blocks(states) is blocks


def test_policy_reads_the_thresholds():
    p = DraftPolicy.of({"warn_loss_min": "5", "warn_harmed_min": "3", "action_member_threshold": "0.5"})
    assert (p.warn_loss_min, p.harmed_min, str(p.member_threshold)) == (5, 3, "1/2")


# ---------- section 2.4 on the deterministic table of a real Ponzi ----------

def aged(r):
    r.at(0, lambda: [r.who(f"v{i}") for i in range(40)])         # accounts opened long before they pay
    ponzi(r, weeks=10, joins=4, start=14)


def test_24_facts_from_the_deterministic_table():
    r, _, _ = world(make=aged, values=FULL | {"warn_loss_min": "100000"})
    tb = Toolbox(r.b.led, packs=PACKS)
    off = r.b.led.head()["ledger_offset"]
    f = warning_facts(tb, "case:1", off, "ponzi", robust=True)
    assert [i for i, _ in f.met] == ["I1", "I2", "I3", "I4", "I5", "I6"]       # I7 and I8 failed: left out
    assert f.harmed == 40 and f.loss > 0
    assert dict(f.pack_checks) == {"cores_met": True, "funded_by_every_method": True}
    assert dict(f.look_alikes)["hui"].count("failed") == 2
    assert warning_conditions(f, DraftPolicy(warn_loss_min=100_000)) == []
    assert W_ROBUST in warning_conditions(replace(f, robust=None), DraftPolicy(warn_loss_min=100_000))
    assert warning_facts(tb, "case:1", off, "ponzi").robust is None            # no cluster_sensitivity yet


def test_24_new_payers_are_not_counted_as_harmed():
    r, _, _ = world()                                             # payers opened their accounts the week they paid
    f = warning_facts(Toolbox(r.b.led, packs=PACKS), "case:1", r.b.led.head()["ledger_offset"], "ponzi", robust=True)
    assert f.harmed == 0 and W_HARMED in warning_conditions(f, DraftPolicy())


def test_T23_a_core_indicator_failed_on_the_deterministic_table():
    r, _, _ = world(make=aged, values=FULL | {"ponzi.others_share": "0.999"})
    f = warning_facts(Toolbox(r.b.led, packs=PACKS), "case:1", r.b.led.head()["ledger_offset"], "ponzi", robust=True)
    assert "I1" not in [i for i, _ in f.met]
    assert dict(f.pack_checks)["cores_met"] is False


def test_the_dossier_shows_the_core_drafts_of_its_version():
    c = drafted(**AGENT_RUN)
    drafts = next(s for s in ds.build(c.tb, "case:1")["sections"] if s["key"] == "actions")["drafts"]
    assert sorted(d["kind"] for d in drafts) == [act.SAR, act.WARNING]
    assert [d["target"] for d in drafts if d["kind"] == act.SAR] == ["ent:S"]


def test_A6_a_draft_still_pending_from_the_last_dossier_is_not_drafted_again():
    c = drafted(**AGENT_RUN)
    life = c.life.life
    d = dict(next(e["payload"] for e in c.b.led.case_events("case:1") if e["type"] == "DossierSubmitted"))
    d["version"] = 2
    member = {"ref": "party:boss", "c": "0.95", "tier": "core", "basis_families": ["identity"]}
    out, _ = core_drafts(life, d, {}, [member], c.b.clock.now_us(), lambda t: GOOD, DraftPolicy())
    assert out == []                                                   # the report and the warning are pending
    fresh, _ = core_drafts(life, d, {}, [member | {"ref": "party:new"}], c.b.clock.now_us(), lambda t: GOOD,
                           DraftPolicy())
    assert [(p["action_kind"], p["target_ref"]) for p in fresh] == [(act.WARNING, "party:new")]


def test_A2_justification_takes_only_claims_that_support_and_are_met():
    refs = [*DECISIVE, {"ref": "c" * 64, "kind": "claim", "stance": "supports", "state": "failed"}]
    c = drafted(agent_verdict=UNCLASSIFIED, c1_verdict=UNCLASSIFIED, decisive_refs=refs)
    assert requested(c)[0]["justification"] == [CLAIM]


def test_T43_a_fallback_dossier_gets_no_warning_even_when_challenged():
    c = drafted(**AGENT_RUN, fallback=True)
    assert kinds(c) == [(act.SAR, "ent:S")]


def test_24_the_pack_compares_funded_by_with_its_threshold(monkeypatch):
    from .test_ponzi_rosca import code
    r, _, _ = world(make=aged)
    tb = Toolbox(r.b.led, packs=PACKS)
    off = r.b.led.head()["ledger_offset"]
    assert dict(warning_facts(tb, "case:1", off, "ponzi", robust=True).pack_checks)["funded_by_every_method"]
    monkeypatch.setattr(code, "FUNDED_BY_WARN", code.Fraction(999, 1000))
    assert not dict(warning_facts(tb, "case:1", off, "ponzi", robust=True).pack_checks)["funded_by_every_method"]
