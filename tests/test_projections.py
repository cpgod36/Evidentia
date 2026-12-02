"""Versions, labels and compartments of projections (2.P6-P8; second halves of 2.T26 and 2.T27; 2.T12)."""

import pytest

from evidentia.canon import fmt_time
from evidentia.funded_by import funded_by
from evidentia.ledger import Identity, Reader, Submission
from evidentia.lifecycle import MACHINE
from evidentia.params import Params
from evidentia.projections import ProjectionStore, edge_label, edges_of
from evidentia.rings import Plan

from .bank import CAT, Bank
from .support import minimal_payload, minimal_value

COORD = Identity("coordinator", "coord", "core")
DRAW = minimal_value(CAT.events["CaseStatusChanged"].fields["draw_proof"].type)
CORE = Reader("coordinator", "c", s_max=3)


def bank():
    b = Bank()
    b.people("x", "y", "a", "c")
    b.pay("acc:a", "acc:x", 100, "t1")
    b.pay("acc:x", "acc:c", 10, "p1")
    return b


def case(b, name, *people, days=90):
    def put(ev, over, who):
        spec = CAT.events[ev]
        p = {k: v for k, v in (minimal_payload(spec) | over).items() if v is not None}
        der = [b.led.scan()[0]["id"]] if spec.assertions[0] == "inferred" else []
        b.led.append([Submission(ev, p, b.now(), spec.assertions[0], derived_from=der)], who, {f"case:{name}": 10**9})

    keep = fmt_time(b.clock.now_us() + days * 86_400_000_000)
    put("AlertRaised", {"alert_id": f"alert:{name}", "key_ref": f"key:alert:{name}", "subject_refs": ["acc:x"], "typology_id": "typ:x",
                        "retention_until": keep}, Identity("system", "core", "core"))
    alert = b.led.scan()[-1]["id"]
    put("CaseOpened", {"case_id": f"case:{name}", "trigger_kind": "alert", "trigger_ref": alert, "key_ref": f"key:case:{name}",
                       "subject_cluster_ref": f"ent:{name}@1", "read_mode": "open"}, COORD)
    for sid in ("O1", "I1", "C1", "S1"):                     # part 4: investigated, challenged, drawn
        t = MACHINE.by_id[sid]
        drawn = {"assignees": list(people), "draw_proof": DRAW} if sid == "S1" else {}
        put("CaseStatusChanged", {"case_id": f"case:{name}", "from_status": t.src, "to_status": t.dst, "reason_code": t.reason,
                                  **drawn}, COORD)


def human(i):
    return Reader("human", i, frozenset({"investigator"}), s_max=2)


def test_T26_filling_the_hole_raises_the_version_and_the_old_one_stays():
    b = bank()
    b.pay("acc:x", "acc:c", 10, "p2", gap=True)
    st = ProjectionStore(b.led)
    old, v1 = st.compute(b.net("x"), "pro_rata")
    off = b.led.head()["ledger_offset"]
    b.people("unrelated")
    _, again = st.compute(b.net("x"), "pro_rata")
    b.write(("InboundTransferReceived", {"transfer_id": "late", "end_to_end_id": "e", "to_account_id": "acc:x", "amount": 5, "currency": "VND",
                                         "from_external_account": "ext:1", "from_institution": "inst:b"}, "observed", None),
            b.posting("late", "acc:x", "credit", 5, seq=3), b.posting("late", "acc:nostro", "debit", 5))
    new, v2 = st.compute(b.net("x"), "pro_rata")
    assert (v1, again, v2) == (1, 1, 2)                            # more events, same answer: same version
    kinds = [{e["source_kind"] for e in st.read(CORE, k)["edges"] if e["payment"] == "p2"} for k in (old, new)]
    assert kinds[0] == {"unresolved"} and "unresolved" not in kinds[1]
    assert st.compute(b.net("x", offset=off), "pro_rata") == (old, 1)   # replayed from its key


def test_T27_each_case_keeps_its_own_edges():
    b = bank()
    case(b, "A", "u:a")
    case(b, "B", "u:b")
    st = ProjectionStore(b.led)
    ka, _ = st.compute(b.net("x", "y", scope=frozenset({"acc:x"})), "fifo", case_id="case:A")
    kb, _ = st.compute(b.net("x", "y"), "fifo", case_id="case:B")
    assert ka != kb
    assert not {e["edge_id"] for e in st.read(human("u:a"), ka)["edges"]} & {e["edge_id"] for e in st.read(human("u:b"), kb)["edges"]}
    assert st.read(human("u:a"), kb) is None and st.read(human("u:b"), ka) is None
    assert st.read(Reader("agent", "ag", s_max=2, case_id="case:A"), kb) is None
    logged = [e for e in b.led.scan() if e["type"] == "RecordAccessed"]
    assert [(e["payload"]["reader"], e["payload"]["case_id"]) for e in logged] == [("u:a", "case:A"), ("u:b", "case:B")]


def test_case_projection_is_sealed_and_dies_with_the_case():
    b = bank()
    case(b, "A", "u:a")
    st = ProjectionStore(b.led)
    k, _ = st.compute(b.net("x", scope=frozenset({"acc:x"})), "fifo", case_id="case:A")
    raw = b.led.db.execute("SELECT * FROM projections WHERE key=?", (k,)).fetchone()
    assert all("acc:" not in str(v) and "t1" not in str(v) for v in raw[:-1]) and b"acc:" not in raw[-1]
    b.led.keys.destroy("case:case:A")
    assert st.read(human("u:a"), k) is None
    for cb in b.led.on_destroy:
        cb("case:case:A")
    assert b.led.db.execute("SELECT COUNT(*) FROM projections").fetchone()[0] == 0


def test_detection_projection_has_no_compartment_but_a_scope_needs_a_case():
    b = bank()
    st = ProjectionStore(b.led)
    k, _ = st.compute(b.net("x"), "fifo")
    assert st.read(human("u:z"), k)["edges"]
    for net in (b.net("x", scope=frozenset({"acc:x"})), b.net("x", params=Params(k_hops=1))):
        with pytest.raises(ValueError, match="belongs to a case"):
            st.compute(net, "fifo")
    with pytest.raises(ValueError, match="belongs to a case"):
        st.compute(b.net("x"), "fifo", rings=Plan({}, {}, {}, {}, set()))


def test_P7_label_is_the_tightest_of_all_inputs_and_is_enforced():
    s, t = edge_label(CAT)
    assert s >= max(CAT.events["PostingRecorded"].fields[f].s for f in ("account_id", "amount_base"))
    assert t == 0 and edge_label(CAT, True) >= (s, 0)
    b = bank()
    st = ProjectionStore(b.led)
    k, _ = st.compute(b.net("x"), "fifo")
    assert st.read(CORE, k)["label"] == {"s": s, "t": t}
    assert st.read(Reader("human", "u", frozenset({"investigator"}), s_max=s - 1), k) is None


def test_T12_same_key_same_edges():
    b = bank()
    runs = [edges_of(funded_by(b.net("x"), "pro_rata")) for _ in range(20)]
    assert all(r == runs[0] for r in runs)
    ids = [e["edge_id"] for e in runs[0]]
    assert len(ids) == len(set(ids))


def test_funds_frame_is_rounded_to_whole_days():
    b = bank()
    w = b.world()
    t = w.transfers["t1"].at
    assert w.funds("acc:a", "acc:x", t + 60_000_000, t + 120_000_000) == 100
    assert w.funds("acc:a", "acc:x", t + 86_400_000_000, t + 2 * 86_400_000_000) == 0
