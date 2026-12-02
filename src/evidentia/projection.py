"""The projection for a model outside the institution (part 8 section 3): aliases, money, time, and the way back.

Nothing here lowers the S label of anything (8.P1). The ledger, the checker and the tools see original values only;
the projection is redone each time a prompt is built (8.P3), and computed values (shares, ranks, flags) come from the
tools on the originals before it (8.P2).

    alias   prefix ‖ base32(HMAC(case key, label ‖ kind ‖ id))[:10]; "model" for the model, "view" for the screen
    money   × k, k = exp(U), U uniform on [ln 0.2, ln 5] from HMAC(case key, "k"), not within 5% of a power of ten;
            three significant figures, written 1.37e9
    time    moved back 52 to 260 whole weeks from HMAC(case key, "t"); hour and weekday kept; floored to 5 minutes

Section 3.5 says it plainly: the money and time layer keeps no secret from a provider who wants to know. It stops
casual search and exact joins. What keeps the data in is that no S2 value and no free text goes out.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, localcontext
from fractions import Fraction
from math import ceil, floor

from .canon import fmt_time, parse_time
from .funded_by import METHODS
from .rows import ROW_TYPES
from .tools import LINK_KINDS, ToolError

ALIAS_LEN, ALIAS_GROW = 10, 4
FIVE_MIN_US = 5 * 60 * 1_000_000
WEEK_US = 7 * 24 * 3600 * 1_000_000
SHIFT_WEEKS = (52, 260)
K_RANGE = (Decimal("0.2"), Decimal(5))
K_GAP = Fraction(5, 100)                     # no factor within 5% of a power of ten
SIG = 3
PREFIX = {"acc": "acc", "party": "pty", "ent": "ent", "dev": "dev", "t": "trf", "ev": "ref", "step": "stp"}
ALIAS_RE = re.compile(r"\b(?:acc|pty|ent|dev|trf|ref|stp|oth)_[a-z2-7]{10}(?:[a-z2-7]{4})*\b")

TIME_COLS = frozenset({"first_at", "last_at", "source_at", "first_in", "first_out"})
PERIOD_COLS = frozenset({"period"})
RATIO_COLS = frozenset({"share", "out_over_new_in", "round_share", "c", "coverage"})
TECH_COLS = frozenset({"handle", "id", "step_id", "public_id", "offset"})
REST_COLS = frozenset({"rest", "rows"})            # the one row for the rest of a cut view (3.C5): a flag, a count
DROP_COLS = {"R_indicator": frozenset({"value", "threshold"})}      # money or count by indicator: not projected yet
ENUMS = {"method": frozenset(METHODS), "kind": frozenset(LINK_KINDS)}
CODE_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
INDICATOR_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}:[A-Za-z][A-Za-z0-9_]{0,19}$")   # typology:I1, a pack's own name


def _mac(key: bytes, *parts: str) -> bytes:
    return hmac.new(key, "\x1f".join(parts).encode(), hashlib.sha256).digest()


def kind_of(ident: str) -> str:
    head = re.split(r"[:_]", ident, maxsplit=1)[0]
    return head if head in PREFIX else "oth"


# ---------- aliases (3.2) ----------

class Aliases:
    """One table per case and label. Stable inside a case, different across cases; the model's and the viewer's
    differ (8.Q9). On a clash both names grow by four characters; the short name then means nothing."""

    def __init__(self, key: bytes, label: str = "model", length: int = ALIAS_LEN):
        self.key, self.label, self.length = key, label, length
        self.by_id: dict[str, str] = {}
        self.by_alias: dict[str, str | None] = {}         # None: the name of a clash, taken by nobody

    def _name(self, ident: str, n: int) -> str:
        k = kind_of(ident)
        b = base64.b32encode(_mac(self.key, self.label, k, ident)).decode().lower().rstrip("=")
        return f"{PREFIX.get(k, 'oth')}_{b[:n]}"

    def of(self, ident: str) -> str:
        if ident in self.by_id:
            return self.by_id[ident]
        n = self.length
        name = self._name(ident, n)
        while name in self.by_alias:
            other = self.by_alias[name]
            self.by_alias[name] = None
            if other is not None:
                longer = self._name(other, len(self.by_id[other].split("_", 1)[1]) + ALIAS_GROW)
                self.by_id[other], self.by_alias[longer] = longer, other
            n += ALIAS_GROW
            name = self._name(ident, n)
        self.by_id[ident], self.by_alias[name] = name, ident
        return name

    def back(self, alias: str) -> str:
        """3.6: an alias the table does not hold is a semantic error, never a guess (8.T11)."""
        ident = self.by_alias.get(alias)
        if ident is None:
            raise ToolError("semantic", "unknown_alias")
        return ident


# ---------- money (3.3) ----------

def money_factor(key: bytes) -> Fraction:
    lo, hi = K_RANGE
    i = 0
    while True:
        u = Fraction(int.from_bytes(_mac(key, "k", str(i))[:8], "big"), 2 ** 64)
        with localcontext() as c:
            c.prec = 34
            k = Fraction((lo.ln() + (hi.ln() - lo.ln()) * Decimal(u.numerator) / Decimal(u.denominator)).exp())
        if abs(k - 1) >= K_GAP:              # 1 is the only power of ten in [0.2, 5]
            return k
        i += 1


def _decade(y: Fraction) -> int:
    """e with 10^e <= y < 10^(e+1), for y > 0."""
    e = len(str(y.numerator)) - len(str(y.denominator))
    while Fraction(10) ** e > y:
        e -= 1
    while Fraction(10) ** (e + 1) <= y:
        e += 1
    return e


def round_sig(y: Fraction) -> tuple[int, int]:
    """(signed mantissa in 100..999, exponent e): y ≈ mantissa × 10^(e-2), half away from zero. (0, 0) for zero."""
    if y == 0:
        return 0, 0
    a = abs(y)
    e = _decade(a)
    n = floor(a / Fraction(10) ** (e - SIG + 1) + Fraction(1, 2))
    if n == 10 ** SIG:
        n, e = 10 ** (SIG - 1), e + 1
    return (n if y > 0 else -n), e


def value_of(m: int, e: int) -> Fraction:
    return Fraction(m) * Fraction(10) ** (e - SIG + 1)


def fmt_sci(m: int, e: int) -> str:
    if m == 0:
        return "0"
    s = str(abs(m))
    return f"{'-' if m < 0 else ''}{s[0]}.{s[1:]}e{e}"


def parse_sci(s) -> Fraction:
    if isinstance(s, int):
        return Fraction(s)
    t = str(s).strip().lower()
    if not re.fullmatch(r"-?\d+(\.\d+)?(e-?\d+)?", t):
        raise ToolError("semantic", "bad_number")
    mant, _, exp = t.partition("e")
    return Fraction(mant) * Fraction(10) ** int(exp or 0)


def _edges(m: int, e: int) -> tuple[Fraction, Fraction]:
    """The displayed m covers y in [lo, hi] (ends shared with neighbours; we only use them to loosen)."""
    if m == 0:
        return Fraction(0), Fraction(0)
    n = abs(m)
    step = Fraction(10) ** (e - SIG + 1)
    lo = (n - Fraction(1, 2)) * step if n > 10 ** (SIG - 1) else (n - Fraction(1, 20)) * step
    hi = (n + Fraction(1, 2)) * step
    return (lo, hi) if m > 0 else (-hi, -lo)


def _ceil_sig(x: Fraction) -> tuple[int, int]:
    """The smallest displayable value >= x."""
    m, e = round_sig(x)
    if value_of(m, e) >= x:
        return m, e
    if m > 0:
        return (m + 1, e) if m + 1 < 10 ** SIG else (10 ** (SIG - 1), e + 1)
    if m < 0:
        return (m + 1, e) if -(m + 1) >= 10 ** (SIG - 1) else (-(10 ** SIG - 1), e - 1)
    return 1, 0                                         # nothing displayable sits between 0 and a positive x here


def _floor_sig(x: Fraction) -> tuple[int, int]:
    m, e = _ceil_sig(-x)
    return -m, e


@dataclass
class Money:
    k: Fraction

    def show(self, v: int) -> str:
        return fmt_sci(*round_sig(v * self.k))

    def back(self, op: str, x) -> int | tuple[int, int]:
        """The original-scale bound for a condition the model wrote on what it saw (3.3). A claim true on the screen
        stays true on the originals (8.T9), and a filter keeps exactly the rows the model saw, but for an amount
        that lands on a rounding midpoint."""
        if op in ("=", "!="):
            raise ToolError("semantic", "eq_on_money_use_in")
        if op == ">=":
            return ceil(_edges(*_ceil_sig(parse_sci(x)))[0] / self.k)
        if op == "<=":
            return floor(_edges(*_floor_sig(parse_sci(x)))[1] / self.k)
        if op == "in":
            a, b = x
            return self.back(">=", a), self.back("<=", b)
        raise ToolError("semantic", "bad_operator")


# ---------- time (3.4) ----------

def time_shift_weeks(key: bytes) -> int:
    lo, hi = SHIFT_WEEKS
    return lo + int.from_bytes(_mac(key, "t")[:8], "big") % (hi - lo + 1)


def _minute(us: int) -> str:
    return fmt_time(us)[:16] + "Z"


@dataclass
class Clock:
    weeks: int

    @property
    def shift_us(self) -> int:
        return self.weeks * WEEK_US

    def show(self, t: str | int | None):
        if t is None:
            return "missing"
        us = parse_time(t) if isinstance(t, str) else t
        moved = us - self.shift_us
        return _minute(moved - moved % FIVE_MIN_US)

    def show_period(self, p: int) -> int:
        return p - self.weeks

    def show_day(self, d: str) -> str:
        return (date.fromisoformat(d) - timedelta(weeks=self.weeks)).isoformat()

    def back(self, op: str, x: str) -> int | tuple[int, int]:
        """In µs on the original clock. `>=` keeps the moment; `<=` reaches to the end of the five minutes."""
        if op in ("=", "!="):
            raise ToolError("semantic", "eq_on_time_use_in")
        if op == "in":
            a, b = x
            return self.back(">=", a), self.back("<=", b)
        if op not in (">=", "<="):
            raise ToolError("semantic", "bad_operator")
        us = _parse_minute(x) + self.shift_us
        return us if op == ">=" else us - us % FIVE_MIN_US + FIVE_MIN_US - 1

    def back_period(self, p: int) -> int:
        return int(p) + self.weeks

    def back_window(self, w: dict) -> dict:
        """A window the model wrote: moved back exactly, then widened to whole days, as every window is."""
        out = {}
        for end in ("from", "to"):
            if w.get(end) is None:
                continue
            s = str(w[end])
            d = date.fromisoformat(s if len(s) == 10 else fmt_time(_parse_minute(s))[:10])
            out[end] = (d + timedelta(weeks=self.weeks)).isoformat()
        return out


def _parse_minute(x: str) -> int:
    s = str(x).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z", s):
        s = s[:-1] + ":00.000000Z"
    try:
        return parse_time(s)
    except Exception as e:
        raise ToolError("semantic", "bad_time") from e


# ---------- the projection of a case ----------

class Projection:
    """What one case shows one model. `outside=False` is a model inside the institution: originals, no aliases
    (8.P4); the column rules on S2 text, S3 and other compartments stay."""

    def __init__(self, key: bytes, outside: bool = True):
        self.outside = outside
        self.aliases = Aliases(key, "model")
        self.view = Aliases(key, "view")
        self.money = Money(money_factor(key) if outside else Fraction(1))
        self.clock = Clock(time_shift_weeks(key) if outside else 0)

    def ref(self, ident: str) -> str:
        return self.aliases.of(ident) if self.outside else ident

    def cell(self, row_type: str, col: str, v):
        """One value, or DROP. Raises when a value has no place (8.G3: the caller drops the whole send)."""
        rt = ROW_TYPES[row_type]
        c = rt.col(col)
        if col in DROP_COLS.get(row_type, ()):
            return DROP
        if col in REST_COLS and c is None and isinstance(v, int):
            return v
        if c is None and col not in TECH_COLS:
            raise ToolError("semantic", "unlabelled_column")
        if v is None:
            return "missing"
        if col in TECH_COLS:
            return self.ref(str(v))
        if c.s >= 3:
            return DROP
        if c.s == 2:
            return self.ref(v) if isinstance(v, str) and _is_ref(v) else DROP
        if c.money:
            return self.money.show(int(v))
        if col in TIME_COLS:
            return self.clock.show(v)
        if col in PERIOD_COLS:
            return self.clock.show_period(int(v))
        if isinstance(v, bool):
            return v
        if isinstance(v, int):
            return v
        if col in RATIO_COLS:
            return str(Fraction(str(v)))
        if isinstance(v, list):
            return [self.code(col, x) for x in v]
        return self.code(col, v)

    @staticmethod
    def code(col: str, v) -> str:
        s = str(v)
        if col == "indicator_id":
            ok = bool(INDICATOR_RE.fullmatch(s))
        else:
            ok = s in ENUMS[col] if col in ENUMS else bool(CODE_RE.fullmatch(s))
        if not ok:
            raise ToolError("semantic", "value_outside_list")
        return s

    def rows(self, row_type: str, rows: list[dict]) -> list[dict]:
        out = []
        for r in rows:
            got = {col: self.cell(row_type, col, v) for col, v in r.items()}
            out.append({k: v for k, v in got.items() if v is not DROP})
        return out

    def tainted(self, row_type: str, col: str) -> bool:
        """An `external` column goes in only with its taint flag (3.1: purpose_category)."""
        c = ROW_TYPES[row_type].col(col)
        return c is not None and c.author == "external"

    # ----- the way back (3.6) -----

    def back_ref(self, alias: str) -> str:
        return self.aliases.back(alias) if self.outside else alias

    def to_view(self, text: str) -> str:
        """Prose from the model: each model alias becomes the viewer's alias (8.T28); an alias the case does not
        hold is a semantic error."""
        return ALIAS_RE.sub(lambda m: self.view.of(self.back_ref(m.group(0))), text)


DROP = object()


def _is_ref(v: str) -> bool:
    return ":" in v or v.startswith(("ev_", "step:"))
