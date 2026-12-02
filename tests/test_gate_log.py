"""The gate log (part 8 section 5): one line per send, written first, no content, tied to the case only by its key."""

import json
import re

import pytest

from evidentia.canon import canonical, content_hash, fmt_time, sha256_hex
from evidentia.detect import offset_time
from evidentia.gate import ECHO, Echo, Gate, Segment, Value
from evidentia.gatelog import AUDIT, GENESIS, GateLog, cross_check, dec_refs
from evidentia.keys import KeyGone
from evidentia.templates import TEMPLATES

from .test_gate import PROVIDER, SYSTEM, AutoGate, Echoer, activate, first_event, flow, world

LINE_KEYS = {"seq", "at", "channel", "destination", "policy_version", "template_versions", "segments", "content_hmac",
             "bytes", "tokens", "scanner", "decision", "prev_hash"}


class Keys:
    """Case keys that can be destroyed, as the key store does."""

    def __init__(self):
        self.gone = set()

    def __call__(self, case_id):
        if case_id in self.gone:
            raise KeyGone(case_id)
        return b"key|" + case_id.encode()


@pytest.fixture
def w():
    b, tb = world()
    out, keys = Echoer(), Keys()
    return b, tb, AutoGate(b.led, tb, keys, out), out, keys


def lines(g):
    return g.log.lines(AUDIT)


def flows(g, case_id="case:1"):
    return sum(1 for _, (rt, _) in g.rows_of(case_id).items() if rt == "R_flow")


def model_call(tb, case_id, gate_seq, prompt_hmac):
    """The AgentStepRecorded{model_call} the coordinator writes after a send (8.L4)."""
    base = dict(next(s for s in tb.steps(case_id) if s["tool"] != "model_call"))
    base = {k: v for k, v in base.items() if not k.startswith("_")}
    base |= {"step_id": "step:mc" + content_hash([case_id, gate_seq])[:24], "tool": "model_call", "tokens_in": 10,
             "tokens_out": 3, "prompt_hmac": prompt_hmac, "gate_seq": gate_seq}
    tb._record(base, "agent:inv")


# ---------- the line ----------

def test_8_L2_a_line_has_the_set_fields_and_keeps_no_content(w):
    b, _, g, out, _ = w
    got = g.send(session="s1", case_id="case:1", segments=[SYSTEM, flow(g)])
    assert out.sent == [got["text"]]
    [ln] = lines(g)
    assert set(ln) == LINE_KEYS
    assert ln["seq"] == got["gate_seq"] == 1 and ln["decision"] == "sent" and ln["scanner"] == "pass"
    assert ln["channel"] == "model_projection" and ln["destination"] == "test/model-x"
    assert ln["template_versions"] == ["rows.flow@1", "system.investigate@1"]
    assert ln["bytes"] == len(got["text"].encode()) and ln["tokens"] == (ln["bytes"] + 3) // 4
    assert ln["content_hmac"] == got["prompt_hmac"] and ln["prev_hash"] == GENESIS
    assert [s["kind"] for s in ln["segments"]] == ["system", "rows"]
    body = json.dumps(ln, ensure_ascii=False)
    _, parts = g.build("case:1", g.sessions["s1"], [SYSTEM, flow(g)])
    values = [p.text for p in parts if p.where == "value" and len(p.text) >= 4 and p.text != "missing"]
    assert len(values) >= 3 and not [v for v in values if v in body]   # no alias, no scaled amount
    assert TEMPLATES["system.investigate"].text[:40] not in body       # no template text either
    assert not re.search(r"acc:|party:|case:|\bev_[0-9a-z]", body)
    assert ln["at"] == fmt_time(offset_time(b.led, b.led.head()["ledger_offset"]))


def test_8_L3_the_hmacs_are_keyed_by_the_case_not_a_plain_hash(w):
    _, _, g, _, _ = w
    a = g.send(session="s1", case_id="case:1", segments=[SYSTEM])
    c = g.send(session="s2", case_id="case:2", segments=[SYSTEM])
    l1, l2 = lines(g)
    assert a["text"] == c["text"]                            # one template, one text
    assert l1["content_hmac"] != l2["content_hmac"]          # two keys, two HMACs
    assert l1["content_hmac"] != sha256_hex(a["text"].encode())
    assert l1["segments"][0]["content_hmac"] != l2["segments"][0]["content_hmac"]


def test_8_L1_the_same_refs_never_seal_the_same_and_open_only_with_their_key(w):
    _, _, g, _, keys = w
    seg = flow(g)
    g.send(session="s1", case_id="case:1", segments=[seg])
    g.send(session="s1", case_id="case:1", segments=[seg])
    l1, l2 = lines(g)
    a, c = l1["segments"][0]["refs_enc"], l2["segments"][0]["refs_enc"]
    assert a[:24] != c[:24] and a[24:-32] != c[24:-32]      # its own nonce, so its own ciphertext
    refs = dec_refs(keys("case:1"), 1, 0, l1["segments"][0]["refs_enc"])
    assert refs == {"template_id": "rows.flow", "values": [[v.kind, v.ref, v.column] for v in seg.values]}
    with pytest.raises(Exception):  # noqa: B017 - AES-GCM refuses the other case's key
        dec_refs(keys("case:2"), 1, 0, l1["segments"][0]["refs_enc"])
    with pytest.raises(Exception):  # noqa: B017 - and the refs of another line or segment
        dec_refs(keys("case:1"), 2, 0, l1["segments"][0]["refs_enc"])


def test_8_L2_an_echo_is_only_an_hmac_with_its_turn(w):
    _, _, g, _, keys = w
    g.send(session="s1", case_id="case:1", segments=[SYSTEM])
    g.send(session="s1", case_id="case:1", segments=[SYSTEM, Echo(0)])
    ln = lines(g)[1]
    echo = ln["segments"][1]
    assert echo["kind"] == ECHO and len(echo["content_hmac"]) == 64
    assert dec_refs(keys("case:1"), 2, 1, echo["refs_enc"]) == {"turn": 0}
    assert ln["template_versions"] == ["system.investigate@1"]
    assert g.audit(ln, ["case:1"]) == {"case_id": "case:1", "matched": 1, "echo": 1, "mismatch": [], "not_built": []}


# ---------- written first (8.G6) ----------

class BrokenLog(GateLog):
    def append(self, line):
        raise OSError("disk full")


def test_8_T19_a_log_that_cannot_be_written_sends_nothing(w):
    b, tb, _, _, keys = w
    out = Echoer()
    g = AutoGate(b.led, tb, keys, out, log=BrokenLog())
    got = g.send(session="s1", case_id="case:1", segments=[SYSTEM, flow(g)])
    assert got == {"decision": "denied", "code": "log_failed"} and out.sent == []
    assert g.alarms == ["log_failed"] and g.sessions["s1"].replies == []
    g.send(session="s2", case_id="case:1", segments=[Segment("system.free")])     # a denial it cannot log
    assert g.alarms == ["log_failed", "log_failed"]


def test_8_G6_the_line_is_in_the_log_before_the_transport_is_called(w):
    b, tb, _, _, keys = w
    seen = []
    g = AutoGate(b.led, tb, keys, lambda text, _, **__: seen.append(len(g.log.lines(AUDIT))) or "ok")
    g.send(session="s1", case_id="case:1", segments=[SYSTEM])
    g.send(session="s1", case_id="case:1", segments=[SYSTEM])
    assert seen == [1, 2]


def test_8_G6_a_destroyed_case_key_leaves_no_line_and_sends_nothing(w):
    _, _, g, out, keys = w
    keys.gone.add("case:1")
    got = g.send(session="s1", case_id="case:1", segments=[SYSTEM])
    assert got["decision"] == "denied" and out.sent == [] and lines(g) == []


# ---------- denials (8.L5) ----------

def test_8_L5_a_denied_send_is_logged_with_why(w):
    b, _, g, out, _ = w
    party = first_event(b, "PartyRegistered", party_id="party:Nguyễn Văn An")["id"]
    g.send(session="s1", case_id="case:1", segments=[Segment("policy.name", (Value("enum", party, "display_name"),))])
    g.send(session="s2", case_id="case:1", segments=[SYSTEM, flow(g)])
    g.send(session="s2", case_id="case:2", segments=[SYSTEM])
    l1, l2, l3 = lines(g)
    assert l1["decision"] == {"denied": "text_value"} and l1["scanner"] == "not_run"
    assert l1["content_hmac"] is None and l1["bytes"] == 0 and l1["segments"][0]["content_hmac"] is None
    assert l2["decision"] == "sent"
    assert l3["decision"] == {"denied": "session_of_another_case"}
    assert [ln["seq"] for ln in lines(g)] == [1, 2, 3] and len(out.sent) == 1


def test_8_L5_a_scanner_block_is_logged_with_its_code_and_the_hmac_of_what_was_built(w):
    _, _, g, _, _ = w
    g.transport = lambda text, _, **__: "call 0901112223"
    g.send(session="s1", case_id="case:1", segments=[SYSTEM])
    g.send(session="s1", case_id="case:1", segments=[SYSTEM, Echo(0)])
    ln = lines(g)[1]
    assert ln["scanner"] == {"block": "echo_shape_phone"} and ln["decision"] == {"denied": "echo_shape_phone"}
    assert ln["content_hmac"] is not None and ln["bytes"] > 0


def test_8_L5_a_send_with_no_session_is_logged_too(w):
    b, tb, _, _, keys = w
    g = Gate(b.led, tb, keys, Echoer())
    assert g.send(session="s1", case_id="case:1", segments=[SYSTEM])["code"] == "no_session"
    [ln] = lines(g)
    assert ln["scanner"] == "not_run" and ln["decision"] == {"denied": "no_session"} and ln["destination"] == "none"


def test_8_G6_a_provider_that_fails_after_the_line_was_written_is_an_infra_error(w):
    _, _, g, _, _ = w

    def down(text, provider, **_):
        raise ConnectionError("reset")
    g.transport = down
    got = g.send(session="s1", case_id="case:1", segments=[SYSTEM])
    assert {k: got[k] for k in ("decision", "code", "error_class", "gate_seq", "tokens_out")} == {
        "decision": "failed", "code": "provider_error", "error_class": "infra", "gate_seq": 1, "tokens_out": 0}
    assert got["prompt_hmac"] == lines(g)[0]["content_hmac"] and "text" not in got and "reply" not in got
    [ln] = lines(g)
    assert ln["decision"] == "sent" and ln["bytes"] == len(TEMPLATES["system.investigate"].text)
    assert g.sessions["s1"].replies == [] and g.sessions["s1"].denials == 0


def test_8_L2_size_is_counted_in_bytes(w):
    _, _, g, _, _ = w
    g.transport = lambda text, _, **__: "đã xem xong"
    g.send(session="s1", case_id="case:1", segments=[SYSTEM])
    g.send(session="s1", case_id="case:1", segments=[Echo(0)])
    ln = lines(g)[1]
    assert ln["bytes"] == len("đã xem xong".encode()) == 13 and ln["tokens"] == 4


def test_8_T29_five_denials_stop_the_session_with_an_alarm(w):
    _, _, g, out, _ = w
    bad = [Segment("system.free")]
    for i in range(4):
        assert g.send(session="s1", case_id="case:1", segments=bad)["code"] == "unknown_template"
        assert not g.sessions["s1"].stopped, i
    assert "session_stopped" not in g.alarms
    g.send(session="s1", case_id="case:1", segments=bad)
    assert g.sessions["s1"].stopped and g.alarms.count("session_stopped") == 1
    assert g.send(session="s1", case_id="case:1", segments=[SYSTEM]) == {"decision": "denied",
                                                                         "code": "session_stopped"}
    assert g.alarms.count("session_stopped") == 1 and out.sent == []
    assert g.send(session="s2", case_id="case:1", segments=[SYSTEM])["decision"] == "sent"     # only that session
    assert [ln["decision"] for ln in lines(g)][-2:] == [{"denied": "session_stopped"}, "sent"]


def test_8_L5_the_limit_is_read_from_the_policy_in_force(w):
    b, _, g, _, _ = w
    activate(b, "policy:7", gate_denials=2, **PROVIDER)
    for _ in range(2):
        g.send(session="s1", case_id="case:1", segments=[Segment("system.free")])
    assert g.sessions["s1"].stopped
    assert lines(g)[0]["policy_version"] == "policy:7"


# ---------- the audit ----------

def test_8_L6_only_the_audit_role_reads_the_log(w):
    _, _, g, _, _ = w
    g.send(session="s1", case_id="case:1", segments=[SYSTEM])
    for role in ("investigator", "reviewer", "agent", ""):
        with pytest.raises(PermissionError):
            g.log.lines(role)
    assert len(g.log.lines(AUDIT)) == 1


def test_8_T20_a_hundred_sends_rebuild_from_the_ledger_and_every_hmac_matches(w):
    b, _, g, out, _ = w
    pol_ref = activate(b, harm_high=10**9, **PROVIDER)["id"]
    party = first_event(b, "PartyRegistered", party_id="party:Nguyễn Văn An")["id"]
    n1 = flows(g, "case:1")
    assert n1 >= 3
    expect = {}
    for i in range(100):
        case = "case:1" if i % 4 else "case:2"
        segs = [SYSTEM, flow(g, case, i % n1)] if case == "case:1" else [SYSTEM]
        if case == "case:1" and i % 3 == 0:
            segs.append(Segment("policy.name", (Value("enum", pol_ref, "values.harm_high"),)))
        if case == "case:1" and i % 5 == 0:
            segs.append(Segment("returns.check", (Value("enum", party, "party_kind"), Value("alias", party,
                                                                                            "party_id"))))
        got = g.send(session=f"{case}-{i // 10}", case_id=case, segments=segs)
        assert got["decision"] == "sent", got
        expect[got["gate_seq"]] = (case, len(segs))
    assert len(out.sent) == 100
    for ln in lines(g):
        case, n = expect[ln["seq"]]
        got = g.audit(ln, ["case:2", "case:1"])
        assert got == {"case_id": case, "matched": n, "echo": 0, "mismatch": [], "not_built": []}


def test_8_T20_a_line_whose_hmac_was_changed_does_not_match(w):
    _, _, g, _, _ = w
    g.send(session="s1", case_id="case:1", segments=[SYSTEM, flow(g)])
    ln = lines(g)[0]
    ln["segments"][1]["content_hmac"] = "0" * 64
    assert g.audit(ln, ["case:1"])["mismatch"] == [1]


def test_8_T20_a_denied_send_has_nothing_to_rebuild(w):
    _, _, g, _, _ = w
    g.send(session="s1", case_id="case:1", segments=[SYSTEM, Segment("system.free")])
    got = g.audit(lines(g)[0], ["case:1"])
    assert got["not_built"] == [0, 1] and got["matched"] == 0


def test_8_T21_a_deleted_line_breaks_the_chain_and_the_cross_check_shows_it(w):
    b, tb, g, _, _ = w
    for i in range(4):
        got = g.send(session="s1", case_id="case:1", segments=[SYSTEM, flow(g, "case:1", i % flows(g))])
        model_call(tb, "case:1", got["gate_seq"], got["prompt_hmac"])
    assert g.log.verify()
    assert cross_check(b.led, g.log) == {"missing_in_log": [], "missing_in_ledger": [], "mismatch": []}
    with g.log.db:
        g.log.db.execute("DELETE FROM gate_log WHERE seq = 2")
    assert not g.log.verify()
    assert cross_check(b.led, g.log)["missing_in_log"] == [2]


def test_8_T21_the_last_line_deleted_still_shows_in_the_cross_check(w):
    b, tb, g, _, _ = w
    for i in range(3):
        got = g.send(session="s1", case_id="case:1", segments=[SYSTEM, flow(g, "case:1", i % flows(g))])
        model_call(tb, "case:1", got["gate_seq"], got["prompt_hmac"])
    with g.log.db:
        g.log.db.execute("DELETE FROM gate_log WHERE seq = 3")
    assert g.log.verify()                                    # the chain alone cannot see a cut tail
    assert cross_check(b.led, g.log)["missing_in_log"] == [3]


def test_8_L4_a_send_with_no_step_or_a_step_with_another_hmac_shows_in_the_cross_check(w):
    b, tb, g, _, _ = w
    a = g.send(session="s1", case_id="case:1", segments=[SYSTEM])
    g.send(session="s1", case_id="case:1", segments=[SYSTEM, flow(g)])
    g.send(session="s1", case_id="case:1", segments=[Segment("system.free")])      # denied: needs no step
    model_call(tb, "case:1", a["gate_seq"], "f" * 64)
    assert cross_check(b.led, g.log) == {"missing_in_log": [], "missing_in_ledger": [2], "mismatch": [1]}


def test_8_T21_an_edited_line_or_a_reordered_line_breaks_the_chain(w):
    _, _, g, _, _ = w
    for _ in range(3):
        g.send(session="s1", case_id="case:1", segments=[SYSTEM])
    body = g.log.db.execute("SELECT line FROM gate_log WHERE seq = 2").fetchone()[0]
    with g.log.db:
        g.log.db.execute("UPDATE gate_log SET line = ? WHERE seq = 2", (body.replace('"sent"', '"lost"'),))
    assert not g.log.verify()
    with g.log.db:
        g.log.db.execute("UPDATE gate_log SET line = ? WHERE seq = 2", (body,))
    assert g.log.verify()
    h3 = g.log.db.execute("SELECT hash FROM gate_log WHERE seq = 3").fetchone()[0]
    with g.log.db:
        g.log.db.execute("UPDATE gate_log SET hash = ? WHERE seq = 3", ("0" * 64,))
    assert not g.log.verify()
    with g.log.db:
        g.log.db.execute("UPDATE gate_log SET hash = ? WHERE seq = 3", (h3,))
        g.log.db.execute("UPDATE gate_log SET seq = 9 WHERE seq = 3")
    assert not g.log.verify()


def test_8_T21_a_line_hung_on_the_wrong_link_breaks_the_chain_even_with_its_hash_redone(w):
    _, _, g, _, _ = w
    for _ in range(2):
        g.send(session="s1", case_id="case:1", segments=[SYSTEM])
    line = lines(g)[1] | {"prev_hash": GENESIS}
    body = canonical(line)
    with g.log.db:
        g.log.db.execute("UPDATE gate_log SET line = ?, hash = ? WHERE seq = 2",
                         (body.decode(), sha256_hex(bytes.fromhex(g.log.db.execute(
                             "SELECT hash FROM gate_log WHERE seq = 1").fetchone()[0]), body)))
    assert not g.log.verify()


def test_8_T22_a_destroyed_case_key_unties_the_line_and_the_chain_still_checks(w):
    _, _, g, _, keys = w
    g.send(session="s1", case_id="case:1", segments=[SYSTEM, flow(g)])
    g.send(session="s2", case_id="case:2", segments=[SYSTEM])
    l1, l2 = lines(g)
    assert g.audit(l1, ["case:1", "case:2"])["case_id"] == "case:1"
    assert g.audit(l1, ["case:2"]) == {"case_id": None}       # the other key opens nothing
    keys.gone.add("case:1")
    assert g.audit(l1, ["case:1", "case:2"]) == {"case_id": None}
    assert g.audit(l2, ["case:1", "case:2"])["case_id"] == "case:2"
    assert g.log.verify()


# ---------- the log itself ----------

def test_the_log_keeps_its_chain_across_a_reopen(tmp_path):
    path = str(tmp_path / "gate.sqlite")
    log = GateLog(path)
    log.append({"seq": 1, "decision": "sent"})
    log.db.close()
    log = GateLog(path)
    assert log.next_seq() == 2 and log.verify()
    log.append({"seq": 2, "decision": "sent"})
    assert log.verify() and [ln["seq"] for ln in log.lines(AUDIT)] == [1, 2]


def test_the_log_takes_only_the_next_seq():
    log = GateLog()
    with pytest.raises(ValueError):
        log.append({"seq": 2})
    log.append({"seq": 1})
    with pytest.raises(ValueError):
        log.append({"seq": 1})
    assert log.lines(AUDIT)[0]["prev_hash"] == GENESIS and log.head() != GENESIS
