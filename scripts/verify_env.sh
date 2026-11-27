#!/usr/bin/env bash
# 环境自检：确认三个 venv、依赖版本、本地模型、数据库目录是否就绪。
set -u

echo "==== 发行版 ===="
grep -E '^(PRETTY_NAME|VERSION_ID)=' /etc/os-release
echo "python: $(python3 --version 2>&1)"
echo "user  : $(whoami)"

echo
echo "==== venv 关键版本 ===="
for v in lab0 lab3 app; do
    echo "[$v]"
    "$HOME/seekdb-labs/$v/.venv/bin/pip" list 2>/dev/null \
        | grep -Ei '^(pyseekdb|pylibseekdb|sentence-transformers|torch|fastapi|uvicorn|jinja2) ' \
        | sed 's/^/    /'
done

echo
echo "==== 本地 BGE 模型 ===="
MODEL="$HOME/seekdb-labs/models/bge-small-zh-v1.5"
if [ -f "$MODEL/config.json" ]; then
    echo "path: $MODEL"
    du -sh "$MODEL" | awk '{print "size: "$1}'
    ls "$MODEL" | tr '\n' ' '
    echo
else
    echo "!! 模型缺失: $MODEL"
fi

echo
echo "==== 数据目录 ===="
ls -d "$HOME/seekdb-labs/app-data/app.db" 2>/dev/null && echo "app.db 存在" || echo "app.db 尚未初始化"

echo
echo "==== 实验脚本 ===="
for f in "$HOME/seekdb-labs/lab0"/*.py "$HOME/seekdb-labs/lab3"/*.py; do
    printf '  %s\n' "$(basename "$f")"
done
