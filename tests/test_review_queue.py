"""The review queue (part 6 section 2; 6.T23–T25)."""

from decimal import Decimal
from fractions import Fraction

import pytest
from hypothesis import given
from hypothesis import strategies as st

from evidentia.canon import content_hash, parse_time
from evidentia.cluster import ClusterService
from evidentia.coordinator import Coordinator
from evidentia.detect import Alert, Detection, PackRun
from evidentia.ledger import Identity, Submission
from evidentia.network import Network, recorded_clusters
from evidentia.review_queue import (
    UNCLASSIFIED,
    Entry,
    Item,
    QueueSettings,
    ReviewQueue,
    apply_shifts,
    growth_of,
    harm_of,
    merge_entries,
    priority,
    speed_bonus,
    split,
    take,
)
from evidentia.world import World

from .test_detect import CAO, PACK, POLICY, RUN
from .test_ponzi_rosca import S, build, code

QS = QueueSettings()
AGED = 14                                           # weeks before the scheme starts: accounts older than 90 days


def scheme(r, boss, tag, weeks=6, joins=2, start=AGED, deposit=10 * S, rate=12, lag=2, point=None):
    """A Ponzi run by `boss`: investors open their accounts in week 0 and join from week `start`."""
    names = [f"{tag}{i}" for i in range(weeks * joins)]

    def setup():
        if boss not in r.known:
            r.known.add(boss)
            r.b.people(boss, **({"point": point} if point else {}))
        r.who(*names)
    r.at(0, setup)
    for k in range(weeks):
        new = names[k * joins:(k + 1) * joins]
        r.at(start + k, lambda new=new: [r.b.pay(f"acc:{u}", f"acc:{boss}", deposit) for u in new])
        for j in range(k + 1):
            if k >= j + lag:
                for u in names[j * joins:(j + 1) * joins]:
                    r.at(start + k, lambda u=u: r.b.pay(f"acc:{boss}", f"acc:{u}", deposit * rate // 100))
    return names


def set_policy(b, values):
    q = {"policy_version": "policy:1", "values": dict(values), "values_hash": content_hash(values),
         "change_kind": "neutral", "activated_by": ["u:cao"], "effective_from": b.now()}
    b.led.append([Submission("PolicyVersionActivated", q, b.now(), "attested")], CAO)


def resolve(r, *bosses):
    ClusterService(r.b.led).run([[f"party:{b}"] for b in bosses], r.b.now())
    head = r.b.led.head()["ledger_offset"]
    clusters = recorded_clusters(r.b.led, head)
    by_boss = {}
    for c in clusters.values():
        for b in bosses:
            if f"party:{b}" in c.refs("core") or f"acc:{b}" in c.refs("core"):
                by_boss[b] = c
    return by_boss


def raise_alerts(r, specs):
    """specs: (cluster, score, typology or None). Written through the detection layer's own writer."""
    head = r.b.led.head()["ledger_offset"]
    alerts = []
    for n, (c, score, typ) in enumerate(specs):
        det = "ponzi.d1_tra_nguoi_nap" if typ else "core.a2_nhieu_vao_mot"
        alerts.append(Alert(f"alert:{n}:{c.id[-8:]}", det, 1, "rule" if typ else "anomaly", typ, Fraction(score),
                            c.id, c.version, ("payback_depositors",) if typ else ("a2_nhieu_vao_mot",)))
    Detection(r.b.led).write(alerts, r.b.now(), head)


def harm_now(r, c, runs=None):
    head = r.b.led.head()["ledger_offset"]
    w = World(r.b.led, head)
    return harm_of(Network(w, c, recorded_clusters(r.b.led, head)), runs or [], QS)


# ---------- harm ----------

def test_2_ponzi_harm_counts_what_independent_depositors_lost():
    """12 investors pay 10S; those of week k get 1.2S in each of weeks k+2..5: 10 payouts a pair, 24S back.
    E_victim = 120S − 24S = 96S; E_other = 120S − 96S = 24S; harm = 96S + 0.3 × 24S."""
    r = build(lambda r: scheme(r, "boss", "v"), opening=0)
    c = resolve(r, "boss")["boss"]
    assert harm_now(r, c, [RUN["ponzi@1"]]) == 96 * S + Fraction(3, 10) * 24 * S
    assert harm_now(r, c) == Fraction(3, 10) * 96 * S                      # unclassified alone


def test_2_young_accounts_are_not_independent_payers_so_no_victim_harm():
    r = build(lambda r: scheme(r, "boss", "v", start=2), opening=0)
    c = resolve(r, "boss")["boss"]
    assert harm_now(r, c, [RUN["ponzi@1"]]) == Fraction(3, 10) * 120 * S    # E_other is the whole inflow


def test_2_harm_is_the_largest_over_packs_and_unclassified():
    class Shell:                                                           # a pack whose harm is always 0
        @staticmethod
        def harm(view):
            return {"E_victim": 0, "E_other": 0}
    r = build(lambda r: scheme(r, "boss", "v"), opening=0)
    c = resolve(r, "boss")["boss"]
    assert harm_now(r, c, [PackRun(PACK, Shell)]) == harm_now(r, c)         # a shell cannot bring harm to 0
    assert harm_now(r, c, [PackRun(PACK, object())]) == harm_now(r, c)      # a pack without harm(): unclassified


def test_2_lambda_comes_from_the_pack():
    raw = dict(PACK.raw)
    raw["canonical_params"] = {**raw["canonical_params"], "harm": {"lambda": "0.5"}}
    other = type(PACK)(PACK.typology_id, PACK.version, raw)
    r = build(lambda r: scheme(r, "boss", "v"), opening=0)
    c = resolve(r, "boss")["boss"]
    assert harm_now(r, c, [PackRun(other, code)]) == 96 * S + Fraction(1, 2) * 24 * S


def test_T24_cycling_a_billion_through_its_own_accounts_leaves_harm_unchanged():
    def cycling(r):
        scheme(r, "boss", "v")

        def own():
            r.b.people("own")
            r.b.device("dev:boss", "boss", "own")
            r.b.pay("ext:bank2", "acc:own", 10**9)
        r.at(0, own)
        for k in (AGED + 1, AGED + 3):
            r.at(k, lambda: (r.b.pay("acc:own", "acc:boss", 10**9), r.b.pay("acc:boss", "acc:own", 10**9)))
    plain = build(lambda r: scheme(r, "boss", "v"), opening=0)
    r = build(cycling, opening=0)
    h0 = harm_now(plain, resolve(plain, "boss")["boss"], [RUN["ponzi@1"]])
    h1 = harm_now(r, resolve(r, "boss")["boss"], [RUN["ponzi@1"]])
    assert h1 == h0
    assert harm_now(r, resolve(r, "boss")["boss"]) == harm_now(plain, resolve(plain, "boss")["boss"])


def test_2_unclassified_harm_counts_the_losses_of_unlinked_counterparties_only():
    """Unlinked buyers pay 30S in all; an accomplice on the boss's phone pays 50S; a supplier gains 20S."""
    def world(r):
        def setup():
            r.who("boss", "x0", "x1", "x2", "mate", "sup")
            r.b.device("dev:boss", "boss", "mate")
        r.at(0, setup)
        r.at(AGED, lambda: [r.b.pay(f"acc:x{i}", "acc:boss", 10 * S) for i in range(3)])
        r.at(AGED, lambda: r.b.pay("acc:mate", "acc:boss", 50 * S))
        r.at(AGED + 1, lambda: r.b.pay("acc:boss", "acc:sup", 20 * S))
    r = build(world, opening=0)
    c = resolve(r, "boss")["boss"]
    assert harm_now(r, c) == Fraction(3, 10) * 30 * S


def test_2_growth_is_measured_on_finished_periods_of_unlinked_inflow():
    def world(r):
        def setup():
            r.who("boss", *(f"x{i}" for i in range(5)), "mate")
            r.b.device("dev:boss", "boss", "mate")
        r.at(0, setup)
        r.at(AGED, lambda: [r.b.pay(f"acc:x{i}", "acc:boss", 10 * S) for i in range(2)])
        r.at(AGED + 1, lambda: [r.b.pay(f"acc:x{i}", "acc:boss", 10 * S) for i in range(2, 5)])
        r.at(AGED + 1, lambda: r.b.pay("acc:mate", "acc:boss", 100 * S))
    r = build(world, opening=0)
    c = resolve(r, "boss")["boss"]
    head = r.b.led.head()["ledger_offset"]
    net = Network(World(r.b.led, head), c, recorded_clusters(r.b.led, head))
    assert growth_of(net) == Fraction(1, 2)                                   # 20S then 30S; the 100S is linked


def test_2_inflow_from_nothing_earns_the_full_speed_bonus():
    r = build(lambda r: scheme(r, "boss", "v", weeks=1), opening=0)
    set_policy(r.b, POLICY)
    c = resolve(r, "boss")["boss"]
    raise_alerts(r, [(c, "0.95", None)])
    item = ReviewQueue(r.b.led, RUN).items(r.b.led.head()["ledger_offset"])[0]
    assert item.speed == Fraction(3, 10)


def test_2_two_clusters_with_five_shared_independent_payers_rank_as_one():
    def world(r):
        names = [f"x{i}" for i in range(5)]
        r.at(0, lambda: r.who("b1", "b2", *names))
        r.at(AGED, lambda: [r.b.pay(f"acc:{u}", f"acc:{b}", 10 * S) for u in names for b in ("b1", "b2")])
    r = build(world, opening=0)
    set_policy(r.b, POLICY)
    cs = resolve(r, "b1", "b2")
    assert cs["b1"].id != cs["b2"].id
    raise_alerts(r, [(cs["b1"], "0.95", None), (cs["b2"], "0.95", None)])
    ranking = ReviewQueue(r.b.led, RUN).rank(r.b.led.head()["ledger_offset"], 5)
    assert [len(e.items) for e in ranking.order] == [2]


# ---------- priority ----------

def test_2_priority_formula():
    assert priority(Fraction(0), 0, Fraction(0), 0, 0, QS) == Decimal(0)
    assert priority(Fraction(10**7), 0, Fraction(0), 0, 0, QS) == Decimal("0.301029")        # log10(2), floored
    assert priority(Fraction(0), 3, Fraction(0), 0, 0, QS) == Decimal("0.4")
    assert priority(Fraction(0), 1, Fraction(0), 0, 0, QS) == Decimal("0.1")
    assert priority(Fraction(0), 2, Fraction(0), 0, 0, QS) == Decimal("0.2")
    assert priority(Fraction(0), 0, Fraction(0), 12, 0, QS) == Decimal("1.2")
    assert priority(Fraction(0), 0, Fraction(0), 40, 0, QS) == Decimal(3)                 # waiting caps at 3
    assert priority(Fraction(0), 0, Fraction(0), 0, 1, QS) == Decimal("0.3")
    assert priority(Fraction(0), 0, Fraction(0), 5, -1, QS) == Decimal("0.2")


def test_2_speed_bonus():
    assert speed_bonus(Fraction(1, 4), False, QS) == Fraction(3, 20)
    assert speed_bonus(Fraction(1, 2), False, QS) == Fraction(3, 10)
    assert speed_bonus(Fraction(3), False, QS) == Fraction(3, 10)
    assert speed_bonus(Fraction(-1, 2), False, QS) == 0
    assert speed_bonus(None, True, QS) == Fraction(3, 10)                    # inflow from nothing
    assert speed_bonus(None, False, QS) == 0


@given(st.integers(10**7, 10**13), st.integers(0, 40))
def test_2_ten_times_the_harm_comes_first_whatever_the_bonuses(h, waited):
    big = priority(Fraction(10 * h), 0, Fraction(0), waited, 0, QS)
    small = priority(Fraction(h), 3, QS.speed_max, waited, 0, QS)
    assert big > small


# ---------- grouping ----------

def _item(cid, harm=0, groups=(), payers=(), typ=(), base=Fraction(1, 2), waited=0, band_=0):
    return Item(cid, 1, [f"alert:{cid}"], frozenset(typ), base, band_, Fraction(harm), Fraction(0), waited,
                frozenset(groups), frozenset(payers))


def test_2_shared_onboarding_group_or_five_shared_payers_rank_as_one():
    five = [f"u{i}" for i in range(5)]
    es = merge_entries([_item("c1", groups={"pt:a"}), _item("c2", groups={"pt:a"}), _item("c3", payers=five),
                        _item("c4", payers=five), _item("c5", payers=five[:4]), _item("c6", payers=five[1:])], QS)
    assert sorted(sorted(i.cluster for i in e.items) for e in es) == [["c1", "c2"], ["c3", "c4"], ["c5"], ["c6"]]
    es = merge_entries([_item("c3", payers=five), _item("c5", payers=five[:4] + ["x"])], QS)
    assert len(es) == 2                                                       # four shared payers are not enough


def test_T23_three_bait_clusters_in_one_onboarding_group_rank_as_one_and_harm_is_not_summed():
    def world(r):
        r.at(0, lambda: r.b.ev("OnboardingPointRegistered", {"onboarding_point_id": "pt:ag", "point_kind": "agent"}))
        for n, b in enumerate(("b1", "b2", "b3")):
            scheme(r, b, f"v{n}_", point="pt:ag")
        scheme(r, "b4", "w", joins=1)
    r = build(world, opening=0)
    set_policy(r.b, POLICY)
    cs = resolve(r, "b1", "b2", "b3", "b4")
    raise_alerts(r, [(cs[b], "0.95", "ponzi") for b in ("b1", "b2", "b3", "b4")])
    q = ReviewQueue(r.b.led, RUN)
    head = r.b.led.head()["ledger_offset"]
    ranking = q.rank(head, capacity=10)
    sizes = sorted(len(e.items) for e in ranking.order)
    assert sizes == [1, 3]
    bait = next(e for e in ranking.order if len(e.items) == 3)
    harms = [i.harm for i in bait.items]
    assert bait.harm == max(harms) < sum(harms)
    q.write(ranking, r.b.now(), head)
    ev = list(r.b.led.scan(1, None, "ReviewQueueRanked"))[-1]["payload"]
    by_ref = dict(zip(ev["ranked_refs"], ev["scores"], strict=True))
    assert len({by_ref[f"{cs[b].id}@{cs[b].version}"] for b in ("b1", "b2", "b3")}) == 1


# ---------- shifts ----------

TRUE_CLAIM = {"stance": "supports", "expr": "true"}
FALSE_CLAIM = {"stance": "supports", "expr": "false"}


def checker(claim):
    return claim["expr"] == "true"


def test_T25_a_shift_with_a_claim_the_checker_rejects_moves_nothing():
    es = [Entry([_item("c1")]), Entry([_item("c2")])]
    apply_shifts(es, [{"ref": "c1@1", "steps": "1", "claim": FALSE_CLAIM}], checker)
    assert [e.shift for e in es] == [0, 0] and es[0].shifts == []
    apply_shifts(es, [{"ref": "c1@1", "steps": "1", "claim": TRUE_CLAIM}], checker)
    assert es[0].shift == 1 and es[0].priority(QS) == Decimal("0.3")


def test_2_an_entry_moves_one_step_at_most_and_a_shift_applies_to_its_whole_group():
    es = merge_entries([_item("c1", groups={"g"}), _item("c2", groups={"g"}), _item("c3")], QS)
    sh = [{"ref": "c1@1", "steps": "1", "claim": TRUE_CLAIM}, {"ref": "c2@1", "steps": "1", "claim": TRUE_CLAIM},
          {"ref": "c3@1", "steps": "-1", "claim": TRUE_CLAIM}, {"ref": "c9@1", "steps": "1", "claim": TRUE_CLAIM},
          {"ref": "c3@1", "steps": "2", "claim": TRUE_CLAIM}]
    apply_shifts(es, sh, checker)
    assert [e.shift for e in es] == [1, -1]
    assert len(es[0].shifts) == 1


def test_2_without_a_checker_no_shift_is_taken():
    r = build(lambda r: scheme(r, "boss", "v"), opening=0)
    set_policy(r.b, POLICY)
    c = resolve(r, "boss")["boss"]
    raise_alerts(r, [(c, "0.95", "ponzi")])
    head = r.b.led.head()["ledger_offset"]
    q = ReviewQueue(r.b.led, RUN)
    sh = [{"ref": f"{c.id}@{c.version}", "steps": "1", "claim": TRUE_CLAIM}]
    assert q.rank(head, 5, sh).order[0].shift == 0
    assert q.rank(head, 5, sh, checker).order[0].shift == 1


# ---------- capacity ----------

def test_2_capacity_split_and_largest_remainder():
    assert split(20, ["ponzi"], QS) == {"base": 3, "ponzi": 2, UNCLASSIFIED: 2, "rest": 13}
    six = [f"p{i}" for i in range(6)]
    got = split(60, six, QS)
    assert all(got[p] == 5 for p in six)                                    # min(10%; 50% / 6) = 8.33%
    assert got["base"] == 9 and got[UNCLASSIFIED] == 6 and sum(got.values()) == 60
    assert split(7, ["ponzi"], QS) == {"base": 1, "ponzi": 1, UNCLASSIFIED: 1, "rest": 4}   # 1.05 0.7 0.7 4.55


def _scored(entries):
    return {e.id: e.priority(QS) for e in entries}


def test_2_floors_reserve_capacity_and_unused_floors_go_back():
    hi = [Entry([_item(f"h{i}", harm=10**10)]) for i in range(10)]           # no pack, anomaly only, high harm
    lo = Entry([_item("p", harm=10**6, typ={"ponzi"})])
    base = Entry([_item("z", base=Fraction(999, 1000))])
    es = hi + [lo, base]
    taken = take(es, _scored(es), 20, ["ponzi"], 99, QS)
    assert "p" in taken and "z" in taken
    taken = take(es, _scored(es), 10, ["ponzi"], 99, QS)
    assert taken[0] == "z" and "p" in taken                                   # base share first, then the pack floor
    only = [Entry([_item(f"h{i}", harm=10**10)]) for i in range(10)]
    assert len(take(only, _scored(only), 10, ["ponzi"], 99, QS)) == 10        # empty pack floor returns its slot


def test_2_an_entry_takes_the_highest_score_and_the_longest_wait_of_its_clusters():
    e = Entry([_item("a", base=Fraction(1, 2), waited=2), _item("b", base=Fraction(999, 1000), waited=7)])
    assert e.base == Fraction(999, 1000) and e.priority(QS) == Decimal("0.7")
    other = Entry([_item("c", base=Fraction(99, 100))])
    assert take([other, e], {"a": Decimal(0), "c": Decimal(0)}, 1, [], 99, QS) == ["a"]


def test_2_the_unclassified_floor_goes_to_anomaly_only_entries():
    es = [Entry([_item(f"p{i:02}", harm=10**10, typ={"ponzi"})]) for i in range(12)]
    es.append(Entry([_item("q", harm=0, base=Fraction(0))]))
    assert "q" in take(es, _scored(es), 10, ["ponzi"], 99, QS)


def test_2_anomaly_cases_per_day_caps_anomaly_only_entries():
    es = [Entry([_item(f"h{i}", harm=10**10)]) for i in range(8)] + [Entry([_item("p", typ={"ponzi"})])]
    taken = take(es, _scored(es), 8, ["ponzi"], 3, QS)
    assert sum(1 for t in taken if t.startswith("h")) == 3 and "p" in taken


def test_2_the_cap_is_read_from_the_policy_and_cases_opened_today_count():
    r = build(lambda r: [scheme(r, b, f"{b}_", joins=1) for b in ("b1", "b2", "b3")], opening=0)
    set_policy(r.b, POLICY | {"anomaly_cases_per_day": "2"})
    cs = resolve(r, "b1", "b2", "b3")
    raise_alerts(r, [(cs[b], "0.95", None) for b in ("b1", "b2", "b3")])
    q = ReviewQueue(r.b.led, RUN)
    head = r.b.led.head()["ledger_offset"]
    assert len(q.rank(head, 10).taken) == 2
    first = next(e for e in r.b.led.scan(1, None, "AlertRaised"))["payload"]["alert_id"]
    triage(r, first, "case:1")
    head = r.b.led.head()["ledger_offset"]
    assert q.opened_today(head) == 1
    assert len(q.rank(head, 10).taken) == 1
    assert cs["b1"].id not in {i.cluster for i in q.items(head)}             # a triaged alert leaves the queue


def triage(r, alert_id, case_id, outcome="open_case"):
    """The triage agent opens a case on the alert (or merges it into an open one) and records it."""
    agent = Identity("agent", "agent:triage", "agent:triage")
    src = next(e["id"] for e in r.b.led.scan(1, None, "AlertRaised") if e["payload"]["alert_id"] == alert_id)
    now = r.b.now()
    if outcome == "open_case":
        p = {"case_id": case_id, "trigger_kind": "alert", "trigger_ref": src, "subject_cluster_ref": f"ent:{case_id}@1",
             "scope": {"accounts": ["acc:b1"], "institutions": ["inst:a"], "window": {"from": now, "to": now}},
             "budget": {"tool_calls": 10, "tokens": 1000, "deadline": now}, "priority": "1", "read_mode": "open",
             "policy_version": "policy:1", "key_ref": f"key:{case_id}"}
        r.b.led.append([Submission("CaseOpened", p, now, "observed")], agent, {case_id: 0})
    r.b.led.append([Submission("AlertTriaged", {"alert_id": alert_id, "triage_outcome": outcome, "case_id": case_id},
                               now, "inferred", derived_from=[src])], agent, {case_id: r.b.led.case_head(case_id)})
    if outcome == "open_case":
        co = Coordinator(r.b.led)
        co.move(co.life(case_id), "O1")                                       # opened -> investigating


def test_2_only_cases_opened_today_on_anomaly_alerts_count_against_the_cap():
    r = build(lambda r: [scheme(r, b, f"{b}_", joins=1) for b in ("b1", "b2", "b3", "b4")], opening=0)
    set_policy(r.b, POLICY)
    cs = resolve(r, "b1", "b2", "b3", "b4")
    raise_alerts(r, [(cs["b1"], "0.95", None)])
    ids = [e["payload"]["alert_id"] for e in r.b.led.scan(1, None, "AlertRaised")]
    triage(r, ids[0], "case:2")                                               # yesterday, anomaly: not today
    r.b.days(1)
    raise_alerts(r, [(cs["b2"], "0.95", None), (cs["b3"], "0.95", "ponzi"), (cs["b4"], "0.95", None)])
    ids = [e["payload"]["alert_id"] for e in r.b.led.scan(1, None, "AlertRaised")][1:]
    triage(r, ids[0], "case:2", "merge")                                      # merged, not opened
    triage(r, ids[1], "case:3")                                               # a pack alert's case
    triage(r, ids[2], "case:1")                                               # counts
    q = ReviewQueue(r.b.led, RUN)
    assert q.opened_today(r.b.led.head()["ledger_offset"]) == 1


# ---------- pending, replay, writing ----------

def test_2_triaged_alerts_leave_the_queue_and_waiting_counts_from_the_first_alert():
    r = build(lambda r: [scheme(r, b, f"{b}_", joins=1) for b in ("b1", "b2")], opening=0)
    set_policy(r.b, POLICY)
    cs = resolve(r, "b1", "b2")
    raise_alerts(r, [(cs["b1"], "0.95", None)])
    r.b.days(5)
    raise_alerts(r, [(cs["b2"], "0.95", None), (cs["b1"], "0.5", None)])
    r.b.days(2)
    r.b.clock.advance(seconds=3600)
    q = ReviewQueue(r.b.led, RUN)
    head = r.b.led.head()["ledger_offset"]
    items = {i.cluster: i for i in q.items(head, parse_time(r.b.now()))}
    assert items[cs["b1"].id].waited_days == 7 and items[cs["b2"].id].waited_days == 2
    assert items[cs["b1"].id].base == Fraction(95, 100) and items[cs["b1"].id].band == 1
    later = q.rank(head, 5, now=r.b.now()).scores[cs["b1"].id]
    assert later - q.rank(head, 5).scores[cs["b1"].id] == Decimal("0.3")     # 7 days at ranking, 4 at the last event


def test_2_replay_gives_the_same_order_and_ties_break_by_cluster_id():
    r = build(lambda r: [scheme(r, b, f"{b}_", joins=1, start=2) for b in ("b1", "b2", "b3")], opening=0)
    set_policy(r.b, POLICY)
    cs = resolve(r, "b1", "b2", "b3")
    raise_alerts(r, [(cs[b], "0.95", None) for b in ("b1", "b2", "b3")])
    q = ReviewQueue(r.b.led, RUN)
    head = r.b.led.head()["ledger_offset"]
    one = q.rank(head, 2)
    q.write(one, r.b.now(), head)
    q.write(q.rank(head, 2), r.b.now(), head)
    evs = [e["payload"] for e in r.b.led.scan(1, None, "ReviewQueueRanked")]
    assert [e["ranking_version"] for e in evs] == [1, 2]
    assert evs[0]["ranked_refs"] == evs[1]["ranked_refs"] and evs[0]["scores"] == evs[1]["scores"]
    scores = [one.scores[e.id] for e in one.order]
    assert len(set(scores)) == 1                                             # same harm, same waiting: a tie
    assert [e.id for e in one.order] == sorted(e.id for e in one.order)
    assert evs[0]["reserved_share"] == "0.15" and evs[0]["policy_version"] == "policy:1"


def test_2_no_ranking_is_written_without_a_policy():
    r = build(lambda r: scheme(r, "boss", "v"), opening=0)
    c = resolve(r, "boss")["boss"]
    raise_alerts(r, [(c, "0.95", None)])
    q = ReviewQueue(r.b.led, RUN)
    head = r.b.led.head()["ledger_offset"]
    with pytest.raises(ValueError):
        q.write(q.rank(head, 1), r.b.now(), head)
