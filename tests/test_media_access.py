import asyncio

import nonebot
import pytest
from nonebot.adapters.onebot.v11 import Adapter, Bot, PrivateMessageEvent

from src.plugins.acl import Role, service
from src.plugins.acl.config import Config, PluginPolicy
from src.plugins.genai_detect import c2pa_monitor


def test_c2pa_guest_access_respects_scope_blacklist_and_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bot = Bot(nonebot.get_adapter(Adapter), self_id="100")
    event = PrivateMessageEvent.model_construct(user_id=200, post_type="message")
    config = Config.model_construct(acl_allow_private=False)
    monkeypatch.setattr(service, "get_config", lambda: config)
    monkeypatch.setattr(service, "is_superuser", lambda _: False)
    monkeypatch.setattr(service.acl_store, "is_blacklisted", lambda _: False)
    monkeypatch.setattr(service, "resolve_role", lambda _: Role.GUEST)

    async def scenario() -> None:
        assert not await c2pa_monitor.check_perm(bot, event)
        config.acl_allow_private = True
        assert await c2pa_monitor.check_perm(bot, event)
        config.acl_blacklist = [event.user_id]
        assert not await c2pa_monitor.check_perm(bot, event)
        config.acl_blacklist = []
        config.plugins["c2pa"] = PluginPolicy(permission=Role.USER)
        assert not await c2pa_monitor.check_perm(bot, event)

    asyncio.run(scenario())
