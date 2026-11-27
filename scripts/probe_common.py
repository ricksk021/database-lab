"""探针公共工具：复制一份应用库供实验使用（跑完删掉，不污染演示库）。

为什么必须复制：
  M1 会反复改写某条商品的描述与向量、M2 会插入几千条合成数据；
  直接在 app.db 上做会破坏演示数据，也无法重复测量。
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

HOME = Path.home()
SRC_DB = HOME / "seekdb-labs" / "app-data" / "app.db"


def _ignore_special(directory, names):
    skipped = []
    for name in names:
        path = Path(directory) / name
        if name == "run":  # 上次运行留下的 sock/pid，复制会报错且无意义
            skipped.append(name)
            continue
        try:
            if path.is_socket() or path.is_fifo():
                skipped.append(name)
        except OSError:
            skipped.append(name)
    return skipped


def prepare_copy(name: str) -> Path:
    """复制 app.db 到 app-data/<name>，并把 DBLAB_DATA_DIR 指过去。必须在 import app.* 之前调用。"""
    if not SRC_DB.exists():
        raise SystemExit("找不到应用库：%s" % SRC_DB)
    dst = SRC_DB.parent / name
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(SRC_DB, dst, ignore=_ignore_special)
    os.environ["DBLAB_DATA_DIR"] = str(dst)
    return dst


def cleanup(path: Path | None) -> None:
    if path is None:
        return
    try:
        from app import db  # 延迟导入：此时环境变量已设置

        db.stop()
    except Exception:  # noqa: BLE001
        pass
    shutil.rmtree(path, ignore_errors=True)
