#!/usr/bin/env bash
# 创建应用专用 venv（与 lab0/lab3 隔离），安装 B/S 后端与向量检索依赖。
set -euo pipefail
export PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
export HF_ENDPOINT=https://hf-mirror.com

mkdir -p "$HOME/seekdb-labs/logs" /mnt/f/db-lab/logs
exec > >(tee -a "$HOME/seekdb-labs/logs/provision_app.log" /mnt/f/db-lab/logs/provision_app.log) 2>&1

APP_VENV="$HOME/seekdb-labs/app/.venv"
[[ -x "$APP_VENV/bin/python" ]] || python3 -m venv "$APP_VENV"
PY="$APP_VENV/bin/python"

"$PY" -m pip install -q --upgrade pip

echo "==== installing backend deps ===="
"$PY" -m pip install \
    "pyseekdb==1.4.0.post1" "pylibseekdb==1.4.0.post1" \
    "fastapi" "uvicorn[standard]" "jinja2" "python-multipart" "itsdangerous"

echo "==== installing embedding deps (same as lab3) ===="
"$PY" -m pip install torch --index-url https://download.pytorch.org/whl/cpu
"$PY" -m pip install "sentence-transformers==6.1.0"

echo "==== versions ===="
"$PY" -m pip list | grep -Ei 'fastapi|uvicorn|jinja2|seekdb|torch|sentence|numpy|pymysql|multipart|itsdangerous' || true
echo "APP PROVISION DONE"
