"""The detection layer (part 6 section 1; 6.D1–D7, 6.T19–T22, 1.4)."""

from datetime import timedelta
from fractions import Fraction

from evidentia import detect as dt
from evidentia.canon import content_hash, fmt_time
from evidentia.claims import FALSE, NE, TRUE
from evidentia.detect import Detection, Measures, PackRun, Settings, anomalies, anomaly_definition, band, percentile
from evidentia.ledger import Identity, Submission
from evidentia.packs import detector_payloads, load_pack, read_pack_file

from .test_ponzi_predicates import ponzi
from .test_ponzi_rosca import CODE_PATH, ROOT, S, build, code

CAO = Identity("human", "u:cao", "u:cao")
PACK = load_pack(read_pack_file((ROOT / "docs/dac-ta/goi-ponzi.yaml").read_text(encoding="utf-8")))
RUN = {"ponzi@1": PackRun(PACK, code)}
POLICY = {"ponzi.min_paid": "5", "ponzi.growth_min": "0.1", "ponzi.new_recent_min": "20",
          "ponzi.fixed_share_min": "0.6", "ponzi.slow_ratio": "0.6", "ponzi.drain_min": "0.4",
          "ponzi.others_share": "0.6"}


def activate(b, payloads, policy=POLICY):
    b.led.append([Submission("DetectorRuleActivated", p, b.now(), "attested") for p in payloads], CAO)
    if policy is not None:
        q = {"policy_version": "policy:1", "values": dict(policy), "values_hash": content_hash(policy),
             "change_kind": "neutral", "activated_by": ["u:cao"], "effective_from": b.now()}
        b.led.append([Submission("PolicyVersionActivated", q, b.now(), "attested")], CAO)


def anomaly_rules(*ids):
    return [{"rule_id": i, "version": 1, "definition": anomaly_definition(i), "detector_kind": "anomaly",
             "thresholds_ref": "policy:1", "policy_version": "policy:1", "approved_by": "u:cao"} for i in ids]


def pack_rules():
    return detector_payloads(PACK, "policy:1", "u:cao")


def blank():
    return build(lambda r: r.at(0, lambda: None), opening=0)


def ponzi_world(**kw):
    r = build(lambda r: ponzi(r, **kw), opening=0)
    activate(r.b, pack_rules())
    return r


def scan(r, **kw):
    return Detection(r.b.led, RUN, **kw).run(r.b.now(), seeds=[["party:boss"]])


# ---------- 6.D1 ----------

def test_D1_rules_in_force_come_from_activations_and_the_latest_version_wins():
    r = blank()
    head = r.b.led.head()["ledger_offset"]
    assert dt.rules_in_force(r.b.led, head) == {}
    activate(r.b, pack_rules())
    v2 = dict(pack_rules()[0], version=2, definition=pack_rules()[0]["definition"] | {"pack": "ponzi@2"})
    activate(r.b, [v2], policy=None)
    rules = dt.rules_in_force(r.b.led, r.b.led.head()["ledger_offset"])
    assert set(rules) == set(PACK.detectors)
    assert rules[v2["rule_id"]].version == 2
    assert dt.rules_in_force(r.b.led, head) == {}


def test_D1_thresholds_come_from_the_policy_in_force():
    r = ponzi_world()
    off = r.b.led.head()["ledger_offset"]
    pv, values = dt.policy_in_force(r.b.led, off, dt.offset_time(r.b.led, off))
    assert pv == "policy:1" and values["ponzi.min_paid"] == "5"
    assert dt.policy_in_force(r.b.led, off, 0) == (None, {})


def test_D1_a_pack_that_is_not_the_pinned_one_is_not_run():
    r = build(lambda r: ponzi(r), opening=0)
    bad = [dict(p, definition=p["definition"] | {"reason_code": "other"}) for p in pack_rules()]
    activate(r.b, bad)
    d = Detection(r.b.led, RUN)
    alerts = d.run(r.b.now(), seeds=[["party:boss"]])
    assert alerts == []
    assert any("not the one DetectorRuleActivated pinned" in e for e in d.errors)


def test_D1_without_a_policy_in_force_no_threshold_holds():
    r = build(lambda r: ponzi(r), opening=0)
    activate(r.b, pack_rules(), policy=None)
    assert scan(r) == []


# ---------- the pack's rule detectors (1.2) ----------

def test_1_2_a_plain_ponzi_raises_d1_and_d3():
    r = ponzi_world()
    alerts = scan(r)
    by = {a.detector_id: a for a in alerts}
    assert set(by) == {"ponzi.d1_tra_nguoi_nap", "ponzi.d3_ty_le_co_dinh"}
    a = by["ponzi.d1_tra_nguoi_nap"]
    assert a.detector_kind == "rule" and a.typology_id == "ponzi" and a.reason_codes == ("payback_depositors",)
    assert 0 <= a.score <= 1
    ev = [e for e in r.b.led.scan(1, None, "AlertRaised")]
    assert len(ev) == 2
    p = ev[0]["payload"]
    assert p["subject_refs"][0].startswith("ent:") and "@" in p["subject_refs"][0]
    assert p["reason_codes"] in (["payback_depositors"], ["fixed_rate"])


def test_1_2_d2_fires_on_fast_growth_of_new_depositors():
    r = build(lambda r: ponzi(r, weeks=8, joins=1, grow=1), opening=0)
    activate(r.b, pack_rules())
    assert "ponzi.d2_tang_truong" in {a.detector_id for a in scan(r)}
    r = build(lambda r: ponzi(r, weeks=8, joins=1), opening=0)
    activate(r.b, pack_rules())
    assert "ponzi.d2_tang_truong" not in {a.detector_id for a in scan(r)}


def test_6Q7_d1_does_not_take_ring_payouts_out_a_real_ring_raises_it():
    from .test_rings import fixed
    r = build(lambda r: (fixed(r, "a", 20, op=True, length=10)), opening=0)
    activate(r.b, pack_rules())
    assert "ponzi.d1_tra_nguoi_nap" in {a.detector_id for a in scan(r)}


def test_1_2_a_detector_without_expr_needs_every_indicator_met():
    r = ponzi_world()
    head = r.b.led.head()["ledger_offset"]
    d = Detection(r.b.led, RUN)
    d.run(r.b.now(), seeds=[["party:boss"]])
    head = r.b.led.head()["ledger_offset"]
    from evidentia.network import Network, recorded_clusters
    from evidentia.world import World
    cl = recorded_clusters(r.b.led, head)
    cid = next(iter(cl))
    sc, _, _ = d.accounts(head)
    v = d._pack_values(Network(World(r.b.led, head), cl[cid], cl), sc)
    pol = POLICY
    assert dt.indicator_state(PACK, "I6", v, pol, Settings()) == "met"
    assert dt.rule_fires(PACK, "ponzi.d3_ty_le_co_dinh", v, pol, Settings())
    assert dt.indicator_state(PACK, "I8", v, pol, Settings()) != "met"
    assert not dt.rule_fires(PACK, "ponzi.d4_rut_dan", v, pol, Settings())
    assert dt.rule_fires(PACK, "ponzi.d3_ty_le_co_dinh", v, pol | {"ponzi.fixed_share_min": "2"}, Settings()) is False


# ---------- 6.D5, 6.T21, 6.T22 ----------

def test_T21_the_same_detector_ten_days_later_in_the_same_band_raises_nothing_new():
    r = ponzi_world()
    first = scan(r)
    assert first
    r.b.days(10)
    r.b.people("someone")
    assert scan(r) == []
    r.b.days(19)
    r.b.people("someone_else")
    again = scan(r)
    assert {a.detector_id for a in again} == {a.detector_id for a in first}


def test_D5_a_higher_band_raises_again():
    r = ponzi_world()
    d = Detection(r.b.led, RUN)
    first = d.run(r.b.now(), seeds=[["party:boss"]])
    head = r.b.led.head()["ledger_offset"]
    a = first[0]
    up = dt.Alert("alert:x", a.detector_id, a.detector_version, a.detector_kind, a.typology_id,
                  Fraction(999, 1000), a.cluster, a.cluster_version, a.reason_codes)
    same = dt.Alert("alert:y", a.detector_id, a.detector_version, a.detector_kind, a.typology_id,
                    a.score, a.cluster, a.cluster_version, a.reason_codes)
    other = dt.Alert("alert:z", "core.a2_nhieu_vao_mot", 1, "anomaly", None, a.score, a.cluster, 1, ("x",))
    assert band(a.score) < 3
    assert d.fresh([up, same, other], head) == [up, other]


def test_D5_bands():
    assert [band(Fraction(x, 1000)) for x in (0, 899, 900, 989, 990, 998, 999, 1000)] == [0, 0, 1, 1, 2, 2, 3, 3]


def test_T22_replaying_the_layer_at_an_old_offset_gives_the_same_alerts():
    r = ponzi_world()
    d = Detection(r.b.led, RUN)
    d.run(r.b.now(), seeds=[["party:boss"]])
    off = r.b.led.head()["ledger_offset"]
    before = d.propose(off)
    for k in range(3):
        r.b.days(7)
        r.b.people(f"late{k}")
        r.b.pay("acc:late0", "acc:boss", 5 * S)
    assert Detection(r.b.led, RUN).propose(off) == before
    assert [a.reason_codes for a in before] == [a.reason_codes for a in Detection(r.b.led, RUN).propose(off)]


# ---------- 6.D6, 6.D7 ----------

def test_T20_changing_every_transfer_text_changes_no_alert():
    def with_text(text):
        def make(r):
            pay = r.b.pay
            r.b.pay = lambda *a, **kw: pay(*a, **(kw | {"text": text}))
            ponzi(r)
        r = build(make, opening=0)
        activate(r.b, pack_rules())
        return r
    a, b = with_text("lai thang 10%"), with_text("tien mua hang")
    assert a.b.led.scan(1, None, "TransferInitiated")[-1]["payload"]["purpose_text"] == "lai thang 10%"
    ra, rb = scan(a), scan(b)
    assert ra
    assert [(x.alert_id, x.detector_id, x.score, x.reason_codes) for x in ra] ==         [(x.alert_id, x.detector_id, x.score, x.reason_codes) for x in rb]


def test_D6_the_world_model_carries_no_transfer_text():
    from evidentia.world import Transfer
    assert "purpose_text" not in Transfer.__dataclass_fields__
    assert "text" not in "".join(Transfer.__dataclass_fields__)


def pumped(r, linked=True):
    """A Ponzi plus 50 payers arriving 5, 10, 15, 20 a week in weeks 6–9, each then paying every week. Linked: the
    boss logs in on eight phones, each shared with up to seven of them (a group of eight is not a public machine)."""
    ponzi(r)

    def setup():
        for i in range(50):
            r.b.people(f"self{i}")
            if linked:
                r.b.device(f"dev:b{i // 7}", "boss", f"self{i}")
    r.at(0, setup)
    start = 0
    for k, n in zip(range(6, 10), (5, 10, 15, 20), strict=True):
        for i in range(start, start + n):
            for w in range(k, 10):
                r.at(w, lambda i=i: r.b.pay(f"acc:self{i}", "acc:boss", S))
        start += n


def test_T19_fifty_linked_payers_add_no_alert():
    """6.D7: the cluster pumps its own signal through payers linked to it; they are dropped before counting."""
    plain = ponzi_world()
    base = {x.detector_id for x in scan(plain)}
    r = build(lambda r: pumped(r, linked=True), opening=0)
    activate(r.b, pack_rules())
    assert {x.detector_id for x in scan(r)} == base
    r = build(lambda r: pumped(r, linked=False), opening=0)
    activate(r.b, pack_rules())
    assert "ponzi.d2_tang_truong" in {x.detector_id for x in scan(r)} - base


def test_D7_linked_payers_are_dropped_before_counting():
    r = blank()
    b = r.b
    b.people("wife", phone="tok:boss")
    for i in range(6):
        b.people(f"u{i}")
        b.pay(f"acc:u{i}", "acc:boss", S)
    b.pay("acc:wife", "acc:boss", S)
    b.days(1)
    b.people("later3")
    from evidentia.world import World
    w = World(b.led)
    sc = dt.Scanner(w, dt.Params(), Settings(), set(), {})
    assert sc.account("acc:boss").payers == 6


# ---------- the anomaly detectors on measures (1.3) ----------

def peers(**kw):
    base = {k: [0] * 999 for k in ("payers", "payees", "infra", "night", "cycle", "new_recent", "drift")}
    return base | kw


def test_a2_a3_need_both_the_percentile_and_thirty():
    s = Settings()
    assert "core.a2_nhieu_vao_mot" in anomalies(Measures(payers=30), peers(payers=[0] * 999 + [30]), s)
    assert "core.a2_nhieu_vao_mot" not in anomalies(Measures(payers=29), peers(payers=[0] * 999 + [29]), s)
    crowd = [40] * 10 + [0] * 990
    assert "core.a2_nhieu_vao_mot" not in anomalies(Measures(payers=40), peers(payers=crowd), s)
    assert "core.a3_mot_ra_nhieu" in anomalies(Measures(payees=31), peers(payees=[0] * 999 + [31]), s)


def test_a5_needs_the_99_9_percentile():
    s = Settings()
    assert "core.a5_chung_ha_tang" in anomalies(Measures(infra=3), peers(infra=[0] * 999 + [3]), s)
    group = [0] * 997 + [3] * 3
    assert percentile(3, group) == Fraction(997, 1000)
    assert "core.a5_chung_ha_tang" not in anomalies(Measures(infra=3), peers(infra=group), s)


def test_a4_cycle_share_and_count():
    s = Settings()
    assert "core.a4_chu_trinh" in anomalies(Measures(cycle=Fraction(3, 10), cycle_n=5), peers(), s)
    assert "core.a4_chu_trinh" not in anomalies(Measures(cycle=Fraction(29, 100), cycle_n=9), peers(), s)
    assert "core.a4_chu_trinh" not in anomalies(Measures(cycle=Fraction(1), cycle_n=4), peers(), s)


def test_a6_growth_needs_the_trend_and_twenty_new():
    s = Settings()
    up = [(k, n) for k, n in enumerate((2, 3, 4, 5, 6, 7, 8))]
    assert dt.growing(up, s)                                   # last four: 5+6+7+8 = 26
    assert not dt.growing([(k, n) for k, n in enumerate((1, 2, 3, 4, 5, 6))], s)     # 18
    assert not dt.growing([(k, 6) for k in range(7)], s)       # flat
    assert "core.a6_tang_truong" in anomalies(Measures(new_series=up), peers(), s)


def test_a7_night_hours_are_local():
    from evidentia.world import World
    r = blank()
    sc = dt.Scanner(World(r.b.led), dt.Params(), Settings(), set(), {})
    h = 3_600_000_000
    assert sc.local_hour(16 * h) == 23 and sc.local_hour(21 * h) == 4 and sc.local_hour(22 * h) == 5
    assert "core.a7_nhip_la" in anomalies(Measures(night=Fraction(1, 2)), peers(night=[0] * 999 + [Fraction(1, 2)]),
                                          Settings())


def test_a1_drift_needs_a_baseline_of_eight_weeks():
    r = blank()
    b = r.b
    t0 = b.now()

    def base(acc, weeks, score):
        frm = fmt_time(dt.parse_time(t0) - weeks * 7 * 86_400_000_000)
        src = next(e["id"] for e in b.led.scan(1, None, "AccountOpened") if e["payload"]["account_id"] == acc)
        b.led.append([Submission("BehaviorBaselineUpdated", {
            "account_id": acc, "window": {"from": frm, "to": t0}, "baseline_ref": f"bl:{acc}:{weeks}",
            "drift_score": score}, b.now(), "inferred", derived_from=[src])], dt.SYSTEM)
    base("acc:boss", 8, "4.5")
    base("acc:boss2", 7, "9.0")
    got = dt.latest_drift(b.led, b.led.head()["ledger_offset"], 8)
    assert got == {"acc:boss": Fraction(9, 2)}
    s = Settings()
    assert "core.a1_lech_chinh_minh" in anomalies(Measures(drift=Fraction(9, 2)),
                                                  peers(drift=[Fraction(1)] * 999 + [Fraction(9, 2)]), s)
    assert "core.a1_lech_chinh_minh" not in anomalies(Measures(drift=None), peers(), s)


# ---------- step 1 and step 2 on a population ----------

def crowd(r, n=220, hub_payers=40):
    """n ordinary accounts that each get one or two payments; one hub gets money from `hub_payers` strangers."""
    for i in range(n):
        r.b.people(f"p{i}")
    r.b.people("hub")
    for i in range(n):
        r.b.pay(f"acc:p{i}", f"acc:p{(i + 1) % n}", S)
    for i in range(hub_payers):
        r.b.pay(f"acc:p{i}", "acc:hub", S)
    r.b.days(1)
    r.b.people("later2")


def test_D3_step_one_finds_the_hub_and_step_two_alerts_on_its_cluster():
    r = blank()
    crowd(r)
    activate(r.b, anomaly_rules("core.a2_nhieu_vao_mot"))
    d = Detection(r.b.led)
    assert d.step1(r.b.led.head()["ledger_offset"]) == ["acc:hub"]
    alerts = d.run(r.b.now())
    assert [(a.detector_id, a.detector_kind, a.typology_id, a.reason_codes) for a in alerts] == [
        ("core.a2_nhieu_vao_mot", "anomaly", None, ("a2_nhieu_vao_mot",))]
    assert alerts[0].score >= Settings().unusual
    ev = r.b.led.scan(1, None, "AlertRaised")[-1]
    assert "typology_id" not in ev["payload"] and ev["derived_from"]


def test_D3_an_anomaly_that_is_not_activated_raises_nothing():
    r = blank()
    crowd(r)
    activate(r.b, anomaly_rules("core.a3_mot_ra_nhieu"))
    assert Detection(r.b.led).run(r.b.now()) == []


def test_calendar_days_are_left_out_of_the_window():
    r = blank()
    crowd(r)
    day = r.b.now()[:10]
    r.b.ev("ExternalEventPublished", {"event_id": "ev:tet", "event_kind": "holiday", "starts_at": day + "T00:00:00.000000Z",
                                      "ends_at": day + "T23:59:59.000000Z", "source": "lich"})
    yesterday = (dt.date.fromisoformat(day) - timedelta(days=1)).isoformat()
    r.b.ev("ExternalEventPublished", {"event_id": "ev:tet2", "event_kind": "holiday",
                                      "starts_at": yesterday + "T00:00:00.000000Z",
                                      "ends_at": yesterday + "T23:59:59.000000Z", "source": "lich"})
    got = dt.calendar_days(r.b.led, r.b.led.head()["ledger_offset"], Settings().calendar_kinds)
    assert dt.date.fromisoformat(day) in got and len(got) == 2
    activate(r.b, anomaly_rules("core.a2_nhieu_vao_mot"))
    assert Detection(r.b.led).step1(r.b.led.head()["ledger_offset"]) == []


def test_D2_a_burst_of_new_payers_in_one_day():
    r = blank()
    b = r.b
    for i in range(21):
        b.people(f"n{i}")
    b.days(1)
    for i in range(21):
        b.pay(f"acc:n{i}", "acc:boss", S)
    from evidentia.cluster import ClusterService
    ClusterService(b.led).run([["party:boss"]], b.now())
    off = b.led.head()["ledger_offset"]
    today = dt.date.fromisoformat(b.now()[:10])
    hit = dt.burst(b.led, off, today)
    assert len(hit) == 1
    assert dt.burst(b.led, off, today - timedelta(days=1)) == set()
    assert dt.burst(b.led, off, today, s=Settings(scan_burst=22)) == set()


def test_1_4_an_alert_left_untriaged_past_two_days_is_overdue():
    r = ponzi_world()
    alerts = scan(r)
    off = r.b.led.head()["ledger_offset"]
    assert dt.overdue(r.b.led, off) == []
    r.b.days(3)
    r.b.people("tick")
    off = r.b.led.head()["ledger_offset"]
    assert dt.overdue(r.b.led, off) == sorted(a.alert_id for a in alerts)


def test_D4_scores_are_percentiles_and_written_as_decimals():
    assert percentile(5, [1, 2, 5, 5]) == Fraction(1, 2)
    assert percentile(1, []) == 0
    assert dt._ratio(Fraction(2, 3)) == "0.666666" and dt._ratio(Fraction(1)) == "1.000000"


def test_the_core_names_no_pack():
    text = (ROOT / "src/evidentia/detect.py").read_text(encoding="utf-8").lower()
    assert all(x not in text for x in ("ponzi", "rosca", "hụi", " hui"))
    assert CODE_PATH.exists()


# ---------- each branch on its own ----------

def test_only_calendar_kinds_are_left_out():
    r = blank()
    day = r.b.now()[:10]
    r.b.ev("ExternalEventPublished", {"event_id": "ev:m", "event_kind": "match", "starts_at": day + "T00:00:00.000000Z",
                                      "ends_at": day + "T23:59:59.000000Z", "source": "lich"})
    assert dt.calendar_days(r.b.led, r.b.led.head()["ledger_offset"], Settings().calendar_kinds) == set()


def at_local(b, hour):
    """Move the clock to the next `hour`:00 local time (UTC+7)."""
    now = dt.parse_time(b.now())
    h = 3_600_000_000
    target = ((hour - 7) % 24) * h
    step = (target - now % (24 * h)) % (24 * h) or 24 * h
    b.clock.advance(seconds=step // 1_000_000 - 1800)          # the payment itself adds the helper's hours


def test_a7_night_share_counts_both_ends_of_the_night():
    r = blank()
    b = r.b
    b.hours = 0.5
    for name, hour in (("n1", 23), ("n2", 3), ("d1", 12), ("d2", 16)):
        b.people(name)
        at_local(b, hour)
        b.pay(f"acc:{name}", "acc:boss", S)
    b.days(1)
    b.people("later3")
    from evidentia.world import World
    sc = dt.Scanner(World(b.led), dt.Params(), Settings(), set(), {})
    assert sc.account("acc:boss").night == Fraction(1, 2)


def test_D7_linked_payees_and_cluster_payers_are_not_counted():
    from evidentia.world import World
    r = blank()
    b = r.b
    b.people("wife", phone="tok:boss")
    for i in range(4):
        b.people(f"u{i}")
        b.pay("acc:boss", f"acc:u{i}", S)
        b.pay(f"acc:u{i}", "acc:boss", S)
    b.pay("acc:boss", "acc:wife", S)
    b.pay("acc:wife", "acc:boss", S)
    b.days(7)
    b.people("later3")
    w = World(b.led)
    sc = dt.Scanner(w, dt.Params(), Settings(), set(), {})
    m = sc.account("acc:boss")
    assert (m.payers, m.payees) == (4, 4)
    net = b.net("boss")
    assert net.linked_to_cluster("party:wife")
    m = sc.cluster(net)
    assert (m.payers, m.payees) == (4, 4)
    assert sum(n for _, n in m.new_series) == 4


def test_a3_a7_a1_need_the_percentile_too():
    s = Settings()
    many = [40] * 10 + [0] * 990
    assert "core.a3_mot_ra_nhieu" not in anomalies(Measures(payees=40), peers(payees=many), s)
    half = [Fraction(1, 2)] * 10 + [0] * 990
    assert "core.a7_nhip_la" not in anomalies(Measures(night=Fraction(1, 2)), peers(night=half), s)
    d = [Fraction(5)] * 10 + [Fraction(1)] * 990
    assert "core.a1_lech_chinh_minh" not in anomalies(Measures(drift=Fraction(5)), peers(drift=d), s)


def test_an_interval_holds_only_when_both_ends_do():
    from evidentia.packs import parse_expr
    e = parse_expr("ponzi:paid_by_others >= 0.6")
    v = {"ponzi:paid_by_others": code.Value((Fraction(7, 10), Fraction(9, 10)), {})}
    assert dt.evaluate(e, v, {}) == TRUE
    v = {"ponzi:paid_by_others": code.Value((Fraction(4, 10), Fraction(9, 10)), {})}
    assert dt.evaluate(e, v, {}) == NE
    v = {"ponzi:paid_by_others": code.Value((Fraction(1, 10), Fraction(2, 10)), {})}
    assert dt.evaluate(e, v, {}) == FALSE
    assert dt.evaluate(parse_expr("ponzi:x >= policy.unset"), {"ponzi:x": 1}, {}) == NE
    assert dt.evaluate(e, {}, {}) == NE


def i6_values(n=12, cov=Fraction(1), share=Fraction(1)):
    return {"ponzi:fixed_rate_share": code.Value(share, {"repeat_payees": n}, cov)}


def test_3_2_on_measured_values_n_min_and_coverage():
    s = Settings()
    assert dt.indicator_state(PACK, "I6", i6_values(), POLICY, s) == "met"
    assert dt.indicator_state(PACK, "I6", i6_values(n=4), POLICY, s) == "failed"          # short, coverage good
    assert dt.indicator_state(PACK, "I6", i6_values(n=4, cov=Fraction(1, 2)), POLICY, s) == "not_evaluable"
    assert dt.indicator_state(PACK, "I6", i6_values(share=Fraction(1, 2)), POLICY, s) == "failed"
    assert dt.indicator_state(PACK, "I6", i6_values(cov=Fraction(1, 2)), POLICY, s) == "not_evaluable"


def test_a_detector_with_two_indicators_needs_both():
    from dataclasses import replace
    two = replace(PACK.detectors["ponzi.d3_ty_le_co_dinh"], indicators=("I6", "I8"))
    pk = replace(PACK, detectors=PACK.detectors | {"ponzi.d3_ty_le_co_dinh": two})
    assert dt.rule_fires(PACK, "ponzi.d3_ty_le_co_dinh", i6_values(), POLICY, Settings())
    assert not dt.rule_fires(pk, "ponzi.d3_ty_le_co_dinh", i6_values(), POLICY, Settings())


def test_D1_an_anomaly_rule_with_another_definition_or_kind_is_not_run():
    r = blank()
    crowd(r)
    changed = [dict(p, definition=p["definition"] | {"numbers": "x"}) for p in anomaly_rules("core.a2_nhieu_vao_mot")]
    activate(r.b, changed)
    d = Detection(r.b.led)
    assert d.run(r.b.now()) == []
    assert any("not the core's" in e for e in d.errors)
    r = blank()
    crowd(r)
    as_rule = [dict(p, detector_kind="rule", typology_id="other") for p in anomaly_rules("core.a2_nhieu_vao_mot")]
    activate(r.b, as_rule)
    assert Detection(r.b.led).run(r.b.now()) == []


def test_an_alert_derives_from_the_latest_resolution_of_its_cluster():
    r = ponzi_world()
    scan(r)
    for k in range(2):
        r.b.days(30)
        r.b.people(f"mate{k}")
        r.b.device(f"dev:m{k}", "boss", f"mate{k}")
        r.b.pay(f"acc:mate{k}", "acc:boss", S)
    off = r.b.led.head()["ledger_offset"]
    from evidentia.cluster import ClusterService
    ClusterService(r.b.led).run([["party:boss"]], r.b.now())
    got = dt.resolution_events(r.b.led, r.b.led.head()["ledger_offset"])
    cid = next(iter(got))
    evs = [e for t in ("EntityResolved", "EntityResolutionRevised") for e in r.b.led.scan(1, None, t)
           if e["payload"]["resolved_entity_id"] == cid]
    assert len(evs) >= 2
    assert got[cid] == max(evs, key=lambda e: e["ledger_offset"])["id"]
    assert off


def burst_world(n, linked=0):
    r = blank()
    b = r.b
    for i in range(n):
        b.people(f"n{i}")
        if i < linked:
            b.device(f"dev:x{i}", "boss", f"n{i}")
    b.days(1)
    for i in range(n):
        b.pay(f"acc:n{i}", "acc:boss", S)
    from evidentia.cluster import ClusterService
    ClusterService(b.led).run([["party:boss"]], b.now())
    return b, b.led.head()["ledger_offset"], dt.date.fromisoformat(b.now()[:10])


def test_D2_burst_counts_twenty_unlinked_new_payers():
    b, off, today = burst_world(20)
    assert len(dt.burst(b.led, off, today)) == 1
    b, off, today = burst_world(22, linked=3)
    assert dt.burst(b.led, off, today) == set()


def test_1_4_a_triaged_alert_is_not_overdue():
    r = ponzi_world()
    alerts = scan(r)
    hum = Identity("human", "u:duty", "u:duty")
    r.b.led.append([Submission("AlertTriaged", {"alert_id": alerts[0].alert_id, "triage_outcome": "dismiss"},
                               r.b.now(), "attested")], hum)
    r.b.days(3)
    r.b.people("tick")
    assert dt.overdue(r.b.led, r.b.led.head()["ledger_offset"]) == sorted(a.alert_id for a in alerts[1:])


def test_D2_a_burst_run_looks_only_at_its_clusters():
    r = ponzi_world()
    d = Detection(r.b.led, RUN)
    d.run(r.b.now(), seeds=[["party:boss"]])
    off = r.b.led.head()["ledger_offset"]
    every = d.propose(off)
    assert every and d.propose(off, only=set()) == []
    assert d.propose(off, only={every[0].cluster}) == every


def test_new_recent_counts_unlinked_first_payers_of_the_last_four_periods():
    bk = code.Book(7, 10, {u: {k: 10} for u, k in (("a", 6), ("b", 7), ("c", 10), ("d", 5), ("e", 8))},
                   {}, [], {}, {"a": 6, "b": 7, "c": 10, "d": 5, "e": 8})
    v = code._new_recent(bk, {"e": {"linked": True}}, Fraction(1))
    assert v.value == 2 and v.n == {"new": 2} and v.coverage == 1             # b, c; a is too old, e linked
