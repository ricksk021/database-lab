"""pytest 公共夹具（G1）。

关键点：**必须在 import app 之前**把数据目录指向副本。
  - `app.config` 在导入时读取环境变量，晚一步设置就会打开演示库；
  - 因此这里在模块顶层（conftest 由 pytest 先导入）完成"复制 → 设环境变量"。

每次会话复制一份 app.db 到 app_test_pytest.db，会话结束删除，
所以测试可以随便造数据，演示库不受影响。
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

HOME = Path.home()
SRC_DB = HOME / "seekdb-labs" / "app-data" / "app.db"
TMP_DB = HOME / "seekdb-labs" / "app-data" / "app_test_pytest.db"
PASSWORD = "Lab@2026"


def _ignore_special(directory, names):  # noqa: ANN001
    skipped = []
    for name in names:
        path = Path(directory) / name
        if name == "run":
            skipped.append(name)
            continue
        try:
            if path.is_socket() or path.is_fifo():
                skipped.append(name)
        except OSError:
            skipped.append(name)
    return skipped


if not SRC_DB.exists():
    raise RuntimeError("找不到应用库 %s，请先运行 scripts/init_app_db.py --reset" % SRC_DB)
if TMP_DB.exists():
    shutil.rmtree(TMP_DB)
shutil.copytree(SRC_DB, TMP_DB, ignore=_ignore_special)
os.environ["DBLAB_DATA_DIR"] = str(TMP_DB)

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session", autouse=True)
def _cleanup_database():
    yield
    try:
        from app import db

        db.stop()
    except Exception:  # noqa: BLE001
        pass
    shutil.rmtree(TMP_DB, ignore_errors=True)


def do_login(client: TestClient, username: str, password: str = PASSWORD) -> TestClient:
    client.cookies.clear()
    resp = client.post("/login", data={"username": username, "password": password}, follow_redirects=False)
    assert resp.status_code == 302, "登录失败：%s" % resp.status_code
    return client


@pytest.fixture
def login():
    """显式切换角色用：同一测试里要多个角色时必须用它（多个角色夹具共用同一个 client，
    后执行的夹具会把 Cookie 覆盖掉，这是踩过的坑）。"""
    return do_login


@pytest.fixture
def as_admin(client):
    return do_login(client, "admin1")


@pytest.fixture
def as_operator(client):
    return do_login(client, "op1")


@pytest.fixture
def as_viewer(client):
    return do_login(client, "view1")


def form_token(client: TestClient, path: str) -> str:
    """从表单页面抓一次性令牌（防重复提交用）。"""
    html = client.get(path).text
    marker = 'name="form_token" value="'
    assert marker in html, "%s 页面没有表单令牌" % path
    return html.split(marker)[1].split('"')[0]


@pytest.fixture
def token():
    return form_token
