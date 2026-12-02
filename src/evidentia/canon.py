"""Canonical JSON, hashes and time format (part 1, section 1).

Canonical form follows RFC 8785 for the values the core uses: keys sorted, no extra
whitespace, no floats (money is an integer, decimals are strings).
"""

from __future__ import annotations

import hashlib
import hmac as _hmac
import json
import re
from datetime import UTC, date, datetime, timedelta

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_EPOCH_DAY = date(1970, 1, 1).toordinal()
_TIME = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})\.([0-9]{6})Z")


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
    d = _EPOCH + timedelta(seconds=sec)
    return f"{d.year:04d}-{d.month:02d}-{d.day:02d}T{d.hour:02d}:{d.minute:02d}:{d.second:02d}.{micro:06d}Z"


def parse_time(s: str) -> int:
    """Exactly YYYY-MM-DDTHH:MM:SS.ffffffZ in ASCII digits, a real date, hours < 24, minutes and seconds < 60.
    Integer arithmetic only: a ledger of millions of events parses every time it reads."""
    m = _TIME.fullmatch(s) if isinstance(s, str) else None
    if m is None:
        raise ValueError(f"time must look like 2026-01-31T08:00:00.000000Z, got {s!r}")
    y, mo, d, h, mi, sec, micro = map(int, m.groups())
    if h > 23 or mi > 59 or sec > 59:
        raise ValueError(f"no such time of day: {s!r}")
    day = date(y, mo, d).toordinal() - _EPOCH_DAY                     # ValueError on a date that does not exist
    return ((day * 86_400 + h * 3_600 + mi * 60 + sec) * 1_000_000) + micro
