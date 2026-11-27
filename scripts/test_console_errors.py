"""F4 验收：SQL 查询台能否把 12 条预设查询全部跑通，以及白名单是否真的拦得住。

这是"适配性"检查：预设 SQL 直接来自 sql/03_queries.sql，若引擎不支持某个语法，
这里会立刻暴露（而不是等验收现场点按钮才发现）。
"""

from __future__ import annotations

import os
import shutil
import sys
import traceback
from datetime import datetime
from pathlib import Path

HOME = Path.home()
REPO = Path("/mnt/f/db-lab")
sys.path.insert(0, str(REPO))

SRC_DB = HOME / "seekdb-labs" / "app-data" / "app.db"
TMP_DB = HOME / "seekdb-labs" / "app-data" / "app_test_f4.db"
if not SRC_DB.exists():
    print("找不到应用库：", SRC_DB)
    raise SystemExit(2)
if TMP_DB.exists():
    shutil.rmtree(TMP_DB)


def _ignore_special(directory, names):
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


shutil.copytree(SRC_DB, TMP_DB, ignore=_ignore_special)
os.environ["DBLAB_DATA_DIR"] = str(TMP_DB)

from fastapi.testclient import TestClient  # noqa: E402

from app import db, presets, services  # noqa: E402
from app.main import app  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print("   [%s] %s %s" % ("PASS" if ok else "FAIL", name, detail))


def login(client: TestClient, username: str, password: str = "Lab@2026"):
    client.cookies.clear()
    client.post("/login", data={"username": username, "password": password}, follow_redirects=False)


def main() -> int:  # noqa: C901
    rows_report: list[dict] = []
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            print("== F4.1 预设解析 ==")
            items = presets.load_presets()
            check("解析出 12 条预设", len(items) == 12, str(len(items)))
            check("全部为只读语句", all(p["readonly"] for p in items))
            check("每条都有 SQL 与标题", all(p["sql"] and p["title"] for p in items))

            print("== F4.2 逐条执行（适配性）==")
            for preset in items:
                try:
                    result = presets.run_preset(preset["id"])
                    rows_report.append(result)
                    check("%s 可执行" % preset["id"], True,
                          "%d 行 / %s ms" % (result["total_rows"], result["elapsed_ms"]))
                except Exception as exc:  # noqa: BLE001
                    check("%s 可执行" % preset["id"], False, "%s: %s" % (type(exc).__name__, exc))

            print("== F4.3 白名单与权限 ==")
            try:
                presets.run_preset("Q999")
                check("不存在的编号被拒", False, "竟然执行了")
            except services.BusinessError as exc:
                check("不存在的编号被拒", "不存在" in str(exc), str(exc))

            login(client, "admin1")
            page = client.get("/admin/query?qid=Q1")
            check("admin 可打开查询台", page.status_code == 200 and "预设查询" in page.text)
            check("页面展示了结果表", "<th>id</th>" in page.text or "order_no" in page.text)
            check("页面展示了执行的 SQL", "SELECT" in page.text)

            login(client, "op1")
            check("operator 访问查询台 403",
                  client.get("/admin/query", follow_redirects=False).status_code == 403)
            login(client, "view1")
            check("viewer 访问查询台 403",
                  client.get("/admin/query", follow_redirects=False).status_code == 403)

            print("== F3.1 六类异常都有页面提示（不裸奔 500）==")
            login(client, "admin1")
            # ① 输入校验：负价格
            token0 = client.get("/products/new").text.split('name="form_token" value="')[1].split('"')[0]
            r = client.post("/products", data={
                "sku": "F3-NEG", "name": "负价商品", "description": "x", "category_id": "1",
                "price": "-1", "safety_stock": "0", "status": "on_sale", "initial_stock": "0",
                "form_token": token0, "image_url": "",
            })
            check("① 输入校验（负价格）→ 200 + 人话", r.status_code == 200 and "不能为负数" in r.text)
            # ② 唯一冲突：直接调服务层，绕过表单
            existing = db.query_one("SELECT sku FROM products LIMIT 1")[0]
            try:
                services.create_product(sku=existing, name="重复", description="x", category_id="1",
                                        price="1", operator_id=1)
                check("② 唯一冲突 → business error", False, "没有报错")
            except services.BusinessError as exc:
                check("② 唯一冲突 → business error", "已存在" in str(exc), str(exc))
            # ③ 外键 RESTRICT：删除被引用商品
            referenced = db.query_one("SELECT product_id FROM stock_movements LIMIT 1")[0]
            try:
                services.delete_product(referenced)
                check("③ 外键 RESTRICT → business error", False, "竟然删掉了")
            except services.BusinessError as exc:
                check("③ 外键 RESTRICT → business error", "不能删除" in str(exc), str(exc))
            # ④ 越权
            login(client, "view1")
            check("④ 越权 → 403 页面",
                  client.get("/admin/users", follow_redirects=False).status_code == 403)
            # ⑤ 重复提交
            login(client, "op1")
            token = client.get("/inbound/new").text.split('name="form_token" value="')[1].split('"')[0]
            form = {"supplier_id": "1", "remark": "F3", "product_id": ["1", "", "", "", ""],
                    "qty": ["1", "", "", "", ""], "unit_price": ["1", "", "", "", ""],
                    "form_token": token}
            client.post("/inbound", data=form, follow_redirects=False)
            r = client.post("/inbound", data=form, follow_redirects=False)
            check("⑤ 重复提交 → 200 + 提示", r.status_code == 200 and "重复提交" in r.text)
            # ⑥ 未预料异常 → 500 兜底页（monkeypatch 让服务层抛错）
            login(client, "admin1")
            original = services.dashboard_stats
            def _boom(*args, **kwargs):
                raise RuntimeError("模拟内部错误")
            services.dashboard_stats = _boom
            try:
                r = client.get("/dashboard")
            finally:
                services.dashboard_stats = original
            check("⑥ 未预料异常 → 500 页面（非堆栈）",
                  r.status_code == 500 and "出错了" in r.text and "Traceback" not in r.text,
                  "status=%d" % r.status_code)
    finally:
        try:
            from app import db as _db

            _db.stop()
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(TMP_DB, ignore_errors=True)

    out_dir = REPO / "docs" / "报告素材" / "F3-F4-console"
    out_dir.mkdir(parents=True, exist_ok=True)
    md = [
        "# F3–F4 错误兜底与 SQL 查询台：验证证据",
        "",
        "- 脚本：`scripts/test_console_errors.py`（数据库副本，跑完删除）",
        "- 时间：%s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "",
        "## 1. 预设查询逐条执行（适配性）",
        "",
        "| 编号 | 说明 | 行数 | 耗时 |",
        "| --- | --- | --- | --- |",
    ]
    for r in rows_report:
        md.append("| %s | %s | %d | %s ms |" % (r["id"], r["title"], r["total_rows"], r["elapsed_ms"]))
    md += ["", "## 2. 检查项", "", "| 用例 | 结果 | 备注 |", "| --- | --- | --- |"]
    for name, ok, detail in RESULTS:
        md.append("| %s | %s | %s |" % (name, "PASS" if ok else "**FAIL**", str(detail).replace("|", "/")))
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    md += ["", "**合计：%d 项，%d 通过，%d 失败。**" % (len(RESULTS), passed, len(RESULTS) - passed), ""]
    (out_dir / "console-test.md").write_text("\n".join(md), encoding="utf-8")

    failed = [r for r in RESULTS if not r[1]]
    print("\n==== 汇总：%d 项，%d 通过，%d 失败 ====" % (len(RESULTS), passed, len(failed)))
    for name, _, detail in failed:
        print("  FAIL:", name, "|", detail)
    print("证据写入：", out_dir / "console-test.md")
    return 0 if not failed else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
