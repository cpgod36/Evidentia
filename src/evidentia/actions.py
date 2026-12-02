"""Actions of a case (part 9 section 2): who may sign, when an action is decided, and when it is settled.

One action, folded from its own events:

    pending -> approved -> effective -> expired | revoked
       |          |    \\-> failed -> rejected | replaced by a new request
       |          \\-> filed (a report: ReportFiled is its execution, 9.A12)
       |-> rejected
       \\-> superseded (a new dossier before enough approvals, 9.A9)

Approvals and rejections are counted apart, by distinct people (9.A7). A split with neither side complete takes a
third person and never a fourth. How many people reject or revoke follows section 2.5; this module has no ledger and
no clock of its own, so every rule here is a pure function of the folded case.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field, fields

HOUR_US = 3_600_000_000
DAY_US = 24 * HOUR_US

SAR = "suspicious_activity_report"
WARNING = "user_warning"
RESTRICTION = "account_restriction"
HELD = frozenset({"contact_customer", "reverification", WARNING})          # held while a report is drafted (2.6)
NOT_SENT = frozenset({"trace_request", "trace_response"})                   # recorded; the gate refuses to send them
SUSPICIOUS = frozenset({"typology", "unclassified"})                        # a suspicious typology or "not yet a typology"

PENDING, APPROVED, REJECTED, SUPERSEDED = "pending", "approved", "rejected", "superseded"
EFFECTIVE, EXPIRED, FAILED, REPLACED, REVOKED, FILED = "effective", "expired", "failed", "replaced", "revoked", "filed"
SETTLED = frozenset({EFFECTIVE, EXPIRED, REVOKED, REJECTED, SUPERSEDED, REPLACED, FILED})     # section 4.1
LIVE = frozenset({PENDING, APPROVED, EFFECTIVE})                                              # 9.A6


@dataclass(frozen=True)
class ActionPolicy:
    """Section 5. Moves into the policy set of part 5."""
    warning_days: int = 30
    restriction_max_days: int = 7
    fence_hours: int = 48
    min_approvals: tuple = ((SAR, 1), (WARNING, 2), (RESTRICTION, 2), ("contact_customer", 1),
                            ("reverification", 1), ("trace_request", 1), ("trace_response", 1))

    def approvals(self, kind: str) -> int:
        """Part 7 section 6: the least number of approvals of a kind; an action template may ask for more."""
        return dict(self.min_approvals).get(kind, 1)

    def expiry_max_us(self, kind: str) -> int | None:
        if kind == WARNING:
            return self.warning_days * DAY_US
        if kind == RESTRICTION:
            return self.restriction_max_days * DAY_US
        return None


POLICY = ActionPolicy()


@dataclass
class Action:
    kind: str
    target: str
    required: int
    produced_by: str
    proposer: str | None                 # the person who proposed it; None for the agent's and the core's drafts
    dossier: tuple[str, int]
    requested_at: int
    seq: int = 0                         # order of request within the case
    approvals: set[str] = field(default_factory=set)
    rejections: set[str] = field(default_factory=set)
    revokers: set[str] = field(default_factory=set)
    escalated: bool = False
    executed: str | None = None          # done | failed
    expires_at: int | None = None
    filed: bool = False
    justification: tuple[str, ...] = ()
    doubted_at: int | None = None        # a claim of its justification turned false, or its target left the cluster
    session: bool = False                # drafted by the core in the 48-hour escalation (9.R2)
    rejected_at: int | None = None       # the last rejection

    def clone(self) -> Action:
        """A copy whose sets are its own."""
        c = copy.copy(self)
        for f in fields(self):
            if isinstance(v := getattr(self, f.name), set):
                setattr(c, f.name, set(v))
        return c

    @property
    def signers(self) -> set[str]:
        return self.approvals | self.rejections

    def state(self, now: int, latest: tuple[str, int] | None, reject_need: int, revoke_need: int,
              replaced: bool = False) -> str:
        if self.filed:
            return FILED
        if len(self.revokers) >= revoke_need:
            return REVOKED
        if self.executed == "done":
            return EXPIRED if self.expires_at is not None and now >= self.expires_at else EFFECTIVE
        if len(self.rejections) >= reject_need:
            return REJECTED
        if self.executed == "failed":
            return REPLACED if replaced else FAILED
        if len(self.approvals) >= self.required:
            return APPROVED
        if latest is not None and self.dossier != latest:
            return SUPERSEDED
        return PENDING


def reject_need(kind: str, verdicts: tuple[str, str] | None) -> int:
    """Section 2.5: two people reject a report while either verdict is suspicious, and a warning (it exists only
    while the conditions of section 2.4 held when it was drafted). One person rejects anything else."""
    if kind == SAR:
        return 2 if verdicts and (verdicts[0] in SUSPICIOUS or verdicts[1] in SUSPICIOUS) else 1
    return 2 if kind == WARNING else 1


def revoke_need(kind: str, doubted: bool = False) -> int:
    """Section 2.5: a shield (restriction, warning) is taken down by two people while its claims hold, and by one
    once a claim of its justification is false or its target left the cluster (9.Q11)."""
    return 2 if kind in (WARNING, RESTRICTION) and not doubted else 1


def differs(outcome: str, verdicts: tuple[str, str]) -> bool:
    """9.D4: a disposition against the agent's or the checker's verdict."""
    if outcome in ("not_suspicious", "monitor"):
        return any(v in SUSPICIOUS for v in verdicts)
    if outcome == "suspicious_report":
        return any(v not in SUSPICIOUS for v in verdicts)
    return False
