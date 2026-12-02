"""Part 9 sections 2 to 4 on the write layer: who signs an action, when it is decided and settled, the hold while a
report is drafted, and what a case needs to close."""

from __future__ import annotations

import pytest

from evidentia import actions as act
from evidentia.coordinator import COORD
from evidentia.ledger import Submission, WriteRejected

from .lifekit import DAY_US, Life, human

SAR, WARN, RESTRICT = "suspicious_activity_report", "user_warning", "account_restriction"
HOUR_US = 3_600_000_000


def rejected(code, fn, *a, **k):
    with pytest.raises(WriteRejected) as e:
        fn(*a, **k)
    assert e.value.code == code, e.value


def on_review(people=2, verdicts=None) -> tuple[Life, list[str]]:
    """A case under review with `people` assigned, each with the dossier open."""
    L = Life()
    L.verdicts = verdicts
    L.to_review()
    more = [u for u in ("u:1", "u:2", "u:3", "u:4") if u not in L.life.assignees][:people - len(L.life.assignees)]
    if more:
        L.add_people(*more)
    return L, sorted(L.life.assignees)


def state(L, aid):
    return L.life.action_state(aid, L.b.clock.now_us())


def core_draft(L, aid, kind, target="acc:boss"):
    L.request(aid, kind, who="core", produced_by="rule_fallback", target=target)


def wait(L, hours):
    L.b.clock.advance(us=int(hours * HOUR_US))


# ---------- signing (9.A4, 9.A7, 9.A8, 9.A9) ----------

def test_T10_two_people_reject_a_report_while_a_verdict_is_suspicious():
    L, (a, b) = on_review()
    core_draft(L, "act:s", SAR)
    L.sign(a, "act:s", yes=False)
    assert state(L, "act:s") == act.PENDING                            # one rejection of two (7.Q2)
    L.sign(b, "act:s", yes=False)
    assert state(L, "act:s") == act.REJECTED
    assert sum(e["type"] == "ActionRejected" for e in L.b.led.case_events(L.case)) == 2


@pytest.mark.parametrize("verdicts,need", [(("look_alike", "novel_legit"), 1), (("look_alike", "unclassified"), 2),
                                          (("unclassified", "look_alike"), 2), (("typology", "typology"), 2)])
def test_Q15_a_report_needs_two_to_reject_when_either_verdict_is_suspicious_or_unclassified(verdicts, need):
    L, (a, _b) = on_review(verdicts=verdicts)
    core_draft(L, "act:s", SAR)
    L.sign(a, "act:s", yes=False)
    assert state(L, "act:s") == (act.REJECTED if need == 1 else act.PENDING)


def test_T11_a_split_on_a_warning_takes_a_third_person_and_never_a_fourth():
    L, (a, b) = on_review()
    core_draft(L, "act:w", WARN)
    L.sign(a, "act:w")
    L.sign(b, "act:w", yes=False)
    assert state(L, "act:w") == act.PENDING
    assert L.tick() == ["U6"]                                           # a third person is drawn
    (c,) = L.life.assignees - {a, b}
    L.sign(c, "act:w")
    assert state(L, "act:w") == act.APPROVED
    L.add_people(*({"u:1", "u:2", "u:3", "u:4"} - {a, b, c}))
    (d,) = L.life.assignees - {a, b, c}
    rejected("W12", L.sign, d, "act:w", yes=False)


def test_A7_the_third_person_on_a_split_decides_a_rejection_too():
    L, (a, b, c) = on_review(people=3)
    core_draft(L, "act:w", WARN)
    L.sign(a, "act:w")
    L.sign(b, "act:w", yes=False)
    L.sign(c, "act:w", yes=False)
    assert state(L, "act:w") == act.REJECTED


def test_T12_the_person_who_proposed_an_action_does_not_sign_it():
    L, (a, b) = on_review()
    L.request("act:c", "contact_customer", who=a)
    rejected("W11", L.sign, a, "act:c")
    L.sign(b, "act:c")
    assert state(L, "act:c") == act.APPROVED


def test_A4_only_a_person_on_the_case_proposes_and_signs():
    L, (a, b) = on_review()
    outsider = next(u for u in ("u:1", "u:2", "u:3", "u:4") if u not in (a, b))
    rejected("W11", L.request, "act:c", "contact_customer", who=outsider)
    core_draft(L, "act:c", "contact_customer")
    rejected("W11", L.sign, outsider, "act:c")


def test_T13_no_signature_and_no_review_without_opening_the_dossier():
    L, (a, _b) = on_review()
    core_draft(L, "act:s", SAR)
    rejected("W11", L.sign, a, "act:s", access=False)
    rejected("W11", L.review, a, access=False)                          # 9.D1
    L.access(a, "answer_question")                                     # another purpose is not a review
    rejected("W11", L.review, a, access=False)
    L.sign(a, "act:s")


def test_A8_a_person_signs_only_for_themselves_and_once():
    L, (a, b) = on_review()
    core_draft(L, "act:w", WARN)
    L.access(a, "approve_action")
    L.access(b, "approve_action")
    rejected("W11", L.put, "ActionApproved", {"action_id": "act:w", "approved_by": b}, human(a))
    L.sign(a, "act:w")
    rejected("W12", L.sign, a, "act:w", yes=False)


def test_T14_one_approval_on_version_1_lapses_with_version_2():
    L, (a, b) = on_review()
    core_draft(L, "act:w", WARN)
    L.sign(a, "act:w")
    L.revalidated()
    assert L.tick() == ["U2"]
    L.to_review()
    assert state(L, "act:w") == act.SUPERSEDED
    rejected("W12", L.sign, b, "act:w")
    core_draft(L, "act:w2", WARN)                                       # drafted again on version 2 (9.A6)


def test_T15_approved_on_version_1_it_is_carried_out_once_and_not_drafted_again():
    L, (a, b) = on_review()
    core_draft(L, "act:w", WARN)
    L.sign(a, "act:w")
    L.sign(b, "act:w")
    L.revalidated()
    assert L.tick() == ["U2"]
    L.to_review()
    assert state(L, "act:w") == act.APPROVED
    rejected("W12", core_draft, L, "act:w2", WARN)
    L.execute("act:w")
    assert state(L, "act:w") == act.EFFECTIVE
    rejected("conflict", L.execute, "act:w", result="failed")          # one execution per action


# ---------- what an action may be (9.A6, 9.A12, part 7 section 6) ----------

def test_A6_one_live_action_per_kind_and_target():
    L, (a, _b) = on_review()
    core_draft(L, "act:1", RESTRICT)
    rejected("W12", core_draft, L, "act:2", RESTRICT)
    core_draft(L, "act:3", RESTRICT, target="acc:other")
    L.sign(a, "act:1", yes=False)                                       # one person rejects a restriction
    core_draft(L, "act:4", RESTRICT)


def test_A6_no_new_report_after_one_was_filed():
    L, (a, _b) = on_review()
    core_draft(L, "act:s", SAR)
    L.sign(a, "act:s")
    L.file(a, "act:s")
    rejected("W12", core_draft, L, "act:s2", SAR, target="acc:other")


def test_part7_an_action_asks_for_at_least_the_approvals_of_its_kind():
    L, _ = on_review()
    rejected("W11", L.request, "act:w", WARN, need="1", who="core", produced_by="rule_fallback")
    rejected("W11", L.request, "act:r", RESTRICT, need="1", who="core", produced_by="rule_fallback")
    L.request("act:s", SAR, need="2", who="core", produced_by="rule_fallback")      # a template may ask for more


def test_A12_a_report_is_filed_not_executed_and_only_once_approved():
    L, (a, b) = on_review()
    core_draft(L, "act:s", SAR)
    rejected("W12", L.file, a, "act:s")
    L.sign(a, "act:s")
    rejected("W11", L.execute, "act:s")
    L.file(b, "act:s")
    assert state(L, "act:s") == act.FILED
    core_draft(L, "act:c", "contact_customer")
    L.sign(a, "act:c")
    rejected("W11", L.file, a, "act:c", report_id="rep:2")


def test_A11_trace_requests_are_recorded_but_never_carried_out():
    L, (a, _b) = on_review()
    core_draft(L, "act:t", "trace_request")
    L.sign(a, "act:t")
    rejected("W11", L.execute, "act:t")


@pytest.mark.parametrize("kind,days,ok", [(WARN, 30, True), (WARN, 31, False), (RESTRICT, 7, True),
                                          (RESTRICT, 8, False), (RESTRICT, 0, False)])
def test_section_5_a_warning_and_a_restriction_end_within_their_limit(kind, days, ok):
    L, (a, b) = on_review()
    core_draft(L, "act:x", kind)
    L.sign(a, "act:x")
    L.sign(b, "act:x")
    if ok:
        L.execute("act:x", days=days)
    else:
        rejected("W11", L.execute, "act:x", days=days)


# ---------- the hold while a report is drafted (section 2.6) ----------

def test_T26_reverification_is_held_while_a_report_is_drafted():
    L, (a, b) = on_review()
    core_draft(L, "act:s", SAR)
    core_draft(L, "act:v", "reverification")
    L.sign(a, "act:v")
    rejected("W12", L.execute, "act:v")
    L.sign(b, "act:s")
    assert L.life.fence(L.b.clock.now_us())                              # approved, not filed: still held
    rejected("W12", L.execute, "act:v")
    L.file(b, "act:s")
    L.execute("act:v")


def test_R4_the_hold_ends_when_the_report_is_rejected():
    L, (a, b) = on_review()
    core_draft(L, "act:s", SAR)
    core_draft(L, "act:c", "contact_customer")
    L.sign(a, "act:c")
    L.sign(a, "act:s", yes=False)
    rejected("W12", L.execute, "act:c")
    L.sign(b, "act:s", yes=False)
    L.execute("act:c")


def test_R_a_restriction_is_not_held():
    L, (a, b) = on_review()
    core_draft(L, "act:s", SAR)
    core_draft(L, "act:r", RESTRICT)
    L.sign(a, "act:r")
    L.sign(b, "act:r")
    L.execute("act:r")


def test_T29_during_the_hold_a_warning_is_approved_only_by_escalation_after_48_hours():
    L, (a, b) = on_review()
    core_draft(L, "act:s", SAR)
    core_draft(L, "act:w", WARN)
    esc = {"trigger": "sar_48h", "reason_code": "r", "reason_text": "x", "paired_action_id": "act:s"}
    rejected("W11", L.sign, a, "act:w")                                 # no escalation
    wait(L, 47)
    rejected("W11", L.sign, a, "act:w", escalation=esc)                 # too early
    wait(L, 1)
    L.sign(a, "act:w", escalation=esc)
    L.sign(b, "act:w", escalation=esc)
    L.execute("act:w")                                                   # escalated: it goes out during the hold


def test_T28_rejected_and_proposed_again_the_48_hours_still_run_from_the_first_report():
    L, (a, b) = on_review()
    core_draft(L, "act:s1", SAR)
    core_draft(L, "act:w", WARN)
    wait(L, 1)
    L.sign(a, "act:s1", yes=False)
    L.sign(b, "act:s1", yes=False)
    wait(L, 46)
    core_draft(L, "act:s2", SAR)                                         # hour 47
    wait(L, 1)
    esc = {"trigger": "sar_48h", "reason_code": "r", "reason_text": "x", "paired_action_id": "act:s2"}
    L.sign(a, "act:w", escalation=esc)                                  # hour 48 from the first report (9.Q8)


def test_R_escalation_is_for_a_warning_or_a_restriction_during_a_hold():
    L, (a, _b) = on_review()
    core_draft(L, "act:s", SAR)
    core_draft(L, "act:c", "contact_customer")
    wait(L, 48)
    esc = {"trigger": "sar_48h", "reason_code": "r", "reason_text": "x", "paired_action_id": "act:s"}
    rejected("W11", L.sign, a, "act:c", escalation=esc)
    L.sign(a, "act:s")
    L.file(a, "act:s")                                                   # the hold is over
    core_draft(L, "act:w", WARN)
    rejected("W11", L.sign, a, "act:w", escalation=esc)


def test_R2_a_warning_approved_before_the_report_is_held_with_it():
    L, (a, b) = on_review()
    core_draft(L, "act:w", WARN)
    L.sign(a, "act:w")
    L.sign(b, "act:w")
    core_draft(L, "act:s", SAR)
    rejected("W12", L.execute, "act:w")                                  # not escalated: it waits for the report


def test_R_escalation_is_only_for_a_hold():
    L, (a, _b) = on_review()
    core_draft(L, "act:w", WARN)
    esc = {"trigger": "sar_48h", "reason_code": "r", "reason_text": "x", "paired_action_id": "act:w"}
    rejected("W11", L.sign, a, "act:w", escalation=esc)


# ---------- one person's batch, and dispositions (9.D3, 9.D4, 9.Q6) ----------

def batch(L, u, *subs):
    L.access(u, "approve_action")
    L.b.led.append([Submission(n, p, L.now(), "attested") for n, p in subs], human(u),
                   {L.case: L.b.led.case_head(L.case)})


def test_T32_not_suspicious_with_the_approval_of_a_report_in_one_batch_is_refused():
    L, (a, _b) = on_review()
    core_draft(L, "act:s", SAR)
    L.review(a)
    disp = {"disposition_id": "disp:x", "case_id": L.case, "outcome": "not_suspicious", "decided_by": a,
            "approvals_required": "1", "rationale": "x"}
    rejected("W11", batch, L, a, ("DispositionRecorded", disp), ("ActionApproved", {"action_id": "act:s", "approved_by": a}))
    rejected("W11", batch, L, a, ("DispositionRecorded", disp | {"outcome": "suspicious_report"}),
             ("ActionRejected", {"action_id": "act:s", "rejected_by": a, "reason": "no"}))
    batch(L, a, ("DispositionRecorded", disp | {"outcome": "suspicious_report"}),
          ("ActionApproved", {"action_id": "act:s", "approved_by": a}))


def test_D3_rejecting_one_of_two_reports_with_a_report_outcome_is_not_a_contradiction():
    L, (a, _b) = on_review()
    core_draft(L, "act:s1", SAR)
    core_draft(L, "act:s2", SAR, target="acc:other")
    L.review(a)
    disp = {"disposition_id": "disp:x", "case_id": L.case, "outcome": "suspicious_report", "decided_by": a,
            "approvals_required": "1", "rationale": "x"}
    batch(L, a, ("DispositionRecorded", disp), ("ActionRejected", {"action_id": "act:s1", "rejected_by": a, "reason": "n"}))


@pytest.mark.parametrize("verdicts,outcome,needs", [
    (("typology", "typology"), "not_suspicious", True), (("typology", "look_alike"), "monitor", True),
    (("look_alike", "look_alike"), "not_suspicious", False), (("look_alike", "typology"), "suspicious_report", True),
    (("typology", "unclassified"), "suspicious_report", False), (("novel_legit", "novel_legit"), "suspicious_report", True)])
def test_T34_a_disposition_against_a_verdict_needs_reason_codes(verdicts, outcome, needs):
    L, (a, b) = on_review(verdicts=verdicts)
    L.review(a, reasons=())
    until = 30 if outcome == "monitor" else None
    if needs:
        rejected("W11", L.decide, a, outcome, until_days=until, review=False)
        L.review(b, reasons=("r:x",))                                    # someone who gave a reason
        a = b
    L.decide(a, outcome, until_days=until, review=False)


def test_T36_monitoring_while_a_report_is_pending_is_refused():
    L, (a, b) = on_review()
    core_draft(L, "act:s", SAR)
    rejected("W12", L.decide, a, "monitor", until_days=30)
    L.sign(a, "act:s", yes=False)
    L.sign(b, "act:s", yes=False)
    L.decide(a, "monitor", until_days=30)


# ---------- closing (section 4.1) ----------

def test_T35_T39_cleared_while_a_warning_is_in_force_one_revocation_is_not_enough():
    L, (a, b) = on_review()
    core_draft(L, "act:w", WARN)
    L.sign(a, "act:w")
    L.sign(b, "act:w")
    L.execute("act:w")
    L.decide(a, "not_suspicious")
    assert L.tick() == ["U4"]
    assert L.tick() == []
    L.revoke(a, "act:w")
    assert state(L, "act:w") == act.EFFECTIVE                            # the claims hold: two people (9.Q11)
    assert L.tick() == []
    L.revoke(a, "act:w")                                                 # the same person again is a resend
    assert state(L, "act:w") == act.EFFECTIVE
    L.revoke(b, "act:w")
    assert L.tick() == ["U5"]


def test_section_4_1_a_cleared_case_closes_once_the_warning_has_expired():
    L, (a, b) = on_review()
    core_draft(L, "act:w", WARN)
    L.sign(a, "act:w")
    L.sign(b, "act:w")
    L.execute("act:w")
    L.decide(a, "not_suspicious")
    assert L.tick() == ["U4"]
    L.b.clock.advance(us=30 * DAY_US)
    assert state(L, "act:w") == act.EXPIRED
    assert L.tick() == ["U5"]


def test_revocation_is_by_a_person_on_the_case():
    L, (a, b) = on_review()
    core_draft(L, "act:r", RESTRICT)
    L.sign(a, "act:r")
    L.sign(b, "act:r")
    L.execute("act:r")
    outsider = next(u for u in ("u:1", "u:2", "u:3", "u:4") if u not in (a, b))
    rejected("W11", L.revoke, outsider, "act:r")


def test_revocation_takes_only_an_action_in_force():
    L, (a, _b) = on_review()
    core_draft(L, "act:c", "contact_customer")
    rejected("W12", L.revoke, a, "act:c")


def test_T37_a_case_with_a_filed_report_closes_without_an_execution():
    L, (a, b) = on_review()
    core_draft(L, "act:s", SAR)
    L.decide(a, "suspicious_report")
    assert L.tick() == ["U4"]
    assert L.tick() == []
    L.sign(b, "act:s")
    assert L.tick() == []
    L.file(b, "act:s")
    assert L.tick() == ["U5"]


def test_Q7_a_failed_action_holds_the_case_until_someone_rejects_it():
    L, (a, b) = on_review()
    core_draft(L, "act:r", RESTRICT)
    L.sign(a, "act:r")
    L.sign(b, "act:r")
    L.execute("act:r", result="failed")
    assert state(L, "act:r") == act.FAILED
    L.decide(a, "not_suspicious")
    assert L.tick() == ["U4"]
    assert L.tick() == []
    L.sign(a, "act:r", yes=False, access=False)
    assert L.tick() == ["U5"]


def test_Q7_a_failed_action_proposed_again_is_replaced():
    L, (a, b) = on_review()
    core_draft(L, "act:r", RESTRICT)
    L.sign(a, "act:r")
    L.sign(b, "act:r")
    L.execute("act:r", result="failed")
    core_draft(L, "act:r2", RESTRICT)
    assert state(L, "act:r") == act.REPLACED
    assert not L.life.settled(L.b.clock.now_us())                       # the new proposal is pending


def test_U5_the_write_layer_refuses_a_close_that_the_outcome_does_not_allow():
    L, (a, _b) = on_review()
    L.decide(a, "suspicious_report")
    assert L.tick() == ["U4"]
    disp = L.life.signatures[a].disposition_id
    rejected("W12", L.b.led.append, [Submission("CaseClosed", {
        "case_id": L.case, "close_reason": "disposition", "disposition_id": disp, "closed_by": "coordinator",
        "sealed": False, "key_ref": f"key:{L.case}", "retention_until": L.now(5 * 365)}, L.now(), "observed")],
        COORD, {L.case: L.b.led.case_head(L.case)})


# ---------- the coordinator finds the signers (9.A7, 9.A8) ----------

def test_A8_a_two_person_action_on_a_one_person_case_draws_a_second_signer():
    L = Life()
    L.to_review()
    assert len(L.life.assignees) == 1
    core_draft(L, "act:w", WARN)
    assert L.tick() == ["U6"]
    assert len(L.life.assignees) == 2


def test_A4_a_proposer_alone_on_the_case_gets_someone_to_sign():
    L = Life()
    L.to_review()
    (a,) = L.life.assignees
    L.request("act:c", "contact_customer", who=a)
    assert L.tick() == ["U6"]
    (b,) = L.life.assignees - {a}
    L.sign(b, "act:c")


def test_Q14_a_two_person_action_proposed_after_the_disposition_still_gets_its_signers():
    L = Life()
    L.to_review()
    (a,) = L.life.assignees
    L.decide(a, "suspicious_report")
    assert L.tick() == ["U4"]
    L.request("act:r", RESTRICT, who=a)                                  # a proposes; two others must sign
    assert L.tick() == ["U6"]                                           # one person can already decide it (reject)
    (b,) = L.life.assignees - {a}
    L.sign(b, "act:r")
    assert L.tick() == ["U6"]                                           # an approval needs one more
    (c,) = L.life.assignees - {a, b}
    L.sign(c, "act:r")
    assert state(L, "act:r") == act.APPROVED
