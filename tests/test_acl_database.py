from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from nonebot.adapters.onebot.v11 import PrivateMessageEvent

from src.plugins.acl import database, service
from src.plugins.acl.config import Config, PluginPolicy
from src.plugins.acl.roles import Role
from src.plugins.acl.store import AclStore

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_NOW = datetime(2026, 1, 1, 23, 59, 58, tzinfo=UTC).timestamp()
_USER = PrivateMessageEvent.model_construct(user_id=10)
_SUPER = PrivateMessageEvent.model_construct(user_id=99)


def _limits(*, daily: int, cooldown: float = 0, rate: int = 0) -> Config:
    policy = PluginPolicy(
        quota_daily=daily, cooldown=cooldown, rate_limit_per_minute=rate
    )
    return Config.model_construct(plugins={"draw": policy})


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[AclStore]:
    local = AclStore(tmp_path / "acl.sqlite3")
    monkeypatch.setattr(service, "acl_store", local)
    monkeypatch.setattr(service, "_superusers", lambda: {str(_SUPER.user_id)})
    monkeypatch.setattr(database, "time", lambda: _NOW)
    try:
        yield local
    finally:
        asyncio.run(local.close())


def test_migrate_once_without_overwriting_sources(
    tmp_path: Path, store: AclStore
) -> None:
    state = tmp_path / "state.json"
    quotas = tmp_path / "quotas.json"
    old = tmp_path / "users.json"
    old.write_text('{"users":{"10":{"role":"admin"}}}')
    state.write_text(
        '{"users":{"10":{"role":"guest"}},"blacklist":[20],'
        '"groups":{"30":{"enabled":false},"40":{"enabled":true}}}'
    )
    quotas.write_text(
        json.dumps({"2026-01-01": {"draw:10": {"count": 1, "last_ts": _NOW - 1}}})
    )
    sources = {p: p.read_bytes() for p in (state, quotas, old)}
    limits = _limits(daily=2)
    asyncio.run(store.load())
    assert store.get_user_role(10) is Role.GUEST
    assert store.is_blacklisted(20)
    assert store.group_enabled(30) is False
    assert store.group_enabled(40) is True
    blocked = asyncio.run(
        service.consume_quota(_USER, "draw", _limits(daily=2, cooldown=5))
    )
    assert not blocked.allowed and "冷却" in (blocked.message or "")
    assert asyncio.run(service.ensure_quota(_USER, "draw", limits)) is None
    asyncio.run(store.set_user_role(10, None))
    asyncio.run(store.unban(20))
    asyncio.run(store.set_group_enabled(30, enabled=None))
    asyncio.run(store.close())
    asyncio.run(store.load())
    assert store.get_user_role(10) is None
    assert not store.is_blacklisted(20)
    assert store.group_enabled(30) is None
    assert store.group_enabled(40) is True
    denial = asyncio.run(service.ensure_quota(_USER, "draw", limits))
    assert denial and "2/2" in denial
    assert all(p.read_bytes() == original for p, original in sources.items())


def test_old_users_and_committed_changes_visible_to_other_readers(
    tmp_path: Path, store: AclStore
) -> None:
    (tmp_path / "users.json").write_text('{"users":{"10":{"role":"superuser"}}}')
    asyncio.run(store.load())
    assert service.resolve_role(10) is Role.ADMIN
    other = AclStore(store.path)
    asyncio.run(other.load())
    try:
        asyncio.run(other.set_user_role(10, Role.USER))
        asyncio.run(other.ban(99))
        asyncio.run(other.set_group_enabled(30, enabled=False))
        assert service.resolve_role(10) is Role.USER
        assert store.is_blacklisted(99)
        assert not service.is_blacklisted(99)
        assert store.group_enabled(30) is False
    finally:
        asyncio.run(other.close())


@pytest.mark.parametrize(
    ("name", "invalid"),
    [
        ("state.json", '{"users":{"10":{"role":"invalid"}}}'),
        ("state.json", '{"groups":{"30":{"enabled":"false"}}}'),
        ("state.json", '{"blacklist":[12],"blacklist":[]}'),
        ("users.json", "[]"),
        ("quotas.json", '{"2026-01-01":'),
        ("quotas.json", '{"_rate_timestamps:draw":["bad"]}'),
        ("quotas.json", '{"2026-01-01":{"draw:10":{"count":-1,"last_ts":0}}}'),
    ],
)
def test_invalid_source_aborts_entire_import_and_can_be_repaired(
    tmp_path: Path, store: AclStore, name: str, invalid: str
) -> None:
    users = tmp_path / "users.json"
    users.write_text('{"blacklist":[10]}')
    source = tmp_path / name
    source.write_text(invalid)
    with pytest.raises(ValueError, match=name):
        asyncio.run(store.load())
    assert source.read_text() == invalid
    source.unlink()
    users.write_text('{"blacklist":[20]}')
    asyncio.run(store.load())
    assert not store.is_blacklisted(10)
    assert store.is_blacklisted(20)


def test_concurrent_consumers_recheck_daily_limit(store: AclStore) -> None:
    limits = _limits(daily=3)

    async def compete() -> list[int]:
        await store.load()
        for _ in range(2):
            preview = await service.check_quota(_USER, "draw", limits)
            assert preview.allowed and preview.used == 0
        results = await asyncio.gather(
            *(service.consume_quota(_USER, "draw", limits) for _ in range(12))
        )
        return sorted(result.used for result in results if result.allowed)

    assert asyncio.run(compete()) == [0, 1, 2]
    denied = asyncio.run(service.check_quota(_USER, "draw", limits))
    assert not denied.allowed and denied.used == denied.limit


def test_global_window_survives_midnight_and_counts_superusers(
    tmp_path: Path, store: AclStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "quotas.json").write_text(
        json.dumps({"_rate_timestamps:draw": [_NOW - 60, _NOW - 1]})
    )
    limits = _limits(daily=1, cooldown=90, rate=4)

    async def compete() -> int:
        await store.load()
        assert await service.ensure_quota(_USER, "draw", limits) is None
        results = await asyncio.gather(
            *(service.consume_quota(_SUPER, "draw", limits) for _ in range(8))
        )
        return sum(result.allowed for result in results)

    # One active imported event + one ordinary user leaves two slots, even
    # though the superuser has no daily limit or cooldown. Timestamps may tie.
    available = 2
    assert asyncio.run(compete()) == available
    asyncio.run(store.close())
    monkeypatch.setattr(database, "time", lambda: _NOW + 3)
    asyncio.run(store.load())
    denied = asyncio.run(service.consume_quota(_USER, "draw", limits))
    assert not denied.allowed and "每分钟" in (denied.message or "")
    monkeypatch.setattr(database, "time", lambda: _NOW + 59)
    refreshed = asyncio.run(service.consume_quota(_USER, "draw", limits))
    assert refreshed.allowed and refreshed.used == 0
