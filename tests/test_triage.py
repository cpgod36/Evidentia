"""The triage agent (part 4 sections 1 and 7, part 6 section 1.4, part 7 sections 1 and 3.4)."""

import pytest

from evidentia import triage as tr
from evidentia.canon import parse_time
from evidentia.coordinator import Coordinator
from evidentia.detect import overdue
from evidentia.intake import cluster_of
from evidentia.lifecycle import DAY_US

from .test_caps import open_case
from .test_detect import ponzi_world, scan


@pytest.fixture
def world():
    r = ponzi_world()
    scan(r)
    co = Coordinator(r.b.led, pool=["u:1", "u:2", "u:3"])
    first = r.b.led.scan(type_="AlertRaised")[0]["payload"]
    return r, co, cluster_of(first["subject_refs"][0])


def events(r, t):
    return [e for e in r.b.led.scan(type_=t) if e.get("payload")]


def test_4_1_an_alert_opens_a_case_on_its_cluster_written_by_the_triage_agent(world):
    r, co, k = world
    first = events(r, "AlertRaised")[0]
    got = tr.triage(r.b.led, co)
    [opened] = events(r, "CaseOpened")
    p = opened["payload"]
    assert got[0] == {"alert_id": first["payload"]["alert_id"], "triage_outcome": "open_case", "case_id": p["case_id"]}
    assert p["trigger_kind"] == "alert" and p["trigger_ref"] == first["id"] and p["read_mode"] == "open"
    assert cluster_of(p["subject_cluster_ref"]) == k and p["budget"] == co.budget_for("alert", "normal", co.now())
    assert opened["actor"] == {"kind": "agent", "id": "agent:triage"}
    assert r.b.led.life(p["case_id"]).status == "investigating"            # the coordinator took it on at once


def test_4_1_the_scope_is_the_clusters_accounts_over_ninety_days(world):
    r, co, _ = world
    tr.triage(r.b.led, co)
    s = events(r, "CaseOpened")[0]["payload"]["scope"]
    assert s["accounts"] == ["acc:boss"] and s["institutions"] == [r.b.led.institution_id]
    assert parse_time(s["window"]["to"]) - parse_time(s["window"]["from"]) == tr.SCOPE_DAYS * DAY_US
    assert parse_time(s["window"]["to"]) == co.now()


def test_4_1_a_second_alert_on_the_cluster_merges_into_the_open_case(world):
    r, co, _ = world
    got = tr.triage(r.b.led, co)
    assert [g["triage_outcome"] for g in got] == ["open_case", "merge"]
    assert got[1]["case_id"] == got[0]["case_id"] and len(events(r, "CaseOpened")) == 1
    merged = events(r, "AlertTriaged")[1]
    assert merged["derived_from"] == [events(r, "AlertRaised")[1]["id"]]


def test_6_1_4_every_alert_is_triaged_exactly_once_and_none_is_left_overdue(world):
    r, co, _ = world
    tr.triage(r.b.led, co)
    assert tr.triage(r.b.led, co) == [] and len(events(r, "AlertTriaged")) == len(events(r, "AlertRaised")) == 2
    r.b.days(3)
    assert overdue(r.b.led, r.b.led.head()["ledger_offset"]) == []
    assert all(e["payload"]["triage_outcome"] != "dismiss" for e in events(r, "AlertTriaged"))


def test_4_1_a_sealed_sample_case_on_the_cluster_is_never_merged_into(world):
    r, co, k = world
    open_case(r.b, "case:sample", k, read_mode="sealed", trigger="random_sample")
    got = tr.triage(r.b.led, co)
    assert got[0]["triage_outcome"] == "open_case" and got[0]["case_id"] != "case:sample"
    assert got[1] == got[1] | {"triage_outcome": "merge", "case_id": got[0]["case_id"]}


def test_7_3_4_a_case_deferred_by_the_caps_takes_new_alerts(world):
    r, co, k = world
    open_case(r.b, "case:deferred", k, read_mode="sealed", trigger="alert")
    got = tr.triage(r.b.led, co)
    assert [(g["triage_outcome"], g["case_id"]) for g in got] == [("merge", "case:deferred")] * 3   # its own alert too
    assert events(r, "CaseOpened")[-1]["payload"]["case_id"] == "case:deferred"


def test_4_1_a_closed_case_takes_nothing(world, monkeypatch):
    r, _, k = world
    open_case(r.b, "case:old", k)
    life = r.b.led.life("case:old").clone()
    life.status = "closed"
    real = r.b.led.life
    monkeypatch.setattr(r.b.led, "life", lambda c: life if c == "case:old" else real(c))
    assert tr.merge_target(r.b.led, k) is None


class Full:
    """Meters with the given read modes full."""

    def __init__(self, *modes):
        self.modes = modes

    def __call__(self, led, off):
        return self

    def blocking(self, p, off):
        return [("x", None)] if p["read_mode"] in self.modes else []


def test_7_C1_a_full_open_meter_opens_the_case_sealed(world, monkeypatch):
    r, co, _ = world
    monkeypatch.setattr(tr, "Meters", Full("open"))
    got = tr.triage(r.b.led, co)
    assert events(r, "CaseOpened")[0]["payload"]["read_mode"] == "sealed"
    assert [g["triage_outcome"] for g in got] == ["open_case", "merge"]   # the deferred case takes the next alert


def test_7_C6_with_the_sealed_meter_full_too_the_alert_waits_with_an_alarm(world, monkeypatch):
    r, co, _ = world
    monkeypatch.setattr(tr, "Meters", Full("open", "sealed"))
    assert tr.triage(r.b.led, co) == [] and events(r, "CaseOpened") == [] and events(r, "AlertTriaged") == []
    assert [a["kind"] for a in co.alarms] == ["trigger_waits", "trigger_waits"]
    assert len(tr.untriaged(r.b.led)) == 2                                 # triage_sla raises the alarm later (1.4)


def test_4_1_the_scope_takes_core_and_extended_members_not_the_rest(world, monkeypatch):
    from evidentia.network import Cluster
    r, co, k = world
    c = Cluster(k, 3, (("acc:boss", "0.9", "core"), ("acc:boss2", "0.7", "extended"), ("acc:v0", "0.5", "peripheral")))
    monkeypatch.setattr(tr, "recorded_clusters", lambda led, off: {k: c})
    ref, scope = tr._scope(r.b.led, k, co.now())
    assert ref == f"{k}@3" and scope["accounts"] == ["acc:boss", "acc:boss2"]
