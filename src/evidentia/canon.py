"""Canonical JSON, hashes and time format (part 1, section 1).

Canonical form follows RFC 8785 for the values the core uses: keys sorted, no extra
whitespace, no floats (money is an integer, decimals are strings).
"""

from __future__ import annotations

import hashlib
import hmac as _hmac
import json
from datetime import UTC, datetime

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _check(v, path="$"):
    if isinstance(v, float):
        raise TypeError(f"float not allowed in canonical data at {path}; use int or a decimal string")
    if isinstance(v, dict):
        for k, x in v.items():
            if not isinstance(k, str):
                raise TypeError(f"non-string key at {path}")
            _check(x, f"{path}.{k}")
    elif isinstance(v, (list, tuple)):
        for i, x in enumerate(v):
            _check(x, f"{path}[{i}]")


def canonical(v) -> bytes:
    _check(v)
    # RFC 8785 sorts keys by UTF-16 code units; all core keys are ASCII, where this equals sort_keys.
    return json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_hex(*parts: bytes) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(p)
    return h.hexdigest()


def content_hash(v) -> str:
    return sha256_hex(canonical(v))


def hmac_hex(key: bytes, data: bytes) -> str:
    return _hmac.new(key, data, hashlib.sha256).hexdigest()


# ---------- time: microseconds since epoch <-> "YYYY-MM-DDTHH:MM:SS.ffffffZ" ----------

def fmt_time(us: int) -> str:
    sec, micro = divmod(us, 1_000_000)
    d = datetime.fromtimestamp(sec, tz=UTC)
    return d.strftime("%Y-%m-%dT%H:%M:%S") + f".{micro:06d}Z"


def parse_time(s: str) -> int:
    if not isinstance(s, str) or not s.endswith("Z") or len(s) != 27 or s[19] != ".":
        raise ValueError(f"time must look like 2026-01-31T08:00:00.000000Z, got {s!r}")
    d = datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC)
    return int((d - _EPOCH).total_seconds()) * 1_000_000 + int(s[20:26])
