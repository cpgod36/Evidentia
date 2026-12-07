"""How a send reaches a model (part 8 section 6; docs/cong-cu-demo.md).

Outside, through the gate: GeminiTransport speaks the generateContent REST call over HTTPS to the endpoint of the
provider row, and nowhere else. The certificate and the host name are checked (the default TLS context), redirects
are not followed (http.client follows none), the key is read from the environment at call time and never written
anywhere. A model's thinking comes back as blocks that the gate keeps and returns byte for byte (8.E1): readable
thought text, the signatures as received, and a small layout block that says where each piece sat.

Inside, without the gate: InsideModel talks to Ollama on 127.0.0.1 only. When it is down the job fails; nothing
falls back to an outside model (8.Q10).
"""

from __future__ import annotations

import http.client
import json
import os
import re
import ssl
from urllib.parse import urlsplit

from .gate import Block, Message, Reply
from .netguard import gate_scope
from .providers import Provider

MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
LOOPBACK = "127.0.0.1"


class ProviderError(Exception):
    """A code only: nothing of the prompt, the answer or the key goes into it."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class InsideModelDown(Exception):
    pass


def https_post(host: str, port: int, path: str, headers: dict, body: bytes, timeout: float) -> tuple[int, bytes]:
    """One POST. The default context checks the chain and that the certificate names this host."""
    conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=ssl.create_default_context())
    try:
        conn.request("POST", path, body, headers)
        r = conn.getresponse()
        return r.status, r.read()
    finally:
        conn.close()


def http_post(host: str, port: int, path: str, headers: dict, body: bytes, timeout: float) -> tuple[int, bytes]:
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("POST", path, body, headers)
        r = conn.getresponse()
        return r.status, r.read()
    finally:
        conn.close()


# ---------- Gemini ----------

def gemini_parts(m: Message) -> list[dict]:
    """A turn as Gemini parts. A model turn is put back exactly as it came, from its layout block; a turn with no
    layout (the gate's own text) is one text part."""
    blocks = {b.where: b for b in m.thinking}
    layout = blocks.get("layout")
    if layout is None:
        return [{"text": m.text}]
    parts = []
    for entry in json.loads(layout.data):
        k = entry[0]
        if entry[1] == "thought":
            part = {"text": blocks[f"{k}:thought"].data.decode(), "thought": True}
        else:
            part = {"text": m.text[entry[2]:entry[3]]} | ({"thought": False} if entry[4:] == [0] else {})
        sig = blocks.get(f"{k}:signature")
        if sig is not None:
            part["thoughtSignature"] = sig.data.decode("ascii")
        parts.append(part)
    return parts


def gemini_request(messages) -> dict:
    return {"contents": [{"role": m.role, "parts": gemini_parts(m)} for m in messages],
            "generationConfig": {"thinkingConfig": {"includeThoughts": True}}}


def gemini_reply(resp: dict) -> Reply:
    """The answer text, and the thinking as blocks in the order the parts came; signatures kept as the very string
    received, so that sending them back changes no byte."""
    try:
        parts = resp["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError, TypeError) as e:
        raise ProviderError("no_answer") from e
    text, blocks, layout = "", [], []
    for k, p in enumerate(parts):
        if not isinstance(p, dict) or set(p) - {"text", "thought", "thoughtSignature"}:
            raise ProviderError("unsupported_part")
        t = p.get("text", "")
        if p.get("thought"):
            blocks.append(Block("readable", t.encode(), f"{k}:thought"))
            layout.append([k, "thought"])
        else:
            layout.append([k, "text", len(text), len(text) + len(t)] + ([0] if "thought" in p else []))
            text += t
        if "thoughtSignature" in p:
            blocks.append(Block("opaque", p["thoughtSignature"].encode("ascii"), f"{k}:signature"))
    blocks.append(Block("opaque", json.dumps(layout, separators=(",", ":")).encode(), "layout"))
    usage = resp.get("usageMetadata") or {}
    out = usage.get("candidatesTokenCount")
    if out is not None:
        out += usage.get("thoughtsTokenCount", 0)
    return Reply(text, tuple(blocks), usage.get("promptTokenCount"), out)


class GeminiTransport:
    def __init__(self, key_env: str = "GEMINI_API_KEY", post=https_post, timeout: float = 120, environ=None):
        self.key_env, self.post, self.timeout = key_env, post, timeout
        self.environ = os.environ if environ is None else environ

    def __call__(self, text: str, provider: Provider, thinking=(), messages=()) -> Reply:
        u = urlsplit(provider.endpoint)
        if u.scheme != "https" or not u.hostname or u.hostname != provider.host:
            raise ProviderError("endpoint")
        if not MODEL_ID.match(provider.model):
            raise ProviderError("bad_model")
        key = self.environ.get(self.key_env)
        if not key:
            raise ProviderError("no_key")
        body = json.dumps(gemini_request(messages or (Message("user", text),)), ensure_ascii=False).encode()
        path = f"{u.path.rstrip('/')}/models/{provider.model}:generateContent"
        try:
            with gate_scope():                                        # 8.G1: the one place that may go out
                status, raw = self.post(u.hostname, u.port or 443, path,
                                        {"Content-Type": "application/json", "x-goog-api-key": key}, body,
                                        self.timeout)
        except OSError as e:                                          # includes ssl.SSLError: a bad certificate
            raise ProviderError("unreachable") from e
        if status != 200:
            raise ProviderError(f"http_{status}")
        try:
            resp = json.loads(raw)
        except ValueError as e:
            raise ProviderError("not_json") from e
        return gemini_reply(resp)


class Transports:
    """One transport per provider host; a provider with no transport here cannot be sent to."""

    def __init__(self, by_host: dict):
        self.by_host = dict(by_host)

    def __call__(self, text: str, provider: Provider, **kw) -> Reply:
        t = self.by_host.get(provider.host)
        if t is None:
            raise ProviderError("no_transport")
        return t(text, provider, **kw)


# ---------- the inside model ----------

class InsideModel:
    """Ollama on this machine. It is never given an address off 127.0.0.1: Ollama has no password."""

    def __init__(self, model: str, url: str = f"http://{LOOPBACK}:11434", post=http_post, timeout: float = 600):
        u = urlsplit(url)
        if u.scheme != "http" or u.hostname != LOOPBACK or u.path not in ("", "/"):
            raise ValueError("the inside model is reached on http://127.0.0.1 only")
        if not MODEL_ID.match(model.replace(":", "-")):
            raise ValueError("bad model name")
        self.model, self.port, self.post, self.timeout = model, u.port or 11434, post, timeout

    def chat(self, messages) -> Reply:
        body = {"model": self.model, "stream": False, "options": {"temperature": 0, "seed": 0},
                "messages": [{"role": "assistant" if m.role == "model" else m.role, "content": m.text}
                             for m in messages]}
        try:
            status, raw = self.post(LOOPBACK, self.port, "/api/chat", {"Content-Type": "application/json"},
                                    json.dumps(body, ensure_ascii=False).encode(), self.timeout)
        except OSError as e:
            raise InsideModelDown("inside_model_down") from e
        if status != 200:
            raise InsideModelDown(f"http_{status}")
        resp = json.loads(raw)
        msg = resp.get("message") or {}
        think = msg.get("thinking")
        return Reply(msg.get("content", ""), (Block("readable", think.encode(), "thinking"),) if think else (),
                     resp.get("prompt_eval_count"), resp.get("eval_count"))
