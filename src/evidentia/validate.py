"""Check a payload value against a catalogue type (rule 1.W1)."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from .canon import parse_time
from .catalog import T

_DEC = re.compile(r"^-?\d+(\.\d+)?$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_CODE = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")


class SchemaError(ValueError):
    def __init__(self, path: str, msg: str):
        super().__init__(f"{path}: {msg}")
        self.path = path


def _nonempty_str(v, path):
    if not isinstance(v, str) or not v:
        raise SchemaError(path, "expected a non-empty string")


def check_value(t: T, v, path: str, registry: dict[str, set[str]] | None) -> None:
    if t.kind == "any":
        return
    if t.kind == "prim":
        _check_prim(t.name, v, path)
    elif t.kind in ("ref", "ver_ref"):
        _nonempty_str(v, path)
        if t.kind == "ver_ref" and "@" not in v:
            raise SchemaError(path, "ver_ref must be ref@version")
    elif t.kind == "reg":
        _nonempty_str(v, path)
        if registry is None or v not in registry.get(t.name, set()):
            raise SchemaError(path, f"{v!r} not in registry list {t.name}")
    elif t.kind == "enum":
        if v not in t.args:
            raise SchemaError(path, f"{v!r} not in {t!r}")
    elif t.kind == "list":
        if not isinstance(v, list):
            raise SchemaError(path, "expected a list")
        for i, x in enumerate(v):
            check_value(t.args[0], x, f"{path}[{i}]", registry)
    elif t.kind == "map":
        if not isinstance(v, dict):
            raise SchemaError(path, "expected a map")
        for k, x in v.items():
            check_value(t.args[0], k, f"{path}.<key>", registry)
            check_value(t.args[1], x, f"{path}.{k}", registry)
    elif t.kind == "union":
        errs = []
        for a in t.args:
            try:
                check_value(a, v, path, registry)
                return
            except SchemaError as e:
                errs.append(str(e))
        raise SchemaError(path, "matches no member of union: " + "; ".join(errs))
    elif t.kind == "struct":
        if not isinstance(v, dict):
            raise SchemaError(path, f"expected {t!r} object")
        names = {n for n, _, _ in t.fields}
        extra = set(v) - names
        if extra:
            raise SchemaError(path, f"unknown members {sorted(extra)}")
        for n, ft, req in t.fields:
            if n not in v or v[n] is None:
                if req:
                    raise SchemaError(f"{path}.{n}", "missing")
                continue
            check_value(ft, v[n], f"{path}.{n}", registry)
    else:
        raise SchemaError(path, f"unknown type kind {t.kind}")


def _check_prim(name: str, v, path: str) -> None:
    if name in ("id", "text", "token", "key_ref", "event_ref", "endpoint"):
        if name == "text":
            if not isinstance(v, str):
                raise SchemaError(path, "expected text")
        else:
            _nonempty_str(v, path)
    elif name == "code":
        if not isinstance(v, str) or not _CODE.match(v):
            raise SchemaError(path, f"bad code {v!r}")
    elif name == "money":
        if type(v) is not int or v < 0:
            raise SchemaError(path, "money must be an integer >= 0 (1.W14)")
    elif name == "int":
        if type(v) is not int:
            raise SchemaError(path, "expected an integer")
    elif name in ("dec", "ratio"):
        if not isinstance(v, str) or not _DEC.match(v):
            raise SchemaError(path, f"{name} must be a decimal string")
        if name == "ratio":
            try:
                d = Decimal(v)
            except InvalidOperation as e:
                raise SchemaError(path, "bad ratio") from e
            if not (0 <= d <= 1):
                raise SchemaError(path, "ratio outside [0,1]")
    elif name == "time":
        try:
            parse_time(v)
        except (ValueError, TypeError) as e:
            raise SchemaError(path, str(e)) from e
    elif name == "date":
        try:
            date.fromisoformat(v)
        except (ValueError, TypeError) as e:
            raise SchemaError(path, "expected YYYY-MM-DD") from e
    elif name == "bool":
        if type(v) is not bool:
            raise SchemaError(path, "expected a boolean")
    elif name in ("hash", "hmac"):
        if not isinstance(v, str) or not _HEX64.match(v):
            raise SchemaError(path, f"{name} must be 64 lowercase hex characters")
    else:
        raise SchemaError(path, f"unknown primitive {name}")
