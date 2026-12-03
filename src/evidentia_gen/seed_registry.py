"""Versioned private seed registry for L3 tuning/report separation."""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from evidentia.canon import canonical
from evidentia_gen.answers import (
    DEFAULT_CODE_ROOT,
    VALID_SEED_USES,
    ProtectedPathError,
    SeedUse,
    validate_output_dir,
)

REGISTRY_VERSION = 1
REGISTRY_FILENAME = "seed_registry.json"


class SeedConflictError(ValueError):
    """Raised when a seed is already permanently bound to the opposite role."""


class SeedRegistryCorruptError(ValueError):
    """Raised when the persisted seed registry file is corrupt or invalid."""


class RegistryLockError(BlockingIOError):
    """Raised when the exclusive registry lock cannot be acquired (busy or stale)."""


def _coerce_path(value: Path | str, name: str) -> Path:
    if isinstance(value, str):
        if not value.strip():
            raise ValueError(f"{name} must be a non-empty path")
        return Path(value)
    if isinstance(value, os.PathLike):
        text = str(os.fspath(value))
        if not text.strip():
            raise ValueError(f"{name} must be a non-empty path")
        return Path(value)
    raise TypeError(f"{name} must be a Path or str, got {type(value).__name__}")


def _validate_seed(seed: Any) -> int:
    if isinstance(seed, bool):
        raise TypeError("seed must be an int, not bool")
    if isinstance(seed, float):
        raise TypeError("seed must be an int, not float")
    if not isinstance(seed, int):
        raise TypeError(f"seed must be an int, got {type(seed).__name__}")
    if seed < 0:
        raise ValueError(f"seed must be >= 0, got {seed}")
    return seed


def _validate_seed_use(seed_use: Any) -> SeedUse:
    if not isinstance(seed_use, str):
        raise TypeError(f"seed_use must be a str, got {type(seed_use).__name__}")
    if seed_use not in VALID_SEED_USES:
        raise ValueError(f"seed_use must be one of {sorted(VALID_SEED_USES)}, got {seed_use!r}")
    return seed_use  # type: ignore[return-value]


def _check_not_in_protected_roots(raw_path: Path, protected_roots: Sequence[Path | str]) -> None:
    roots = [DEFAULT_CODE_ROOT]
    for idx, item in enumerate(protected_roots):
        roots.append(_coerce_path(item, f"protected_roots[{idx}]"))

    lexical_path = Path(os.path.abspath(raw_path))
    resolved_path = raw_path.resolve()

    for root in roots:
        lexical_root = Path(os.path.abspath(root))
        resolved_root = root.resolve()
        if (
            resolved_path.is_relative_to(resolved_root)
            or lexical_path.is_relative_to(lexical_root)
            or resolved_path.is_relative_to(lexical_root)
            or lexical_path.is_relative_to(resolved_root)
        ):
            raise ProtectedPathError(
                f"registry_path {str(raw_path)!r} resolves inside protected code root {str(root)!r}"
            )


def _reject_json_float(token: str) -> Any:
    raise SeedRegistryCorruptError(f"float not allowed in seed registry JSON: {token!r}")


def _no_duplicate_keys_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise SeedRegistryCorruptError(f"duplicate JSON key in seed registry: {key!r}")
        obj[key] = value
    return obj


def _parse_canonical_seed_key(key: str) -> int:
    if not key or not key.isascii() or not key.isdigit():
        raise SeedRegistryCorruptError(f"invalid seed key in registry: {key!r}")
    if key != "0" and key.startswith("0"):
        raise SeedRegistryCorruptError(f"non-canonical seed key in registry: {key!r}")
    return int(key)


def _decode_registry_bytes(raw_bytes: bytes) -> dict[int, SeedUse]:
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SeedRegistryCorruptError("seed registry file is not valid UTF-8") from exc

    try:
        decoded = json.loads(
            text,
            parse_float=_reject_json_float,
            object_pairs_hook=_no_duplicate_keys_hook,
        )
    except json.JSONDecodeError as exc:
        raise SeedRegistryCorruptError(f"seed registry file is not valid JSON: {exc}") from exc

    if not isinstance(decoded, dict):
        raise SeedRegistryCorruptError("seed registry JSON root must be an object")

    allowed_keys = {"registry_version", "seeds"}
    unknown = set(decoded.keys()) - allowed_keys
    if unknown:
        raise SeedRegistryCorruptError(f"unknown keys in seed registry: {sorted(unknown)}")
    for required in ("registry_version", "seeds"):
        if required not in decoded:
            raise SeedRegistryCorruptError(f"missing required key in seed registry: {required}")

    version = decoded["registry_version"]
    if isinstance(version, bool) or not isinstance(version, int):
        raise SeedRegistryCorruptError("registry_version must be an integer")
    if version != REGISTRY_VERSION:
        raise SeedRegistryCorruptError(f"unsupported registry_version: {version}")

    raw_seeds = decoded["seeds"]
    if not isinstance(raw_seeds, dict):
        raise SeedRegistryCorruptError("registry 'seeds' entry must be a JSON object")

    parsed: dict[int, SeedUse] = {}
    for key, value in raw_seeds.items():
        if not isinstance(key, str):
            raise SeedRegistryCorruptError(f"non-string seed key in registry: {key!r}")
        seed = _parse_canonical_seed_key(key)
        if not isinstance(value, str) or value not in VALID_SEED_USES:
            raise SeedRegistryCorruptError(f"invalid seed_use {value!r} for seed {seed}")
        parsed[seed] = value  # type: ignore[assignment]
    return parsed


def _encode_registry_bytes(seeds: Mapping[int, SeedUse]) -> bytes:
    payload = {
        "registry_version": REGISTRY_VERSION,
        "seeds": {str(seed): seeds[seed] for seed in sorted(seeds)},
    }
    return canonical(payload)


def _atomic_write_bytes(target_path: Path, payload: bytes) -> None:
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target_path.parent,
            prefix=f".{target_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        if target_path.is_symlink():
            raise ValueError(f"registry path must not be a symlink: {target_path}")
        os.replace(tmp_path, target_path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


@contextmanager
def _exclusive_lock(lock_path: Path) -> Iterator[None]:
    if lock_path.is_symlink():
        raise ValueError(f"registry lock path must not be a symlink: {lock_path}")
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    try:
        fd = os.open(lock_path, flags, 0o600)
    except FileExistsError as exc:
        raise RegistryLockError(f"seed registry is locked (busy or stale lock): {lock_path}") from exc
    except OSError as exc:
        raise RegistryLockError(f"unable to acquire seed registry lock {lock_path}: {exc}") from exc

    try:
        os.close(fd)
        yield
    finally:
        lock_path.unlink(missing_ok=True)


class SeedRegistry:
    """Versioned single-file registry binding each seed to 'tuning' or 'report'.

    One shared registry file should be used per experiment so tuning and report
    seeds cannot silently overlap.

    Limits:
    - Exclusive locking uses an ``O_CREAT | O_EXCL`` lockfile and fails closed
      with ``RegistryLockError`` when busy. An abrupt process crash (for example
      ``SIGKILL`` or power loss) can leave a stale ``.lock`` file behind until
      an operator inspects and removes it.
    - Path and symlink guards operate at the application layer and do not
      provide OS-level access-control isolation.
    - Uniqueness is enforced only within this single registry file, not globally
      across separate registry files.
    """

    def __init__(
        self,
        registry_path: Path | str,
        *,
        protected_roots: Sequence[Path | str] = (),
    ) -> None:
        raw_path = _coerce_path(registry_path, "registry_path")
        if raw_path.name in ("", ".", ".."):
            raise ValueError(f"registry_path must name a file, got {str(raw_path)!r}")

        _check_not_in_protected_roots(raw_path, protected_roots)
        resolved_dir = validate_output_dir(raw_path.parent, protected_roots=protected_roots)

        self._raw_path = raw_path
        self._protected_roots = tuple(protected_roots)
        self._path = resolved_dir / raw_path.name
        self._lock_path = resolved_dir / f"{raw_path.name}.lock"
        self._validate_file_paths()

    @property
    def path(self) -> Path:
        """Resolved registry file path."""
        return self._path

    @property
    def lock_path(self) -> Path:
        """Exclusive lockfile path paired with the registry file."""
        return self._lock_path

    def _validate_file_paths(self) -> None:
        _check_not_in_protected_roots(self._raw_path, self._protected_roots)
        if self._raw_path.is_symlink() or self._path.is_symlink():
            raise ValueError(f"registry_path must not be a symlink: {self._path}")
        if self._lock_path.is_symlink():
            raise ValueError(f"registry lock path must not be a symlink: {self._lock_path}")
        if self._path.exists() and self._path.is_dir():
            raise IsADirectoryError(f"registry_path points to a directory: {self._path}")

    def _load_unlocked(self) -> dict[int, SeedUse]:
        self._validate_file_paths()
        if not self._path.exists():
            return {}
        try:
            raw_bytes = self._path.read_bytes()
        except OSError as exc:
            raise SeedRegistryCorruptError(f"unable to read seed registry {self._path}: {exc}") from exc
        return _decode_registry_bytes(raw_bytes)

    def get(self, seed: int) -> SeedUse | None:
        """Return the bound role for ``seed``, or ``None`` if unbound."""
        checked_seed = _validate_seed(seed)
        state = self._load_unlocked()
        return state.get(checked_seed)

    def snapshot(self) -> dict[int, SeedUse]:
        """Return a deterministic sorted copy of all bound ``seed -> seed_use`` pairs."""
        state = self._load_unlocked()
        return {seed: state[seed] for seed in sorted(state)}

    def reserve(self, seed: int, seed_use: SeedUse) -> SeedUse:
        """Permanently bind ``seed`` to ``seed_use`` ('tuning' or 'report').

        Repeating the identical binding is idempotent and leaves the registry file
        unchanged. Binding an already-reserved seed to the opposite role raises
        ``SeedConflictError`` without modifying state.
        """
        checked_seed = _validate_seed(seed)
        checked_use = _validate_seed_use(seed_use)

        self._validate_file_paths()
        self._path.parent.mkdir(parents=True, exist_ok=True)

        with _exclusive_lock(self._lock_path):
            state = self._load_unlocked()
            existing = state.get(checked_seed)
            if existing is not None:
                if existing == checked_use:
                    return checked_use
                raise SeedConflictError(
                    f"seed {checked_seed} is already bound to {existing!r}, cannot bind to {checked_use!r}"
                )
            state[checked_seed] = checked_use
            payload = _encode_registry_bytes(state)
            _atomic_write_bytes(self._path, payload)
        return checked_use
