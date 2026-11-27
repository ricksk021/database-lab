#!/usr/bin/env bash
# 按手册顺序跑实验3 的 00→09 脚本，每步日志单独落盘，最后汇总退出码。
# 必须在 ext4 家目录下运行（seekdb 无法在 /mnt/f 的 drvfs 上初始化数据目录）。
set -u

LAB3="$HOME/seekdb-labs/lab3"
LOGDIR="/mnt/f/db-lab/logs/lab3"
PY="$HOME/seekdb-labs/lab3/.venv/bin/python"

mkdir -p "$LOGDIR"
cd "$LAB3" || exit 2

echo "== cwd: $(pwd) =="
echo "== python: $($PY --version 2>&1) =="

FAIL=0
for f in 00_check_env.py 01_semantic_similarity_demo.py 02_prepare_semantic_dataset.py \
         03_build_semantic_seekdb.py 04_single_semantic_query.py 05_evaluate_semantic_retrieval.py \
         06_paraphrase_query_test.py 07_error_analysis.py 08_keyword_vs_semantic.py 09_final_summary.py; do
    out="$LOGDIR/${f%.py}.log"
    echo "---- run $f ----"
    "$PY" "$f" > "$out" 2>&1
    code=$?
    echo "$f exit=$code  (log: $out)"
    if [ "$code" -ne 0 ]; then
        FAIL=1
        tail -20 "$out"
    fi
done

echo "== DONE fail=$FAIL =="
exit "$FAIL"
