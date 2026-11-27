#!/usr/bin/env bash
# 把 F:\db-lab\labs 下的实验脚本同步到 WSL 的 ext4 家目录（seekdb 数据目录必须放在 ext4，drvfs 上无法初始化）。
set -eu
for lab in lab0 lab3; do
    src="/mnt/f/db-lab/labs/$lab"
    dst="$HOME/seekdb-labs/$lab"
    mkdir -p "$dst"
    cp -f "$src"/*.py "$dst"/
    echo "synced $src -> $dst"
done
ls -1 "$HOME/seekdb-labs/lab0"
ls -1 "$HOME/seekdb-labs/lab3"
