"""Part 7 section 6 and part 9 section 3.3: a clearing that needs two people gets its second person from the
dossier, before anyone signs, and whether one comes says nothing about what the first person chose."""

from __future__ import annotations

from .test_dossier import Case


def risky() -> Case:
    """Challenge not run on a suspicious typology: clearing it needs two people (7 section 6)."""
    return Case()


def calm() -> Case:
    """The challenge ran and both verdicts agree on the typology: one person may clear it."""
    return Case(challenge_status="run")


def steps(c: Case) -> list[str]:
    return [h["step"] for h in c.b.led.life("case:1").history]


def test_7_6_a_risky_dossier_gets_a_second_person_before_anyone_signs():
    c = risky()                                                           # the case ticks once when it is built
    life = c.b.led.life("case:1")
    assert steps(c)[-2:] == ["S1", "U6"]                                  # drawn right after the first one
    assert len(life.assignees) == 2 and not life.signatures
    assert c.life.tick() == []                                            # two is enough: no third


def test_7_6_a_dossier_one_person_may_clear_keeps_one_person():
    c = calm()
    assert c.life.tick() == []
    assert len(c.b.led.life("case:1").assignees) == 1


def test_9_3_3_the_second_person_comes_whatever_the_first_one_chooses():
    drawn = []
    for outcome in ("suspicious_report", "not_suspicious", "monitor"):
        c = risky()
        c.life.tick()
        drawn.append(sorted(c.b.led.life("case:1").assignees))
        first = min(drawn[-1])
        c.life.decide(first, outcome, need="1" if outcome == "suspicious_report" else "2",
                      until_days=10 if outcome == "monitor" else None)
        c.life.tick()
    assert drawn[0] == drawn[1] == drawn[2] and len(drawn[0]) == 2


def test_9_3_3_a_calm_dossier_draws_nobody_after_a_clearing():
    c = calm()
    u = min(c.b.led.life("case:1").assignees)
    c.life.decide(u, "not_suspicious", need="1")
    c.life.tick()
    assert "U6" not in steps(c)


def test_7_6_a_risky_clearing_can_now_be_signed_by_two_people():
    c = risky()
    c.life.tick()
    a, b = sorted(c.b.led.life("case:1").assignees)
    c.life.decide(a, "not_suspicious", need="2")
    assert c.life.tick() == []                                            # one of two: waits
    c.life.decide(b, "not_suspicious", need="2")
    assert c.life.tick()[:1] == ["U4"]                                    # disposed by both
    assert c.b.led.life("case:1").disposition() == ("not_suspicious", [a, b])


def test_7_6_a_disposed_case_draws_nobody_for_the_clearing():
    """Once the case is disposed, the clearing is signed: a risky dossier with one person left draws nobody."""
    c = risky()
    life = c.b.led.life("case:1").clone()
    life.assignees = {min(life.assignees)}
    assert c.life.co._short_for_clearing(life)                            # not yet disposed: one more person
    life.counters["disposed"] = True
    assert not c.life.co._short_for_clearing(life)


def test_7_6_a_case_with_no_dossier_draws_nobody_for_the_clearing():
    """Without a dossier there is nothing to read the need from; the check says no rather than fail."""
    c = risky()
    life = c.b.led.life("case:1").clone()
    life.assignees = {min(life.assignees)}
    life.case_id = "case:none"
    assert not c.life.co._short_for_clearing(life)
