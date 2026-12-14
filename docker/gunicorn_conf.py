import json
import os

host = os.getenv("HOST", "0.0.0.0")
port = os.getenv("PORT", "8080")
bind_env = os.getenv("BIND", None)
use_bind = bind_env or f"{host}:{port}"

use_loglevel = os.getenv("LOG_LEVEL", "INFO").upper()
accesslog_var = os.getenv("ACCESS_LOG", "-")
use_accesslog = accesslog_var or None
errorlog_var = os.getenv("ERROR_LOG", "-")
use_errorlog = errorlog_var or None

# OneBot connections, APScheduler jobs and session locks belong to one process.
if int(os.getenv("WEB_CONCURRENCY", "1")) != 1:
    raise ValueError("nanofish requires WEB_CONCURRENCY=1")

graceful_timeout_str = os.getenv("GRACEFUL_TIMEOUT", "120")
timeout_str = os.getenv("TIMEOUT", "120")
keepalive_str = os.getenv("KEEP_ALIVE", "5")

# Gunicorn config variables
loglevel = use_loglevel.lower()
workers = 1
bind = use_bind
errorlog = use_errorlog
worker_tmp_dir = "/dev/shm"
accesslog = use_accesslog
graceful_timeout = int(graceful_timeout_str)
timeout = int(timeout_str)
keepalive = int(keepalive_str)
keyfile = os.getenv("KEYFILE", None)
certfile = os.getenv("CERTFILE", None)

logconfig_dict = {
    "root": {"level": use_loglevel, "handlers": ["default"]},
    "handlers": {"default": {"class": "nonebot.log.LoguruHandler"}},
    "loggers": {
        "gunicorn.error": {
            "level": use_loglevel,
            "handlers": ["default"],
            "propagate": True,
            "qualname": "gunicorn.error",
        },
        "gunicorn.access": {
            "level": use_loglevel,
            "handlers": ["default"],
            "propagate": True,
            "qualname": "gunicorn.access",
        },
    },
}

# For debugging and testing
log_data = {
    "loglevel": loglevel,
    "workers": workers,
    "bind": bind,
    "graceful_timeout": graceful_timeout,
    "timeout": timeout,
    "keepalive": keepalive,
    "errorlog": errorlog,
    "accesslog": accesslog,
    "host": host,
    "port": port,
}
print(json.dumps(log_data))  # noqa: T201
