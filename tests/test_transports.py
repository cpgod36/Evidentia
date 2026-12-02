"""Transports (part 8 section 6): Gemini over HTTPS to the provider's own host, thinking back byte for byte; the inside
model on 127.0.0.1 only, with no fallback. No test here touches the network."""

import json
import ssl

import pytest
from hypothesis import given
from hypothesis import strategies as st

from evidentia import transports as tr
from evidentia.gate import Block, Echo, Message, Reply
from evidentia.providers import Provider
from evidentia.scanner import SEP
from evidentia.transports import (
    GeminiTransport,
    InsideModel,
    InsideModelDown,
    ProviderError,
    Transports,
    gemini_parts,
    gemini_reply,
    gemini_request,
)

from .test_gate import PROVIDER, SYSTEM, AutoGate, activate, key_of, world

GEM = Provider("free", "gemini-x-flash", "https://generativelanguage.googleapis.com/v1beta", "us", 55, True,
               "terms:free", frozenset({"investigator"}), True)
KEY = "k-test-not-real"


class FakePost:
    def __init__(self, *answers, status=200):
        self.answers, self.status, self.calls = list(answers), status, []

    def __call__(self, host, port, path, headers, body, timeout):
        self.calls.append({"host": host, "port": port, "path": path, "headers": headers, "body": json.loads(body)})
        a = self.answers.pop(0) if self.answers else answer([{"text": "ok"}])
        return self.status, json.dumps(a).encode()


def answer(parts, usage=None):
    out = {"candidates": [{"content": {"role": "model", "parts": parts}}]}
    if usage:
        out["usageMetadata"] = usage
    return out


def gemini(post):
    return GeminiTransport(post=post, environ={"GEMINI_API_KEY": KEY})


# ---------- the request ----------

def test_6_gemini_posts_to_the_rows_own_host_with_the_key_in_a_header():
    post = FakePost()
    gemini(post)("hello", GEM, messages=(Message("user", "hello"),))
    [c] = post.calls
    assert (c["host"], c["port"], c["path"]) == ("generativelanguage.googleapis.com", 443,
                                                 "/v1beta/models/gemini-x-flash:generateContent")
    assert c["headers"]["x-goog-api-key"] == KEY and KEY not in json.dumps(c["body"])
    assert c["body"] == {"contents": [{"role": "user", "parts": [{"text": "hello"}]}],
                         "generationConfig": {"thinkingConfig": {"includeThoughts": True}}}


def test_6_without_messages_the_text_goes_as_one_user_turn():
    post = FakePost()
    gemini(post)("only text", GEM)
    assert post.calls[0]["body"]["contents"] == [{"role": "user", "parts": [{"text": "only text"}]}]


@pytest.mark.parametrize("model", ["../x", "gemini?key=1", "a/b", "", "x" * 101])
def test_6_a_model_name_cannot_reach_another_path(model):
    post = FakePost()
    with pytest.raises(ProviderError, match="bad_model"):
        gemini(post)("t", GEM.__class__(**{**GEM.__dict__, "model": model}))
    assert post.calls == []


def test_6_an_endpoint_that_is_not_https_on_the_rows_host_is_refused():
    post = FakePost()
    for endpoint in ("http://generativelanguage.googleapis.com/v1beta", "https:///v1beta"):
        with pytest.raises(ProviderError, match="endpoint"):
            gemini(post)("t", GEM.__class__(**{**GEM.__dict__, "endpoint": endpoint}))
    assert post.calls == []


def test_7_1_no_key_no_call_and_the_key_is_never_in_an_error():
    post = FakePost()
    with pytest.raises(ProviderError, match="no_key"):
        GeminiTransport(post=post, environ={})("t", GEM)
    assert post.calls == []
    with pytest.raises(ProviderError) as e:
        gemini(FakePost(status=429))("t", GEM)
    assert e.value.code == "http_429" and KEY not in str(e.value) and "t" != str(e.value)


@pytest.mark.parametrize("error", [ssl.SSLCertVerificationError("hostname mismatch"), ConnectionRefusedError(),
                                   TimeoutError()])
def test_6_a_network_or_certificate_failure_is_a_code(error):
    def broken(*a):
        raise error
    with pytest.raises(ProviderError, match="unreachable"):
        gemini(broken)("t", GEM)


def test_a_part_that_says_it_is_not_a_thought_stays_answer_text():
    parts = [{"text": "Đáp.", "thought": False}]
    r = gemini_reply(answer(parts))
    assert r.text == "Đáp." and [b.where for b in r.thinking] == ["layout"]
    assert gemini_parts(Message("model", r.text, r.thinking)) == parts


def test_6_the_default_post_checks_the_certificate_and_follows_no_redirect(monkeypatch):
    seen = {}

    class Conn:
        def __init__(self, host, port, timeout, context):
            seen.update(host=host, port=port, context=context)

        def request(self, method, path, body, headers):
            seen.update(method=method, path=path)

        def getresponse(self):
            class R:
                status = 302

                def read(self):
                    return b""
            return R()

        def close(self):
            seen["closed"] = True
    monkeypatch.setattr(tr.http.client, "HTTPSConnection", Conn)
    assert tr.https_post("h.example", 443, "/p", {}, b"{}", 5) == (302, b"")
    ctx = seen["context"]
    assert ctx.check_hostname and ctx.verify_mode == ssl.CERT_REQUIRED and seen["closed"]
    with pytest.raises(ProviderError, match="http_302"):                  # a redirect is an error, not a hop
        GeminiTransport(environ={"GEMINI_API_KEY": KEY})("t", GEM)


# ---------- the answer ----------

def test_8_E1_thought_text_and_signatures_become_blocks_and_tokens_are_counted():
    r = gemini_reply(answer([{"text": "Nghĩ về dòng tiền.", "thought": True},
                             {"text": "Gọi trace_funds.", "thoughtSignature": "c2lnLTE="},
                             {"text": " Rồi growth_curve."}],
                            {"promptTokenCount": 120, "candidatesTokenCount": 9, "thoughtsTokenCount": 30}))
    assert r.text == "Gọi trace_funds. Rồi growth_curve."
    assert r.thinking[:2] == (Block("readable", "Nghĩ về dòng tiền.".encode(), "0:thought"),
                              Block("opaque", b"c2lnLTE=", "1:signature"))
    assert r.thinking[2].where == "layout" and (r.tokens_in, r.tokens_out) == (120, 39)


def test_an_answer_with_no_usage_leaves_the_estimate_to_the_gate():
    r = gemini_reply(answer([{"text": "x"}]))
    assert (r.tokens_in, r.tokens_out) == (None, None)


@pytest.mark.parametrize("resp", [{}, {"candidates": []}, {"candidates": [{"content": {}}]},
                                  answer([{"functionCall": {"name": "x"}}]), answer(["text"])])
def test_an_answer_the_transport_cannot_read_is_a_code(resp):
    with pytest.raises(ProviderError):
        gemini_reply(resp)


def test_a_body_that_is_not_json_is_a_code():
    class Bad:
        def __call__(self, *a):
            return 200, b"<html>"
    with pytest.raises(ProviderError, match="not_json"):
        gemini(Bad())("t", GEM)


part = st.one_of(
    st.fixed_dictionaries({"text": st.text(max_size=30), "thought": st.just(True)},
                          optional={"thoughtSignature": st.text("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdef0123456789+/=",
                                                                min_size=1, max_size=40)}),
    st.fixed_dictionaries({"text": st.text(max_size=30)},
                          optional={"thought": st.just(False), "thoughtSignature": st.text("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+/=",
                                                                min_size=1, max_size=40)}))


@given(st.lists(part, min_size=1, max_size=6))
def test_8_T32_an_answer_goes_back_as_the_very_parts_it_came_as(parts):
    r = gemini_reply(answer(parts))
    assert gemini_parts(Message("model", r.text, r.thinking)) == parts


def test_a_model_turn_without_a_layout_is_one_text_part():
    assert gemini_parts(Message("model", "plain", ())) == [{"text": "plain"}]
    assert gemini_request([Message("user", "a"), Message("model", "b")])["contents"][1] == {
        "role": "model", "parts": [{"text": "b"}]}


# ---------- through the gate ----------

def test_8_T32_through_the_gate_the_signature_returns_in_its_own_part(monkeypatch):
    b, tb = world()
    activate(b, "policy:demo-1", "loosen", ("u:cao", "u:long"),
             **{k: v.replace("api.example.test/v1", "generativelanguage.googleapis.com/v1beta")
                for k, v in PROVIDER.items()})
    first = [{"text": "nghĩ", "thought": True}, {"text": "Bước một.", "thoughtSignature": "U0lHLUE="}]
    post = FakePost(answer(first), answer([{"text": "Bước hai."}]))
    g = AutoGate(b.led, tb, key_of, Transports({"generativelanguage.googleapis.com": gemini(post)}))
    assert g.send(session="s", case_id="case:1", segments=[SYSTEM])["reply"] == "Bước một."
    got = g.send(session="s", case_id="case:1", segments=[SYSTEM, Echo(0), SYSTEM])
    assert got["decision"] == "sent"
    contents = post.calls[1]["body"]["contents"]
    assert [c["role"] for c in contents] == ["user", "model", "user"]
    assert contents[0]["parts"] == contents[2]["parts"] == [{"text": got["text"].split(SEP)[0]}]
    assert contents[1]["parts"] == first and "nghĩ" not in got["text"]
    assert post.calls[1]["path"] == "/v1beta/models/model-x:generateContent"


def test_6_a_provider_with_no_transport_is_an_infra_error_at_the_gate():
    b, tb = world()
    post = FakePost()
    g = AutoGate(b.led, tb, key_of, Transports({"generativelanguage.googleapis.com": gemini(post)}))
    got = g.send(session="s", case_id="case:1", segments=[SYSTEM])                 # the row's host: api.example.test
    assert got["decision"] == "failed" and got["error_class"] == "infra" and post.calls == []
    with pytest.raises(ProviderError, match="no_transport"):
        Transports({"generativelanguage.googleapis.com": gemini(post)})("t", GEM.__class__(
            **{**GEM.__dict__, "endpoint": "https://other.example/v1"}))


# ---------- the inside model ----------

@pytest.mark.parametrize("url", ["http://0.0.0.0:11434", "http://192.168.1.5:11434", "https://127.0.0.1:11434",
                                 "http://localhost:11434", "http://127.0.0.1:11434/v1", "http://[::1]:11434"])
def test_7_4_the_inside_model_is_reached_on_127_0_0_1_only(url):
    with pytest.raises(ValueError):
        InsideModel("qwen3:4b", url)


def test_the_inside_model_speaks_ollama_chat_and_keeps_its_thinking_beside_the_answer():
    calls = []

    def post(host, port, path, headers, body, timeout):
        calls.append((host, port, path, json.loads(body)))
        return 200, json.dumps({"message": {"role": "assistant", "content": "Kết luận.", "thinking": "Nghĩ."},
                                "prompt_eval_count": 50, "eval_count": 7}).encode()
    m = InsideModel("qwen3:4b", post=post)
    r = m.chat([Message("user", "Hỏi"), Message("model", "Đáp"), Message("user", "Hỏi tiếp")])
    assert r == Reply("Kết luận.", (Block("readable", "Nghĩ.".encode(), "thinking"),), 50, 7)
    host, port, path, body = calls[0]
    assert (host, port, path) == ("127.0.0.1", 11434, "/api/chat") and body["stream"] is False
    assert [x["role"] for x in body["messages"]] == ["user", "assistant", "user"]
    assert body["model"] == "qwen3:4b"


def test_8_Q10_an_inside_model_that_is_down_fails_and_calls_nothing_else():
    def refused(*a):
        raise ConnectionRefusedError
    with pytest.raises(InsideModelDown, match="inside_model_down"):
        InsideModel("qwen3:4b", post=refused).chat([Message("user", "x")])

    def busy(*a):
        return 503, b""
    with pytest.raises(InsideModelDown, match="http_503"):
        InsideModel("qwen3:4b", post=busy).chat([Message("user", "x")])


def test_the_inside_model_answer_without_thinking_has_no_block():
    def post(*a):
        return 200, json.dumps({"message": {"content": "ok"}}).encode()
    assert InsideModel("qwen3:4b", post=post).chat([]) == Reply("ok")
