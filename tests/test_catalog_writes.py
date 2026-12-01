"""Tests generated from the catalogue for all 64 events: 1.T1-1.T5 (part 1 section 10)."""

import pytest

from evidentia.catalog import ACTOR_KINDS, load_catalog, pulls_compartment
from evidentia.ledger import Identity, Submission, WriteRejected

from .support import expected_for, minimal_submission, new_ledger

CAT = load_catalog()
EVENTS = sorted(CAT.events)


def test_catalogue_has_64_events_and_every_field_is_labelled():
    assert len(CAT.events) == 64
    for e in CAT.events.values():
        for f in e.fields.values():
            assert 0 <= f.s <= 3 and 0 <= f.t <= 3 and f.author in {"system", "external", "agent", "human"}


@pytest.mark.parametrize("name", EVENTS)
def test_T4_compartment_pulling_refs_need_a_compartment_rule(name):
    e = CAT.events[name]
    if any(pulls_compartment(f.type, CAT.no_pull) for f in e.fields.values()):
        assert e.compart != "none"


@pytest.mark.parametrize("name", EVENTS)
def test_T1_minimal_record_writes(name):
    led = new_ledger(CAT)
    sub, who = minimal_submission(led, CAT.events[name])
    r = led.append([sub], who, expected_for(sub))
    assert r[0]["ledger_offset"] >= 1


@pytest.mark.parametrize("name", EVENTS)
def test_T1_missing_required_or_unknown_field_is_W1(name):
    spec = CAT.events[name]
    led = new_ledger(CAT)
    sub, who = minimal_submission(led, spec)
    for f in [f for f in spec.fields.values() if f.required]:
        p = dict(sub.payload)
        del p[f.name]
        with pytest.raises(WriteRejected) as e:
            led.append([Submission(**{**sub.__dict__, "payload": p})], who, expected_for(sub))
        assert e.value.code == "W1"
    p = dict(sub.payload, zz_unknown="x")
    with pytest.raises(WriteRejected) as e:
        led.append([Submission(**{**sub.__dict__, "payload": p})], who, expected_for(sub))
    assert e.value.code == "W1"


@pytest.mark.parametrize("name", EVENTS)
def test_T2_actor_kind_outside_by_is_W3(name):
    spec = CAT.events[name]
    led = new_ledger(CAT)
    sub, _ = minimal_submission(led, spec)
    for kind in sorted(ACTOR_KINDS - set(spec.by)):
        with pytest.raises(WriteRejected) as e:
            led.append([sub], Identity(kind, f"{kind}:1", f"sys-{kind}"), expected_for(sub))
        assert e.value.code == "W3"


@pytest.mark.parametrize("name", EVENTS)
def test_T3_labels_are_computed_from_present_fields(name):
    spec = CAT.events[name]
    led = new_ledger(CAT)
    sub, who = minimal_submission(led, spec)
    off = led.append([sub], who, expected_for(sub))[0]["ledger_offset"]
    ev = led.scan(off, off)[0]
    present = [f for f in spec.fields.values() if sub.payload.get(f.name) is not None]
    assert ev["sensitivity"] == f"S{max(f.s for f in present)}"
    assert ev["share_tier"] == f"T{max(f.t for f in present)}"


@pytest.mark.parametrize("name", [n for n in EVENTS if "inferred" in CAT.events[n].assertions])
def test_T5_inferred_without_derived_from_is_W4(name):
    led = new_ledger(CAT)
    sub, who = minimal_submission(led, CAT.events[name])
    sub.derived_from = []
    with pytest.raises(WriteRejected) as e:
        led.append([sub], who, expected_for(sub))
    assert e.value.code == "W4"


@pytest.mark.parametrize("name", [n for n in EVENTS if CAT.events[n].conf in (None, "none")])
def test_T5_confidence_where_catalogue_forbids_is_W6(name):
    led = new_ledger(CAT)
    sub, who = minimal_submission(led, CAT.events[name])
    sub.confidence = "0.7"
    with pytest.raises(WriteRejected) as e:
        led.append([sub], who, expected_for(sub))
    assert e.value.code == "W6"
