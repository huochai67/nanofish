"""Runtime roles, blacklist and group overrides in localstore."""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from typing import TYPE_CHECKING

from nonebot import require

require("nonebot_plugin_localstore")
import nonebot_plugin_localstore as store

from .database import initialize, transaction
from .roles import Role

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(slots=True)
class AclState:
    users: dict[int, Role]
    blacklist: set[int]
    groups: dict[int, bool]


class AclStore:
    """Keep synchronous permission checks on a read-only, indexed connection.

    Each check sees committed changes, including those from another process.
    All migrations, mutations and bulk reads run off the event loop.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._reader: sqlite3.Connection | None = None

    def _open(self) -> sqlite3.Connection:
        initialize(self.path)
        # Hand the connection off to the event loop; workers never share it.
        return sqlite3.connect(
            self.path.resolve().as_uri() + "?mode=ro",
            uri=True,
            check_same_thread=False,
        )

    async def load(self) -> None:
        self._reader = await asyncio.to_thread(self._open)

    async def close(self) -> None:
        if self._reader is not None:
            await asyncio.to_thread(self._reader.close)
            self._reader = None

    @property
    def _db(self) -> sqlite3.Connection:
        if self._reader is None:
            raise RuntimeError("[acl] database not initialized")
        return self._reader

    def _snapshot(self) -> AclState:
        with transaction(self.path, write=False) as db:
            return AclState(
                users={
                    uid: Role.parse(role)
                    for uid, role in db.execute("SELECT user_id, role FROM user_roles")
                },
                blacklist={
                    uid for (uid,) in db.execute("SELECT user_id FROM blacklist")
                },
                groups={
                    gid: bool(enabled)
                    for gid, enabled in db.execute(
                        "SELECT group_id, enabled FROM group_overrides"
                    )
                },
            )

    async def snapshot(self) -> AclState:
        return await asyncio.to_thread(self._snapshot)

    def _write(self, sql: str, *values: int | str) -> None:
        with transaction(self.path) as db:
            db.execute(sql, values)

    def get_user_role(self, user_id: int) -> Role | None:
        row = self._db.execute(
            "SELECT role FROM user_roles WHERE user_id = ?", (user_id,)
        ).fetchone()
        return Role.parse(row[0]) if row else None

    async def set_user_role(self, user_id: int, role: Role | None) -> None:
        if role is None:
            await asyncio.to_thread(
                self._write, "DELETE FROM user_roles WHERE user_id = ?", user_id
            )
        else:
            await asyncio.to_thread(
                self._write,
                "INSERT OR REPLACE INTO user_roles VALUES (?, ?)",
                user_id,
                role.label(),
            )

    def is_blacklisted(self, user_id: int) -> bool:
        row = self._db.execute(
            "SELECT 1 FROM blacklist WHERE user_id = ?", (user_id,)
        ).fetchone()
        return row is not None

    async def ban(self, user_id: int) -> None:
        await asyncio.to_thread(
            self._write, "INSERT OR IGNORE INTO blacklist VALUES (?)", user_id
        )

    async def unban(self, user_id: int) -> None:
        await asyncio.to_thread(
            self._write, "DELETE FROM blacklist WHERE user_id = ?", user_id
        )

    def group_enabled(self, group_id: int) -> bool | None:
        """None = inherit global whitelist rules."""
        row = self._db.execute(
            "SELECT enabled FROM group_overrides WHERE group_id = ?", (group_id,)
        ).fetchone()
        return bool(row[0]) if row else None

    async def set_group_enabled(self, group_id: int, *, enabled: bool | None) -> None:
        if enabled is None:
            await asyncio.to_thread(
                self._write, "DELETE FROM group_overrides WHERE group_id = ?", group_id
            )
        else:
            await asyncio.to_thread(
                self._write,
                "INSERT OR REPLACE INTO group_overrides VALUES (?, ?)",
                group_id,
                enabled,
            )


acl_store = AclStore(store.get_plugin_data_file("acl.sqlite3"))
