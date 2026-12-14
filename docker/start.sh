#!/bin/sh
set -eu

case "$1" in
  bot)
    shift
    if [ -f "${PRE_START_PATH:-/app/prestart.sh}" ]; then
      . "${PRE_START_PATH:-/app/prestart.sh}"
    fi
    exec gunicorn -k "${WORKER_CLASS:-uvicorn.workers.UvicornWorker}" \
      -c "${GUNICORN_CONF:-/gunicorn_conf.py}" "${APP_MODULE:-_main:app}" "$@"
    ;;
  renderer)
    shift
    cd /renderer
    export HOSTNAME=0.0.0.0 PORT="${PORT:-3000}"
    exec node server.js "$@"
    ;;
  *)
    # Allow one-off maintenance commands, e.g. importing a volume backup.
    exec "$@"
    ;;
esac
