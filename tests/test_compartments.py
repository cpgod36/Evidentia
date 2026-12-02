"""Compartments, keys, releases and reader filtering (part 1 section 5; 1.T11, T12, T13, T19-T26)."""

import itertools

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia.canon import fmt_time
from evidentia.catalog import load_catalog
from evidentia.ledger import Identity, Ledger, Reader, SimClock, Submission, WriteRejected
from evidentia.lifecycle import MACHINE

from .support import T0, minimal_payload, minimal_value, registry_for

CAT = load_catalog()
SYS, COORD, AGENT = Identity("system", "core", "core"), Identity("coordinator", "coord", "core"), Identity("agent", "ag", "core")
DAY = 86_400
DRAW = minimal_value(CAT.events["CaseStatusChanged"].fields["draw_proof"].type)
MARK = "ZQMARK"                        # appears only inside payloads under test


class World:
    """Small scenario builder: alerts, reports, cases, assignments."""

    def __init__(self, path=":memory:", **kw):
        self.clock = SimClock(T0)
        self.led = Ledger(path, institution_id="inst:a", ledger_kind="synthetic", clock=self.clock, catalog=CAT,
                          registry=registry_for(CAT), **kw)
        self.n = itertools.count(1)
        self.root = self.put("PartyRegistered", {"party_id": "party:1", "party_kind": "individual",
                                                 "display_name": "A", "phone_token": "tok:p"}, SYS)

    def now(self, days=0):
        return fmt_time(self.clock.now_us() + days * DAY * 1_000_000)

    def put(self, name, over, who, assertion=None, derived=(), batch_with=(), **kw):
        spec = CAT.events[name]
        p = {k: v for k, v in (minimal_payload(spec) | over).items() if v is not None}
        a = assertion or spec.assertions[0]
        d = list(derived) or ([self.root] if a == "inferred" else [])
        conf = "0.9" if spec.conf == "resolver" and a == "inferred" else None
        sub = Submission(name, p, self.now(), a, derived_from=d, confidence=conf, **kw)
        exp = {f"case:{k}": 10**9 for k in "ABCDEFGHIJNS"}
        return self.led.append([sub, *batch_with], who, exp)[0]["id"]

    def alert(self, i, keep=90):
        return self.put("AlertRaised", {"alert_id": f"alert:{i}", "key_ref": f"key:alert:{i}", "subject_refs": [f"acc:{MARK}"],
                                        "typology_id": "typ:x", "retention_until": self.now(keep)}, SYS)

    def report(self, i, keep=90):
        return self.put("VictimReportReceived", {"report_id": f"rep:{i}", "key_ref": f"key:rep:{i}",
                                                 "reporter_account_ref": f"acc:{MARK}", "retention_until": self.now(keep)}, SYS)

    def case(self, c, trigger, kind="alert", mode="open", people=(), cluster=None):
        r = self.put("CaseOpened", {"case_id": f"case:{c}", "trigger_kind": kind, "trigger_ref": trigger, "key_ref": f"key:case:{c}",
                                    "subject_cluster_ref": f"{cluster or 'ent:' + c}@1", "read_mode": mode}, COORD)
        self.move(c, "O1" if mode == "open" else "O2")
        if people and mode == "open":                # a sealed case never reaches people (part 4 section 3)
            self.assign(c, people)
        return r

    def move(self, c, step_id, **extra):
        t = MACHINE.by_id[step_id]
        self.put("CaseStatusChanged", {"case_id": f"case:{c}", "from_status": t.src, "to_status": t.dst, "reason_code": t.reason,
                                       **extra}, COORD)

    def assign(self, c, people):
        """Investigate, pass the challenge with a dossier, and draw `people` (part 4: O1, I1, C1, S1)."""
        self.put("HypothesisProposed", {"hypothesis_id": f"hyp:{c}", "case_id": f"case:{c}"}, AGENT)
        self.put("AgentStepRecorded", {"step_id": f"step:dossier:{c}", "case_id": f"case:{c}", "tool": "submit_dossier"}, AGENT)
        self.move(c, "I1")
        self.put("DossierSubmitted", {"dossier_id": f"dos:{c}", "case_id": f"case:{c}", "draft_action_ids": [],
                                      "top_hypothesis": f"hyp:{c}", "validator_report": f"step:dossier:{c}"}, AGENT)
        self.move(c, "C1")
        self.move(c, "S1", assignees=list(people), draw_proof=DRAW)

    def redraw(self, c, people):
        self.move(c, "U6", assignees=list(people), draw_proof=DRAW)

    def step(self, c, i, **over):
        return self.put("AgentStepRecorded", {"step_id": f"step:{i}", "case_id": f"case:{c}", "tool": "flow",
                                              "input": {"account": f"acc:{MARK}"}, **over}, AGENT)

    def close(self, c, keep):
        life = self.led.life(f"case:{c}")
        if life.status == "sealed_scoring":
            self.put("CaseClosed", {"case_id": f"case:{c}", "key_ref": f"key:case:{c}", "close_reason": "scored_unread",
                                    "retention_until": self.now(keep)}, COORD)
            return
        if not life.assignees:
            self.assign(c, ["u:close"])
            life = self.led.life(f"case:{c}")
        who = Identity("human", min(life.assignees), "ui")
        self.access(c, who.id)
        self.put("DossierReviewed", {"dossier_id": f"dos:{c}", "version": 0}, who, "attested")
        self.put("DispositionRecorded", {"disposition_id": f"disp:{c}", "case_id": f"case:{c}", "decided_by": who.id,
                                         "approvals_required": "1"}, who, "attested")
        self.move(c, "U4")
        self.put("CaseClosed", {"case_id": f"case:{c}", "key_ref": f"key:case:{c}", "close_reason": "disposition",
                                "disposition_id": f"disp:{c}", "retention_until": self.now(keep)}, COORD)

    def access(self, c, u, purposes=("review", "approve_action")):
        """What the ledger writes when a person opens the latest dossier of a case (9.D1, 9.A8)."""
        dos = [e for e in self.led.case_events(f"case:{c}") if e["type"] == "DossierSubmitted"][-1]
        for purpose in purposes:
            self.put("RecordAccessed", {"case_id": f"case:{c}", "reader": u, "refs": [dos["id"]], "purpose": purpose},
                     Identity("system", "core", "core"))

    def pass_days(self, n):
        self.clock.advance(seconds=n * DAY)
        return self.led.destroy_expired()


def person(i, roles=("investigator",), s=3):
    return Reader("human", f"u:{i}", frozenset(roles), s)


def seen(evs, ev_id):
    """The event as returned, or None if the reader did not get it at all."""
    return next((e for e in evs if e["id"] == ev_id), None)


def opened(evs, ev_id):
    e = seen(evs, ev_id)
    return e is not None and "payload" in e


# ---------- keys and the chain ----------

def test_sealed_payloads_never_reach_the_ledger_file_in_clear(tmp_path):
    w = World(tmp_path / "l.db")
    a = w.alert(1)
    w.case("A", a)
    w.step("A", 1)
    w.led.db.close()
    for f in tmp_path.iterdir():
        assert MARK.encode() not in f.read_bytes(), f.name


def test_T11_destroying_a_key_keeps_the_chain_and_loses_the_content():
    w = World()
    a = w.alert(1)
    w.case("A", a, people=["u:1"])
    s = w.step("A", 1)
    w.close("A", keep=10)
    told = []
    w.led.on_destroy.append(told.append)
    assert w.led.get(s)["payload"]["input"]
    assert w.pass_days(11) == ["case:case:A"]
    assert told == ["case:case:A"]
    assert w.led.verify_chain()
    for ev in w.led.scan():
        assert MARK not in str(ev)
        assert ev.get("locked") or not ev["compartment"]
    with pytest.raises(WriteRejected) as e:       # 1.W10
        w.step("A", 2)
    assert e.value.code == "W10"


def test_T11_no_key_bytes_are_left_in_the_key_file(tmp_path):
    w = World(tmp_path / "l.db")
    for i in range(60):
        w.alert(i, keep=5 if i % 3 else 900)
    raws = [w.led.keys.get(f"alert:alert:{i}") for i in range(60) if i % 3]
    data = (tmp_path / "l.db.keys").read_bytes()
    assert all(r in data for r in raws)
    w.case("A", w.alert(60))                        # and one adopted key, whose raw copy must go
    w.pass_days(6)
    w.led.db.close()
    for f in tmp_path.iterdir():
        data = f.read_bytes()
        assert not any(r in data for r in raws), f.name


def test_T19_alert_never_adopted_becomes_unreadable_at_its_retention():
    w = World()
    a = w.alert(1, keep=90)
    assert w.pass_days(89) == []
    assert "payload" in w.led.get(a)
    assert w.pass_days(2) == ["alert:alert:1"]
    ev = w.led.get(a)
    assert ev["locked"] and "payload" not in ev and ev["type"] == "AlertRaised"
    assert w.led.verify_chain()


def test_adopted_alert_outlives_its_own_retention():
    w = World()
    a = w.alert(1, keep=5)
    w.case("A", a)
    assert w.pass_days(30) == []
    assert "payload" in w.led.get(a)


def test_T20_report_shared_by_a_sealed_and_an_open_case_survives_the_sealed_key():
    w = World()
    r, a = w.report(1), w.alert(1)
    w.case("S", r, kind="random_sample", mode="sealed")
    w.case("N", r, people=["u:1"])
    w.close("S", keep=1)
    assert w.pass_days(2) == ["case:case:S"]
    assert opened(w.led.read(person(1)), r)
    w.close("N", keep=1)
    w.pass_days(2)
    assert w.led.get(r)["locked"]                 # the last adopting case is gone
    assert "payload" in w.led.get(a)


def test_merged_alert_is_adopted_by_the_second_case_too():
    w = World()
    a, b = w.alert(1), w.alert(2)
    w.case("A", a)
    w.case("B", b, people=["u:2"])
    assert not opened(w.led.read(person(2)), a)
    w.put("AlertTriaged", {"alert_id": "alert:1", "triage_outcome": "merge", "case_id": "case:B"}, Identity("human", "u:9", "ui"), "attested")
    assert opened(w.led.read(person(2)), a)


def test_same_seed_gives_the_same_bytes_and_a_real_ledger_refuses_a_seed():
    def run():
        w = World(seed=b"s")
        w.case("A", w.alert(1))
        w.step("A", 1)
        return w.led.head()["hash"]

    assert run() == run()
    with pytest.raises(ValueError):
        Ledger(":memory:", institution_id="i", ledger_kind="real", clock=SimClock(T0), catalog=CAT, seed=b"s")


def test_rejected_batch_leaves_no_key_behind():
    w = World()
    a = w.alert(1)
    bad = Submission("PartyRegistered", {}, w.now(), "observed")
    with pytest.raises(WriteRejected):
        w.put("CaseOpened", {"case_id": "case:A", "trigger_ref": a, "key_ref": "key:case:A"}, COORD, batch_with=[bad])
    assert not w.led.keys.has("case:case:A")
    assert w.led.keys.alive("alert:alert:1")
    assert w.led.db.execute("SELECT COUNT(*) FROM oplog").fetchone()[0] == 1


# ---------- how compartments are computed ----------

def comps(ev):
    return {f"{c['kind']}:{c['id']}" for c in ev["compartment"]}


def test_compartments_are_not_transitive_across_cases():
    w = World()
    w.case("A", w.alert(1))
    w.case("B", w.alert(2))
    link = Submission("CasesLinked", {"case_a": "case:B", "case_b": "case:C", "shared_refs": ["acc:1"], "confidence": "0.9",
                                      "proposed_by": "agent:inv"}, w.now(), "inferred", confidence="0.9", derived_from=[w.root])
    w.put("CaseOpened", {"case_id": "case:C", "trigger_kind": "linked_case", "trigger_ref": "@1", "key_ref": "key:case:C",
                         "subject_cluster_ref": "ent:C@1", "supersedes_case_id": "case:B"}, COORD, batch_with=[link])
    last = w.led.scan()[-2]
    assert comps(last) == {"case:case:C", "case:case:B"}          # not alert:2


def test_events_without_case_id_fall_into_the_case_of_their_entity():
    w = World()
    w.case("A", w.alert(1))
    w.put("HypothesisProposed", {"hypothesis_id": "hyp:1", "case_id": "case:A"}, AGENT)
    w.step("A", 1)
    w.move("A", "I1")
    w.put("DossierSubmitted", {"dossier_id": "dos:1", "case_id": "case:A", "draft_action_ids": [], "top_hypothesis": "hyp:1",
                               "validator_report": "step:1"}, SYS if "system" in CAT.events["DossierSubmitted"].by else AGENT)
    w.move("A", "C1")
    w.move("A", "S1", assignees=["u:1"], draw_proof=DRAW)
    w.access("A", "u:1")
    w.put("DossierReviewed", {"dossier_id": "dos:1", "version": 0}, Identity("human", "u:1", "ui"))
    assert comps(w.led.scan()[-1]) == {"case:case:A"}


def test_W8_an_open_event_may_not_name_an_investigation():
    w = World()
    a = w.alert(1)
    with pytest.raises(WriteRejected) as e:       # derived from an alert would reveal there is one
        w.put("EntityResolutionRevised", {}, SYS, derived=[a])
    assert e.value.code == "W8"
    with pytest.raises(WriteRejected) as e:       # 1.T25: an extra case_id is an unknown field
        w.put("EntityResolutionRevised", {"case_id": "case:A"}, SYS)
    assert e.value.code == "W1"


def test_reference_to_an_unknown_entity_is_refused():
    w = World()
    with pytest.raises(WriteRejected) as e:
        w.step("A", 1)
    assert e.value.code == "unknown_ref"


def test_T13_dossier_and_its_drafts_point_at_each_other_in_one_batch():
    w = World()
    w.case("A", w.alert(1))
    w.put("HypothesisProposed", {"hypothesis_id": "hyp:1", "case_id": "case:A"}, AGENT)
    w.step("A", 1)
    drafts = [Submission("ActionRequested", minimal_payload(CAT.events["ActionRequested"]) | {
        "action_id": f"act:{i}", "case_id": "case:A", "dossier_id": "dos:1", "target_ref": f"acc:{i}"}, w.now(), "observed")
              for i in (1, 2)]
    w.move("A", "I1")
    w.put("DossierSubmitted", {"dossier_id": "dos:1", "case_id": "case:A", "draft_action_ids": ["act:1", "act:2"],
                               "top_hypothesis": "hyp:1", "validator_report": "step:1"}, AGENT, batch_with=drafts)
    assert [comps(e) for e in w.led.scan()[-3:]] == [{"case:case:A"}] * 3


# ---------- who reads what ----------

def test_assigned_person_reads_and_the_access_is_recorded_first():
    w = World()
    a = w.alert(1)
    w.case("A", a, people=["u:1"])
    s = w.step("A", 1)
    evs = w.led.read(person(1))
    assert opened(evs, s) and opened(evs, a)
    log = w.led.scan()[-1]
    assert log["type"] == "RecordAccessed" and log["payload"]["reader"] == "u:1" and s in log["payload"]["refs"]
    before = w.led.head()["ledger_offset"]
    w.led.read(person(2))                          # sees nothing, so nothing to record
    assert w.led.head()["ledger_offset"] == before


def test_every_reading_is_recorded_even_at_the_same_instant():
    w = World()
    w.case("A", w.alert(1), people=["u:1"])
    w.led.read(person(1), 1, 3)
    w.led.read(person(1), 1, 3)
    assert len(w.led.scan(type_="RecordAccessed")) == 2


def test_T26_no_record_no_data(monkeypatch):
    w = World()
    w.case("A", w.alert(1), people=["u:1"])

    def broken(*a, **k):
        raise OSError("store unreachable")

    monkeypatch.setattr(w.led, "_write", broken)
    with pytest.raises(OSError):
        w.led.read(person(1))


def test_T32_locked_stub_does_not_say_which_case_or_alert():
    w = World()
    a = w.alert(1)
    w.case("A", a, people=["u:1"])
    e = seen(w.led.read(person(2)), a)
    assert e["locked"] and not {"payload", "compartment", "release", "derived_from", "correlation_id"} & set(e)
    assert "alert:1" not in str(e) and "case:A" not in str(e)


def duty(i, role, *items):
    return Reader("human", f"u:{i}", frozenset({role}), 2, duty=frozenset(items))


def test_T34_person_on_duty_reads_only_the_items_handed_to_them(monkeypatch):
    w = World()
    w.alert(1)
    w.alert(2)
    req = w.put("InvestigationRequested", {"request_id": "req:1", "key_ref": "key:req:1", "requested_by": "u:1",
                                           "subject_refs": [f"acc:{MARK}"]}, Identity("human", "u:1", "ui"))
    w.report(1)
    e = w.led.read_duty(duty(7, "triage", "alert:alert:1"), "alert:alert:1")
    assert e["payload"]["score"] and e["payload"]["subject_refs"][0].startswith("tg:")
    assert MARK not in str(e) and "derived_from" not in e and "actor" not in e
    log = w.led.scan()[-1]
    assert log["payload"]["queue_ref"] == "alert:1" and log["payload"]["purpose"] == "triage"
    assert comps(log) == {"alert:alert:1"}
    head = w.led.head()["ledger_offset"]
    assert w.led.read_duty(duty(7, "triage", "alert:alert:1"), "alert:alert:2") is None          # not handed over
    assert w.led.read_duty(duty(7, "investigator", "alert:alert:1"), "alert:alert:1") is None    # wrong role
    assert w.led.read_duty(duty(7, "triage", "request:req:1"), "request:req:1") is None          # triage does not approve requests
    assert w.led.read_duty(duty(1, "approver", "request:req:1"), "request:req:1") is None        # own request
    assert w.led.head()["ledger_offset"] == head                                                 # nothing read, nothing recorded
    assert "requested_by" not in w.led.read_duty(duty(2, "approver", "request:req:1"), "request:req:1")["payload"]
    assert w.led.read_duty(duty(2, "approver", "report:rep:1"), "report:rep:1")["payload"]["report_id"] == "rep:1"
    w.put("AlertTriaged", {"alert_id": "alert:1", "triage_outcome": "dismiss"}, Identity("human", "u:7", "ui"), "attested")
    assert w.led.read_duty(duty(8, "triage", "alert:alert:1"), "alert:alert:1") is None          # decided
    w.case("A", w.led.scan(type_="VictimReportReceived")[0]["id"], kind="victim_report", mode="sealed")
    assert w.led.read_duty(duty(2, "approver", "report:rep:1"), "report:rep:1") is None          # held by a case
    chk = w.put("ConflictCheckPerformed", {"request_id": "req:1", "checked_refs": [], "link_refs": []}, COORD)
    w.put("InvestigationDecided", {"decision_for": ["req:1"], "conflict_check_ref": chk}, Identity("human", "u:2", "ui"), "attested")
    assert w.led.read_duty(duty(3, "approver", "request:req:1"), "request:req:1") is None
    assert not opened(w.led.read(person(7, ("investigator", "triage", "approver"))), req)        # no way round through read()

    def broken(*a, **k):
        raise OSError

    monkeypatch.setattr(w.led, "_write", broken)
    with pytest.raises(OSError):
        w.led.read_duty(duty(7, "triage", "alert:alert:2"), "alert:alert:2")


def test_record_accessed_rule():
    w = World()
    w.case("A", w.alert(1))
    for bad in ({"case_id": "case:A", "queue_ref": "alert:1"}, {}, {"case_id": "case:A", "purpose": "triage"},
                {"queue_ref": "alert:1", "purpose": "review"}):
        with pytest.raises(WriteRejected) as e:
            w.put("RecordAccessed", {"purpose": "review"} | bad, SYS)
        assert e.value.code == "W11"


def test_T33_opening_a_case_does_not_make_anothers_signature_stale():
    w = World()
    submit_action(w)
    off = w.led.head()["ledger_offset"]
    w.led.read(person(1))
    assert w.led.head()["ledger_offset"] > off
    sub = Submission("ActionApproved", {"action_id": "act:1", "approved_by": "u:2"}, w.now(), "attested")
    w.led.append([sub], Identity("human", "u:2", "ui"), {"case:A": off})


def test_T31_two_cases_sharing_an_alert_do_not_read_each_other():
    w = World()
    a = w.alert(1)
    s_open = w.case("S", a, mode="sealed")
    n_open = w.case("N", a, people=["u:1"])
    evs = w.led.read(person(1))
    assert opened(evs, a) and opened(evs, n_open)
    assert not opened(evs, s_open)


def test_T21_sealed_escalation_does_not_open_the_sealed_case():
    w = World()
    r = w.report(1)
    w.case("S", r, kind="random_sample", mode="sealed")
    step = w.step("S", 1)
    c = w.case("N", step, kind="sealed_escalation", people=["u:1"])
    evs = w.led.read(person(1))
    assert opened(evs, c)
    assert not opened(evs, step) and not opened(evs, r)
    assert not opened(w.led.read(Reader("agent", "ag", s_max=3, case_id="case:N")), step)


def test_T21_sealed_escalation_does_not_adopt_the_sealed_trigger():
    w = World()
    a = w.alert(1)
    w.case("S", a, mode="sealed")
    w.case("N", a, kind="sealed_escalation", people=["u:1"])
    assert not opened(w.led.read(person(1)), a)


def test_sealed_case_is_closed_to_people_and_open_to_its_agent():
    w = World()
    w.case("S", w.alert(1), mode="sealed")
    s = w.step("S", 1)
    with pytest.raises(WriteRejected) as e:        # a sealed case cannot be handed to people at all
        w.move("S", "S1", assignees=["u:1"], draw_proof=DRAW)
    assert e.value.code == "W12"
    assert not opened(w.led.read(person(1)), s)
    assert not opened(w.led.read(person(1, ("audit",)), purpose="audit"), s)
    assert opened(w.led.read(Reader("agent", "ag", s_max=3, case_id="case:S", sealed=True)), s)
    assert not opened(w.led.read(Reader("agent", "ag", s_max=3, case_id="case:S")), s)
    assert opened(w.led.read(Reader("validator", "v", s_max=3)), s)


def test_closed_case_is_for_audit_only():
    w = World()
    w.case("A", w.alert(1), people=["u:1"])
    s = w.step("A", 1)
    w.close("A", keep=100)
    assert not opened(w.led.read(person(1)), s)
    assert not opened(w.led.read(person(2, ("audit",))), s)
    assert opened(w.led.read(person(2, ("audit",)), purpose="audit"), s)


def test_removed_assignee_loses_access():
    w = World()
    w.case("A", w.alert(1), people=["u:1"])
    s = w.step("A", 1)
    w.redraw("A", ["u:2"])
    assert not opened(w.led.read(person(1)), s)
    assert opened(w.led.read(person(2)), s)


def test_T22_linked_cases_show_the_other_side_as_another_case():
    w = World()
    a, b = w.alert(1), w.alert(2)
    w.case("A", a, people=["u:1"])
    w.case("B", b, people=["u:2"])
    link = w.put("CasesLinked", {"case_a": "case:A", "case_b": "case:B", "shared_refs": ["acc:shared", "alert:2"],
                                 "confidence": "0.8"}, COORD, derived=[a, b])
    p = seen(w.led.read(person(1)), link)
    assert p["payload"]["case_a"] == "case:A" and p["payload"]["case_b"] == {"hidden": True}
    assert p["payload"]["shared_refs"] == ["acc:shared", {"hidden": True}]
    assert p["derived_from"] == [a, {"hidden": True}]
    q = seen(w.led.read(person(2)), link)
    assert q["payload"]["case_b"] == "case:B" and q["payload"]["case_a"] == {"hidden": True}
    assert not opened(w.led.read(person(3)), link)


def test_T24_customer_care_sees_no_trace_of_an_investigation():
    w = World()
    a = w.alert(1)
    w.case("A", a, people=["u:1"])
    w.step("A", 1)
    evs = w.led.read(person(7, ("care",), s=2))
    assert [e["type"] for e in evs] == ["PartyRegistered"]


def test_read_roles_of_the_catalogue():
    w = World()
    w.case("A", w.alert(1), people=["u:1"])
    chk = w.put("ConflictCheckPerformed", {"case_id": "case:A", "request_id": None, "link_refs": [], "checked_refs": []}, COORD)
    cap = w.put("PopulationCapReached", {}, COORD)
    assert seen(w.led.read(person(1)), chk) is None and seen(w.led.read(person(1)), cap) is None
    assert opened(w.led.read(person(5, ("audit",))), cap) and seen(w.led.read(person(5, ("audit",))), chk) is None
    assert opened(w.led.read(Reader("coordinator", "c", s_max=3)), chk)


def test_fields_above_the_readers_level_are_masked():
    w = World()
    w.case("A", w.alert(1), people=["u:1"])
    s = w.step("A", 1)
    e = seen(w.led.read(person(1, s=1)), s)
    assert "input" in e["masked"] and "input" not in e["payload"] and e["payload"]["tool"] == "flow"


def test_sample_element_opens_only_to_the_case_drawn_from_it():
    w = World()
    draw = w.put("RandomSampleDrawn", {"sample_id": "smp:1", "selected_refs": [
        {"ref": "ent:1", "key_ref": "k:1"}, {"ref": "ent:2", "key_ref": "k:2"}], "retention_until": w.now(5)}, SYS)
    w.case("A", draw, kind="random_sample", people=["u:1"], cluster="ent:1")
    p = seen(w.led.read(person(1)), draw)["payload"]
    assert p["selected_refs"] == [{"ref": "ent:1", "key_ref": "k:1"}, {"hidden": True}]
    assert w.pass_days(6) == ["sample:smp:1/k:2"]   # the element nobody drew a case from
    assert seen(w.led.read(person(1)), draw)["payload"]["selected_refs"][0]["ref"] == "ent:1"


@settings(max_examples=25, deadline=None)
@given(st.data())
def test_T12_unassigned_people_get_headers_only(data):
    w = World()
    cases = "ABC"
    modes = {c: data.draw(st.sampled_from(["open", "sealed"])) for c in cases}
    staff = {c: data.draw(st.sets(st.sampled_from(["u:1", "u:2", "u:3"]))) for c in cases}
    alerts = {i: w.alert(i) for i in range(1, 4)}
    owner = {}                                      # event id -> cases that may open it
    adopts = {i: set() for i in alerts}
    for c in cases:
        i = data.draw(st.integers(1, 3))
        adopts[i].add(c)
        owner[w.case(c, alerts[i], mode=modes[c], people=sorted(staff[c]) or ["u:9"])] = {c}
        owner[w.step(c, c)] = {c}
    owner |= {alerts[i]: adopts[i] for i in alerts}
    for u in (1, 2, 3):
        evs = w.led.read(person(u))
        for ev_id, allowed in owner.items():
            may = any(modes[c] == "open" and f"u:{u}" in staff[c] for c in allowed)
            assert opened(evs, ev_id) == may
        for e in evs:
            if "payload" not in e:
                assert MARK not in str(e)


# ---------- releases ----------

def submit_action(w, need="2"):
    w.case("A", w.alert(1), people=["u:1"])           # under review, with dossier dos:A
    w.redraw("A", ["u:1", "u:2"])                      # two signers, each with the dossier open (9.A8)
    w.access("A", "u:1")
    w.access("A", "u:2")
    w.put("ActionRequested", {"action_id": "act:1", "case_id": "case:A", "dossier_id": "dos:A", "approvals_required": need}, SYS)


def test_W9_action_needs_approvals_from_different_people():
    w = World()
    submit_action(w)

    def approve(u):
        w.put("ActionApproved", {"action_id": "act:1", "approved_by": f"u:{u}"}, Identity("human", f"u:{u}", "ui"))

    approve(1)
    with pytest.raises(WriteRejected) as e:
        w.put("ActionExecuted", {"action_id": "act:1"}, SYS)
    assert e.value.code == "W12"                      # the action is not approved yet (9.A7), before the release (W9)
    # the same person under another name in the payload does not count twice
    with pytest.raises(WriteRejected):
        w.put("ActionApproved", {"action_id": "act:1", "approved_by": "u:x"}, Identity("human", "u:1", "ui"))
    with pytest.raises(WriteRejected):
        w.put("ActionExecuted", {"action_id": "act:1"}, SYS)
    approve(2)
    ex = w.led.get(w.put("ActionExecuted", {"action_id": "act:1"}, SYS))
    assert ex["release"]["kind"] == "action" and ex["release"]["approved_by"] == ["u:1", "u:2"]
    assert comps(ex) == {"case:case:A"} and "case:A" not in str(ex["release"])


def test_T23_history_count_carries_no_compartment_of_the_old_case():
    w = World()
    w.case("A", w.alert(1))
    w.case("B", w.alert(2), people=["u:2"])
    hist = {"step_id": "step:h", "case_id": "case:B", "tool": "customer_history", "agent_id": "core"}
    who = Identity("system", "core", "core")
    s = w.put("AgentStepRecorded", hist, who, release_sources=["case:A"])
    ev = w.led.get(s)
    assert comps(ev) == {"case:case:B"} and ev["release"]["kind"] == "history_count" and len(ev["release"]["from"]) == 1
    with pytest.raises(WriteRejected) as e:
        w.put("AgentStepRecorded", hist | {"step_id": "step:h2"}, AGENT, release_sources=["case:A"])
    assert e.value.code == "W9"
    with pytest.raises(WriteRejected) as e:
        w.put("AgentStepRecorded", hist | {"step_id": "step:h3", "input": {"of": "case:A"}}, who)
    assert e.value.code == "W9"
    w.close("A", keep=1)
    w.pass_days(2)
    assert opened(w.led.read(person(2)), s)


def test_W9_aggregate_needs_five_new_sources():
    w = World()
    for c in "ABCDEF":
        w.case(c, w.alert(c))
    human = Identity("human", "u:1", "ui")

    def publish(v, cases):
        return w.put("TypologyPublished", {"typology_id": "typ:new", "version": v}, human, release_sources=[f"case:{c}" for c in cases])

    with pytest.raises(WriteRejected) as e:
        publish(1, "ABCD")
    assert e.value.code == "W9"
    ev = w.led.get(publish(1, "ABCDE"))
    assert len(ev["release"]["from"]) == 5 and "case:" not in str(ev["release"])
    with pytest.raises(WriteRejected):
        publish(2, "ABCDEF")                       # only F is new
    publish(2, "")                                  # a fix without source cases
    with pytest.raises(WriteRejected) as e:         # no other event may carry a release
        w.put("PartyRegistered", {"party_id": "party:9"}, SYS, release_sources=["case:A"])
    assert e.value.code == "W9"


def test_stale_case_covers_events_that_name_no_case():
    w = World()
    submit_action(w)
    off = w.led.head()["ledger_offset"]
    sub = Submission("ActionApproved", {"action_id": "act:1", "approved_by": "u:1"}, w.now(), "attested")
    other = Submission("ActionApproved", {"action_id": "act:1", "approved_by": "u:2"}, w.now(), "attested")
    w.led.append([sub], Identity("human", "u:1", "ui"), {"case:A": off})
    with pytest.raises(WriteRejected) as e:
        w.led.append([other], Identity("human", "u:2", "ui"), {"case:A": off})
    assert e.value.code == "stale_case"
