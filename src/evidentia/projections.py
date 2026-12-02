"""Where computed FUNDED_BY projections are kept (part 2: 2.P6 versions, 2.P7 labels, 2.P8 compartments).

A projection is fully determined by its key, so what is stored is only a copy. The copy of a case
projection is sealed with the case key and disappears with it.
"""

from __future__ import annotations

import json
from datetime import date

from .canon import canonical, content_hash, fmt_time
from .catalog import Catalog
from .funded_by import Result, edge_id, funded_by
from .keys import KeyGone, seal, unseal
from .ledger import Identity, Ledger, Reader, Submission
from .network import Network
from .params import Params
from .rings import Plan

#: every field FUNDED_BY reads. Labels sit on the schema, so an edge's label does not depend on the data.
INPUT_FIELDS = {
    "PartyRegistered": ("party_id", "party_kind", "phone_token", "email_token"),
    "AccountOpened": ("account_id", "account_type", "holder_party_id"),
    "BusinessProfileVerified": ("party_id", "verified_fields", "result"),
    "DeviceBound": ("account_id", "device_id"), "SessionStarted": ("account_id", "device_id"),
    "TransferInitiated": ("transfer_id", "rail", "from_ref", "to_ref", "amount", "end_to_end_id"),
    "TransferCompleted": ("transfer_id", "completed_at"),
    "InboundTransferReceived": ("transfer_id", "end_to_end_id", "to_account_id", "amount", "from_external_account", "from_institution"),
    "TransferReversed": ("transfer_id", "reversal_transfer_id"),
    "PostingRecorded": ("transfer_id", "account_id", "direction", "amount_base", "value_date", "posting_seq", "balance_after"),
    "EntityResolved": ("resolved_entity_id", "version", "members"),
    "EntityResolutionRevised": ("resolved_entity_id", "new_version", "added_members", "removed_members", "tier_changes"),
}
FINDING_FIELDS = {"FindingDerived": ("finding_id", "component_refs", "attributes")}


def edge_label(cat: Catalog, with_finding: bool = False) -> tuple[int, int]:
    """(S, T): the most sensitive and the least shareable of everything an edge is made of."""
    use = INPUT_FIELDS | (FINDING_FIELDS if with_finding else {})
    fs = [cat.events[e].fields[f] for e, names in use.items() for f in names]
    return max(f.s for f in fs), min(f.t for f in fs)


def edges_of(res: Result) -> list[dict]:
    out = []
    for i, p in sorted(res.payments.items()):
        for r in p.rows():
            out.append({"edge_id": edge_id(res.key, i, r["source"], r["source_kind"], r["allocation_method"] or "", r["reassigned"]),
                        "payment": i, "source": r["source"], "source_kind": r["source_kind"],
                        "counterparty_unit": r["counterparty_unit"], "amount": r["amount"],
                        "reassigned": r["reassigned"], "allocation_method": r["allocation_method"] or res.method})
    return out


class ProjectionStore:
    def __init__(self, ledger: Ledger):
        self.led = ledger
        ledger.db.execute("CREATE TABLE IF NOT EXISTS projections(key TEXT PRIMARY KEY, slot TEXT NOT NULL, version INTEGER NOT NULL,"
                          " ledger_offset INTEGER NOT NULL, comp TEXT, result TEXT NOT NULL, blob BLOB NOT NULL)")
        ledger.db.execute("CREATE INDEX IF NOT EXISTS proj_slot ON projections(slot, version)")
        ledger.on_destroy.append(self._drop)

    def compute(self, net: Network, method: str, *, case_id: str | None = None, rings: Plan | None = None, pack: str | None = None,
                finding_version: int | None = None, members: str = "core",
                window: tuple[date | None, date | None] = (None, None)) -> tuple[str, int]:
        """Compute, keep, and return (key, projection_version)."""
        key, version, _ = self.compute_full(net, method, case_id=case_id, rings=rings, pack=pack, finding_version=finding_version,
                                            members=members, window=window)
        return key, version

    def compute_full(self, net: Network, method: str, *, case_id: str | None = None, rings: Plan | None = None, pack: str | None = None,
                     finding_version: int | None = None, members: str = "core",
                     window: tuple[date | None, date | None] = (None, None)) -> tuple[str, int, Result]:
        """As compute, and the result itself for a tool that reads more than the edges."""
        if case_id is None and (net.scope is not None or rings is not None or net.p != Params()):
            raise ValueError("a projection with a scope, a finding or its own parameters belongs to a case (2.P8)")
        comp = f"case:{case_id}" if case_id else None
        res = funded_by(net, method, members=members, window=window, rings=rings, pack=pack, finding_version=finding_version)
        s, t = edge_label(self.led.cat, rings is not None)
        body = {"edges": edges_of(res), "k": res.k, "frozen": res.frozen, "label": {"s": s, "t": t}, "pending": net.w.pending,
                "at_ledger_offset": net.w.offset}
        facts = [{k: v for k, v in e.items() if k != "edge_id"} for e in body["edges"]]
        key, version = self._keep(res.key, self._slot(net, method, members, window, pack, comp), net.w.offset, comp,
                                  self.led._mac(content_hash([facts, res.k])), canonical(body))
        return key, version, res

    def _slot(self, net: Network, method: str, members: str, window, pack: str | None, comp: str | None) -> str:
        """The same question at any offset, cluster version or finding version. Keyed, so it does not show the scope."""
        return self.led._mac(content_hash([net.cluster.id, members, sorted(net.scope) if net.scope is not None else None,
                                           [d.isoformat() if d else None for d in window], method, pack, comp]))

    def _keep(self, key: str, slot: str, offset: int, comp: str | None, result: str, body: bytes) -> tuple[str, int]:
        db = self.led.db
        self.led._begin()
        try:
            same = db.execute("SELECT version, result FROM projections WHERE key=?", (key,)).fetchone()
            if same:
                if same[1] != result:
                    raise AssertionError(f"projection {key} is not deterministic (2.P1)")
                db.execute("COMMIT")
                return key, same[0]
            last = db.execute("SELECT version, result FROM projections WHERE slot=? ORDER BY ledger_offset DESC, version DESC LIMIT 1",
                              (slot,)).fetchone()
            top = db.execute("SELECT MAX(version) FROM projections WHERE slot=?", (slot,)).fetchone()[0] or 0
            version = last[0] if last and last[1] == result else top + 1
            if comp:
                body = seal(self.led.keys.get(comp), self.led._rand(f"projection|{key}", 12), body, f"{comp}|{key}".encode())
            db.execute("INSERT INTO projections VALUES(?,?,?,?,?,?,?)", (key, slot, version, offset, comp, result, body))
            db.execute("COMMIT")
        except Exception:
            db.execute("ROLLBACK")
            raise
        return key, version

    def read(self, reader: Reader, key: str, purpose: str = "review") -> dict | None:
        """The projection, or None when it does not exist for this reader. A person reading a case one is logged first."""
        r = self.led.db.execute("SELECT version, comp, blob FROM projections WHERE key=?", (key,)).fetchone()
        if r is None:
            return None
        version, comp, blob = r
        if comp:
            case_id = comp.split(":", 1)[1]
            if not self.led._case_open_to(reader, case_id, purpose):
                return None
            try:
                blob = unseal(self.led.keys.get(comp), blob, f"{comp}|{key}".encode())
            except KeyGone:
                return None
        body = json.loads(blob)
        if body["label"]["s"] > reader.s_max:
            return None
        if comp and reader.kind == "human":
            sub = Submission("RecordAccessed", {"case_id": case_id, "reader": reader.id, "refs": [f"projection:{key}"], "purpose": purpose},
                             fmt_time(self.led.clock.now_us()), "observed")
            self.led._append_txn([sub], Identity("system", "core", "core"), {}, internal=True)
        return body | {"key": key, "projection_version": version}

    def _drop(self, comp: str) -> None:
        self.led.db.execute("DELETE FROM projections WHERE comp=?", (comp,))
