#!/bin/sh
set -e

if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
  echo "[api] Running Alembic migrations..."
  alembic upgrade head
fi

exec uvicorn app.main:app \
  --host 0.0.0.0 \
  --port "${PORT:-${API_PORT:-8000}}" \
  --proxy-headers \
  --forwarded-allow-ips="*"
