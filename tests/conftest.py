from pathlib import Path
from tempfile import TemporaryDirectory

import nonebot
from nonebot.adapters.onebot.v11 import Adapter as OneBotV11Adapter

from src.core import config as plugin_config

plugin_config._CONFIG_PATH = Path(__file__).parents[1] / "config.example.yaml"
_storage = TemporaryDirectory(prefix="nanofish-tests-")
nonebot.init(
    app_api_base="http://127.0.0.1:3000",
    localstore_data_dir=Path(_storage.name) / "data",
    localstore_cache_dir=Path(_storage.name) / "cache",
)
nonebot.get_driver().register_adapter(OneBotV11Adapter)
nonebot.load_plugins("src/plugins")
