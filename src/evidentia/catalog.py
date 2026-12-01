"""Load the normative event catalogue (docs/dac-ta/danh-muc-su-kien.yaml).

The YAML is the single source: field types, S/T/author labels, families, keys and
compartment rules are read from it, never copied by hand (part 1, section 6).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

CATALOG_PATH = Path(__file__).resolve().parents[2] / "docs" / "dac-ta" / "danh-muc-su-kien.yaml"

PRIMITIVES = {
    "id", "money", "int", "dec", "ratio", "time", "date", "bool", "text", "code",
    "token", "hash", "hmac", "key_ref", "event_ref", "endpoint",
}
FAMILIES = {"world", "derived", "control", "audit"}
ACTOR_KINDS = {"system", "human", "agent", "core", "validator", "coordinator", "detector", "external"}
ASSERTIONS = {"observed", "inferred", "attested"}
AUTHORS = {"system", "external", "agent", "human"}

# Struct members the catalogue leaves conditional in prose (part 3, 5). Everything else
# in a struct type is required. Kept here, small and explicit, because the YAML has no
# optional marker inside struct types.
STRUCT_OPTIONAL = {
    "Objection": {"claim", "test_request", "note"},
    "IndicatorRow": {"explained_by"},
}


# ---------- type expressions ----------

@dataclass(frozen=True)
class T:
    """A parsed type: kind in prim|ref|ver_ref|reg|enum|list|map|union|struct|any."""
    kind: str
    name: str = ""                      # prim name, ref target, registry list, struct name
    args: tuple = ()                    # enum values, list/map element types, union members
    fields: tuple = ()                  # struct: ((name, T, required), ...)

    def __repr__(self) -> str:  # compact, for test ids
        if self.kind == "prim":
            return self.name
        if self.kind in ("ref", "ver_ref", "reg"):
            return f"{self.kind}<{self.name}>"
        if self.kind == "enum":
            return "enum(" + ",".join(self.args) + ")"
        if self.kind == "list":
            return f"list<{self.args[0]!r}>"
        if self.kind == "map":
            return f"map<{self.args[0]!r},{self.args[1]!r}>"
        if self.kind == "union":
            return "|".join(repr(a) for a in self.args)
        if self.kind == "struct":
            return self.name or "{...}"
        return "any"


ANY = T("any")


def _split_top(s: str, sep: str) -> list[str]:
    """Split on sep at nesting depth 0 of <>, (), {}."""
    out, depth, cur = [], 0, []
    for ch in s:
        if ch in "<({":
            depth += 1
        elif ch in ">)}":
            depth -= 1
        if ch == sep and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return [x.strip() for x in out]


class TypeParser:
    def __init__(self, named: dict[str, str]):
        self.named_src = {k: v for k, v in named.items() if not re.search(r"[<(]", k)}
        self.named: dict[str, T] = {}

    def parse(self, s: str) -> T:
        s = s.strip()
        parts = _split_top(s, "|")
        if len(parts) > 1:
            return T("union", args=tuple(self.parse(p) for p in parts))
        if s.startswith("{"):
            return self._struct("", s)
        m = re.fullmatch(r"enum\((.*)\)", s)
        if m:
            return T("enum", args=tuple(x.strip() for x in m.group(1).split(",")))
        m = re.fullmatch(r"(\w+)<(.*)>", s)
        if m:
            head, inner = m.group(1), m.group(2)
            if head in ("ref", "ver_ref", "reg"):
                return T(head, name=inner.strip())
            if head == "list":
                return T("list", args=(self.parse(inner),))
            if head == "map":
                k, v = _split_top(inner, ",")
                return T("map", args=(self.parse(k), self.parse(v)))
            raise ValueError(f"unknown generic type {s!r}")
        if s in PRIMITIVES:
            return T("prim", name=s)
        if s in self.named_src:
            if s not in self.named:
                self.named[s] = T("struct", name=s)  # placeholder against recursion
                self.named[s] = self._struct(s, self.named_src[s])
            return self.named[s]
        # free prose inside a struct ("cây vị từ; đặc tả ở phần 3"): checked by later parts
        if re.match(r"^(text|hash)\b", s):
            return T("prim", name=s.split()[0])
        return ANY

    def _struct(self, name: str, src: str) -> T:
        body = src.strip()[1:-1]
        fields = []
        for item in _split_top(body, ","):
            if not item:
                continue
            k, _, v = item.partition(":")
            k = k.strip()
            fields.append((k, self.parse(v), k not in STRUCT_OPTIONAL.get(name, set())))
        return T("struct", name=name, fields=tuple(fields))


# ---------- catalogue ----------

FIELD_RE = re.compile(r"^(?P<type>.+?) S(?P<s>[0-3])(?: T(?P<t>[0-3]))?(?: (?P<author>external|agent|human))?$")


@dataclass(frozen=True)
class FieldSpec:
    name: str
    type: T
    required: bool
    s: int
    t: int
    author: str


@dataclass(frozen=True)
class EventSpec:
    name: str
    group: str
    demo: bool
    family: str
    by: tuple[str, ...]
    assertions: tuple[str, ...]
    conf: str | None
    key: tuple[str, ...]
    compart: str
    release: tuple[str, ...]
    read_role: tuple[str, ...]
    rules: tuple[str, ...]
    fields: dict[str, FieldSpec]


@dataclass
class Catalog:
    version: int
    compartment_kinds: tuple[str, ...]
    no_pull: frozenset[str]
    registry_lists: tuple[str, ...]
    events: dict[str, EventSpec] = field(default_factory=dict)

    def spec(self, type_name: str) -> tuple[EventSpec, bool]:
        """Return (spec, is_correction) for a type name, or raise KeyError."""
        if type_name in self.events:
            return self.events[type_name], False
        if type_name.endswith("Corrected") and type_name[: -len("Corrected")] in self.events:
            return self.events[type_name[: -len("Corrected")]], True
        raise KeyError(type_name)


def load_catalog(path: Path | str = CATALOG_PATH) -> Catalog:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    parser = TypeParser(raw["types"])
    cat = Catalog(
        version=int(raw["schema_catalog_version"]),
        compartment_kinds=tuple(raw["compartment_kinds"]),
        no_pull=frozenset(raw["no_pull"]),
        registry_lists=tuple(raw["registry_lists"]),
    )
    for name, e in raw["events"].items():
        fields = {}
        for fname, fsrc in e["payload"].items():
            m = FIELD_RE.match(fsrc)
            if not m:
                raise ValueError(f"{name}.{fname}: unlabelled field {fsrc!r}")
            opt = fname.endswith("?")
            fname = fname.rstrip("?")
            fields[fname] = FieldSpec(
                name=fname, type=parser.parse(m.group("type")), required=not opt,
                s=int(m.group("s")), t=int(m.group("t") or 0), author=m.group("author") or "system",
            )
        if e["family"] not in FAMILIES:
            raise ValueError(f"{name}: family {e['family']}")
        cat.events[name] = EventSpec(
            name=name, group=e["group"], demo=bool(e["demo"]), family=e["family"],
            by=tuple(e["by"]), assertions=tuple(e["assert"]), conf=e.get("conf"),
            key=tuple(e["key"]), compart=e["compart"], release=tuple(e.get("release", [])),
            read_role=(e["read_role"],) if e.get("read_role") else (), rules=tuple(e.get("rules", [])), fields=fields,
        )
    return cat


def pulls_compartment(t: T, no_pull: frozenset[str]) -> bool:
    """True if a value of type t can reference something that carries a compartment (1.T4)."""
    if t.kind in ("ref", "ver_ref"):
        return t.name not in no_pull
    if t.kind in ("list", "map", "union"):
        return any(pulls_compartment(a, no_pull) for a in t.args)
    if t.kind == "struct":
        return any(pulls_compartment(ft, no_pull) for _, ft, _ in t.fields)
    return False
