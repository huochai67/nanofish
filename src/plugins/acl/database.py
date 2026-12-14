"""SQLite transactions and the one-time import of the localstore JSON files."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, date, datetime
from time import time
from typing import TYPE_CHECKING, Annotated, Any

from pydantic import BaseModel, Field, StrictBool, StrictInt, TypeAdapter

from .roles import Role

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

_SCHEMA_VERSION = 1
_SCHEMA = (
    "CREATE TABLE user_roles (user_id INTEGER PRIMARY KEY, role TEXT NOT NULL)",
    "CREATE TABLE blacklist (user_id INTEGER PRIMARY KEY)",
    """CREATE TABLE group_overrides (
        group_id INTEGER PRIMARY KEY,
        enabled INTEGER NOT NULL CHECK (enabled IN (0, 1))
    )""",
    """CREATE TABLE quota_usage (
        day TEXT NOT NULL,
        command TEXT NOT NULL,
        user_id INTEGER NOT NULL,
        count INTEGER NOT NULL CHECK (count >= 0),
        last_ts REAL NOT NULL,
        PRIMARY KEY (day, command, user_id)
    ) WITHOUT ROWID""",
    "CREATE TABLE rate_limit_events (command TEXT NOT NULL, ts REAL NOT NULL)",
    "CREATE INDEX rate_window ON rate_limit_events (command, ts)",
)
_RATE_PREFIX = "_rate_timestamps:"
RATE_WINDOW_SECONDS = 60.0


def quota_clock() -> tuple[float, str]:
    """Use the same instant for the rolling window, cooldown and UTC day."""
    now = time()
    return now, datetime.fromtimestamp(now, UTC).date().isoformat()


class _User(BaseModel, extra="forbid"):
    role: str


class _Group(BaseModel, extra="forbid"):
    enabled: StrictBool


class _State(BaseModel, extra="forbid"):
    users: dict[str, _User] = Field(default_factory=dict)
    blacklist: list[StrictInt | str] = Field(default_factory=list)
    groups: dict[str, _Group] = Field(default_factory=dict)


_Timestamp = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]


class _Usage(BaseModel, extra="forbid"):
    count: StrictInt = Field(ge=0)
    last_ts: _Timestamp


def _import_state(db: sqlite3.Connection, data: dict[str, Any]) -> None:
    state = _State.model_validate(data)
    db.executemany(
        "INSERT INTO user_roles VALUES (?, ?)",
        (
            (int(uid), Role.parse(user.role).label())
            for uid, user in state.users.items()
        ),
    )
    db.executemany(
        "INSERT INTO blacklist VALUES (?)", ((int(uid),) for uid in state.blacklist)
    )
    db.executemany(
        "INSERT INTO group_overrides VALUES (?, ?)",
        ((int(gid), group.enabled) for gid, group in state.groups.items()),
    )


def _import_quotas(db: sqlite3.Connection, data: dict[str, Any]) -> None:
    timestamps = TypeAdapter(list[_Timestamp])
    entries = TypeAdapter(dict[str, _Usage])
    for key, raw in data.items():
        if key.startswith(_RATE_PREFIX):
            command = key.removeprefix(_RATE_PREFIX)
            if not command.strip():
                raise ValueError(f"invalid rate key: {key!r}")
            db.executemany(
                "INSERT INTO rate_limit_events VALUES (?, ?)",
                ((command, ts) for ts in timestamps.validate_python(raw)),
            )
            continue
        day = date.fromisoformat(key).isoformat()
        for entry, usage in entries.validate_python(raw).items():
            command, _, uid = entry.rpartition(":")
            if not command.strip():
                raise ValueError(f"invalid quota key: {entry!r}")
            db.execute(
                "INSERT INTO quota_usage VALUES (?, ?, ?, ?, ?)",
                (day, command, int(uid), usage.count, usage.last_ts),
            )


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate JSON key")
    return data


def _import_file(
    db: sqlite3.Connection,
    path: Path,
    importer: Callable[[sqlite3.Connection, dict[str, Any]], None],
) -> bool:
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return False
    try:
        data = json.loads(raw, object_pairs_hook=_unique_keys)
        if isinstance(data, dict):
            importer(db, data)
            return True
    except (ValueError, OverflowError, sqlite3.IntegrityError) as exc:
        raise ValueError(f"[acl] cannot migrate {path}: {exc}") from exc
    raise ValueError(f"[acl] cannot migrate {path}: expected a JSON object")


def initialize(path: Path) -> None:
    """Commit schema, both imports and version together, even on a fresh install."""
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute("PRAGMA journal_mode = WAL")
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            # executescript() would implicitly commit before the DDL.
            for statement in _SCHEMA:
                db.execute(statement)
            if not _import_file(db, path.with_name("state.json"), _import_state):
                _import_file(db, path.with_name("users.json"), _import_state)
            _import_file(db, path.with_name("quotas.json"), _import_quotas)
            db.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
        elif version != _SCHEMA_VERSION:
            raise ValueError(f"[acl] unsupported schema version {version} in {path}")

        now, day = quota_clock()
        db.execute("DELETE FROM quota_usage WHERE day <> ?", (day,))
        db.execute(
            "DELETE FROM rate_limit_events WHERE ts <= ? OR ts > ?",
            (now - RATE_WINDOW_SECONDS, now),
        )


@contextmanager
def transaction(path: Path, *, write: bool = True) -> Iterator[sqlite3.Connection]:
    """Run on a worker thread; serialize reservations before reading usage."""
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
