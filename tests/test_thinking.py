"""Thinking blocks in assistant_echo (part 8 section 2.1): back to the same model, same session, byte for byte, or not
at all."""

import json
import random

import pytest

from evidentia.canon import hmac_hex
from evidentia.gate import Block, Echo, Reply
from evidentia.gatelog import AUDIT, dec_refs

from .test_gate import PROVIDER, SYSTEM, AutoGate, activate, key_of, world

RNG = random.Random(832)


def opaque(n):
    return Block("opaque", bytes(RNG.randrange(256) for _ in range(n)))


def readable(text):
    return Block("readable", text.encode())


class Thinker:
    """A provider that thinks: each reply comes with the blocks queued for it, and it keeps what it got back."""

    def __init__(self, *turns):
        self.turns, self.got, self.sent = list(turns), [], []

    def __call__(self, text, provider, thinking=(), messages=()):
        self.sent.append(text)
        self.got.append(thinking)
        blocks = self.turns.pop(0) if self.turns else ()
        return Reply(f"answer {len(self.sent)}", tuple(blocks))


@pytest.fixture
def w():
    b, tb = world()
    return b, tb


def gate(w, *turns):
    b, tb = w
    t = Thinker(*turns)
    return AutoGate(b.led, tb, key_of, t), t


def go(g, *segs, session="s"):
    return g.send(session=session, case_id="case:1", segments=list(segs))


# ---------- 8.E1, 8.T32 ----------

def test_8_T32_thinking_goes_back_byte_for_byte_in_order(w):
    t0 = [readable("Kiểm dòng tiền vào trước."), opaque(300), opaque(17)]
    t1 = [opaque(5)]
    g, t = gate(w, t0, t1, [])
    go(g, SYSTEM)
    go(g, SYSTEM, Echo(0))
    assert t.got[1] == tuple((0, b) for b in t0)
    go(g, SYSTEM, Echo(0), Echo(1))
    assert t.got[2] == tuple((0, b) for b in t0) + ((1, t1[0]),)
    assert all(x[1].data == y.data for x, y in zip(t.got[2], t0 + t1, strict=True))


def test_8_E1_echoes_go_in_order_each_turn_once(w):
    g, t = gate(w, [opaque(4)], [opaque(4)])
    go(g, SYSTEM)
    go(g, SYSTEM)
    assert go(g, Echo(1), Echo(0)) == {"decision": "denied", "code": "echo_order"}
    assert go(g, Echo(0), Echo(0)) == {"decision": "denied", "code": "echo_order"}
    assert go(g, Echo(0), Echo(1))["decision"] == "sent"
    assert len(t.sent) == 3


def test_a_plain_reply_has_no_thinking(w):
    b, tb = w
    g = AutoGate(b.led, tb, key_of, lambda text, provider, **_: "plain")
    go(g, SYSTEM)
    assert g.sessions["s"].replies == [Reply("plain")] and g.sessions["s"].marks == [()]
    assert go(g, Echo(0))["text"] == "plain"


# ---------- 8.E2, 8.T33 ----------

def tamper(g, turn, j, data):
    s = g.sessions["s"]
    r = s.replies[turn]
    blocks = list(r.thinking)
    blocks[j] = Block(blocks[j].kind, data)
    s.replies[turn] = Reply(r.text, tuple(blocks))


@pytest.mark.parametrize("j", [0, 1])
def test_8_T33_one_wrong_byte_in_a_block_is_blocked(w, j):
    sig = opaque(64)
    g, t = gate(w, [readable("Xem kỳ trả lãi."), sig])
    go(g, SYSTEM)
    data = g.sessions["s"].replies[0].thinking[j].data
    tamper(g, 0, j, data[:-1] + bytes([data[-1] ^ 1]))
    assert go(g, SYSTEM, Echo(0)) == {"decision": "denied", "code": "echo_thinking_changed"}
    assert g.alarms == ["echo_thinking_changed"] and g.sessions["s"].inside and len(t.sent) == 1
    assert not g.inside_all


def test_8_T33_a_block_moved_to_another_place_is_blocked(w):
    g, _ = gate(w, [Block("opaque", b"sig", "1:signature")])
    go(g, SYSTEM)
    s = g.sessions["s"]
    s.replies[0] = Reply(s.replies[0].text, (Block("opaque", b"sig", "0:signature"),))
    assert go(g, Echo(0))["code"] == "echo_thinking_changed"


def test_8_T33_a_block_whose_kind_was_changed_is_blocked(w):
    g, _ = gate(w, [opaque(8)])
    go(g, SYSTEM)
    s = g.sessions["s"]
    s.replies[0] = Reply(s.replies[0].text, (Block("readable", s.replies[0].thinking[0].data),))
    assert go(g, Echo(0))["code"] == "echo_thinking_changed"


def test_8_E2_opaque_blocks_of_a_turn_are_within_the_policy_size(w):
    b, _ = w
    activate(b, "policy:2", echo_opaque_max_bytes=100, **PROVIDER)
    g, t = gate(w, [opaque(60), readable("x" * 500), opaque(40)], [opaque(60)], [opaque(60), opaque(41)])
    go(g, SYSTEM)
    go(g, SYSTEM)
    go(g, SYSTEM)
    assert go(g, Echo(0), Echo(1))["decision"] == "sent"        # 100 in turn 0, 60 in turn 1: per turn, not per send
    assert go(g, Echo(2)) == {"decision": "denied", "code": "echo_opaque_too_big"}
    assert g.sessions["s"].inside and len(t.sent) == 4


def test_8_E2_the_default_size_is_64_kb(w):
    g, _ = gate(w, [opaque(64 * 1024)], [opaque(64 * 1024 + 1)])
    go(g, SYSTEM)
    go(g, SYSTEM)
    assert go(g, Echo(0))["decision"] == "sent"
    assert go(g, Echo(1))["code"] == "echo_opaque_too_big"


# ---------- 8.E3, 8.T34 ----------

@pytest.mark.parametrize("text,code", [
    ("Tài khoản 1234567890123 nhận nhiều nhất.", "thinking_echo_shape_account_number"),
    ("Chủ tài khoản là Nguyễn Văn An.", "thinking_secret_in_echo"),
    ("Gọi 0912345678.", "thinking_secret_in_echo")])
def test_8_T34_readable_thinking_with_a_real_value_drops_the_echo_and_goes_inside(w, text, code):
    block = readable(text)
    g, t = gate(w, [block])
    go(g, SYSTEM)
    assert go(g, SYSTEM, Echo(0)) == {"decision": "denied", "code": code}
    s = g.sessions["s"]
    assert s.inside and s.replies[0].thinking == (block,)       # not cut, not mended
    assert go(g, SYSTEM)["code"] == "inside_only"
    assert not g.inside_all and g.alarms == []
    assert go(g, SYSTEM, session="other")["decision"] == "sent"  # only that session
    assert len(t.sent) == 2


def test_8_E2_readable_thinking_that_is_not_text_is_blocked(w):
    g, _ = gate(w, [Block("readable", b"\xff\xfe")])
    go(g, SYSTEM)
    assert go(g, Echo(0))["code"] == "echo_thinking_unreadable" and g.sessions["s"].inside


def test_8_E2_an_opaque_block_is_not_read(w):
    g, _ = gate(w, [Block("opaque", b"0912345678 Nguyen Van An")])
    go(g, SYSTEM)
    assert go(g, Echo(0))["decision"] == "sent"


# ---------- 8.E4 ----------

def test_8_E4_each_block_is_a_log_segment_with_an_hmac_and_a_size(w):
    blocks = [readable("Đếm người nạp mới mỗi tuần."), opaque(33)]
    g, _ = gate(w, blocks)
    go(g, SYSTEM)
    got = go(g, SYSTEM, Echo(0))
    ln = g.log.lines(AUDIT)[1]
    kinds = [sg["kind"] for sg in ln["segments"]]
    assert kinds == ["system", "assistant_echo", "echo_thinking", "echo_thinking"]
    key = key_of("case:1")
    for i, b in enumerate(blocks, 2):
        sg = ln["segments"][i]
        assert sg["content_hmac"] == hmac_hex(key, b.data) and sg["bytes"] == len(b.data)
        assert dec_refs(key, 2, i, sg["refs_enc"]) == {"turn": 0, "block": i - 2}
    assert ln["bytes"] == len(got["text"].encode()) + sum(len(b.data) for b in blocks)
    body = json.dumps(ln, ensure_ascii=False)
    assert "Đếm người" not in body and blocks[1].data.hex() not in body
    assert g.audit(ln, ["case:1"]) == {"case_id": "case:1", "matched": 1, "echo": 3, "mismatch": [], "not_built": []}


def test_8_E4_a_blocked_block_is_logged_too(w):
    g, _ = gate(w, [readable("Số 1234567890123.")])
    go(g, SYSTEM)
    go(g, Echo(0))
    ln = g.log.lines(AUDIT)[1]
    assert ln["decision"] == {"denied": "thinking_echo_shape_account_number"}
    assert ln["scanner"] == {"block": "thinking_echo_shape_account_number"}
    assert [sg["kind"] for sg in ln["segments"]] == ["assistant_echo", "echo_thinking"]


# ---------- 8.E5, 8.T35 ----------

def test_8_T35_a_new_session_starts_with_no_thinking(w):
    g, t = gate(w, [opaque(9)], [opaque(9)])
    go(g, SYSTEM)
    assert go(g, Echo(0), session="s2") == {"decision": "denied", "code": "unknown_turn"}
    go(g, SYSTEM, session="s2")
    assert t.got[-1] == ()
    go(g, Echo(0), session="s2")
    mine, theirs = g.sessions["s2"].replies[0].thinking[0], g.sessions["s"].replies[0].thinking[0]
    assert t.got[-1] == ((0, mine),) and mine != theirs


def test_8_T35_a_new_model_means_a_new_session_and_the_old_one_is_over(w):
    b, _ = w
    g, t = gate(w, [opaque(9)])
    go(g, SYSTEM)
    activate(b, "policy:2", **PROVIDER | {"provider.test.model": "model-z"})
    assert go(g, SYSTEM, Echo(0))["code"] == "provider_gone"
    assert go(g, SYSTEM, session="s3")["model"] == "model-z" and t.got[-1] == ()


# ---------- 8.E6 ----------

def test_8_E6_the_thinking_never_leaves_the_gate_in_what_it_returns(w):
    sig = opaque(40)
    g, _ = gate(w, [readable("Suy nghĩ riêng."), sig])
    got = go(g, SYSTEM)
    assert set(got) == {"decision", "text", "reply", "gate_seq", "prompt_hmac", "reply_hmac", "provider", "model",
                        "tokens_in", "tokens_out"}
    assert got["reply"] == "answer 1" and "Suy nghĩ" not in repr(got) and sig.data.hex() not in repr(got)
    later = go(g, SYSTEM, Echo(0))
    assert "Suy nghĩ" not in later["text"]                       # it rides beside the prompt, never inside it
