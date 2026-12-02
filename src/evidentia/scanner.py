"""The scanner of the gate (part 8 section 4): the second net, after the prompt is built and before it is sent.

It shares no code with the builder (gate.py, projection.py): it reads the finished text and the pieces it claims to
be made of, and checks them on its own.

    in a value cell        a S2 string of the case (>= 6 characters), as is or folded     block; every case inside
    anywhere               phone, account number, e-mail, citizen id, ULID, case or dossier id   block; every case
                           inside, unless it sits only in assistant_echo
    template text          not byte for byte the fixed template                            block; every case inside
    in assistant_echo      a S2 string of the case, or one of the shapes above             block; this session inside

Names are not looked for in template text: a holder who names himself "DONG TIEN" would otherwise switch the
external model off for the whole institution (8.Q11). An enum cell that is exactly a code is not looked at either.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from .templates import TEMPLATES

MIN_LEN = 6
SEP = chr(10)
SHAPES = {
    "phone": re.compile(r"(?<![\w.])(?:\+?84|0)\d{9,10}(?!\w)"),
    "account_number": re.compile(r"(?<![\w.])\d{9,19}(?!\w)"),
    "email": re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    "ulid": re.compile(r"(?<![0-9A-Z])[0-7][0-9A-HJKMNP-TV-Z]{25}(?![0-9A-Z])"),
    "internal_ref": re.compile(r"\b(?:case|dossier|acc|party|dev|step):[\w.-]"),
}
CODE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


def fold(s: str) -> str:
    """No marks, no spaces, lower case: "Đồng Tiền" and "DONG TIEN" are the same string."""
    s = s.replace("đ", "d").replace("Đ", "D")
    s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", "", s).lower()


@dataclass(frozen=True)
class Part:
    where: str             # literal | value | echo | sep
    text: str
    template_id: str = ""
    kind: str = ""         # the value's kind
    seg: int = -1          # which segment


@dataclass(frozen=True)
class Verdict:
    ok: bool
    code: str = ""
    scope: str = ""        # all | session


def scan(text: str, parts: list[Part], secrets: list[str]) -> Verdict:
    if "".join(p.text for p in parts) != text:
        return Verdict(False, "text_not_its_parts", "all")
    hit = _templates(parts)
    if hit:
        return Verdict(False, hit, "all")
    folded = [(s, fold(s)) for s in secrets if len(fold(s)) >= MIN_LEN]
    for p in parts:
        if p.where == "value" and not (p.kind == "enum" and CODE.fullmatch(p.text)):
            f = fold(p.text)
            if any(s in p.text or fs in f for s, fs in folded):
                return Verdict(False, "secret_in_value", "all")
    for p in parts:
        if p.where != "echo":
            for name, rx in SHAPES.items():
                if rx.search(p.text):
                    return Verdict(False, f"shape_{name}", "all")
    for p in parts:
        if p.where == "echo":
            f = fold(p.text)
            if any(s in p.text or fs in f for s, fs in folded):
                return Verdict(False, "secret_in_echo", "session")
            for name, rx in SHAPES.items():
                if rx.search(p.text):
                    return Verdict(False, f"echo_shape_{name}", "session")
    return Verdict(True)


def _templates(parts: list[Part]) -> str:
    """Each segment's literal pieces, with a slot for each value, are its template byte for byte; segments are
    parted by one newline."""
    segs: dict[int, tuple[str, list[str]]] = {}
    for p in parts:
        if p.where == "sep":
            if p.text != SEP:
                return "template_changed"
        elif p.where in ("literal", "value"):
            tid, pieces = segs.setdefault(p.seg, (p.template_id, []))
            if tid != p.template_id:
                return "template_changed"
            pieces.append(p.text if p.where == "literal" else "{}")
    for tid, pieces in segs.values():
        t = TEMPLATES.get(tid)
        if t is None:
            return "unknown_template"
        if "".join(pieces) != t.text:
            return "template_changed"
    return ""
