"""`/agent` command: forward QQ messages to a Hermes Agent session."""

from nonebot import require
from nonebot.plugin import PluginMetadata

from .config import Config

require("acl")
require("app")
require("utils")
require("nonebot_plugin_localstore")

from . import handlers  # noqa: F401 - register matchers after their dependencies

__plugin_meta__ = PluginMetadata(
    name="hermes_agent",
    description="通过 Hermes Agent 会话处理 QQ 消息，支持引用消息/文件作为上下文",
    usage=(
        "/agent [@profile] <消息>（可引用一条消息附加文本或文件）；"
        "引用机器人回复后可直接发送内容继续会话"
    ),
    config=Config,
)
