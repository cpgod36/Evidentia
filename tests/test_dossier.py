"""Part 9 section 1: building the dossier (9.H1-H7, 9.T1-T8, sections 1.2-1.4)."""

from __future__ import annotations

import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia import dossier as ds
from evidentia.caps import TOTAL, Meters
from evidentia.detect import PackRun
from evidentia.ledger import Identity, WriteRejected
from evidentia.tools import Toolbox

from .bank import Bank
from .casekit import record_cluster
from .lifekit import AGENT, Life, human
from .test_detect import PACK
from .test_ponzi_rosca import code

SYSTEM = Identity("system", "core", "core")


class Case:
    """A cluster `boss` taking money from `payers` people a week, and a case on it handed in as dossier 1."""

    def __init__(self, payers=4, weeks=4, fallback=False, statement=None, extra=(), core=("boss",), **over):
        b = self.b = Bank()
        b.people("boss", *[f"p{i}" for i in range(payers)])
        b.days(30)
        for _ in range(weeks):
            for i in range(payers):
                b.pay(f"acc:p{i}", "acc:boss", 1_000_000 + i)
            b.pay("acc:boss", "acc:p0", 300_000)
            b.days(7)
        for frm, to, amount, tid in extra:
            b.pay(frm, to, amount, tid=tid)
        record_cluster(b, list(core))
        self.life = life = Life(bank=b)
        life.hypothesis(new=True)
        if statement is not None:
            life.put("HypothesisProposed", {"hypothesis_id": "hyp:said", "case_id": life.case, "statement": statement},
                     AGENT)
        life.submit()
        life.tick()
        life.challenge("pass")
        self.offset = b.led.head()["ledger_offset"]
        p = life.dossier_payload(1, "not_run", "rule_fallback" if fallback else "agent", "x" if fallback else None)
        p |= {"dossier_offset": self.offset, "cluster_ref": "ent:S@1", "draft_action_ids": []} | over
        life.put("DossierSubmitted", p, SYSTEM if fallback else AGENT)
        life.tick()
        assert life.status == "under_review", life.status
        self.tb = Toolbox(b.led, packs={("ponzi", 1): PackRun(PACK, code)})

    def build(self, viewer=None, **kw):
        return ds.build(self.tb, "case:1", viewer=viewer, **kw)

    def section(self, key, viewer=None):
        return next(s for s in self.build(viewer)["sections"] if s["key"] == key)

    def transfers(self):
        return sorted(self.tb.world(self.offset).transfers)


def cells(x):
    """Every cell of a built dossier."""
    if isinstance(x, dict):
        if "v" in x and "ref" in x:
            yield x
        for v in x.values():
            yield from cells(v)
    elif isinstance(x, list):
        for v in x:
            yield from cells(v)


def keys(x):
    if isinstance(x, dict):
        for k, v in x.items():
            yield k
            yield from keys(v)
    elif isinstance(x, list):
        for v in x:
            yield from keys(v)


TYPOLOGY = {"top": {"hypothesis_kind": "typology", "id": "ponzi"}, "ranking": ["ponzi"]}
UNCLASSIFIED = {"top": {"hypothesis_kind": "unclassified", "id": "unclassified"}, "ranking": ["unclassified"]}
PONZI = {"agent_verdict": TYPOLOGY, "c1_verdict": TYPOLOGY, "typology_versions": {"ponzi": 1}}


# ---------- 9.H1, 9.T1: a projection at dossier_offset ----------

def test_T1_same_offset_same_bytes():
    c = Case(**PONZI)
    first = ds.to_bytes(c.build())
    c.b.days(1)
    c.b.pay("acc:p1", "acc:boss", 9_000_000)                   # after the offset: not in the dossier
    c.b.pay("acc:boss", "acc:p2", 4_000_000)
    assert ds.to_bytes(c.build()) == first
    assert ds.to_bytes(Case(**PONZI).build()) == first          # built again from the same events


def test_H1_an_older_version_stays_as_it_was():
    c = Case()
    v1 = ds.to_bytes(c.build(version=1))
    L = c.life
    u = min(L.life.assignees)
    ds.open_dossier(c.tb, "case:1", u)
    L.review(u, "more_requested")
    L.put("CaseBudgetGranted", {"case_id": L.case, "granted_by": u, "round": 1,
                                "budget_delta": {"tool_calls": 30, "tokens": 200_000, "deadline": L.now(0.5)}}, human(u))
    assert L.tick() == ["U1"]
    L.to_review()                                                           # a second round and dossier 2
    assert ds.to_bytes(c.build(version=1)) == v1


def test_H1_the_dossier_reads_the_world_at_its_offset():
    c = Case(suspicious_transfer_refs=[])
    tid = "t:late"
    c.b.pay("acc:p1", "acc:boss", 5_000_000, tid=tid)
    sus = Case(suspicious_transfer_refs=[tid])                  # a ref the world did not have at the offset
    assert sus.section("front")["suspicious_transfers"]["rows"] == {"empty": "no_data"}


# ---------- 9.H2, 9.T2: every value has a ref ----------

def test_H2_every_value_has_a_ref():
    c = Case(**PONZI, suspicious_transfer_refs=["t:1", "t:2"])
    d = c.build()
    found = list(cells(d))
    assert len(found) > 50
    for x in found:
        assert x["v"] is None or x["ref"], x


def test_H2_a_cell_without_a_ref_is_refused():
    with pytest.raises(ds.BuildError):
        ds.cell(12, None)
    with pytest.raises(ds.BuildError):
        ds.cell(12, [])
    assert ds.cell(12, ["t:1"]) == {"v": 12, "ref": ["t:1"]}


class PackCode:
    def __init__(self, *rows):
        self.rows = [{"unit": "party:p0", "paid": 3, "ref": ["t:1"]}, *rows]

    def dossier(self, view):
        return {"net_position_table": self.rows}


@pytest.mark.parametrize("row", [{"unit": "party:p1", "paid": 4}, {"unit": "party:p1"}, {"paid": 4, "ref": []}])
def test_T2_a_pack_row_without_a_ref_fails_the_build(row):
    c = Case(**PONZI)
    c.tb.packs[("ponzi", 1)] = PackRun(PACK, PackCode(row))
    with pytest.raises(ds.BuildError, match="9.H2"):
        c.build()


def test_T2_the_pack_section_comes_from_its_code_with_refs():
    c = Case(**PONZI)
    packs = c.section("pack")["packs"]
    assert [p["typology"] for p in packs] == ["ponzi"]
    sections = {s["name"]: s["rows"] for s in packs[0]["sections"]}
    assert list(sections) == PACK.raw["package"]["dossier_sections"]
    assert isinstance(sections["net_position_table"], list) and sections["net_position_table"]
    assert sections["money_inside"] == {"empty": "no_data"}                 # not filled: shown, with the reason
    world = set(c.transfers())
    units = [r["unit"] for r in sections["net_position_table"]]
    assert all(u.startswith("tg:") for u in units)                         # 9.H5 holds in the pack's rows too
    assert "party:p" not in json.dumps(packs)
    for name in ("net_position_table", "period_balance_table", "growth_curve"):
        for row in sections[name]:
            for x in cells(row):
                assert set(x["ref"]) <= world and x["ref"], (name, row)


def test_section_6_shows_both_packs_when_the_verdicts_differ():
    c = Case(agent_verdict=UNCLASSIFIED, c1_verdict=TYPOLOGY, typology_versions={"ponzi": 1})
    assert [p["typology"] for p in c.section("pack")["packs"]] == ["ponzi"]
    c = Case(agent_verdict=UNCLASSIFIED, c1_verdict=UNCLASSIFIED)
    assert c.section("pack")["packs"] == {"empty": "not_applicable"}


# ---------- 9.H3, 9.T3: one template; the blind mode ----------

def test_T3_agent_and_fallback_dossiers_look_the_same_blind():
    blind = ds.Viewer("u:1", blind=True)
    agent, fallback = Case(), Case(fallback=True)
    a, f = agent.build(blind), fallback.build(blind)
    assert [s["key"] for s in a["sections"]] == list(ds.SECTIONS) == [s["key"] for s in f["sections"]]
    assert ds.to_bytes(a) == ds.to_bytes(f)                      # nothing tells which one made it
    assert b"rule_fallback" not in ds.to_bytes(f)
    seen = agent.build()
    assert seen["produced_by"] == "agent" and fallback.build()["produced_by"] == "rule_fallback"


def test_H3_blind_leaves_out_verdicts_score_overrides_and_prose():
    c = Case(**PONZI, confidence="0.8", statement="Dòng tiền vào tăng đều.")
    open_ = c.build()
    blind = c.build(ds.Viewer("u:1", blind=True))
    assert {"produced_by", "verdicts", "confidence", "statement"} <= set(keys(open_))
    assert not {"produced_by", "verdicts", "confidence", "statement"} & set(keys(blind))
    hyp = next(s for s in blind["sections"] if s["key"] == "hypotheses")
    assert hyp["overrides"] == {"empty": "blind"} and "overrides_without_effect" not in hyp
    assert next(s for s in blind["sections"] if s["key"] == "pack")["packs"] == {"empty": "blind"}
    front = blind["sections"][0]
    assert front["amount"]["label"] == ds.TEXTS["amount"]
    assert [s["key"] for s in blind["sections"]] == [s["key"] for s in open_["sections"]]


# ---------- 9.H4, 9.T4: forbidden terms ----------

def test_T4_agent_prose_with_a_forbidden_term_is_fenced():
    c = Case(statement="Dòng tiền vào tăng đều. Đây là phạm tội rõ ràng! Người nạp mới mỗi tuần.")
    tried = c.section("hypotheses")["tried"]
    said = next(r for r in tried if r["hypothesis"]["v"] == "hyp:said")["statement"]
    assert [x.get("text") for x in said] == ["Dòng tiền vào tăng đều.", None, "Người nạp mới mỗi tuần."]
    assert said[1]["fenced"] == "forbidden_term"
    assert "phạm tội" not in json.dumps(c.build(), ensure_ascii=False)


@pytest.mark.parametrize("term", ds.FORBIDDEN_TERMS)
def test_H4_a_fixed_text_with_a_forbidden_term_fails_the_build(term):
    with pytest.raises(ds.BuildError, match="9.H4"):
        ds.check_texts({"summary": f"Cụm này có dấu hiệu {term.upper()}."})
    ds.check_texts(ds.TEXTS)


# ---------- 9.H5: counterparties under the viewer's pseudonym ----------

def test_H5_counterparties_are_pseudonyms_of_the_viewer():
    c = Case()
    one = c.section("flows", ds.Viewer("u:1"))["counterparties"]
    again = c.section("flows", ds.Viewer("u:1"))["counterparties"]
    other = c.section("flows", ds.Viewer("u:2"))["counterparties"]
    units = [x["unit"] for x in one]
    assert units == [x["unit"] for x in again]
    assert all(u.startswith("tg:") for u in units)
    assert set(units).isdisjoint(x["unit"] for x in other)
    text = json.dumps(c.build(ds.Viewer("u:1")))
    for i in range(4):
        assert f"party:p{i}" not in text and f"acc:p{i}" not in text


def test_H5_cluster_members_keep_their_names():
    c = Case()
    members = c.section("cluster")["members"]
    assert [m["member"]["v"] for m in members] == ["party:boss"]
    assert c.build()["sections"][0]["summary"]["slots"]["members"]["v"] == 1


# ---------- 9.H6: RecordAccessed first ----------

def test_H6_opening_records_the_access_before_the_data(monkeypatch):
    c = Case()
    seen = []
    real = ds.Builder.build

    def build(self):
        seen.append([e for e in c.b.led.case_events("case:1") if e["type"] == "RecordAccessed"])
        return real(self)

    monkeypatch.setattr(ds.Builder, "build", build)
    d = ds.open_dossier(c.tb, "case:1", "u:1")
    assert d["sections"]
    rec = seen[0][-1]["payload"]
    dossier_event = next(e for e in c.b.led.case_events("case:1") if e["type"] == "DossierSubmitted")
    assert rec["reader"] == "u:1" and rec["refs"] == [dossier_event["id"]] and rec["purpose"] == "review"


def test_H6_no_record_no_data(monkeypatch):
    c = Case()
    called = []
    monkeypatch.setattr(ds.Builder, "build", lambda self: called.append(1))
    with pytest.raises(WriteRejected):
        ds.open_dossier(c.tb, "case:1", "u:1", purpose="gossip")
    assert called == []


# ---------- 9.H7, 9.T5: what the account holder wrote ----------

def test_T5_a_display_name_with_a_link_and_markup_is_plain_text():
    name = '<a href="https://x.example/pay">Boss</a><script>alert(1)</script>\n\x07' + "y" * 300
    frame = ds.holder_text(name, "party:boss")
    assert frame["frame"] == "account_holder" and frame["format"] == "plain" and frame["label"] == ds.TEXTS["holder"]
    assert frame["text"].startswith('<a href="https://x.example/pay">Boss</a><script>')   # shown as it is, as text
    assert len(frame["text"]) == ds.HOLDER_MAX
    assert "\n" not in frame["text"] and "\x07" not in frame["text"]


def test_H7_the_customer_section_frames_external_text():
    c = Case()
    acc = c.section("customer")["accounts"][0]
    by = {f["field"]: f["value"] for f in acc["holder_fields"]}
    assert by["display_name"]["frame"] == "account_holder" and by["display_name"]["text"] == "boss"
    assert "frame" not in by["party_kind"] and by["party_kind"]["ref"] == "party:boss"


# ---------- 1.3: the front page ----------

def test_front_page_labels_the_amount_by_the_top_verdict():
    assert Case(**PONZI).section("front")["amount"]["label"] == "Tiền bị đe dọa"
    c = Case(agent_verdict=UNCLASSIFIED, c1_verdict=UNCLASSIFIED)
    assert c.section("front")["amount"]["label"] == "Dòng tiền bất thường"


def test_front_page_shows_both_verdicts_and_the_overrides_behind_when_they_differ():
    c = Case(agent_verdict=UNCLASSIFIED, c1_verdict=TYPOLOGY, typology_versions={"ponzi": 1})
    v = c.section("front")["verdicts"]
    assert v["c1"]["v"] == "ponzi" and v["agent"]["v"] == "unclassified" and v["overrides"]["v"] == 0
    assert "overrides" not in Case(**PONZI).section("front")["verdicts"]


def test_front_page_takes_three_decisive_refs_that_support_and_are_met():
    refs = [{"ref": f"claim:{i}", "kind": "claim", "stance": s, "state": m}
            for i, (s, m) in enumerate([("supports", "met"), ("contradicts", "met"), ("supports", "failed"),
                                        ("supports", "met"), ("supports", "met"), ("supports", "met")])]
    front = Case(decisive_refs=refs).section("front")
    assert [x["ref"] for x in front["decisive"]] == ["claim:0", "claim:3", "claim:4"]
    assert Case(confidence="0.8", **PONZI).section("front")["confidence"]["v"] == "0.8"
    assert Case().section("front")["confidence"] == {"empty": "not_applicable"}


def test_front_page_totals_the_suspicious_transfers():
    c = Case()
    ts = c.transfers()[:3]
    sus = Case(suspicious_transfer_refs=ts).section("front")["suspicious_transfers"]
    world = c.tb.world(c.offset).transfers
    assert sus["count"]["v"] == 3 and sus["total"]["v"] == sum(world[t].amount for t in ts)
    assert sus["total"]["ref"] == ts


# ---------- 1.2: nine sections, empty ones with a reason ----------

def test_nine_sections_in_order_and_empty_ones_say_why():
    d = Case().build()
    assert [(s["n"], s["key"]) for s in d["sections"]] == list(enumerate(ds.SECTIONS, 1))
    actions = next(s for s in d["sections"] if s["key"] == "actions")
    assert actions["drafts"] == {"empty": "no_data"}
    assert next(s for s in d["sections"] if s["key"] == "cluster")["sensitivity"] == {"empty": "no_data"}


def test_log_lists_every_agent_step_up_to_the_dossier():
    c = Case()
    steps = c.section("log")["steps"]
    recorded = [e["payload"]["step_id"] for e in c.b.led.case_events("case:1") if e["type"] == "AgentStepRecorded"]
    assert [s["step"]["v"] for s in steps] == recorded and recorded


def test_flows_sum_the_money_of_each_period():
    c = Case()
    periods = c.section("flows")["periods"]
    world = c.tb.world(c.offset).transfers
    for p in periods:
        for way in ("in", "out"):
            if "v" in p[way]:
                assert p[way]["v"] == sum(world[t].amount for t in p[way]["ref"])
    assert sum(p["in"]["v"] for p in periods if "v" in p["in"]) == 4 * sum(1_000_000 + i for i in range(4))


# ---------- 1.4, 9.T6, 9.T7: the report list ----------

def test_T6_a_claim_that_clears_gives_no_transfers():
    refs = [{"ref": "claim:ring", "kind": "claim", "stance": "supports", "state": "met"},
            {"ref": "claim:supplier", "kind": "claim", "stance": "contradicts", "state": "met"},
            {"ref": "claim:weak", "kind": "claim", "stance": "supports", "state": "not_evaluable"}]
    assert ds.suspicious_claims(refs) == ["claim:ring"]


def test_T7_a_claim_with_many_large_transfers_does_not_crowd_out_the_small_ones():
    big = [(f"t:big:{i:03}", 10_000_000 + i) for i in range(300)]
    small = [(f"t:small:{i}", 1_000 + i) for i in range(10)]
    out = ds.select_suspicious([big, small], cap=200)
    assert {r for r, _ in small} <= set(out["refs"]) and len(out["refs"]) == 200
    assert out["total_count"] == 310 and out["cut"] == 110
    assert out["total_amount"] == sum(a for _, a in big + small)
    assert out["refs"][:2] == ["t:big:299", "t:small:9"]                  # turns: each claim's largest first


@settings(max_examples=60, deadline=None)
@given(st.lists(st.lists(st.tuples(st.integers(0, 40).map(lambda i: f"t:{i}"), st.integers(1, 10**9)),
                         max_size=30), max_size=5), st.integers(0, 60))
def test_14_report_list_takes_turns_and_keeps_full_totals(per_claim, cap):
    out = ds.select_suspicious(per_claim, cap)
    every = {r: a for c in per_claim for r, a in c}
    assert len(out["refs"]) == len(set(out["refs"])) == min(cap, len(every))
    assert set(out["refs"]) <= set(every)
    assert out["total_count"] == len(every) and out["total_amount"] == sum(every.values())
    assert out["cut"] == len(every) - len(out["refs"])
    if cap >= len(per_claim):                             # the first round gives every claim a place
        for c in per_claim:
            assert not c or {r for r, _ in c} & set(out["refs"])


# ---------- 9.T8: the report draft names cluster members only ----------

def test_T8_report_draft_with_150_depositors():
    c = Case(payers=150, weeks=1)
    ins = [t for t, tr in c.tb.world(c.offset).transfers.items() if tr.to == "acc:boss"]
    assert len(ins) == 150
    aside = [("acc:p1", "acc:p2", 70_000, "t:aside")]                     # a transfer that does not touch the cluster
    c = Case(payers=150, weeks=1, suspicious_transfer_refs=[*ins, "t:boss-out", "t:aside"],
             extra=[("acc:boss", "acc:p0", 50_000, "t:boss-out"), *aside])
    off = c.b.led.head()["ledger_offset"]
    before = Meters(c.b.led, off).level((TOTAL, None))
    draft = ds.report_draft(c.tb, "case:1", "u:1")
    after = Meters(c.b.led, c.b.led.head()["ledger_offset"]).level((TOTAL, None))
    assert after == before                                                  # the population cap does not move
    assert len(draft["rows"]) == 152
    assert {r["counterparty_role"] for r in draft["rows"][:150]} == {"depositor"}
    out, aside = draft["rows"][150:]
    assert out["counterparty_role"] == "receiver" and out["member"]["v"] == "party:boss"
    assert aside["member"] == {"empty": "no_data"}
    assert [m["member"]["v"] for m in draft["members"]] == ["party:boss"]
    text = json.dumps(draft)
    assert "party:p" not in text and "acc:p" not in text and '"p1"' not in text
    rec = [e for e in c.b.led.case_events("case:1") if e["type"] == "RecordAccessed"][-1]["payload"]
    assert rec["refs"][1:] == ["party:boss"]
