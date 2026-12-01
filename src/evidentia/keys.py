"""Key store (part 1, section 5.3).

Kept in its own SQLite file, attached to the ledger connection so that an event, the key it
creates and the wrapping it causes are committed together or not at all.

- One key per compartment. Sample elements each have their own ("sample:S/key_ref").
- Adoption wraps a trigger key under the case key, then drops the raw copy. A second case wraps
  it again. The trigger content is lost when the last adopting case key is destroyed.
- secure_delete overwrites freed pages. Snapshots and backups of the key file are outside what
  this code can erase.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_LEN, NONCE_LEN = 32, 12


class KeyGone(Exception):
    """The compartment has no usable key: never created, or destroyed."""


def seal(key: bytes, nonce: bytes, data: bytes, aad: bytes) -> bytes:
    return nonce + AESGCM(key).encrypt(nonce, data, aad)


def unseal(key: bytes, blob: bytes, aad: bytes) -> bytes:
    return AESGCM(key).decrypt(blob[:NONCE_LEN], blob[NONCE_LEN:], aad)


class KeyStore:
    def __init__(self, db: sqlite3.Connection, path: str):
        self.db = db
        db.execute("ATTACH DATABASE ? AS ks", (path,))
        db.execute("PRAGMA ks.secure_delete=ON")
        for stmt in (
            "CREATE TABLE IF NOT EXISTS ks.secret(k TEXT PRIMARY KEY, v BLOB NOT NULL)",
            # raw IS NULL and destroyed=0: reachable only through `wraps`
            """CREATE TABLE IF NOT EXISTS ks.keys(comp TEXT PRIMARY KEY, key_ref TEXT UNIQUE NOT NULL, raw BLOB,
              expires_at INTEGER, destroyed INTEGER NOT NULL DEFAULT 0)""",
            "CREATE TABLE IF NOT EXISTS ks.wraps(comp TEXT, by_comp TEXT, blob BLOB NOT NULL, PRIMARY KEY(comp, by_comp))",
        ):
            db.execute(stmt)

    def secret(self, name: str, seed: bytes | None = None) -> bytes:
        value = hashlib.sha256(seed + name.encode()).digest() if seed else os.urandom(KEY_LEN)
        self.db.execute("INSERT OR IGNORE INTO ks.secret(k, v) VALUES(?, ?)", (name, value))
        return self.db.execute("SELECT v FROM ks.secret WHERE k=?", (name,)).fetchone()[0]

    def has(self, comp: str) -> bool:
        return self.db.execute("SELECT 1 FROM ks.keys WHERE comp=?", (comp,)).fetchone() is not None

    def key_ref_used(self, key_ref: str) -> bool:
        return self.db.execute("SELECT 1 FROM ks.keys WHERE key_ref=?", (key_ref,)).fetchone() is not None

    def create(self, comp: str, key_ref: str, raw: bytes, expires_at: int | None) -> None:
        self.db.execute("INSERT INTO ks.keys(comp, key_ref, raw, expires_at) VALUES(?,?,?,?)",
                        (comp, key_ref, raw, expires_at))

    def set_expiry(self, comp: str, expires_at: int) -> None:
        self.db.execute("UPDATE ks.keys SET expires_at=? WHERE comp=?", (expires_at, comp))

    def get(self, comp: str) -> bytes:
        r = self.db.execute("SELECT raw, destroyed FROM ks.keys WHERE comp=?", (comp,)).fetchone()
        if r is None or r[1]:
            raise KeyGone(comp)
        if r[0] is not None:
            return r[0]
        rows = self.db.execute("SELECT by_comp, blob FROM ks.wraps WHERE comp=? ORDER BY by_comp", (comp,)).fetchall()
        for by, blob in rows:
            try:
                return unseal(self.get(by), blob, f"{comp}<{by}".encode())
            except KeyGone:
                continue
        raise KeyGone(comp)

    def alive(self, comp: str) -> bool:
        try:
            self.get(comp)
        except KeyGone:
            return False
        return True

    def adopt(self, comp: str, case_comp: str, nonce: bytes) -> None:
        """Wrap a trigger key under a case key, then drop the raw copy."""
        raw = self.get(comp)
        blob = seal(self.get(case_comp), nonce, raw, f"{comp}<{case_comp}".encode())
        self.db.execute("INSERT OR IGNORE INTO ks.wraps(comp, by_comp, blob) VALUES(?,?,?)", (comp, case_comp, blob))
        self.db.execute("UPDATE ks.keys SET raw=NULL WHERE comp=?", (comp,))

    def destroy(self, comp: str) -> None:
        self.db.execute("UPDATE ks.keys SET raw=NULL, destroyed=1 WHERE comp=?", (comp,))
        self.db.execute("DELETE FROM ks.wraps WHERE comp=? OR by_comp=?", (comp, comp))

    def expired(self, now: int) -> list[str]:
        """Case keys past retention, and trigger keys past retention that no case adopted
        (an adopted trigger has no raw copy left)."""
        return [r[0] for r in self.db.execute(
            "SELECT comp FROM ks.keys WHERE destroyed=0 AND raw IS NOT NULL AND expires_at IS NOT NULL"
            " AND expires_at<=? ORDER BY comp", (now,))]
