"""Typology packs: the file format, the load checks 6.G1–G9, reading an indicator (3.2), versions (3.4).

The core knows no pack by name (6.T5). Everything about a pattern comes from its file: indicators, look-alikes,
predicates, detectors. A pack's own tool code is audited before it is loaded (6.G8) and only ever gets the core's
read tools.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field, replace
from fractions import Fraction

import yaml

from .canon import content_hash
from .claims import FALSE, NE, TRUE, combine, sensitive
from .predicates import CORE as CORE_PREDICATES
from .predicates import PredicateSpec
from .rows import ROW_TYPES

MET, FAILED, NOT_EVALUABLE = "met", "failed", "not_evaluable"
OPS = (">=", "<=", ">", "<", "=", "exists", "absent", "trend_up", "trend_down")
NO_THRESHOLD = ("exists", "absent")
SHORT_IS = {"failed": "failed", "not_evaluable": "not_evaluable", "failed_if_covered": "failed_if_covered"}
# the fields 3.1 requires in the published payload; the rest may be empty
REQUIRED = ("typology_id", "name", "version", "indicators", "look_alikes", "predicates", "tool_refs", "finding_kinds",
            "allocation_methods", "detector_refs", "canonical_params", "dossier_template", "action_templates", "labels")
NAME_MAX = 40                            # the typology's short name, one line on the dashboard (12.G4)
MAY_BE_EMPTY = ("registry_values", "edge_kinds", "event_schemas", "projection_rules")
INDICATOR_KEYS = ("is_core", "tools", "expr", "n_min", "short_is", "coverage_basis", "source")
LOOK_ALIKE_KEYS = ("tests", "explains", "reference_types")
PREDICATE_KEYS = ("tools", "value", "n_min", "direction", "khuon")
# 3.4: a loosening needs two approvers, anything else one
APPROVERS = {"loosen": 2, "tighten": 1}


class PackRejected(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(f"[{code}] {detail}")
        self.code, self.detail = code, detail


# ---------- reading the file ----------

class _Loader(yaml.SafeLoader):
    """Floats stay as the decimal text that was written, so nothing in a pack becomes a binary float."""


_Loader.add_constructor("tag:yaml.org,2002:float", lambda loader, node: loader.construct_scalar(node))


def read_pack_file(text: str) -> dict:
    return yaml.load(text, Loader=_Loader)


# ---------- the expression language of indicators and look-alike tests ----------

@dataclass(frozen=True)
class Term:
    predicate: str
    args: tuple[str, ...] = ()
    field: str | None = None


@dataclass(frozen=True)
class Cmp:
    term: Term
    op: str
    threshold: str | None = None          # "policy.<name>" or a decimal

    def policy_name(self) -> str | None:
        return self.threshold[7:] if self.threshold and self.threshold.startswith("policy.") else None


@dataclass(frozen=True)
class Join:
    op: str                               # any | all
    args: tuple


_LEAF = re.compile(r"^(?P<pred>[a-z_][\w:]*)(?:\((?P<args>[^()]*)\))?(?:\.(?P<field>\w+))?\s+"
                   r"(?P<op>>=|<=|>|<|=|exists|absent|trend_up|trend_down)(?:\s+(?P<thr>\S+))?$")
_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")


def _split_top(s: str) -> list[str]:
    out, depth, cur = [], 0, []
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur).strip())
    return out


def parse_expr(s: str):
    s = " ".join(str(s).split())
    for op in ("any", "all"):
        if s.startswith(op + "(") and s.endswith(")"):
            parts = _split_top(s[len(op) + 1:-1])
            if len(parts) < 2:
                raise PackRejected("format", f"{op}() needs two or more parts: {s}")
            return Join(op, tuple(parse_expr(p) for p in parts))
    m = _LEAF.match(s)
    if not m:
        raise PackRejected("format", f"cannot read expression: {s}")
    op, thr = m["op"], m["thr"]
    if (op in NO_THRESHOLD) != (thr is None):
        raise PackRejected("format", f"{op} {'takes no' if op in NO_THRESHOLD else 'needs a'} threshold: {s}")
    if thr is not None and not (thr.startswith("policy.") or _NUMBER.match(thr)):
        raise PackRejected("format", f"a threshold is policy.<name> or a number: {s}")
    args = tuple(a.strip() for a in m["args"].split(",")) if m["args"] else ()
    return Cmp(Term(m["pred"], args, m["field"]), op, thr)


def leaves(e) -> list[Cmp]:
    return [e] if isinstance(e, Cmp) else [x for a in e.args for x in leaves(a)]


# ---------- the pack ----------

@dataclass(frozen=True)
class Indicator:
    id: str
    is_core: bool
    tools: tuple[str, ...]
    expr: object
    n_min: dict
    short_is: str
    coverage_basis: str
    source: str
    precondition: object = None
    not_evaluable_when: object = None
    name: str = ""

    def exprs(self) -> list:
        return [e for e in (self.expr, self.precondition, self.not_evaluable_when) if e is not None]


@dataclass(frozen=True)
class Test:
    id: str
    expr: object
    coverage_basis: str | None = None
    name: str = ""


@dataclass(frozen=True)
class LookAlike:
    id: str
    tests: tuple[Test, ...]
    explains: tuple[str, ...]
    reference_types: tuple[str, ...]
    min_age_periods: int | None = None
    demote_to_unclassified: tuple[str, ...] = ()
    name: str = ""


@dataclass(frozen=True)
class Detector:
    """A detector of the package (1.2): it fires when `expr` holds, or, without one, when every indicator it
    names is met. The indicators are also what its alert cites."""
    id: str
    kind: str
    indicators: tuple[str, ...]
    reason_code: str
    expr: object = None
    expr_text: str | None = None


@dataclass(frozen=True)
class Pack:
    typology_id: str
    version: int
    raw: dict = field(repr=False, hash=False, compare=False)
    indicators: dict[str, Indicator] = field(default_factory=dict)
    look_alikes: dict[str, LookAlike] = field(default_factory=dict)
    predicates: dict[str, dict] = field(default_factory=dict)
    detectors: dict[str, Detector] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return self.raw["name"]

    def core_indicators(self) -> list[str]:
        return [i for i, x in self.indicators.items() if x.is_core]

    def all_exprs(self) -> list:
        out = [e for x in self.indicators.values() for e in x.exprs()]
        out += [d.expr for d in self.detectors.values() if d.expr is not None]
        return out + [t.expr for la in self.look_alikes.values() for t in la.tests]

    def tools(self) -> set[str]:
        return set(self.raw.get("tool_refs") or {})


def _short_is(text: str) -> str:
    t = str(text).strip()
    if t.startswith("failed nếu coverage") or t == "failed_if_covered":
        return SHORT_IS["failed_if_covered"]
    if t in SHORT_IS:
        return SHORT_IS[t]
    raise PackRejected("format", f"unknown short_is: {t}")


def load_pack(doc: dict) -> Pack:
    """Builds a Pack from the file's dictionary. Format faults raise; the G-checks are `check_pack`."""
    missing = [k for k in REQUIRED + MAY_BE_EMPTY if k not in doc]
    if missing:
        raise PackRejected("format", f"missing {', '.join(missing)}")
    tid = doc["typology_id"]
    inds: dict[str, Indicator] = {}
    for iid, d in (doc["indicators"] or {}).items():
        lack = [k for k in INDICATOR_KEYS if k not in d]
        if lack:
            raise PackRejected("format", f"indicator {iid}: missing {', '.join(lack)}")
        inds[iid] = Indicator(
            iid, bool(d["is_core"]), tuple(d["tools"]), parse_expr(d["expr"]), dict(d["n_min"] or {}),
            _short_is(d["short_is"]), d["coverage_basis"], d["source"],
            parse_expr(d["precondition"]) if d.get("precondition") else None,
            parse_expr(d["not_evaluable_when"]) if d.get("not_evaluable_when") else None, d.get("name", ""))
    las: dict[str, LookAlike] = {}
    for lid, d in (doc["look_alikes"] or {}).items():
        lack = [k for k in LOOK_ALIKE_KEYS if k not in d]
        if lack:
            raise PackRejected("format", f"look-alike {lid}: missing {', '.join(lack)}")
        tests = tuple(Test(t, parse_expr(x["expr"]), x.get("coverage_basis"), x.get("name", ""))
                      for t, x in (d["tests"] or {}).items())
        demote = tuple(d.get("demote_to_unclassified") or ())
        if set(demote) - {t.id for t in tests}:
            raise PackRejected("format", f"look-alike {lid}: demote_to_unclassified names a test it does not have")
        las[lid] = LookAlike(lid, tests, tuple(d["explains"]), tuple(d["reference_types"]),
                             int(d["min_age_periods"]) if d.get("min_age_periods") is not None else None, demote,
                             d.get("name", ""))
    preds = dict(doc["predicates"] or {})
    for name, e in preds.items():
        lack = [k for k in PREDICATE_KEYS if k not in e]
        if lack:
            raise PackRejected("format", f"predicate {name}: missing {', '.join(lack)}")
    dets: dict[str, Detector] = {}
    for did, d in ((doc.get("package") or {}).get("detectors") or {}).items():
        text = d.get("expr")
        dets[did] = Detector(did, d["kind"], tuple(d.get("indicators") or ()), d["reason_code"],
                             parse_expr(text) if text is not None else None, text)
    if set(doc["detector_refs"] or ()) != set(dets):
        raise PackRejected("format", "detector_refs and package.detectors name different detectors")
    name = doc["name"]
    if not isinstance(name, str) or not name.strip() or len(name) > NAME_MAX:
        raise PackRejected("format", f"name is a short text of at most {NAME_MAX} characters")
    # imported here: the dossier reads packs through the tools
    from .dossier import FORBIDDEN_TERMS
    if any(w in name.lower() for w in FORBIDDEN_TERMS):
        raise PackRejected("format", "name uses a word of policy.forbidden_terms")
    return Pack(tid, int(doc["version"]), doc, inds, las, preds, dets)


# ---------- load checks 6.G1–G9 ----------

def _label_s(text: str) -> int:
    m = re.search(r"S(\d)", str(text))
    return int(m.group(1)) if m else 0


def _floors() -> dict[str, int]:
    """6.G6 floors, from the row types the pack's tools read: references carry the label of the reference
    columns, attributes the label of the other columns."""
    refs = max(c.s for rt in ROW_TYPES.values() for c in rt.cols if c.s >= 2)
    attrs = max(c.s for rt in ROW_TYPES.values() for c in rt.cols if c.s < 2)
    return {"component_refs": refs, "finding_attributes": attrs}


@dataclass
class Environment:
    """What a pack is checked against: the core, the packs in force, the policy version, the reference set."""
    core_tools: frozenset[str]
    registry_lists: frozenset[str]
    gated_allocation: frozenset[str]                         # core allocation steps a pack may switch on by a gate
    policy_values: dict = field(default_factory=dict)       # the policy version the pack points to
    packs: dict[str, Pack] = field(default_factory=dict)    # other packs in force, by typology_id
    reference_counts: dict[str, int] | None = None          # clusters per reference type in the current set
    ref_min_per_type: int = 50


def _used_predicates(pack: Pack) -> set[str]:
    return {c.term.predicate for e in pack.all_exprs() for c in leaves(e)}


def _used_policy(pack: Pack) -> set[str]:
    return {n for e in pack.all_exprs() for c in leaves(e) if (n := c.policy_name())}


def _pack_names(p: Pack) -> set[str]:
    raw = p.raw
    return (set(p.predicates) | p.tools() | set(raw.get("finding_kinds") or {}) | set(p.detectors)
            | {v for vs in (raw.get("registry_values") or {}).values() for v in vs})


def check_pack(pack: Pack, env: Environment) -> list[str]:
    """Every failing line, as '<code>: <detail>'. Empty means the pack may be published (6.T1)."""
    out: list[str] = []
    raw, tid = pack.raw, pack.typology_id
    tools = set(env.core_tools) | pack.tools()
    others = {k: v for k, v in env.packs.items() if k != tid}
    other_preds = {n for p in others.values() for n in p.predicates}
    # G1: everything used exists in the core or in this pack
    for where, ts in ([(f"indicator {i}", x.tools) for i, x in pack.indicators.items()]
                      + [(f"predicate {n}", e["tools"]) for n, e in pack.predicates.items()]):
        for t in ts:
            if t not in tools and t != "finding":
                out.append(f"G1: {where} uses tool {t} that is neither in the core nor in the pack")
    for name in sorted(_used_predicates(pack)):
        if name not in CORE_PREDICATES and name not in pack.predicates and name not in other_preds:
            out.append(f"G1: predicate {name} is not declared")
    for lst in raw.get("registry_values") or {}:
        if lst not in env.registry_lists:
            out.append(f"G1: registry list {lst} does not exist")
    for method, d in (raw.get("allocation_methods") or {}).items():
        if method not in env.gated_allocation:
            out.append(f"G1: allocation method {method} is not one the core can switch on")
        if d.get("gate") and d["gate"].split(".")[0] not in pack.predicates:
            out.append(f"G1: allocation gate {d['gate']} is not a predicate of the pack")
        if d.get("uses_finding") and d["uses_finding"] not in (raw.get("finding_kinds") or {}):
            out.append(f"G1: allocation uses finding kind {d['uses_finding']} that the pack does not define")
    for did, d in pack.detectors.items():
        for i in d.indicators:
            if i not in pack.indicators:
                out.append(f"G1: detector {did} reads indicator {i} that does not exist")
    # G2: new names live in the pack's namespace and redefine nothing
    for name in pack.predicates:
        if name.split(":", 1)[0] != tid or ":" not in name:
            out.append(f"G2: predicate {name} is not named {tid}:<name>")
        elif name.split(":", 1)[1] in CORE_PREDICATES:
            out.append(f"G2: predicate {name} redefines a core predicate")
    for lst, vals in (raw.get("registry_values") or {}).items():
        for v in vals:
            if not str(v).startswith(tid + ":"):
                out.append(f"G2: registry value {v} is not named {tid}:<name>")
    for did in pack.detectors:
        if not did.startswith(tid + "."):
            out.append(f"G2: detector {did} is not named {tid}.<name>")
    for t in pack.tools():
        if t in env.core_tools:
            out.append(f"G2: tool {t} redefines a core tool")
    for oid, p in others.items():
        for n in sorted(_pack_names(pack) & _pack_names(p)):
            out.append(f"G2: {n} is already defined by pack {oid}")
    # G3: explains point to real indicators of this pack or of a pack in force
    for lid, la in pack.look_alikes.items():
        for x in la.explains:
            owner, _, ind = x.partition(":")
            src = pack if owner == tid else others.get(owner)
            if src is None or ind not in src.indicators:
                out.append(f"G3: look-alike {lid} explains {x}, which does not exist")
    # G4
    if not pack.core_indicators():
        out.append("G4: the pack has no core indicator")
    if not pack.look_alikes:
        out.append("G4: the pack has no look-alike")
    # G5: every policy value used has a value in the policy version
    for n in sorted(_used_policy(pack)):
        if n not in env.policy_values:
            out.append(f"G5: policy.{n} has no value in the policy version")
    # G6: labels of derived things are not lower than their inputs
    floors = _floors()
    for k, floor in floors.items():
        if k in (raw.get("labels") or {}) and _label_s(raw["labels"][k]) < floor:
            out.append(f"G6: {k} labelled S{_label_s(raw['labels'][k])}, below its input S{floor}")
    # G7: every reference type has enough clusters in the current reference set
    for lid, la in pack.look_alikes.items():
        for rt in la.reference_types:
            n = (env.reference_counts or {}).get(rt, 0)
            if n < env.ref_min_per_type:
                out.append(f"G7: reference type {rt} of {lid} has {n} clusters, needs {env.ref_min_per_type}")
    # G9: a look-alike that covers a core indicator needs a coverage basis on every test
    for lid, la in pack.look_alikes.items():
        if covers_core(la, pack, others):
            for t in la.tests:
                if not t.coverage_basis:
                    out.append(f"G9: look-alike {lid} covers a core indicator; test {t.id} has no coverage_basis")
    return out


def covers_core(la: LookAlike, pack: Pack, others: dict[str, Pack] | None = None) -> bool:
    for x in la.explains:
        owner, _, ind = x.partition(":")
        src = pack if owner == pack.typology_id else (others or {}).get(owner)
        if src is not None and ind in src.indicators and src.indicators[ind].is_core:
            return True
    return False


# ---------- 6.G8: a pack's own tool code ----------

ALLOWED_IMPORTS = frozenset({"__future__", "collections", "dataclasses", "datetime", "decimal", "fractions", "functools",
                             "itertools", "math", "statistics", "typing", "evidentia.packapi"})
FORBIDDEN_NAMES = frozenset({"open", "eval", "exec", "compile", "__import__", "globals", "locals", "vars", "input",
                             "breakpoint", "getattr", "setattr", "delattr", "memoryview"})


def audit_source(src: str) -> list[str]:
    """6.G8 at load time: the pack's code imports only plain computing modules and the core's read-only pack
    API, and does not reach files, the network, the interpreter or private attributes."""
    out = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Import):
            out += [f"G8: imports {a.name}" for a in node.names if a.name not in ALLOWED_IMPORTS]
        elif isinstance(node, ast.ImportFrom):
            mod = ("." * node.level) + (node.module or "")
            if mod not in ALLOWED_IMPORTS:              # a relative import starts with "." and is never allowed
                out.append(f"G8: imports from {mod}")
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            out.append(f"G8: uses {node.id}")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            out.append(f"G8: reaches {node.attr}")
    return out


# ---------- publishing ----------

def payload(pack: Pack, policy_version: str, approved_by: list[str]) -> dict:
    """The TypologyPublished payload. The catalogue types its maps as <id,id>: each definition is written as the
    content hash of its canonical form, and the pack file is the content the hash pins (replay loads the file and
    compares)."""
    raw = pack.raw

    def hashed(m) -> dict:
        return {k: content_hash(v) for k, v in (m or {}).items()}

    out = {"typology_id": pack.typology_id, "name": pack.name, "version": pack.version, "policy_version": policy_version,
           "approved_by": sorted(set(approved_by)),
           "detector_refs": list(raw["detector_refs"]), "dossier_template": raw["dossier_template"],
           "tool_refs": {k: int(v) for k, v in (raw["tool_refs"] or {}).items()},
           "labels": {k: str(v) for k, v in (raw["labels"] or {}).items()}}
    for k in ("indicators", "look_alikes", "registry_values", "finding_kinds", "edge_kinds", "event_schemas",
              "projection_rules", "predicates", "action_templates", "canonical_params", "allocation_methods"):
        out[k] = hashed(raw.get(k))
    return out


def detector_payloads(pack: Pack, policy_version: str, approved_by: str) -> list[dict]:
    """One DetectorRuleActivated per detector of the package (3.1)."""
    out = []
    for did, d in sorted(pack.detectors.items()):
        definition = {"indicators": content_hash(list(d.indicators)), "reason_code": d.reason_code,
                      "pack": f"{pack.typology_id}@{pack.version}",
                      "expr": content_hash(d.expr_text) if d.expr_text is not None else "none"}
        out.append({"rule_id": did, "version": pack.version, "definition": definition, "detector_kind": d.kind,
                    "typology_id": pack.typology_id, "thresholds_ref": policy_version,
                    "policy_version": policy_version, "approved_by": approved_by})
    return out


def matches(pack: Pack, published: dict) -> bool:
    """Replay: the file loaded now is the one the ledger pinned."""
    return payload(pack, published["policy_version"], published["approved_by"]) == published


# ---------- 3.4 versions ----------

def change_kind(old: Pack, new: Pack) -> str:
    """'loosen' when the new version can only clear more: explains grows, a core flag is dropped, a look-alike
    test is dropped, an indicator threshold is lowered for >=, raised for <=. Anything else is 'tighten'."""
    for lid, la in new.look_alikes.items():
        before = old.look_alikes.get(lid)
        if before is None:
            if la.explains:
                return "loosen"               # a new look-alike that explains something clears more
            continue
        if set(la.explains) - set(before.explains):
            return "loosen"
        if {t.id for t in before.tests} - {t.id for t in la.tests}:
            return "loosen"
    for iid, ind in old.indicators.items():
        now = new.indicators.get(iid)
        if now is None:
            continue
        if ind.is_core and not now.is_core:
            return "loosen"
        for a, b in zip(leaves(ind.expr), leaves(now.expr), strict=False):
            if a.term != b.term or a.op != b.op or a.threshold == b.threshold:
                continue
            if not (a.threshold and b.threshold and _NUMBER.match(a.threshold) and _NUMBER.match(b.threshold)):
                return "loosen"               # a threshold moved to another policy name: cannot tell, treat as loosen
            lower = Fraction(b.threshold) < Fraction(a.threshold)
            if (a.op in (">=", ">") and lower) or (a.op in ("<=", "<") and not lower):
                return "loosen"
    return "tighten"


def version_problems(old: Pack | None, new: Pack, approvers: list[str]) -> list[str]:
    """3.4: versions go up by one; a loosening needs two different approvers, anything else one."""
    out = []
    want = 1 if old is None else old.version + 1
    if new.version != want:
        out.append(f"version: expected {want}, got {new.version}")
    need = 1 if old is None else APPROVERS[change_kind(old, new)]
    if len(set(approvers)) < need:
        out.append(f"approvers: {need} needed, {len(set(approvers))} given")
    return out


# ---------- 3.2 reading an indicator ----------

def read_indicator(ind: Indicator, *, expr: str, precondition: str | None = None, ne_when: str | None = None,
                   enough: bool = True, covered: bool | None = None, sensitive_leaf: bool = False) -> str:
    """The state of one indicator from what its parts evaluated to (TRUE / FALSE / NE from part 3).

    `enough`: n_min is met. `covered`: coverage reaches the policy minimum on the indicator's coverage basis
    (None: it could not be computed). `sensitive_leaf`: the expression has a leaf that unseen data could turn
    (part 3 section 4), so it needs coverage to stand."""
    if ind.not_evaluable_when is not None and ne_when == TRUE and expr == TRUE:
        return NOT_EVALUABLE
    if ind.precondition is not None and precondition != TRUE:
        return FAILED if precondition == FALSE and covered else NOT_EVALUABLE
    if not enough:
        if ind.short_is == "failed_if_covered":
            return FAILED if covered else NOT_EVALUABLE
        return FAILED if ind.short_is == "failed" else NOT_EVALUABLE
    if expr == NE:
        return NOT_EVALUABLE
    if sensitive_leaf and not covered:
        return NOT_EVALUABLE
    return MET if expr == TRUE else FAILED


def is_sensitive(e, specs: dict[str, PredicateSpec]) -> bool:
    """Whether any leaf of the expression is sensitive to unseen data (part 3 section 4.1)."""
    return any(sensitive(specs[c.term.predicate], c.op) for c in leaves(e) if c.term.predicate in specs)


def look_alike_state(la: LookAlike, tests: dict[str, str], *, coverages: dict[str, Fraction | None],
                     covers_core_ind: bool, coverage_core_min: Fraction, age_periods: int | None = None) -> str:
    """A look-alike stands (MET) when every distinguishing test holds (4.5). Below its minimum age it does not
    stand. Covering a core indicator needs coverage ≥ coverage_core_min on every test (6.G9, 6.Q4)."""
    if la.min_age_periods is not None and (age_periods is None or age_periods < la.min_age_periods):
        return FAILED
    state = combine("all", [tests.get(t.id, NE) for t in la.tests])
    thin = any(coverages.get(t.id) is None or coverages[t.id] < coverage_core_min for t in la.tests)
    if state == TRUE and covers_core_ind and thin:
        return NOT_EVALUABLE
    return {TRUE: MET, FALSE: FAILED, NE: NOT_EVALUABLE}[state]


def demoted(la: LookAlike, tests: dict[str, str]) -> bool:
    """A failed `demote_to_unclassified` test sends the cluster to "unclassified" instead of clearing it (4.5)."""
    return any(tests.get(t) == FALSE for t in la.demote_to_unclassified)


# ---------- the write gate for TypologyPublished ----------

class PackShelf:
    """The pack files the institution holds, by (typology_id, version).

    It is the ledger's gate for TypologyPublished: the payload must be the file's, the file must pass 6.G1–G9
    against the packs in force at that offset, and the version step must have the approvers its payload names
    (3.4), the publisher among them."""

    def __init__(self, env: Environment):
        self.env = env
        self.files: dict[tuple[str, int], Pack] = {}

    def add(self, pack: Pack) -> None:
        self.files[(pack.typology_id, pack.version)] = pack

    def in_force(self, ledger) -> dict[str, Pack]:
        out: dict[str, Pack] = {}
        for e in ledger.scan(type_="TypologyPublished"):
            got = self.files.get((e["payload"]["typology_id"], e["payload"]["version"]))
            if got is not None:
                out[got.typology_id] = got
        return out

    def gate(self, published: dict, who, ledger) -> list[str]:
        got = self.files.get((published["typology_id"], published["version"]))
        if got is None:
            return ["the pack file for this version is not on the shelf"]
        pack, approvers = got, list(published["approved_by"])
        if not matches(pack, published):
            return ["the payload is not the pack file's"]
        if who.id not in approvers:
            return ["the publisher is not one of the approvers"]
        live = self.in_force(ledger)
        env = replace(self.env, packs=live)
        return check_pack(pack, env) + version_problems(live.get(pack.typology_id), pack, approvers)


def load_code(path: str):
    """Loads a pack's tool code after the 6.G8 audit. The module name comes from the file's hash, never from the
    pack's name."""
    import importlib.util
    import sys
    from pathlib import Path

    src = Path(path).read_text(encoding="utf-8")
    bad = audit_source(src)
    if bad:
        raise PackRejected("G8", "; ".join(bad))
    name = "evidentia_pack_" + content_hash(src)[:16]
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod                              # dataclasses look their module up while defining
    spec.loader.exec_module(mod)
    return mod
