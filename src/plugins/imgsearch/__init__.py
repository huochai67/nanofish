"""Reverse image search with SauceNAO and Soutubot."""

from nonebot import require
from nonebot.plugin import PluginMetadata

from .config import Config

require("acl")
require("app")
require("utils")

from . import handlers  # noqa: F401 - register matchers after their dependencies

__plugin_meta__ = PluginMetadata(
    name="imgsearch",
    description="SauceNAO 与 Soutubot 反向图片搜索",
    usage="/imgsearch 后附图，或回复一张图片后发送 /imgsearch",
    config=Config,
)
