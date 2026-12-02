"""Which model may do which job (part 8 sections 1.2, 6 and 6.1).

The provider list lives in the policy in force (8.G5), one row per provider, written as flat keys of the policy values:

    provider.<name>.model            the model id
    provider.<name>.endpoint         https://host/...
    provider.<name>.region
    provider.<name>.retention_days   an integer
    provider.<name>.trains_on_data   true | false
    provider.<name>.contract_ref
    provider.<name>.roles            comma list: investigator, challenger, triage
    provider.<name>.synthetic_only   true | false (absent = false)

A row that is malformed, keeps data longer than `policy.provider_retention_max` or trains on it, is dropped unless it
is `synthetic_only` (8.D2). A `synthetic_only` row counts only on a synthetic ledger, and only in a policy that was
activated as a loosening by two people under a version named "demo" (8.D3); otherwise it is as if it were not there.
Dropping is the only failure: nothing here ever widens what the gate may do.

Jobs that never leave the institution (section 1.2) go to the inside model or do not run (8.Q10).
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

PREFIX = "provider."
FIELDS = ("model", "endpoint", "region", "retention_days", "trains_on_data", "contract_ref", "roles")
OUTSIDE_ROLES = frozenset({"investigator", "challenger", "triage"})
INSIDE_ONLY = frozenset({"sealed", "purpose_classification", "reviewer_question", "safety", "unprojectable"})
RETENTION_MAX = 0                    # policy.provider_retention_max, days


@dataclass(frozen=True)
class Provider:
    name: str
    model: str
    endpoint: str
    region: str
    retention_days: int
    trains_on_data: bool
    contract_ref: str
    roles: frozenset[str]
    synthetic_only: bool = False

    @property
    def host(self) -> str:
        return urlsplit(self.endpoint).hostname or ""


@dataclass(frozen=True)
class Route:
    where: str | None                # outside | inside | None
    provider: Provider | None = None
    reason: str = ""


def _bool(x: str) -> bool:
    if x not in ("true", "false"):
        raise ValueError(x)
    return x == "true"


def parse(values: dict) -> tuple[list[Provider], list[str]]:
    """The rows in the policy values, and the names of rows that could not be read."""
    rows: dict[str, dict[str, str]] = {}
    for k, v in values.items():
        if k.startswith(PREFIX) and k.count(".") == 2:
            _, name, f = k.split(".")
            rows.setdefault(name, {})[f] = v
    out, bad = [], []
    for name in sorted(rows):
        r = rows[name]
        try:
            if any(f not in r for f in FIELDS) or set(r) - set(FIELDS) - {"synthetic_only"}:
                raise ValueError("fields")
            parts = urlsplit(r["endpoint"])
            if parts.scheme != "https" or not parts.hostname:
                raise ValueError("endpoint")
            roles = frozenset(x.strip() for x in r["roles"].split(",") if x.strip())
            if not roles or roles - OUTSIDE_ROLES:
                raise ValueError("roles")
            retention = int(r["retention_days"])
            if retention < 0:
                raise ValueError("retention")
            out.append(Provider(name, r["model"], r["endpoint"], r["region"], retention, _bool(r["trains_on_data"]),
                                r["contract_ref"], roles, _bool(r.get("synthetic_only", "false"))))
        except ValueError:
            bad.append(name)
    return out, bad


def usable(activation: dict | None, ledger_kind: str) -> list[Provider]:
    """The rows the gate may send through now, given the activation in force and the kind of ledger."""
    if activation is None:
        return []
    values = activation["values"]
    rows, _ = parse(values)
    try:
        retention_max = int(values.get("provider_retention_max", RETENTION_MAX))
    except ValueError:
        retention_max = RETENTION_MAX
    demo_ok = (activation["change_kind"] == "loosen" and len(set(activation["activated_by"])) >= 2
               and "demo" in activation["policy_version"])
    out = []
    for p in rows:
        risky = p.trains_on_data or p.retention_days > retention_max
        if risky and not p.synthetic_only:                                       # 8.D2
            continue
        if p.synthetic_only and not (ledger_kind == "synthetic" and demo_ok):  # 8.D2, 8.D3, 8.T36
            continue
        out.append(p)
    return out


def route(role: str, read_mode: str, providers: list[Provider], inside: bool, inside_all: bool = False) -> Route:
    """The model for one job. Inside-only jobs, a sealed case, or a gate that has sent everything inside, go to the
    inside model or nowhere (8.Q10). Otherwise the first listed provider that takes the role, then the inside model."""
    if role not in OUTSIDE_ROLES or read_mode != "open" or inside_all:      # INSIDE_ONLY, and any unknown job
        return Route("inside") if inside else Route(None, reason="no_inside_model")
    for p in providers:
        if role in p.roles:
            return Route("outside", p)
    return Route("inside") if inside else Route(None, reason="no_model")
