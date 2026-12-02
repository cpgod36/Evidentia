"""The gate log (part 8 section 5): its own append-only chain, one line per send, no content.

    { seq, at, channel, destination, policy_version, template_versions[],
      segments: [ { kind, refs_enc, content_hmac } ], content_hmac, bytes, tokens,
      scanner: pass | {block: code} | not_run, decision: sent | {denied: code}, prev_hash }

Not a ledger event (the catalogue keeps its 64). `refs_enc` and every `content_hmac` use the case key (8.L1): once the
key is destroyed, nobody can tie a line to its case, and the chain still checks. The audit rebuilds a segment from its
refs and compares the HMAC (8.L2); an assistant_echo segment is only an HMAC. HMAC and not a plain hash, because
content with little entropy can be guessed (8.L3). The clear part (channel, destination, time, size) is for the audit
role only (8.L6).
"""

from __future__ import annotations

import json
import sqlite3

from .canon import canonical, hmac_hex, sha256_hex
from .keys import seal, unseal

GENESIS = sha256_hex(b"evidentia gate log v1")
AUDIT = "auditor"


class GateLog:
    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS gate_log(seq INTEGER PRIMARY KEY, line TEXT NOT NULL, "
                        "hash TEXT NOT NULL)")

    def next_seq(self) -> int:
        r = self.db.execute("SELECT MAX(seq) FROM gate_log").fetchone()
        return (r[0] or 0) + 1

    def head(self) -> str:
        r = self.db.execute("SELECT hash FROM gate_log ORDER BY seq DESC LIMIT 1").fetchone()
        return r[0] if r else GENESIS

    def append(self, line: dict) -> int:
        """8.G6: the line is written, and committed, before anything is sent."""
        seq = self.next_seq()
        if line.get("seq") != seq:
            raise ValueError("the line must carry the next sequence number")
        body = canonical({**line, "prev_hash": self.head()})
        h = sha256_hex(bytes.fromhex(self.head()), body)
        with self.db:
            self.db.execute("INSERT INTO gate_log(seq, line, hash) VALUES (?, ?, ?)", (seq, body.decode(), h))
        return seq

    def lines(self, role: str) -> list[dict]:
        """8.L6: how many sends an hour tells how many cases run; only the audit reads the log."""
        if role != AUDIT:
            raise PermissionError("only the audit role reads the gate log")
        return [json.loads(r[0]) for r in self.db.execute("SELECT line FROM gate_log ORDER BY seq")]

    def verify(self) -> bool:
        """Every line hangs on the one before, and the numbers run without a gap (8.T21)."""
        h = GENESIS
        rows = self.db.execute("SELECT seq, line, hash FROM gate_log ORDER BY seq")
        for n, (seq, body, stored) in enumerate(rows, 1):
            line = json.loads(body)
            if seq != n or line.get("prev_hash") != h:
                return False
            h = sha256_hex(bytes.fromhex(h), body.encode())
            if h != stored:
                return False
        return True


# ---------- what the gate puts in a line ----------

def mac(key: bytes, text: str) -> str:
    return hmac_hex(key, text.encode())


def _sealing_key(key: bytes) -> bytes:
    """A key of its own for sealing, drawn from the case key: the HMACs and the seal never share one key."""
    return bytes.fromhex(hmac_hex(key, b"gate log refs"))


def enc_refs(key: bytes, seq: int, i: int, refs) -> str:
    """Sealed under the case key; the nonce is unique per (line, segment), so the same refs never look the same."""
    k = _sealing_key(key)
    nonce = bytes.fromhex(hmac_hex(k, f"nonce|{seq}|{i}".encode()))[:12]
    return seal(k, nonce, canonical(refs), f"gate|{seq}|{i}".encode()).hex()


def dec_refs(key: bytes, seq: int, i: int, blob: str):
    return json.loads(unseal(_sealing_key(key), bytes.fromhex(blob), f"gate|{seq}|{i}".encode()))


def tokens_of(text: str) -> int:
    """An estimate written before the send: four bytes a token."""
    return (len(text.encode()) + 3) // 4


# ---------- the audit ----------

def cross_check(led, log: GateLog) -> dict:
    """8.L4: each model_call step names its gate line (gate_seq) and the HMAC of what was sent (prompt_hmac); each
    line that says sent has its step. A line or a step missing on either side shows here."""
    steps = {}
    for e in led.scan(1, None, "AgentStepRecorded"):
        p = e.get("payload")
        if p and p.get("gate_seq") is not None:                    # only model_call carries it (catalogue)
            steps[p["gate_seq"]] = p["prompt_hmac"]
    sent = {ln["seq"]: ln["content_hmac"] for ln in log.lines(AUDIT) if ln["decision"] == "sent"}
    return {"missing_in_log": sorted(set(steps) - set(sent)), "missing_in_ledger": sorted(set(sent) - set(steps)),
            "mismatch": sorted(s for s in set(steps) & set(sent) if steps[s] != sent[s])}
