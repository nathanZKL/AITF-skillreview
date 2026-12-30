#!/bin/sh
set -eu

if [ "${1:-}" = "api" ]; then
    python manage.py migrate --noinput
    python manage.py load_config
    # nginx serves these from the shared static volume at /static/.
    python manage.py collectstatic --noinput
    exec gunicorn aitf.wsgi:application --bind 0.0.0.0:8000 --workers 3 --timeout 60
fi

exec "$@"
