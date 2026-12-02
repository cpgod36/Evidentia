"""The random sample (part 7 section 3.5): frame, seed, strata, allocation, replay, estimate, blind subsample."""

import random
from fractions import Fraction

import pytest

from evidentia.canon import content_hash, parse_time
from evidentia.coordinator import COORD, Coordinator
from evidentia.ledger import Identity, Submission
from evidentia.sampling import (
    Chosen,
    Sampler,
    Stratum,
    Unit,
    allocate,
    choose,
    commitment,
    conclusion,
    cp_upper,
    dossier_for,
    estimate,
    frame,
    frame_offset,
    hmac_rank,
    is_blind,
    largest_remainder,
    open_cases,
    outcomes,
    sample_size,
    strata_of,
    written_sets,
)

from .bank import SYS, Bank
from .casekit import open_case, record_cluster
from .test_detect import S

SEED = b"audit-seed-of-the-period"
CAO = Identity("human", "u:cao", "u:cao")


# ---------- strata and allocation (pure) ----------

def test_3_5_four_strata_by_the_highest_score():
    got = [Unit("x", 1, Fraction(v)).stratum for v in ("0", "0.49", "0.5", "0.89", "0.9", "0.969", "0.97", "0.999")]
    assert got == [0, 0, 1, 1, 2, 2, 3, 3]


def test_largest_remainder_hands_out_exactly_n_in_proportion():
    assert largest_remainder([1000, 500, 100, 50], 150) == [91, 45, 9, 5]
    assert sum(largest_remainder([7, 3, 1, 0], 5)) == 5
    assert largest_remainder([0, 0], 3) == [0, 0]


def test_7_Q5_half_in_proportion_half_on_the_top_two_forty_sixty():
    prop, lean = allocate([10000, 5000, 1000, 1000], 300)
    assert sum(prop) == 150 and prop == largest_remainder([10000, 5000, 1000, 1000], 150)
    assert lean == [0, 0, 60, 90]


def test_3_5_what_the_top_strata_cannot_take_goes_down_and_no_stratum_gives_more_than_it_has():
    sizes = [1000, 500, 100, 50]
    prop, lean = allocate(sizes, 300)
    assert sum(prop) + sum(lean) == 300
    assert all(p + c <= s for p, c, s in zip(prop, lean, sizes, strict=True))
    assert (prop, lean) == ([91, 45, 9, 5], [0, 14, 91, 45])      # 60 / 90 asked; 50 - 5 left in s3, the rest down
    prop, lean = allocate([1000, 500, 10, 500], 300)
    assert lean[2] == 9 and lean[3] == 141 and lean[1] == lean[0] == 0   # what s2 cannot take goes to s3 first
    prop, lean = allocate([3, 2, 1, 1], 100)
    assert all(0 <= p <= s and c >= 0 for p, c, s in zip(prop, lean, [3, 2, 1, 1], strict=True))
    assert [p + c for p, c in zip(prop, lean, strict=True)] == [3, 2, 1, 1]


def test_3_5_an_odd_sample_gives_the_extra_one_to_the_leaning_half():
    prop, lean = allocate([10000, 5000, 1000, 1000], 301)
    assert sum(prop) == 150 and sum(lean) == 151


def test_3_5_choice_follows_the_rank_and_tags_the_halves():
    units = [Unit(f"ent:{i}", 1, Fraction(i % 100, 100)) for i in range(400)]
    s = b"s"
    chosen = choose(units, 40, hmac_rank(s))
    assert chosen == choose(list(reversed(units)), 40, hmac_rank(s))
    assert len(chosen) == 40 and sum(1 for c in chosen if c.half == "p") == 20
    s0 = sorted((u for u in units if u.stratum == 0), key=lambda u: hmac_rank(s)(u.id))
    assert [c.unit for c in chosen if c.unit.stratum == 0] == s0[:len([c for c in chosen if c.unit.stratum == 0])]
    assert choose(units, 40, hmac_rank(b"t")) != chosen


def test_3_5_the_frame_commitment_binds_the_set_not_its_order():
    from evidentia.sampling import frame_commitment
    units = [Unit(f"ent:{i}", 1, Fraction(0)) for i in range(5)]
    got = frame_commitment(b"s", units)
    assert got == frame_commitment(b"s", list(reversed(units)))
    assert got != frame_commitment(b"s", units[:-1]) and got != frame_commitment(b"t", units)


def test_9_the_monthly_sample_is_two_thirds_of_the_sealed_cap_less_a_tenth():
    assert sample_size(300) == 180 and sample_size(10) == 6


# ---------- the estimate ----------

def test_3_5_the_estimate_weights_each_stratum_by_its_size():
    got = estimate([Stratum(1000, 10, 1, 10, 1), Stratum(100, 10, 5, 0, 0), Stratum(0, 0, 0)])
    assert got["estimate"] == pytest.approx(1000 * 0.1 + 100 * 0.5)
    assert got["upper_proportional"] == pytest.approx(1100 * cp_upper(1, 10))
    assert got["upper_strata"] == pytest.approx(1000 * cp_upper(1, 10, 0.025) + 100 * cp_upper(5, 10, 0.025))
    assert got["lower_bound_of_real_misses"] is True


def test_3_5_a_stratum_nobody_was_drawn_from_adds_its_whole_size_to_the_strata_bound():
    got = estimate([Stratum(1000, 10, 0, 10, 0), Stratum(50, 0, 0)])
    assert got["upper_strata"] == pytest.approx(1000 * cp_upper(0, 10, 0.025) + 50)


def test_clopper_pearson_upper_bound():
    assert cp_upper(0, 10) == pytest.approx(1 - 0.05 ** (1 / 10), abs=1e-9)
    assert cp_upper(10, 10) == 1.0 and cp_upper(0, 0) == 1.0
    assert cp_upper(3, 100) > 0.03


def test_strata_of_counts_the_halves():
    units = [Unit("a", 1, Fraction(0)), Unit("b", 1, Fraction(0)), Unit("c", 1, Fraction(95, 100))]
    chosen = [Chosen(units[0], "p"), Chosen(units[2], "c")]
    assert strata_of(units, chosen, {"a", "c"}) == [Stratum(2, 1, 1, 1, 1), Stratum(0, 0, 0, 0, 0),
                                                    Stratum(1, 1, 1, 0, 0), Stratum(0, 0, 0, 0, 0)]


def simulate(where, reps=400, months=12, n=60, seed=7):
    """A population of 5,000 clusters, 40 real misses. Each month a fresh sample; the sealed run sees every miss
    it is given. `where`: 'near' (misses in the top strata) or 'spread' (in proportion to the population)."""
    sizes = [3000, 1500, 350, 150]
    rng = random.Random(seed)
    if where == "near":
        missed = [0, 0, 16, 24]
    else:
        missed = largest_remainder(sizes, 40)
    est, cover_p, cover_s = [], 0, 0
    prop, lean = allocate(sizes, n)
    for _ in range(reps):
        totals, x_p, n_p, per = [], 0, 0, [[0, 0] for _ in sizes]
        for _ in range(months):
            strata = []
            for h, size in enumerate(sizes):
                picked = rng.sample(range(size), prop[h] + lean[h])
                hits = [i < missed[h] for i in picked]
                hp = sum(hits[:prop[h]])
                strata.append(Stratum(size, len(picked), sum(hits), prop[h], hp))
                per[h][0] += len(picked)
                per[h][1] += sum(hits)
            got = estimate(strata)
            totals.append(got["estimate"])
            x_p += sum(s.above_p for s in strata)
            n_p += sum(s.n_p for s in strata)
        est.append(sum(totals) / months)
        cover_p += sum(sizes) * cp_upper(x_p, n_p) >= 40
        cover_s += sum(sizes[h] * cp_upper(per[h][1], per[h][0], 0.05 / 4) for h in range(4)) >= 40
    return sum(est) / reps, cover_p / reps, cover_s / reps


@pytest.mark.parametrize("where", ["near", "spread"])
def test_7_T16_over_twelve_months_the_estimate_is_unbiased_and_the_bounds_cover(where):
    mean, cover_p, cover_s = simulate(where)
    assert abs(mean - 40) <= 4
    assert cover_p >= 0.95 and cover_s >= 0.95


# ---------- the frame and the draw on a ledger ----------

def alert(b, k, aid):
    b.led.append([Submission("AlertRaised", {
        "alert_id": aid, "detector_id": "core.a2_nhieu_vao_mot", "detector_version": 1,
        "detector_kind": "anomaly", "score": "0.999", "subject_refs": [f"{k}@1"], "reason_codes": ["x"],
        "key_ref": f"key:{aid}", "retention_until": b.now()}, b.now(), "inferred",
        derived_from=[b.led.scan(1, 1)[0]["id"]])], SYS)


def weak_case(b, case_id, k):
    """A sealed case from a request: a below result closes it at once."""
    p = {"case_id": case_id, "trigger_kind": "human_request", "trigger_ref": b.led.scan(1, 1)[0]["id"],
         "subject_cluster_ref": f"{k}@1", "scope": {"accounts": [], "institutions": ["inst:a"],
                                                    "window": {"from": b.now(), "to": b.now()}},
         "budget": {"tool_calls": 100, "tokens": 100000, "deadline": b.now()}, "priority": "1", "read_mode": "sealed",
         "policy_version": "policy:1", "key_ref": f"key:{case_id}"}
    start = {"case_id": case_id, "from_status": "opened", "reason_code": "sealed_start", "to_status": "sealed_scoring"}
    b.led.append([Submission("CaseOpened", p, b.now(), "observed"), Submission("CaseStatusChanged", start, b.now(),
                                                                                 "observed")], COORD, {case_id: 0})


def town(n=12):
    """n one-person clusters paying each other. Beside them: one with an alert, one with an open case, one gone
    quiet; one whose alert is older than 90 days and one whose case is closed (both stay in the frame)."""
    b = Bank()
    names = [f"c{i}" for i in range(n)] + ["loud", "busy", "quiet", "done"]
    b.people(*names, "old")
    b.pay("acc:quiet", "acc:c0", S)
    record_cluster(b, ["old"], cid="ent:old")
    alert(b, "ent:old", "alert:old")
    b.days(120)
    for i in range(n):
        b.pay(f"acc:c{i}", f"acc:c{(i + 1) % n}", S * (i + 1))
    for x in ("loud", "busy", "done", "old"):
        b.pay(f"acc:{x}", "acc:c0", S)
    for x in names:
        record_cluster(b, [x], cid=f"ent:{x}")
    alert(b, "ent:loud", "alert:1")
    open_case(b, "case:busy", ["acc:busy"], b.now(), b.now(), cid="ent:busy")
    weak_case(b, "case:done", "ent:done")
    Coordinator(b.led, pool=["u:1", "u:2"], seed_key=b"x").scored("case:done", "below")
    assert b.led.life("case:done").closed
    return b


def publish(b, seed=SEED):
    pol = {"sample.seed_commitment": commitment(seed)}
    q = {"policy_version": "policy:1", "values": pol, "values_hash": content_hash(pol), "change_kind": "neutral",
         "activated_by": ["u:cao"], "effective_from": b.now()}
    b.led.append([Submission("PolicyVersionActivated", q, b.now(), "attested")], CAO)


def next_month(b):
    y, m = map(int, b.now()[:7].split("-"))
    nm = f"{y + (m == 12)}-{(m % 12) + 1:02d}"
    b.clock.t = max(b.clock.t, parse_time(f"{nm}-01T01:00:00.000000Z"))
    return nm


def test_3_5_the_frame_leaves_out_clusters_with_an_alert_an_unclosed_case_or_no_money_in_ninety_days():
    b = town()
    month = next_month(b)
    ids = {u.id for u in frame(b.led, frame_offset(b.led, month))}
    assert ids == {f"ent:c{i}" for i in range(12)} | {"ent:done", "ent:old"}


def test_3_5_the_frame_is_taken_at_midnight_on_the_first():
    b = town()
    month = next_month(b)
    f = frame_offset(b.led, month)
    b.people("late")
    b.pay("acc:late", "acc:c0", S)
    record_cluster(b, ["late"], cid="ent:late")
    assert "ent:late" not in {u.id for u in frame(b.led, f)}
    assert frame_offset(b.led, month) == f


def test_7_T15_replaying_with_the_opened_seed_gives_the_same_set():
    b = town()
    publish(b)
    month = next_month(b)
    Sampler(b.led, SEED, n_blind=2).write(month, 6, b.now(), "policy:1", b.now())
    sets = written_sets(b.led, month)
    assert sum(len(v) for k, v in sets.items() if not k.startswith("blind:")) == 6
    assert sum(len(v) for k, v in sets.items() if k.startswith("blind:")) == 2
    assert not set().union(*[set(v) for k, v in sets.items() if k.startswith("blind:")]) & set().union(
        *[set(v) for k, v in sets.items() if not k.startswith("blind:")])
    assert Sampler(b.led, SEED, n_blind=2).replay(month, 6) == sets
    with pytest.raises(ValueError, match="not the one committed"):
        Sampler(b.led, b"another", n_blind=2).replay(month, 6)


def test_7_Q6_the_blind_subsample_comes_from_the_rest_of_the_frame_by_its_own_ranking():
    b = town()
    month = next_month(b)
    got = Sampler(b.led, SEED, n_blind=3).draw(month, 11)
    taken = {c.unit.id for c in got["main"]}
    assert len(taken) == 11 and len(got["blind"]) == 3 and not taken & {u.id for u in got["blind"]}
    rest = [u for u in got["frame"] if u.id not in taken]
    sizes = largest_remainder([sum(1 for u in rest if u.stratum == h) for h in range(4)], 3)
    want = [u for h in range(4) for u in sorted((u for u in rest if u.stratum == h),
                                                key=lambda u: hmac_rank(got["s"], "blind|")(u.id))[:sizes[h]]]
    assert got["blind"] == want


def test_7_Q7_the_seed_depends_on_the_ledger_at_the_frame():
    b, c = town(), town()
    c.people("extra")
    month_b, month_c = next_month(b), next_month(c)
    assert month_b == month_c
    sb = Sampler(b.led, SEED).draw(month_b, 6)["s"]
    sc = Sampler(c.led, SEED).draw(month_c, 6)["s"]
    assert sb != sc
    assert Sampler(b.led, SEED).draw(month_b, 6)["s"] == sb


def test_7_Q7_no_draw_without_the_seed_commitment_in_the_policy_before_the_frame():
    b = town()
    month = next_month(b)
    with pytest.raises(ValueError, match="seed commitment"):
        Sampler(b.led, SEED).write(month, 6, b.now(), "policy:1", b.now())
    c = town()
    publish(c, b"other")
    with pytest.raises(ValueError, match="seed commitment"):
        Sampler(c.led, SEED).write(next_month(c), 6, c.now(), "policy:1", c.now())


def test_3_5_the_written_sample_carries_the_commitments_and_the_inclusion_probability():
    b = town()
    publish(b)
    month = next_month(b)
    got = Sampler(b.led, SEED, n_blind=0).write(month, 6, b.now(), "policy:1", b.now())
    for e in b.led.scan(1, None, "RandomSampleDrawn"):
        p = e["payload"]
        size = sum(1 for u in got["frame"] if f"s{u.stratum}" == p["stratum"])
        assert 0 <= Fraction(p["selected_count"], size) - Fraction(p["inclusion_prob"]) < Fraction(1, 10**6)
        assert p["seed_commitment"] == commitment(SEED)
    from evidentia.sampling import frame_commitment
    assert {e["payload"]["frame_commitment"] for e in b.led.scan(1, None, "RandomSampleDrawn")} == {
        frame_commitment(got["s"], got["frame"])}


def sampled(b, n=6, blind=2):
    publish(b)
    month = next_month(b)
    co = Coordinator(b.led, pool=["u:1", "u:2", "u:3", "u:4"], seed_key=b"draw")
    Sampler(b.led, SEED, n_blind=blind).write(month, n, b.now(), "policy:1", b.now())
    return co, month, open_cases(b.led, co, month)


def test_3_5_a_case_per_chosen_cluster_sealed_for_the_sample_open_for_the_blind_subsample():
    b = town()
    co, _, cases = sampled(b)
    assert len(cases) == 8
    modes = {c: co.life(c).read_mode for c in cases}
    assert sum(1 for c in cases if modes[c] == "sealed") == 6
    assert all(is_blind(b.led, c) == (modes[c] == "open") for c in cases)
    p = b.led.scan(1, None, "CaseOpened")[-1]["payload"]
    assert p["trigger_kind"] == "random_sample" and p["scope"]["accounts"][0].startswith("acc:")
    assert co.life(cases[0]).counters["sealed_kind"] in ("sample", "none")


def test_7_T17_a_chosen_cluster_that_raises_an_alert_later_is_still_scored_and_counted():
    b = town()
    co, month, cases = sampled(b, blind=0)
    case = cases[0]
    k = co.life(case).cluster
    assert outcomes(b.led, month)[k] == "running"
    alert(b, k, "alert:late")
    co.scored(case, "above")
    got = outcomes(b.led, month)
    assert got[k] == "above" and len(got) == 6
    co.scored(cases[1], "below")
    assert outcomes(b.led, month)[co.life(cases[1]).cluster] == "below"


def test_3_5_the_estimate_counts_the_main_sample_only_and_a_handed_in_result_before_closing(monkeypatch):
    from evidentia import sealed
    b = town()
    _, month, _ = sampled(b)
    assert len(outcomes(b.led, month)) == 6
    monkeypatch.setattr(sealed, "score_of", lambda led, c: "below")
    assert set(outcomes(b.led, month).values()) == {"below"}
    monkeypatch.setattr(sealed, "score_of", lambda led, c: None)
    assert set(outcomes(b.led, month).values()) == {"running"}


# ---------- the blind subsample (7.Q6, 7.T18) ----------

class FakeLedger:
    def __init__(self, stratum, events):
        self.stratum, self.events = stratum, events

    def case_events(self, case_id):
        return [{"type": "CaseOpened", "payload": {"trigger_kind": "random_sample", "trigger_ref": "e:1"}}, *self.events]

    def get(self, ref):
        return {"payload": {"stratum": self.stratum}}


DOSSIER = {"c1_verdict": {"top": {"hypothesis_kind": "typology", "id": "t"}}, "agent_verdict": {"top": {
    "hypothesis_kind": "novel_legit", "id": "n"}}, "overrides": [{"id": "o"}], "top_hypothesis": "h",
    "amount_at_risk": 5, "indicator_table": [{"indicator_id": "i1", "state": "met", "coverage": "0.9",
                                              "explained_by": "-", "evidence": ["t:1"]}]}


def test_7_T18_a_blind_reviewer_cannot_get_the_conclusion_before_their_first_review():
    led = FakeLedger("blind:s2", [{"type": "DossierSubmitted", "payload": DOSSIER}])
    with pytest.raises(PermissionError, match="7.T18"):
        conclusion(led, "case:x", "u:1")
    seen = dossier_for(led, "case:x", "u:1")
    assert "c1_verdict" not in seen and "agent_verdict" not in seen and "overrides" not in seen
    assert "top_hypothesis" not in seen and seen["amount_at_risk"] == 5
    assert seen["indicator_table"] == [{"indicator_id": "i1", "coverage": "0.9", "evidence": ["t:1"]}]
    led.events.append({"type": "DossierReviewed", "actor": {"id": "u:1"}, "payload": {}})
    assert conclusion(led, "case:x", "u:1")["c1_verdict"]["top"]["hypothesis_kind"] == "typology"
    assert dossier_for(led, "case:x", "u:1") == DOSSIER
    with pytest.raises(PermissionError):
        conclusion(led, "case:x", "u:2")                    # someone else's review does not open it


def test_3_5_a_case_from_the_main_sample_is_not_blind():
    led = FakeLedger("s2", [{"type": "DossierSubmitted", "payload": DOSSIER}])
    assert not is_blind(led, "case:x")
    assert dossier_for(led, "case:x", "u:1") == DOSSIER
    assert conclusion(led, "case:x", "u:1")["overrides"] == [{"id": "o"}]
