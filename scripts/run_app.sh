#!/usr/bin/env bash
# 在 WSL(ext4) 里启动 B/S 后端。代码在 /mnt/f/db-lab，数据目录在 ~/seekdb-labs/app-data/app.db。
set -euo pipefail

APP_DIR="/mnt/f/db-lab"
PY="$HOME/seekdb-labs/app/.venv/bin/python"
HOST="${DBLAB_HOST:-0.0.0.0}"
PORT="${DBLAB_PORT:-8000}"

cd "$APP_DIR"

if [[ "${DBLAB_RELOAD:-0}" == "1" ]]; then
    exec "$PY" -m uvicorn app.main:app --host "$HOST" --port "$PORT" --reload
else
    exec "$PY" -m uvicorn app.main:app --host "$HOST" --port "$PORT"
fi
