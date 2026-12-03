"""Part 12: naming a counterparty (12.H8, 9.H5, 7 section 4.2) and asking the dossier (12.H7, 9 section 1.5)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from evidentia import dossier as ds
from evidentia.canon import fmt_time
from evidentia.ledger import Identity, Submission, WriteRejected

from .test_api_reviewer import as_role, client, is_error, trial, types
from .test_dossier import SYSTEM, Case

REASON = "r:holder_check"


def aliases(cl, case="case:1") -> list[str]:
    """The counterparties the opened dossier shows, under this viewer's pseudonyms."""
    got = cl.get(f"/api/cases/{case}/dossier").json()["dossier"]
    flows = next(s for s in got["sections"] if s["key"] == "flows")
    return [r["unit"] for r in flows["counterparties"]]


def reads(c: Case) -> list[dict]:
    return [e["payload"] for e in c.b.led.case_events("case:1") if e["type"] == "RecordAccessed"]


# ---------- 12.H8: naming one counterparty ----------

def test_H8_unmask_names_one_counterparty_and_records_it_with_the_reason_first():
    t, c = trial(Case(payers=6, core=("boss", "p0")))
    cl = client(t)
    alias = aliases(cl)[0]
    assert alias.startswith("tg:")
    before = len(c.b.led.case_events("case:1"))
    r = cl.post("/api/cases/case:1/unmask", json={"alias": alias, "reason_code": REASON})
    assert r.status_code == 200, r.text
    got = r.json()
    party = got["ref"]["v"]
    assert party.startswith("party:p") and party != "party:p0"                     # a counterparty, not a member
    assert got["name"]["frame"] == "account_holder" and got["name"]["text"] == party.split(":", 1)[1]
    after = c.b.led.case_events("case:1")[before:]
    assert [e["type"] for e in after] == ["RecordAccessed"]                         # 12.A1: the record, nothing else
    p = after[0]["payload"]
    assert (p["refs"], p["reason_code"], p["purpose"], p["reader"]) == ([party], REASON, "review", "u:1")


def test_H8_a_pseudonym_of_another_viewer_or_made_up_names_nobody_and_writes_nothing():
    t, c = trial(Case(payers=6))
    cl = client(t)
    mine = aliases(cl)
    as_role(cl, "reviewer_2")
    theirs = aliases(cl)
    as_role(cl, "reviewer_1")
    before = types(c)
    for alias in [a for a in theirs if a not in mine][:1] + ["tg:0000000000", "party:p1"]:
        is_error(cl.post("/api/cases/case:1/unmask", json={"alias": alias, "reason_code": REASON}), 422,
                 "unknown_alias")
    assert types(c) == before


def test_H8_a_member_of_the_cluster_is_not_a_pseudonym_to_name():
    t, c = trial(Case(payers=6, core=("boss", "p0")))
    cl = client(t)
    aliases(cl)
    before = types(c)
    is_error(cl.post("/api/cases/case:1/unmask", json={"alias": "party:p0", "reason_code": REASON}), 422,
             "unknown_alias")
    assert types(c) == before


def test_H8_only_a_person_on_the_case_names_anyone():
    t, c = trial(Case(payers=6))
    cl = client(t)
    alias = aliases(cl)[0]
    as_role(cl, "auditor")
    before = types(c)
    is_error(cl.post("/api/cases/case:1/unmask", json={"alias": alias, "reason_code": REASON}), 403, "not_assigned")
    assert types(c) == before


@pytest.mark.parametrize("extra", [{}, {"reason_code": ""}, {"reason_code": "có dấu"}, {"reason_code": "x" * 65},
                                   {"reason_code": REASON, "note": "x"}])
def test_H8_naming_needs_a_reason_code(extra):
    t, c = trial(Case(payers=6))
    cl = client(t)
    alias = aliases(cl)[0]
    before = types(c)
    is_error(cl.post("/api/cases/case:1/unmask", json={"alias": alias, **extra}), 422, "bad_request")
    assert types(c) == before


def test_H8_nobody_is_named_on_a_sealed_case(monkeypatch):
    t, c = trial(Case(payers=6))
    cl = client(t)
    alias = aliases(cl)[0]
    life = c.b.led.life("case:1")
    life.counters["read_mode"] = "sealed"
    monkeypatch.setattr(t.led, "life", lambda case_id: life if case_id == "case:1" else None)
    before = types(c)
    is_error(cl.post("/api/cases/case:1/unmask", json={"alias": alias, "reason_code": REASON}), 403, "sealed_case")
    assert types(c) == before


def drafts_on(c: Case, *targets: str) -> None:
    """Core drafts on this version of the dossier (9.A2), aimed at `targets`."""
    for i, target in enumerate(targets):
        c.life.put("ActionRequested", {"action_id": f"act:core:{i}", "dossier_id": "dos:case:1",
                                       "action_kind": "contact_customer", "target_ref": target,
                                       "produced_by": "rule_fallback", "approvals_required": "1",
                                       "justification": []}, SYSTEM)


def test_H8_the_target_of_a_draft_shown_under_a_pseudonym_can_be_named_a_member_cannot():
    c = Case(payers=6)
    drafts_on(c, "party:outsider", "party:boss")
    t, _ = trial(c)
    cl = client(t)
    got = cl.get("/api/cases/case:1/dossier").json()["dossier"]
    shown = [r["target"] for r in next(s for s in got["sections"] if s["key"] == "actions")["drafts"]]
    assert shown[0].startswith("tg:") and shown[1] == "party:boss"
    r = cl.post("/api/cases/case:1/unmask", json={"alias": shown[0], "reason_code": REASON})
    assert r.status_code == 200 and r.json()["ref"]["v"] == "party:outsider"
    is_error(cl.post("/api/cases/case:1/unmask", json={"alias": "party:boss", "reason_code": REASON}), 422,
             "unknown_alias")


# ---------- 7 section 4.2: at most reveal_per_case per case ----------

def test_7_4_2_a_case_names_at_most_reveal_per_case_counterparties_and_a_repeat_does_not_count():
    t, c = trial(Case(payers=6))
    t.co.policy = replace(t.co.policy, reveal_per_case=2)
    cl = client(t)
    first, second, third = aliases(cl)[:3]
    for alias in (first, second, first):
        r = cl.post("/api/cases/case:1/unmask", json={"alias": alias, "reason_code": REASON})
        assert r.status_code == 200, r.text
    assert r.json()["revealed"]["v"] == 2
    before = types(c)
    r = cl.post("/api/cases/case:1/unmask", json={"alias": third, "reason_code": REASON})
    assert r.status_code == 202 and r.json()["pending"] is True and "name" not in r.json()
    assert types(c) == [*before, "RevealRequested"]                                # asked, nobody named


def test_7_4_2_the_limit_is_per_case_across_people():
    c = Case(payers=6)
    first = [r["unit"] for r in c.section("flows", ds.Viewer("u:1"))["counterparties"]]
    other = [r["unit"] for r in c.section("flows", ds.Viewer("u:9"))["counterparties"]]
    got = ds.reveal(c.tb, "case:1", "u:1", first[0], REASON, 1)
    named = got["ref"]["v"]
    elsewhere = next(a for a in other if ds.Builder(c.tb, "case:1", viewer=ds.Viewer("u:9")).show(named) != a)
    with pytest.raises(ds.RevealRefused) as e:
        ds.reveal(c.tb, "case:1", "u:9", elsewhere, REASON, 1)
    assert e.value.code == "reveal_limit"
    again = ds.Builder(c.tb, "case:1", viewer=ds.Viewer("u:9")).show(named)
    assert ds.reveal(c.tb, "case:1", "u:9", again, REASON, 1)["ref"]["v"] == named   # the same one again is fine


def test_7_4_2_only_records_with_a_reason_count_as_named():
    t, c = trial(Case(payers=6))
    t.co.policy = replace(t.co.policy, reveal_per_case=1)
    cl = client(t)
    for _ in range(3):
        aliases(cl)                                                                 # plain reads name nobody
    assert cl.post("/api/cases/case:1/unmask", json={"alias": aliases(cl)[0], "reason_code": REASON}).status_code == 200
    assert sum(1 for p in reads(c) if p.get("reason_code")) == 1


# ---------- 7 section 6, 7.T21: past the limit a second person approves ----------

def past_limit(limit=1):
    """reviewer_1 has named `limit` counterparties and asks for one more."""
    t, c = trial(Case(payers=6))
    t.co.policy = replace(t.co.policy, reveal_per_case=limit)
    cl = client(t)
    mine = aliases(cl)
    for alias in mine[:limit]:
        assert cl.post("/api/cases/case:1/unmask", json={"alias": alias, "reason_code": REASON}).status_code == 200
    r = cl.post("/api/cases/case:1/unmask", json={"alias": mine[limit], "reason_code": "r:second"})
    assert r.status_code == 202, r.text
    return t, c, cl, mine[limit], r.json()["request_id"]


def requested(c: Case) -> list[dict]:
    return [e for e in c.b.led.case_events("case:1") if e["type"] == "RevealRequested"]


def test_7_T21_naming_the_21st_needs_a_second_person_and_the_request_is_in_the_ledger():
    _t, c, cl, alias, rid = past_limit()
    [ev] = requested(c)
    p = ev["payload"]
    assert (p["request_id"], p["requested_by"], p["reason_code"]) == (rid, "u:1", "r:second")
    assert (ev["actor"]["kind"], ev["actor"]["id"]) == ("human", "u:1")
    assert p["unit"] not in ds.revealed(c.b.led, "case:1")                        # nobody named yet
    again = cl.post("/api/cases/case:1/unmask", json={"alias": alias, "reason_code": "r:second"})
    assert again.status_code == 202 and again.json()["request_id"] == rid and len(requested(c)) == 1


def test_7_6_the_second_person_approves_without_the_name_then_the_first_names_it():
    _t, c, cl, alias, rid = past_limit()
    as_role(cl, "reviewer_2")
    seen = cl.get("/api/cases/case:1/dossier").json()["reveal_requests"]
    assert [(x["request_id"], x["mine"], x["state"], x["requested_by"]) for x in seen] == [(rid, False, "pending", "u:1")]
    assert seen[0]["alias"] in aliases(cl) and seen[0]["alias"] != alias          # the approver's own pseudonym
    r = cl.post(f"/api/cases/case:1/reveal-requests/{rid}/approve")
    assert r.status_code == 200, r.text
    assert r.json()["approved"] is True and "name" not in r.json() and "ref" not in r.json()
    ok = [x for x in reads(c) if x.get("approved_by")]
    assert [(x["reader"], x["approved_by"], x["reason_code"]) for x in ok] == [("u:1", "u:2", "r:second")]
    as_role(cl, "reviewer_1")
    mine = cl.get("/api/cases/case:1/dossier").json()["reveal_requests"]
    assert [(x["mine"], x["state"], x["alias"]) for x in mine] == [(True, "approved", alias)]
    got = cl.post("/api/cases/case:1/unmask", json={"alias": alias, "reason_code": "r:second"})
    assert got.status_code == 200 and got.json()["name"]["text"]


def test_7_6_the_requester_cannot_approve_their_own_request():
    _t, c, cl, _alias, rid = past_limit()
    before = types(c)
    is_error(cl.post(f"/api/cases/case:1/reveal-requests/{rid}/approve"), 403, "own_request")
    assert types(c) == before
    as_role(cl, "reviewer_2")
    is_error(cl.post("/api/cases/case:1/reveal-requests/rv:000000000000000000000000/approve"), 404, "unknown_request")
    assert types(c) == before


def test_7_6_only_a_person_on_the_case_approves():
    _t, c, cl, _alias, rid = past_limit()
    as_role(cl, "auditor")
    before = types(c)
    is_error(cl.post(f"/api/cases/case:1/reveal-requests/{rid}/approve"), 403, "not_assigned")
    assert types(c) == before


def test_7_6_approving_twice_writes_once():
    _t, c, cl, _alias, rid = past_limit()
    as_role(cl, "reviewer_2")
    assert cl.post(f"/api/cases/case:1/reveal-requests/{rid}/approve").status_code == 200
    r = cl.post(f"/api/cases/case:1/reveal-requests/{rid}/approve")
    assert r.status_code == 200 and r.json()["approved_by"] == "u:2"
    assert ds.approve_reveal(c.tb, "case:1", "u:3", rid)["approved_by"] == "u:2"      # a third finds it approved
    assert sum(1 for x in reads(c) if x.get("approved_by")) == 1


def test_7_6_no_request_while_under_the_limit():
    c = Case(payers=6)
    alias = c.section("flows", ds.Viewer("u:1"))["counterparties"][0]["unit"]
    with pytest.raises(ds.RevealRefused) as e:
        ds.request_reveal(c.tb, "case:1", "u:1", alias, REASON, 5)
    assert e.value.code == "within_limit" and not requested(c)


def test_7_6_a_sealed_case_takes_no_approval(monkeypatch):
    t, c, cl, _alias, rid = past_limit()
    as_role(cl, "reviewer_2")
    life = c.b.led.life("case:1").clone()
    life.counters["read_mode"] = "sealed"
    monkeypatch.setattr(t.led, "life", lambda case_id: life if case_id == "case:1" else None)
    before = types(c)
    is_error(cl.post(f"/api/cases/case:1/reveal-requests/{rid}/approve"), 403, "sealed_case")
    assert types(c) == before
    assert cl.get("/api/cases/case:1/dossier").json()["reveal_requests"] == []


# ---------- 1.W11: approved_by and RevealRequested ----------

def _request(c: Case, by="u:1", sender="u:1", unit="party:p1", reason=REASON):
    sub = Submission("RevealRequested", {"request_id": "rv:x", "case_id": "case:1", "requested_by": by, "unit": unit,
                                         "reason_code": reason}, fmt_time(c.b.led.clock.now_us()), "attested")
    return c.b.led.append([sub], Identity("human", sender, "ui"), {"case:1": c.b.led.case_head("case:1")})[0]


def _approved(c: Case, request_id: str, **p):
    sub = Submission("RecordAccessed", {"reader": "u:1", "refs": ["party:p1"], "purpose": "review", "case_id": "case:1",
                                        "reason_code": REASON, "approved_by": "u:2"} | p,
                     fmt_time(c.b.led.clock.now_us()), "observed", derived_from=[request_id])
    return c.b.led.append([sub], SYSTEM)


def reviewed_case() -> Case:
    _t, c = trial(Case(payers=6))
    assert c.b.led.life("case:1").status == "under_review"
    return c


def test_W11_a_person_requests_a_reveal_only_for_themselves():
    c = reviewed_case()
    with pytest.raises(WriteRejected) as e:
        _request(c, by="u:2", sender="u:1")
    assert e.value.code == "W11"
    assert _request(c)


@pytest.mark.parametrize("change", [{"approved_by": "u:1"}, {"reason_code": None}, {"refs": ["party:p2"]},
                                    {"reader": "u:3"}, {"reason_code": "r:other"}])
def test_W11_approved_by_goes_with_the_readers_own_request(change):
    c = reviewed_case()
    req = _request(c)
    with pytest.raises(WriteRejected) as e:
        _approved(c, req["id"], **change)
    assert e.value.code == "W11"
    assert _approved(c, req["id"])


def test_W11_approved_by_without_a_request_is_refused():
    c = reviewed_case()
    other = c.b.led.case_events("case:1")[-1]["id"]
    with pytest.raises(WriteRejected) as e:
        _approved(c, other)
    assert e.value.code == "W11"


# ---------- 1.W11: where a reason code may go ----------

def _access(c: Case, **p):
    sub = Submission("RecordAccessed", {"reader": "u:1", "refs": ["party:p1"], "purpose": "review",
                                        "case_id": "case:1", "reason_code": REASON} | p,
                     fmt_time(c.b.led.clock.now_us()), "observed")
    return c.b.led.append([sub], Identity("system", "core", "core"))


@pytest.mark.parametrize("change", [{"purpose": "approve_action"}, {"purpose": "audit"},
                                    {"refs": ["party:p1", "party:p2"]}, {"refs": []}])
def test_W11_a_reason_code_goes_only_with_naming_one_counterparty_on_a_case(change):
    c = Case(payers=6)
    with pytest.raises(WriteRejected) as e:
        _access(c, **change)
    assert e.value.code == "W11"


def test_W11_a_reason_code_on_a_queue_read_is_refused():
    c = Case(payers=6)
    sub = Submission("RecordAccessed", {"reader": "u:1", "refs": ["party:p1"], "purpose": "triage",
                                        "queue_ref": "alert:1", "reason_code": REASON},
                     fmt_time(c.b.led.clock.now_us()), "observed")
    with pytest.raises(WriteRejected) as e:
        c.b.led.append([sub], Identity("system", "core", "core"))
    assert e.value.code == "W11"


def test_W11_naming_one_counterparty_with_a_reason_is_written():
    c = Case(payers=6)
    assert _access(c)


# ---------- 12.H7: asking the dossier with no inside model ----------

QUESTION = "Tài khoản tg:abc có liên quan tới ai khác không?"


def test_H7_with_no_inside_model_the_answer_is_no_data_and_nothing_is_written_or_kept():
    t, c = trial(Case(payers=6))
    cl = client(t)
    before = types(c)
    r = cl.post("/api/cases/case:1/questions", json={"question": QUESTION})
    assert r.status_code == 200, r.text
    assert r.json() == {"answered": False, "message_key": "question.no_inside_model", "claims": []}
    assert types(c) == before
    raw = b"".join(x.encode() if isinstance(x, str) else bytes(x)
                  for row in c.b.led.db.execute("SELECT header, content FROM events") for x in row if x)
    assert QUESTION.encode() not in raw


def test_H7_only_a_person_on_the_case_asks():
    t, _ = trial(Case(payers=6))
    cl = client(t)
    as_role(cl, "auditor")
    is_error(cl.post("/api/cases/case:1/questions", json={"question": QUESTION}), 403, "not_assigned")


@pytest.mark.parametrize("payload", [{}, {"question": ""}, {"question": "x" * 501}, {"question": "x", "to": "y"}])
def test_H7_a_malformed_question_is_refused_without_echo(payload):
    t, _ = trial(Case(payers=6))
    cl = client(t)
    r = cl.post("/api/cases/case:1/questions", json=payload)
    is_error(r, 422, "bad_request")
