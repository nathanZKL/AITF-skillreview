#!/bin/sh
set -eu

if [ "${1:-}" = "api" ]; then
    python manage.py migrate --noinput
    python manage.py load_config
    exec python manage.py runserver 0.0.0.0:8000 --noreload
fi

exec "$@"
