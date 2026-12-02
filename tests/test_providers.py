"""Which model may do which job (part 8 sections 1.2, 6, 6.1): the provider list of the policy in force, inside-only
jobs, and providers that keep or learn from data only on a synthetic ledger."""

import pytest

from evidentia.gate import Gate
from evidentia.providers import INSIDE_ONLY, Provider, Route, parse, route, usable

from .casekit import open_case
from .test_gate import PROVIDER, SYSTEM, Echoer, activate, key_of, world

GEMINI = {"provider.free.model": "gemini-x-flash", "provider.free.endpoint": "https://generativelanguage.example/v1",
          "provider.free.region": "us", "provider.free.retention_days": "55", "provider.free.trains_on_data": "true",
          "provider.free.contract_ref": "terms:free", "provider.free.roles": "investigator",
          "provider.free.synthetic_only": "true"}
OTHER = {k.replace(".test.", ".other."): v for k, v in PROVIDER.items()} | {"provider.other.model": "model-y"}


def act(values, version="policy:demo-2", change_kind="loosen", by=("u:cao", "u:long")):
    return {"policy_version": version, "values": values, "change_kind": change_kind, "activated_by": list(by)}


def names(rows):
    return [p.name for p in rows]


# ---------- reading the rows ----------

def test_6_a_row_is_read_from_the_flat_keys_of_the_policy():
    [p], bad = parse(PROVIDER | {"harm_high": "1", "provider.x": "y"})
    assert bad == []
    assert p == Provider("test", "model-x", "https://api.example.test/v1", "vn", 0, False, "contract:1",
                         frozenset({"investigator", "challenger"}))
    assert p.host == "api.example.test"


@pytest.mark.parametrize("field,value", [
    ("endpoint", "http://api.example.test/v1"), ("endpoint", "https:///v1"), ("roles", "investigator,sealed"),
    ("roles", ""), ("retention_days", "-1"), ("retention_days", "zero"), ("trains_on_data", "no"),
    ("synthetic_only", "yes"), ("color", "red")])
def test_6_a_row_that_cannot_be_read_is_dropped_never_guessed(field, value):
    rows, bad = parse(PROVIDER | {f"provider.test.{field}": value})
    assert rows == [] and bad == ["test"]


@pytest.mark.parametrize("field", ["model", "endpoint", "region", "retention_days", "trains_on_data", "contract_ref",
                                   "roles"])
def test_6_a_row_missing_a_field_is_dropped(field):
    rows, bad = parse({k: v for k, v in PROVIDER.items() if k != f"provider.test.{field}"})
    assert rows == [] and bad == ["test"]


# ---------- 8.D2, 8.D3, 8.T36 ----------

def test_6_a_provider_that_learns_or_keeps_data_is_dropped_unless_synthetic_only():
    for extra in ({"provider.test.trains_on_data": "true"}, {"provider.test.retention_days": "1"}):
        assert usable(act(PROVIDER | extra), "synthetic") == []
        assert names(usable(act(PROVIDER | extra | {"provider.test.synthetic_only": "true"}), "synthetic")) == ["test"]


def test_6_the_retention_limit_is_a_policy_value():
    kept = PROVIDER | {"provider.test.retention_days": "3"}
    assert usable(act(kept | {"provider_retention_max": "3"}), "real") != []
    assert usable(act(kept | {"provider_retention_max": "2"}), "real") == []
    assert usable(act(kept | {"provider_retention_max": "two"}), "real") == []      # unreadable: the default, 0


def test_8_T36_a_synthetic_only_row_on_a_real_ledger_is_as_if_it_were_not_there():
    both = GEMINI | PROVIDER
    assert names(usable(act(both), "synthetic")) == ["free", "test"]
    assert names(usable(act(both), "real")) == ["test"]
    assert route("investigator", "open", usable(act(both), "real"), inside=False).provider.name == "test"
    assert route("investigator", "open", usable(act(GEMINI), "real"), inside=True) == Route("inside")


@pytest.mark.parametrize("change", [{"change_kind": "neutral"}, {"change_kind": "tighten"}, {"by": ("u:cao",)},
                                    {"by": ("u:cao", "u:cao")}, {"version": "policy:2"}])
def test_8_D3_a_synthetic_only_row_needs_a_loosening_by_two_under_a_demo_version(change):
    assert names(usable(act(GEMINI), "synthetic")) == ["free"]
    assert usable(act(GEMINI, **change), "synthetic") == []
    assert names(usable(act(GEMINI | PROVIDER, **change), "synthetic")) == ["test"]   # the safe row still counts


def test_6_no_policy_no_provider():
    assert usable(None, "synthetic") == []


# ---------- section 1.2 ----------

def test_1_2_inside_only_jobs_never_go_out():
    rows = usable(act(PROVIDER | {"provider.test.roles": "investigator,challenger,triage"}), "synthetic")
    for role in sorted(INSIDE_ONLY) + ["unknown_job"]:
        assert route(role, "open", rows, inside=True) == Route("inside")
        assert route(role, "open", rows, inside=False) == Route(None, reason="no_inside_model")
    for role in ("investigator", "challenger", "triage"):
        assert route(role, "open", rows, inside=True).where == "outside"


def test_8_T27_a_sealed_case_with_no_inside_model_cannot_be_scored():
    rows = usable(act(PROVIDER), "synthetic")
    assert route("investigator", "sealed", rows, inside=True) == Route("inside")
    assert route("sealed", "sealed", rows, inside=False) == Route(None, reason="no_inside_model")


def test_1_2_a_job_no_listed_provider_takes_goes_inside_or_nowhere():
    rows = usable(act(PROVIDER | {"provider.test.roles": "challenger"}), "synthetic")
    assert route("investigator", "open", rows, inside=True) == Route("inside")
    assert route("investigator", "open", rows, inside=False) == Route(None, reason="no_model")
    assert route("challenger", "open", rows, inside=False).where == "outside"
    assert route("challenger", "open", rows, inside=True, inside_all=True) == Route("inside")


def test_6_the_first_listed_row_that_takes_the_role_is_chosen():
    rows = usable(act(OTHER | PROVIDER | {"provider.other.roles": "challenger"}), "synthetic")
    assert names(rows) == ["other", "test"]
    assert route("investigator", "open", rows, inside=False).provider.name == "test"
    assert route("challenger", "open", rows, inside=False).provider.name == "other"


# ---------- through the gate ----------

@pytest.fixture
def w():
    b, tb = world()
    out = Echoer()
    return b, tb, Gate(b.led, tb, key_of, out, inside=True), out


def test_8_T25_a_sealed_case_opens_no_outside_session(w):
    b, tb, g, out = w
    open_case(b, "case:9", ["acc:q1"], b.now(), b.now(), cid="ent:T", read_mode="sealed")
    assert g.open_session(session="s", case_id="case:9", role="investigator") == {"decision": "refused",
                                                                                  "code": "inside_only"}
    bare = Gate(b.led, tb, key_of, out)
    assert bare.open_session(session="s", case_id="case:9", role="sealed")["code"] == "no_inside_model"
    assert g.send(session="s", case_id="case:9", segments=[SYSTEM])["code"] == "no_session" and out.sent == []


def test_8_T26_a_reviewers_question_opens_no_session(w):
    _, _, g, out = w
    assert g.open_session(session="s", case_id="case:1", role="reviewer_question")["code"] == "inside_only"
    assert g.sessions == {} and out.sent == []


def test_8_D5_a_send_says_which_provider_and_model_and_the_transport_gets_the_row(w):
    _, _, g, out = w
    assert g.open_session(session="s", case_id="case:1", role="investigator") == {
        "decision": "opened", "provider": "test", "model": "model-x", "synthetic_only": False}
    got = g.send(session="s", case_id="case:1", segments=[SYSTEM])
    assert got["provider"] == "test" and got["model"] == "model-x"
    assert out.to[0].name == "test" and out.to[0].endpoint == "https://api.example.test/v1"
    assert g.open_session(session="s", case_id="case:1", role="investigator")["code"] == "session_exists"


def test_8_T18_a_provider_removed_mid_session_blocks_the_next_send(w):
    b, _, g, out = w
    g.open_session(session="s", case_id="case:1", role="investigator")
    assert g.send(session="s", case_id="case:1", segments=[SYSTEM])["decision"] == "sent"
    activate(b, "policy:2", **OTHER)
    assert g.send(session="s", case_id="case:1", segments=[SYSTEM]) == {"decision": "denied", "code": "provider_gone"}
    activate(b, "policy:3", **PROVIDER | OTHER)                    # back on the list: this session stays over
    assert g.send(session="s", case_id="case:1", segments=[SYSTEM])["code"] == "provider_gone"
    assert len(out.sent) == 1
    assert g.open_session(session="s2", case_id="case:1", role="investigator")["provider"] == "other"


def test_8_G5_a_row_changed_in_the_policy_is_another_row(w):
    b, _, g, out = w
    g.open_session(session="s", case_id="case:1", role="investigator")
    activate(b, "policy:2", **PROVIDER | {"provider.test.region": "sg"})
    assert g.send(session="s", case_id="case:1", segments=[SYSTEM])["code"] == "provider_gone" and out.sent == []


def test_8_T36_through_the_gate_a_free_tier_goes_only_on_a_synthetic_ledger(w, monkeypatch):
    b, _, g, out = w
    activate(b, "policy:demo-2", "loosen", ("u:cao", "u:long"), **GEMINI)
    assert g.open_session(session="s", case_id="case:1", role="investigator")["synthetic_only"] is True
    assert g.send(session="s", case_id="case:1", segments=[SYSTEM])["model"] == "gemini-x-flash"
    monkeypatch.setattr(b.led, "ledger_kind", "real")
    assert g.send(session="s", case_id="case:1", segments=[SYSTEM])["code"] == "provider_gone"
    assert g.open_session(session="s2", case_id="case:1", role="investigator")["code"] == "inside_only"
    assert len(out.sent) == 1


def test_8_G8_a_broken_gate_shuts_and_raises_an_alarm(w, monkeypatch):
    _, _, g, out = w
    g.open_session(session="s", case_id="case:1", role="investigator")

    def broken(*a, **k):
        raise RuntimeError("bug")
    monkeypatch.setattr(g, "build", broken)
    assert g.send(session="s", case_id="case:1", segments=[SYSTEM]) == {"decision": "denied", "code": "gate_error"}
    assert g.alarms == ["gate_error"] and out.sent == []
