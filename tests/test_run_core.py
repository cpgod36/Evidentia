"""The core as a black box over a synthetic world (contract L2, part 12 section 4.1): install, then one pass a day."""

import json
from fractions import Fraction

import pytest

from evidentia import run_core as rc
from evidentia.detect import ANOMALY, policy_in_force, rules_in_force
from evidentia.ledger import Submission
from evidentia.network import version_members

from .bank import SYS as SYSTEM
from .test_detect import blank, crowd
from .test_ponzi_predicates import ponzi
from .test_ponzi_rosca import ROOT, build

PACK = (ROOT / "docs/dac-ta/goi-ponzi.yaml", ROOT / "packs/ponzi/code.py")
SETUP = rc.load_setup([PACK], ROOT / "packs/ponzi/policy.yaml", ROOT / "packs/ponzi/g.yaml")
NO_G = rc.Setup(SETUP.runs, SETUP.values)


def head(r):
    return r.b.led.head()["ledger_offset"]


# ---------- setup ----------

def test_the_setup_reads_values_as_strings_and_g_with_the_packs_core():
    assert SETUP.values["ponzi.min_paid"] == "5" and all(isinstance(v, str) for v in SETUP.values.values())
    assert set(SETUP.runs) == {"ponzi@1"}
    s = SETUP.g.scorings["ponzi"]
    assert s.core == frozenset({"I1", "I2"}) and s.bias == Fraction(-3) and s.weights["I1"] == (Fraction(7, 4),
                                                                                                 Fraction(11, 20))
    assert rc.load_setup([PACK], ROOT / "packs/ponzi/policy.yaml").g is None


def test_install_writes_the_policy_the_anomalies_and_the_pack_once_signed_by_two():
    r = blank()
    assert rc.install(r.b.led, SETUP) is True
    off = head(r)
    ref, values = policy_in_force(r.b.led, off, r.b.led.clock.now_us())
    assert ref == rc.POLICY_VERSION and values == SETUP.values
    rules = rules_in_force(r.b.led, off)
    assert set(ANOMALY) <= set(rules) and "ponzi.d1_tra_nguoi_nap" in rules
    [pub] = r.b.led.scan(type_="TypologyPublished")
    assert pub["payload"]["approved_by"] == ["u:demo:1", "u:demo:2"]
    assert rc.install(r.b.led, SETUP) is False and head(r) == off


# ---------- one pass a day ----------

def test_a_day_raises_triages_and_reports_in_plain_json():
    r = blank()
    crowd(r)
    rc.install(r.b.led, SETUP)
    run = rc.CoreRun(r.b.led, SETUP)
    out = run.day(r.b.led.clock.now_us())
    json.dumps(out)                                                        # plain JSON as it is
    [a] = out["alerts"]
    assert a["detector_id"] == "core.a2_nhieu_vao_mot" and a["typology_id"] is None
    [t] = out["triaged"]
    assert t["alert_id"] == a["alert_id"] and t["outcome"] == "open_case"
    [c] = out["cases"]
    assert c["case_id"] == t["case_id"] and c["status"] == "investigating" and c["read_mode"] == "open"
    assert c["cluster"] == a["subject_refs"][0] and c["trigger_kind"] == "alert"
    assert out["head"] == head(r) and out["now"] == r.b.now()


def test_the_report_names_the_members_of_the_cluster_version_each_alert_names_and_the_one_c1_reads():
    """Contract L2: a scenario finds its own accounts in an alert or a case without reading the core's clusters."""
    r = blank()
    crowd(r)
    rc.install(r.b.led, SETUP)
    run = rc.CoreRun(r.b.led, SETUP)
    out = run.day(r.b.led.clock.now_us())
    [a], [c] = out["alerts"], out["cases"]
    [ref] = a["subject_refs"]
    cid = ref.split("@", 1)[0]
    [ev] = [e for e in r.b.led.scan(type_="EntityResolved") if e["payload"]["resolved_entity_id"] == cid]
    want = sorted(({"ref": m["ref"], "tier": m["tier"]} for m in ev["payload"]["members"]), key=lambda m: m["ref"])
    assert a["members"] == {ref: want} and want
    assert c["c1_cluster"] == ref and c["c1_members"] == want
    # a later version: the alert keeps the version it named, the case follows the one in force at the head
    v = int(ref.split("@", 1)[1])
    added = {"ref": "party:new", "c": "0.9", "tier": "extended", "basis_families": ["identity"]}
    rev = {"resolved_entity_id": cid, "previous_version": v, "new_version": v + 1, "removed_members": [],
           "added_members": [added], "tier_changes": [], "reason_code": "new_link"}
    r.b.led.append([Submission("EntityResolutionRevised", rev, r.b.now(), "inferred", confidence="0.9",
                               derived_from=[ev["id"]])], SYSTEM)
    again = rc.report(r.b.led, 0, SETUP)
    [a2], [c2] = again["alerts"], again["cases"]
    assert a2["members"] == {ref: want}
    assert c2["c1_cluster"] == f"{cid}@{v + 1}"
    assert c2["c1_members"] == sorted(want + [{"ref": "party:new", "tier": "extended"}], key=lambda m: m["ref"])
    assert version_members(r.b.led, f"{cid}@{v + 1}", head(r)) == c2["c1_members"]
    assert version_members(r.b.led, f"{cid}@{v + 2}", head(r)) is None
    assert version_members(r.b.led, ref, ev["ledger_offset"] - 1) is None   # not recorded yet before its event


def test_the_next_day_reports_only_what_it_added():
    r = blank()
    crowd(r)
    rc.install(r.b.led, SETUP)
    run = rc.CoreRun(r.b.led, SETUP)
    first = run.day(r.b.led.clock.now_us())
    r.b.days(1)
    second = run.day(r.b.led.clock.now_us())
    assert second["alerts"] == second["triaged"] == [] and second["head"] >= first["head"]
    assert [c["case_id"] for c in second["cases"]] == [c["case_id"] for c in first["cases"]]   # every case, each day


def test_without_g_a_case_waiting_for_a_fallback_dossier_is_reported_not_fatal():
    r = blank()
    crowd(r)
    rc.install(r.b.led, SETUP)
    run = rc.CoreRun(r.b.led, NO_G)                                       # no g: no C1+ dossier
    first = run.day(r.b.led.clock.now_us())
    assert first["blocked"] == {}
    r.b.days(1)                                                            # the budget's deadline goes by
    second = run.day(r.b.led.clock.now_us())
    [c] = second["cases"]
    assert c["status"] == "insufficient" and second["blocked"] == {c["case_id"]: "insufficient"}


def test_with_g_a_case_out_of_budget_reaches_people_with_the_systems_dossier():
    r = blank()
    crowd(r)
    rc.install(r.b.led, SETUP)
    run = rc.CoreRun(r.b.led, SETUP)
    run.day(r.b.led.clock.now_us())
    r.b.days(1)
    out = run.day(r.b.led.clock.now_us())
    [c] = out["cases"]
    assert c["status"] == "under_review" and out["blocked"] == {}
    [d] = [e["payload"] for e in r.b.led.case_events(c["case_id"]) if e["type"] == "DossierSubmitted"]
    assert d["produced_by"] == "rule_fallback" and d["fallback_reason"] == "budget"


def test_with_a_dossier_maker_a_failure_is_not_swallowed():
    r = blank()
    crowd(r)
    rc.install(r.b.led, SETUP)
    run = rc.CoreRun(r.b.led, SETUP)
    run.day(r.b.led.clock.now_us())

    def broken(life, kind):
        raise RuntimeError("broken maker")
    run.co.dossier_maker = broken
    r.b.days(1)
    with pytest.raises(RuntimeError, match="broken maker"):
        run.day(r.b.led.clock.now_us())


@pytest.fixture
def ponzi_case():
    r = build(lambda r: ponzi(r), opening=0)
    rc.install(r.b.led, SETUP)
    run = rc.CoreRun(r.b.led, SETUP)
    run.detection.run(r.b.now(), seeds=[["party:boss"]])                   # the small world: step 1 is seeded
    return r, run


def test_c1_is_the_cores_verdict_on_every_case_not_closed(ponzi_case):
    r, run = ponzi_case
    out = run.day(r.b.led.clock.now_us())
    assert {a["detector_id"] for a in out["alerts"]} == {"ponzi.d1_tra_nguoi_nap", "ponzi.d3_ty_le_co_dinh"}
    [c] = out["cases"]
    assert out["c1"] == {c["case_id"]: {"top": {"kind": "typology", "id": "ponzi"}, "confidence": "0.943",
                                        "at": out["head"]}}


def test_without_g_there_is_no_verdict_and_a_g_that_misses_a_pack_says_so(ponzi_case):
    r, run = ponzi_case
    assert rc.report(r.b.led, 0, rc.Setup(SETUP.runs, SETUP.values))["c1"] == {}
    run.day(r.b.led.clock.now_us())
    empty = rc.Setup(SETUP.runs, SETUP.values, rc.GModel("g:empty", {}))
    [got] = rc.report(r.b.led, 0, empty)["c1"].values()
    assert got == {"error": "g_missing"}


def test_a_closed_case_gets_no_verdict(ponzi_case, monkeypatch):
    r, run = ponzi_case
    run.day(r.b.led.clock.now_us())
    [cid] = rc.report(r.b.led, 0, SETUP)["c1"]
    life = r.b.led.life(cid).clone()
    life.status = "closed"
    real = r.b.led.life
    monkeypatch.setattr(r.b.led, "life", lambda c: life if c == cid else real(c))
    out = rc.report(r.b.led, 0, SETUP)
    assert out["c1"] == {} and out["cases"][0]["status"] == "closed"


def test_a_case_that_moves_again_is_no_longer_blocked():
    r = blank()
    crowd(r)
    rc.install(r.b.led, SETUP)
    run = rc.CoreRun(r.b.led, SETUP)
    [c] = run.day(r.b.led.clock.now_us())["cases"]
    run.blocked[c["case_id"]] = "insufficient"                             # as if it had waited for a dossier
    assert run.day(r.b.led.clock.now_us())["blocked"] == {}
