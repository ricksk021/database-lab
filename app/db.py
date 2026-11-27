"""seekdb 运行时与连接管理。

设计要点（已在本机验证）：
- 用 pylibseekdb.open() 在应用进程内启动嵌入式 seekdb，同一进程内通过 PyMySQL 走 MySQL 协议执行 SQL；
- 之所以不用 pyseekdb 的 Collection API 存业务数据：综合应用需要关系模式、JOIN、事务与 CHECK 约束，
  这些必须落在真正的表上；向量只作为 products 表的一个 VECTOR 列，业务数据与向量天然同源、同事务。
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from pathlib import Path

import pymysql

logger = logging.getLogger(__name__)

_runtime = None
_options: dict | None = None
_db_name: str | None = None


def start(data_dir: Path, db_name: str) -> None:
    """启动嵌入式 seekdb（幂等）。数据目录必须在 ext4 上，否则 seekdb_open 会失败。"""
    global _runtime, _options, _db_name
    if _runtime is not None:
        return

    import pylibseekdb as seekdb

    data_dir.parent.mkdir(parents=True, exist_ok=True)
    _runtime = seekdb.open(db_dir=str(data_dir))
    _options = dict(_runtime.connection_options())
    _db_name = db_name
    logger.info("seekdb opened at %s, options=%s", _runtime.db_dir, list(_options))


def stop() -> None:
    global _runtime, _options
    if _runtime is not None:
        _runtime.close()
        _runtime = None
        _options = None


def is_started() -> bool:
    return _runtime is not None


def _connect(database: str | None, autocommit: bool) -> pymysql.connections.Connection:
    if _options is None:
        raise RuntimeError("seekdb 尚未启动，请先调用 db.start()")
    kwargs = dict(_options)
    kwargs.update(charset="utf8mb4", autocommit=autocommit, connect_timeout=10)
    if database:
        kwargs["database"] = database
    return pymysql.connect(**kwargs)


@contextmanager
def connect(database: str | None = None, autocommit: bool = True):
    conn = _connect(database, autocommit)
    try:
        yield conn
    finally:
        conn.close()


def current_db() -> str:
    if _db_name is None:
        raise RuntimeError("seekdb 尚未启动")
    return _db_name


@contextmanager
def transaction():
    """多步骤业务操作统一走这里：异常自动回滚。"""
    conn = _connect(current_db(), autocommit=False)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def query_all(sql: str, params: tuple | list | None = None, database: str | None = None) -> list[tuple]:
    with connect(database or current_db(), autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()


def query_one(sql: str, params: tuple | list | None = None) -> tuple | None:
    rows = query_all(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params: tuple | list | None = None) -> int:
    with connect(current_db(), autocommit=True) as conn:
        with conn.cursor() as cur:
            return cur.execute(sql, params)


def vector_literal(values) -> str:
    """seekdb 的 VECTOR 列以字符串字面量接收：'[0.1,0.2,...]'（PyMySQL 会把 list 当成元组渲染）。"""
    return "[" + ",".join("%.8f" % float(v) for v in values) + "]"
