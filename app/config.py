"""应用配置：所有路径/端口都能用环境变量覆盖，默认值对齐 WSL 里的实际目录。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _home() -> Path:
    return Path.home()


def _load_dotenv() -> None:
    """有 .env 就加载（python-dotenv 随 uvicorn[standard] 一起装好）；没有就静默跳过。"""
    env_file = Path(__file__).resolve().parents[1] / ".env"
    if not env_file.exists():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(env_file, override=False)
    except ImportError:
        pass


_load_dotenv()


def _env_path(name: str, default: Path) -> Path:
    raw = os.environ.get(name)
    return Path(raw).expanduser() if raw else default


@dataclass(frozen=True)
class Settings:
    # seekdb 嵌入式实例的数据目录：必须在 WSL 的 ext4 上，放 /mnt/f 会初始化失败
    data_dir: Path = field(
        default_factory=lambda: _env_path("DBLAB_DATA_DIR", _home() / "seekdb-labs" / "app-data" / "app.db")
    )
    db_name: str = os.environ.get("DBLAB_DB_NAME", "shop")
    # 与实验3 完全一致的本地 BGE 检索模型
    model_path: Path = field(
        default_factory=lambda: _env_path(
            "DBLAB_MODEL_PATH", _home() / "seekdb-labs" / "models" / "bge-small-zh-v1.5"
        )
    )
    embedding_dim: int = int(os.environ.get("DBLAB_EMBED_DIM", "512"))
    query_instruction: str = os.environ.get("DBLAB_QUERY_INSTRUCTION", "为这个句子生成表示以用于检索相关文章：")
    host: str = os.environ.get("DBLAB_HOST", "0.0.0.0")
    port: int = int(os.environ.get("DBLAB_PORT", "8000"))
    schema_path: Path = field(
        default_factory=lambda: _env_path(
            "DBLAB_SCHEMA", Path(__file__).resolve().parents[1] / "sql" / "01_schema.sql"
        )
    )
    seed_path: Path = field(
        default_factory=lambda: _env_path(
            "DBLAB_SEED", Path(__file__).resolve().parents[1] / "seed" / "products_seed.py"
        )
    )


settings = Settings()
