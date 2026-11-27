"""C1–C3 验收：认证与权限的集成测试（真实 HTTP 层 + 真实数据库）。

为什么不用手工点页面：权限漏洞最常出现在"UI 藏了、接口没校验"，
所以这里重点测**直接构造请求**（绕过页面）时后端是否仍然拦住。

用例：
  1) 未登录访问受保护页面 → 302 到 /login
  2) 错误口令 → 页面提示、不建会话
  3) 三种角色登录 → 看到的商品范围不同（viewer 看不到下架商品）
  4) viewer / operator 直接访问 /admin/users → 403（不是靠菜单隐藏）
  5) 管理员访问 /admin/users → 200
  6) 管理员创建用户、重置口令、停用用户
  7) 用户自助改口令 → 旧口令失效、新口令可登录
  8) 登出后会话失效

输出：docs/报告素材/C1-auth/auth-test.md
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

REPO = Path("/mnt/f/db-lab")
sys.path.insert(0, str(REPO))

from fastapi.testclient import TestClient  # noqa: E402

from app import db  # noqa: E402
from app.config import settings  # noqa: E402
from app.main import app  # noqa: E402

OUT_DIR = REPO / "docs" / "报告素材" / "C1-auth"
PASSWORD = "Lab@2026"
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print("   [%s] %s %s" % ("PASS" if ok else "FAIL", name, detail))


def login(client: TestClient, username: str, password: str):
    client.cookies.clear()
    return client.post("/login", data={"username": username, "password": password}, follow_redirects=False)


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    created_users: list[str] = []
    with TestClient(app) as client:
        off_sale = db.query_one("SELECT name FROM products WHERE status='off_sale' LIMIT 1")
        off_sale_name = off_sale[0] if off_sale else None
        check("库中存在下架商品（用于行级隔离测试）", off_sale_name is not None, str(off_sale_name))

        print("== 1. 未登录 ==")
        r = client.get("/", follow_redirects=False)
        check("未登录访问 / → 302", r.status_code == 302, "status=%d" % r.status_code)
        check("重定向到 /login", "/login" in r.headers.get("location", ""), r.headers.get("location", ""))
        r = client.get("/login")
        check("登录页可访问且含表单", r.status_code == 200 and "登录" in r.text and 'name="password"' in r.text)
        r = client.get("/api/search", params={"q": "台灯"}, follow_redirects=False)
        check("未登录调用检索 API → 302（不是 200）", r.status_code == 302, "status=%d" % r.status_code)

        print("== 2. 错误口令 ==")
        r = login(client, "admin1", "wrong-password")
        check("错误口令返回 200 并提示", r.status_code == 200 and "用户名或口令不正确" in r.text)
        r = client.get("/", follow_redirects=False)
        check("错误口令未建立会话", r.status_code == 302)

        print("== 3. 三种角色的数据可见性 ==")
        r = login(client, "admin1", PASSWORD)
        check("admin1 登录成功并跳转", r.status_code == 302, r.headers.get("location", ""))
        r = client.get("/")
        page_admin = r.text
        check("admin 首页含下架商品", off_sale_name is not None and off_sale_name in page_admin)
        check("admin 首页含「用户管理」入口", "用户管理" in page_admin)

        r = login(client, "view1", PASSWORD)
        check("view1 登录成功", r.status_code == 302)
        r = client.get("/")
        page_viewer = r.text
        check("viewer 首页不含下架商品（行级隔离）", off_sale_name is not None and off_sale_name not in page_viewer)
        check("viewer 首页不含「用户管理」入口", "用户管理" not in page_viewer)

        print("== 4. 越权访问（绕过菜单直接请求）==")
        r = client.get("/admin/users", follow_redirects=False)
        check("viewer 直接 GET /admin/users → 403", r.status_code == 403, "status=%d" % r.status_code)
        r = login(client, "op1", PASSWORD)
        check("op1 登录成功", r.status_code == 302)
        r = client.get("/admin/users", follow_redirects=False)
        check("operator 直接 GET /admin/users → 403", r.status_code == 403, "status=%d" % r.status_code)
        r = client.post("/admin/users", data={"username": "hacker", "role_id": 1, "password": "12345678"},
                        follow_redirects=False)
        check("operator 直接 POST 建用户 → 403", r.status_code == 403, "status=%d" % r.status_code)

        print("== 5. 管理员用户管理 ==")
        login(client, "admin1", PASSWORD)
        r = client.get("/admin/users")
        check("admin 可打开用户管理页", r.status_code == 200 and "用户列表" in r.text)

        new_user = "test_case_%s" % datetime.now().strftime("%H%M%S")
        r = client.post(
            "/admin/users",
            data={"username": new_user, "full_name": "测试账号", "role_id": 3, "password": "Init@2026"},
            follow_redirects=False,
        )
        created_users.append(new_user)
        check("创建用户成功（302 且带 ok）", r.status_code == 302 and "ok=" in r.headers.get("location", ""),
              r.headers.get("location", ""))
        row = db.query_one("SELECT id, is_active FROM users WHERE username = %s", (new_user,))
        check("新用户已入库且启用", bool(row) and row[1] == 1, str(row))

        r = client.post(
            "/admin/users",
            data={"username": new_user, "full_name": "重复", "role_id": 3, "password": "Init@2026"},
            follow_redirects=False,
        )
        check("重复用户名被拒（提示而不是 500）", "error=" in r.headers.get("location", ""),
              r.headers.get("location", ""))

        uid = row[0]
        r = client.post("/admin/users/%d/reset" % uid, data={"password": "Reset@2026"}, follow_redirects=False)
        check("管理员重置口令成功", r.status_code == 302 and "ok=" in r.headers.get("location", ""))
        r = login(client, new_user, "Reset@2026")
        check("被重置的用户可用新口令登录", r.status_code == 302)
        r = login(client, new_user, "Init@2026")
        check("旧口令已失效", r.status_code == 200 and "不正确" in r.text)

        print("== 6. 自助改口令 ==")
        login(client, new_user, "Reset@2026")
        r = client.post(
            "/me/password",
            data={"old_password": "wrong", "new_password": "Self@2026", "confirm": "Self@2026"},
        )
        check("原口令错误被拒", "原口令不正确" in r.text)
        r = client.post(
            "/me/password",
            data={"old_password": "Reset@2026", "new_password": "Self@2026", "confirm": "Self@2026"},
        )
        check("改口令成功", "口令已修改" in r.text)
        r = login(client, new_user, "Self@2026")
        check("新口令可登录", r.status_code == 302)

        print("== 7. 停用用户 ==")
        login(client, "admin1", PASSWORD)
        r = client.post("/admin/users/%d/toggle" % uid, follow_redirects=False)
        check("停用用户成功", r.status_code == 302 and "ok=" in r.headers.get("location", ""))
        r = login(client, new_user, "Self@2026")
        check("被停用用户无法登录", r.status_code == 200 and "不正确" in r.text)
        # 恢复启用，保持环境干净
        login(client, "admin1", PASSWORD)
        client.post("/admin/users/%d/toggle" % uid, follow_redirects=False)

        print("== 8. 登出 ==")
        login(client, "admin1", PASSWORD)
        r = client.post("/logout", follow_redirects=False)
        check("登出返回 302", r.status_code == 302)
        r = client.get("/", follow_redirects=False)
        check("登出后访问 / → 302 到登录页", r.status_code == 302 and "/login" in r.headers.get("location", ""))

        print("== 9. 清理测试账号 ==")
        for name in created_users:
            db.execute("DELETE FROM users WHERE username = %s", (name,))
        check("测试账号已清理", db.query_one("SELECT id FROM users WHERE username = %s", (created_users[0],)) is None
              if created_users else True)

    # ---- 证据 ----
    md = [
        "# C1–C3 认证与权限：集成测试证据",
        "",
        "- 脚本：`scripts/test_auth.py`（FastAPI TestClient，走真实 HTTP 与真实数据库）",
        "- 时间：%s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "- 初始口令：`%s`（演示账号 admin1/op1/view1）" % PASSWORD,
        "",
        "| # | 用例 | 结果 | 备注 |",
        "| --- | --- | --- | --- |",
    ]
    for i, (name, ok, detail) in enumerate(results, 1):
        md.append("| %d | %s | %s | %s |" % (i, name, "PASS" if ok else "**FAIL**", detail.replace("|", "/")))
    passed = sum(1 for _, ok, _ in results if ok)
    md += ["", "**合计：%d 项，%d 通过，%d 失败。**" % (len(results), passed, len(results) - passed), ""]
    (OUT_DIR / "auth-test.md").write_text("\n".join(md), encoding="utf-8")

    failed = [r for r in results if not r[1]]
    print("\n==== 汇总：%d 项，%d 通过，%d 失败 ====" % (len(results), passed, len(failed)))
    print("证据写入：", OUT_DIR / "auth-test.md")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
