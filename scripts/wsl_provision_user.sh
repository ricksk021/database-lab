#!/usr/bin/env bash
# 以 student 身份运行一次：创建 lab0 / lab3 两个 venv，按手册固定版本装依赖，下载本地 BGE 模型。
# 日志同时写到 ~/seekdb-labs/logs/provision_user.log 和 /mnt/f/db-lab/logs/provision_user.log
set -euo pipefail

LOG_DIR="$HOME/seekdb-labs/logs"
mkdir -p "$LOG_DIR" /mnt/f/db-lab/logs
exec > >(tee -a "$LOG_DIR/provision_user.log" /mnt/f/db-lab/logs/provision_user.log) 2>&1

echo "==== start: $(date '+%F %T') ===="
echo "user=$(whoami) home=$HOME"
python3 --version

export PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
export HF_ENDPOINT=https://hf-mirror.com

mkdir -p "$HOME/seekdb-labs"/{lab0,lab3,models,app-data}

# ---------- lab0 ----------
echo "==== lab0 venv ===="
if [ ! -x "$HOME/seekdb-labs/lab0/.venv/bin/python" ]; then
    python3 -m venv "$HOME/seekdb-labs/lab0/.venv"
fi
L0="$HOME/seekdb-labs/lab0/.venv/bin/python"
"$L0" -m pip install --upgrade -q pip
echo "---- installing pinned pyseekdb/pylibseekdb ----"
"$L0" -m pip install "pyseekdb==1.4.0.post1" "pylibseekdb==1.4.0.post1"
"$L0" -m pip list | grep -Ei 'seekdb|pymysql|numpy|onnx' || true

# ---------- lab3 ----------
echo "==== lab3 venv ===="
if [ ! -x "$HOME/seekdb-labs/lab3/.venv/bin/python" ]; then
    python3 -m venv "$HOME/seekdb-labs/lab3/.venv"
fi
L3="$HOME/seekdb-labs/lab3/.venv/bin/python"
"$L3" -m pip install --upgrade -q pip
echo "---- installing pinned pyseekdb/pylibseekdb ----"
"$L3" -m pip install "pyseekdb==1.4.0.post1" "pylibseekdb==1.4.0.post1"

echo "---- installing CPU-only torch ----"
if ! "$L3" -m pip install torch --index-url https://download.pytorch.org/whl/cpu; then
    echo "!! download.pytorch.org failed, fallback to PyPI mirror"
    "$L3" -m pip install torch
fi

echo "---- installing sentence-transformers 6.1.0 ----"
"$L3" -m pip install "sentence-transformers==6.1.0"

echo "---- lab3 versions ----"
"$L3" -m pip list | grep -Ei 'seekdb|torch|transformers|sentence|numpy|onnx' || true

echo "==== download BGE model ===="
MODEL_DIR="$HOME/seekdb-labs/models/bge-small-zh-v1.5"
if [ ! -f "$MODEL_DIR/config.json" ]; then
    "$L3" - <<'PY'
import os
from huggingface_hub import snapshot_download
target = os.path.expanduser("~/seekdb-labs/models/bge-small-zh-v1.5")
print("downloading BAAI/bge-small-zh-v1.5 ->", target)
snapshot_download(
    repo_id="BAAI/bge-small-zh-v1.5",
    local_dir=target,
    allow_patterns=["*.json", "*.txt", "*.md", "*.bin", "*.safetensors", "*.model", "*.py", "*.onnx"],
)
print("done")
PY
else
    echo "model already present"
fi
ls -la "$MODEL_DIR" | head -20

echo "==== end: $(date '+%F %T') ===="
echo "USER PROVISION DONE"
