#!/bin/sh
set -e

if [ -d /app/media_seed ] && [ -z "$(ls -A /app/media/services 2>/dev/null)" ]; then
  mkdir -p /app/media
  cp -rn /app/media_seed/* /app/media/ 2>/dev/null || true
fi
if [ -d /app/media_seed/categories ] && [ -z "$(ls -A /app/media/categories 2>/dev/null)" ]; then
  mkdir -p /app/media/categories
  cp -rn /app/media_seed/categories/* /app/media/categories/ 2>/dev/null || true
fi

python manage.py migrate --noinput
python manage.py collectstatic --noinput

exec gunicorn config.wsgi:application \
  --bind 0.0.0.0:${PORT:-8000} \
  --workers ${GUNICORN_WORKERS:-2} \
  --worker-class gthread \
  --threads ${GUNICORN_THREADS:-4} \
  --timeout 120 \
  --access-logfile - \
  --error-logfile -
