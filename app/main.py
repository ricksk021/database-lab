"""B/S 主应用：FastAPI + Jinja2 服务端渲染（无前端构建步骤）。

层次约定：
  浏览器 → 路由（本文件）→ 服务层（db / embedding / auth）→ seekdb
权限约定：所有写操作与受保护页面都通过 `Depends(require_roles(...))` 在服务端校验；
         模板里的菜单隐藏只是体验，不构成权限边界。
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, FastAPI, Form, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from . import db, idempotency, presets, services
from .auth import (
    CurrentUser,
    authenticate,
    change_password,
    current_user,
    load_or_create_secret,
    require_login,
    require_roles,
    reset_password,
)
from .config import settings
from .embedding import dimension, encode_query, get_model
from .services import BusinessError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("dblab")

BASE_DIR = Path(__file__).resolve().parent


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.start(settings.data_dir, settings.db_name)
    logger.info("seekdb ready: %s db=%s", settings.data_dir, settings.db_name)
    get_model()  # 预热模型，避免首次搜索等待
    logger.info("embedding model ready, dim=%d", dimension())
    # 预热向量索引：实测"进程启动后的首次刷新"可能明显慢于预热之后（见 docs/报告素材/M1-M3-index-latency），
    # 放在启动阶段付一次，用户第一次保存商品就不会撞上冷启动尖峰。
    elapsed = services.warm_up_vector_index()
    if elapsed >= 0:
        logger.info("vector index warm-up done in %.2fs", elapsed)
    else:
        logger.warning("vector index warm-up failed (%.2fs); 首次保存可能较慢，检索仍可用", -elapsed)
    yield
    db.stop()


app = FastAPI(title="智能商品与库存管理系统", lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=load_or_create_secret(), session_cookie="dblab_session")
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


# --------------------------------------------------------------------------- #
# 数据访问（本文件只放展示所需的读查询；写操作在 D 段加入业务层）
# --------------------------------------------------------------------------- #
def list_products(role_code: str) -> list[dict]:
    """商品列表。viewer 只能看在售商品（行级隔离写在 SQL 里，不靠前端过滤）。"""
    where = "" if role_code in ("admin", "operator") else "WHERE p.status = 'on_sale'"
    rows = db.query_all(
        """
        SELECT p.id, p.sku, p.name, p.description, c.name AS category,
               p.price, p.stock, p.safety_stock, p.status
        FROM products p
        JOIN categories c ON c.id = p.category_id
        %s
        ORDER BY p.id
        """
        % where
    )
    items = [
        {
            "id": r[0],
            "sku": r[1],
            "name": r[2],
            "description": r[3],
            "category": r[4],
            "price": float(r[5]),
            "stock": r[6],
            "safety_stock": r[7],
            "status": r[8],
        }
        for r in rows
    ]
    if role_code == "viewer":  # E6：库存精确数量属于内部数据，对外只给状态
        return [services.project_stock(item, exact_stock=False) for item in items]
    return items


def _render(request: Request, template: str, ctx: dict, user: CurrentUser | None = None):
    payload = {"user": user or current_user(request)}
    payload.update(ctx)
    return templates.TemplateResponse(request, template, payload)


# --------------------------------------------------------------------------- #
# 认证
# --------------------------------------------------------------------------- #
@app.get("/login", response_class=HTMLResponse)
def login_form(request: Request, next: str = "/"):
    if current_user(request):
        return RedirectResponse("/", status_code=302)
    return _render(request, "login.html", {"next": next, "error": None, "username": ""}, user=None)


@app.post("/login")
def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    next: str = Form("/"),
):
    user = authenticate(username.strip(), password)
    if user is None:
        return _render(
            request,
            "login.html",
            {"next": next, "error": "用户名或口令不正确", "username": username},
            user=None,
        )
    request.session["uid"] = user.id
    logger.info("login ok: %s (%s)", user.username, user.role_code)
    target = next if next.startswith("/") else "/"
    return RedirectResponse(target, status_code=302)


@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=302)


@app.get("/me/password", response_class=HTMLResponse)
def password_form(request: Request, user: CurrentUser = Depends(require_login)):
    return _render(request, "password.html", {"error": None, "ok": None}, user=user)


@app.post("/me/password")
def password_submit(
    request: Request,
    old_password: str = Form(...),
    new_password: str = Form(...),
    confirm: str = Form(...),
    user: CurrentUser = Depends(require_login),
):
    if new_password != confirm:
        return _render(request, "password.html", {"error": "两次输入的新口令不一致", "ok": None}, user=user)
    try:
        change_password(user, old_password, new_password)
    except ValueError as exc:
        return _render(request, "password.html", {"error": str(exc), "ok": None}, user=user)
    return _render(
        request, "password.html", {"error": None, "ok": "口令已修改，下次登录请使用新口令"}, user=user
    )


# --------------------------------------------------------------------------- #
# 用户管理（仅管理员）
# --------------------------------------------------------------------------- #
@app.get("/admin/users", response_class=HTMLResponse)
def users_page(request: Request, user: CurrentUser = Depends(require_roles("admin"))):
    rows = db.query_all(
        "SELECT u.id, u.username, u.full_name, r.code, r.name, u.is_active, u.last_login_at "
        "FROM users u JOIN roles r ON r.id = u.role_id ORDER BY u.id"
    )
    users = [
        {
            "id": r[0],
            "username": r[1],
            "full_name": r[2],
            "role_code": r[3],
            "role_name": r[4],
            "is_active": r[5],
            "last_login_at": r[6],
        }
        for r in rows
    ]
    roles = db.query_all("SELECT id, code, name FROM roles ORDER BY id")
    return _render(
        request,
        "users.html",
        {
            "users": users,
            "roles": roles,
            "error": request.query_params.get("error"),
            "ok": request.query_params.get("ok"),
        },
        user=user,
    )


@app.post("/admin/users")
def user_create(
    username: str = Form(...),
    full_name: str = Form(""),
    role_id: int = Form(...),
    password: str = Form(...),
    user: CurrentUser = Depends(require_roles("admin")),
):
    from .security import hash_password

    username = username.strip()
    if len(username) < 3:
        return RedirectResponse("/admin/users?error=用户名至少 3 个字符", status_code=302)
    if len(password) < 8:
        return RedirectResponse("/admin/users?error=口令至少 8 位", status_code=302)
    if db.query_one("SELECT id FROM users WHERE username = %s", (username,)):
        return RedirectResponse("/admin/users?error=用户名已存在", status_code=302)
    pwd_hash, salt = hash_password(password)
    try:
        db.execute(
            "INSERT INTO users (username, password_hash, salt, role_id, full_name) VALUES (%s,%s,%s,%s,%s)",
            (username, pwd_hash, salt, role_id, full_name),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("create user failed: %s", exc)
        return RedirectResponse("/admin/users?error=创建失败（角色不存在或数据非法）", status_code=302)
    return RedirectResponse("/admin/users?ok=用户 %s 已创建" % username, status_code=302)


@app.post("/admin/users/{user_id}/reset")
def user_reset_password(
    user_id: int,
    password: str = Form(...),
    user: CurrentUser = Depends(require_roles("admin")),
):
    try:
        reset_password(user_id, password)
    except ValueError as exc:
        return RedirectResponse("/admin/users?error=%s" % exc, status_code=302)
    return RedirectResponse("/admin/users?ok=已重置该用户口令", status_code=302)


@app.post("/admin/users/{user_id}/toggle")
def user_toggle(user_id: int, user: CurrentUser = Depends(require_roles("admin"))):
    if user_id == user.id:
        return RedirectResponse("/admin/users?error=不能停用自己", status_code=302)
    db.execute("UPDATE users SET is_active = 1 - is_active WHERE id = %s", (user_id,))
    return RedirectResponse("/admin/users?ok=已切换启用状态", status_code=302)


# --------------------------------------------------------------------------- #
# 商品与语义检索
# --------------------------------------------------------------------------- #
@app.get("/", response_class=HTMLResponse)
def index(
    request: Request,
    q: str | None = Query(default=None),
    mode: str = Query(default="semantic"),
    category_id: str | None = Query(default=None),
    price_min: str | None = Query(default=None),
    price_max: str | None = Query(default=None),
    in_stock: str | None = Query(default="1"),
    top_k: int = Query(default=12, ge=1, le=50),
    user: CurrentUser = Depends(require_login),
):
    q = (q or "").strip()
    filters = {
        "mode": mode if mode in ("semantic", "keyword", "hybrid") else "semantic",
        "category_id": category_id or "",
        "price_min": price_min or "",
        "price_max": price_max or "",
        "in_stock": "1" if in_stock in (None, "", "1") else "0",
    }
    search = None
    if q:
        try:
            search = services.search_products(
                q,
                role_code=user.role_code,
                category_id=filters["category_id"],
                price_min=filters["price_min"],
                price_max=filters["price_max"],
                in_stock_only=filters["in_stock"] == "1",
                mode=filters["mode"],
                top_k=top_k,
            )
        except BusinessError as exc:
            return _render(
                request,
                "index.html",
                {
                    "q": q, "search": None, "search_error": str(exc), "filters": filters,
                    "products": [], "categories": services.list_categories(),
                    "top_k": top_k, "backend": "FastAPI + seekdb(BGE 512d, HNSW l2)",
                },
                user=user,
            )
    return _render(
        request,
        "index.html",
        {
            "q": q,
            "search": search,
            "search_error": None,
            "filters": filters,
            "products": [] if q else list_products(user.role_code),
            "categories": services.list_categories(),
            "top_k": top_k,
            "backend": "FastAPI + seekdb(BGE 512d, HNSW l2)",
        },
        user=user,
    )


@app.get("/api/search")
def api_search(
    q: str = Query(min_length=1),
    mode: str = Query(default="semantic"),
    category_id: str | None = Query(default=None),
    price_min: str | None = Query(default=None),
    price_max: str | None = Query(default=None),
    in_stock: str | None = Query(default="1"),
    top_k: int = Query(default=8, ge=1, le=50),
    user: CurrentUser = Depends(require_login),
):
    try:
        result = services.search_products(
            q,
            role_code=user.role_code,
            category_id=category_id,
            price_min=price_min,
            price_max=price_max,
            in_stock_only=in_stock not in ("0", "false", "False"),
            mode=mode,
            top_k=top_k,
        )
    except BusinessError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    result["role"] = user.role_code
    return JSONResponse(result)


@app.get("/healthz")
def healthz():
    info = {"app": "ok", "db": "down", "model_dim": None, "products": None}
    try:
        row = db.query_one("SELECT COUNT(*) FROM products")
        info["products"] = int(row[0]) if row else 0
        info["db"] = "ok"
        info["db_name"] = settings.db_name
        info["data_dir"] = str(settings.data_dir)
    except Exception as exc:  # noqa: BLE001
        info["db_error"] = repr(exc)
    try:
        info["model_dim"] = dimension()
    except Exception as exc:  # noqa: BLE001
        info["model_error"] = repr(exc)
    return info


# --------------------------------------------------------------------------- #
# 商品 / 分类 / 供应商管理（D1）
# --------------------------------------------------------------------------- #
def _redirect(path: str, *, ok: str | None = None, error: str | None = None) -> RedirectResponse:
    params = []
    if ok:
        params.append("ok=" + quote(ok))
    if error:
        params.append("error=" + quote(error))
    if params:
        path = path + ("&" if "?" in path else "?") + "&".join(params)
    return RedirectResponse(path, status_code=302)


def _product_form_ctx(product: dict | None, error: str | None = None) -> dict:
    return {
        "product": product,
        "categories": services.list_categories(),
        "error": error,
        "token": idempotency.issue("product"),
    }


@app.get("/products", response_class=HTMLResponse)
def products_page(request: Request, user: CurrentUser = Depends(require_roles("admin", "operator"))):
    return _render(
        request,
        "products.html",
        {
            "products": services.list_products(),
            "error": request.query_params.get("error"),
            "ok": request.query_params.get("ok"),
        },
        user=user,
    )


@app.get("/products/new", response_class=HTMLResponse)
def product_new_page(request: Request, user: CurrentUser = Depends(require_roles("admin"))):
    return _render(request, "product_form.html", _product_form_ctx(None), user=user)


@app.post("/products")
def product_create(
    request: Request,
    sku: str = Form(...),
    name: str = Form(...),
    description: str = Form(...),
    category_id: str = Form(...),
    price: str = Form(...),
    safety_stock: str = Form("10"),
    status: str = Form("on_sale"),
    image_url: str = Form(""),
    initial_stock: str = Form("0"),
    form_token: str = Form(""),
    user: CurrentUser = Depends(require_roles("admin")),
):
    form = {
        "sku": sku, "name": name, "description": description, "category_id": category_id,
        "price": price, "safety_stock": safety_stock, "status": status,
        "image_url": image_url, "initial_stock": initial_stock, "id": None,
    }
    if not idempotency.consume(form_token, "product"):
        return _render(
            request,
            "product_form.html",
            _product_form_ctx(form, "该表单已提交过或已过期（防重复提交），请确认商品是否已创建后再试"),
            user=user,
        )
    try:
        services.create_product(
            sku=sku, name=name, description=description, category_id=category_id, price=price,
            safety_stock=safety_stock, status=status, image_url=image_url,
            initial_stock=initial_stock, operator_id=user.id,
        )
    except BusinessError as exc:
        return _render(request, "product_form.html", _product_form_ctx(form, str(exc)), user=user)
    return _redirect("/products", ok="商品已创建（含语义向量与期初库存流水）")


@app.get("/products/{product_id}/edit", response_class=HTMLResponse)
def product_edit_page(
    request: Request, product_id: int, user: CurrentUser = Depends(require_roles("admin"))
):
    product = services.get_product(product_id)
    if product is None:
        return _redirect("/products", error="商品不存在")
    return _render(request, "product_form.html", _product_form_ctx(product), user=user)


@app.post("/products/{product_id}")
def product_update(
    request: Request,
    product_id: int,
    name: str = Form(...),
    description: str = Form(...),
    category_id: str = Form(...),
    price: str = Form(...),
    safety_stock: str = Form("10"),
    status: str = Form("on_sale"),
    image_url: str = Form(""),
    user: CurrentUser = Depends(require_roles("admin")),
):
    try:
        index_ok = services.update_product(
            product_id, name=name, description=description, category_id=category_id,
            price=price, safety_stock=safety_stock, status=status, image_url=image_url,
        )
    except BusinessError as exc:
        form = services.get_product(product_id) or {"id": product_id}
        form.update({"name": name, "description": description, "category_id": category_id,
                     "price": price, "safety_stock": safety_stock, "status": status,
                     "image_url": image_url})
        return _render(request, "product_form.html", _product_form_ctx(form, str(exc)), user=user)
    if index_ok:
        return _redirect("/products", ok="商品已更新；描述变化时向量已同步重建")
    # 数据已保存，只是索引没刷成功——给软提示，绝不报错（否则用户会以为没保存）
    return _redirect("/products", ok="商品已保存；索引刷新未完成，检索结果可能短暂滞后几秒")


@app.post("/products/{product_id}/delete")
def product_delete(product_id: int, user: CurrentUser = Depends(require_roles("admin"))):
    try:
        services.delete_product(product_id)
    except BusinessError as exc:
        return _redirect("/products", error=str(exc))
    return _redirect("/products", ok="商品已删除")


@app.get("/categories", response_class=HTMLResponse)
def categories_page(request: Request, user: CurrentUser = Depends(require_roles("admin", "operator"))):
    return _render(
        request,
        "categories.html",
        {
            "categories": services.list_categories(),
            "error": request.query_params.get("error"),
            "ok": request.query_params.get("ok"),
        },
        user=user,
    )


@app.post("/categories")
def category_create(
    name: str = Form(...),
    description: str = Form(""),
    sort_order: str = Form("0"),
    user: CurrentUser = Depends(require_roles("admin")),
):
    try:
        services.create_category(name, description, sort_order)
    except BusinessError as exc:
        return _redirect("/categories", error=str(exc))
    return _redirect("/categories", ok="分类已创建")


@app.post("/categories/{category_id}/delete")
def category_delete(category_id: int, user: CurrentUser = Depends(require_roles("admin"))):
    try:
        services.delete_category(category_id)
    except BusinessError as exc:
        return _redirect("/categories", error=str(exc))
    return _redirect("/categories", ok="分类已删除")


@app.get("/suppliers", response_class=HTMLResponse)
def suppliers_page(request: Request, user: CurrentUser = Depends(require_roles("admin", "operator"))):
    return _render(
        request,
        "suppliers.html",
        {
            # 成本列只给 admin（列级隔离；operator 连查询都不带这列）
            "suppliers": services.list_suppliers(with_cost=user.is_admin()),
            "show_cost": user.is_admin(),
            "error": request.query_params.get("error"),
            "ok": request.query_params.get("ok"),
        },
        user=user,
    )


@app.post("/suppliers")
def supplier_create(
    code: str = Form(...),
    name: str = Form(...),
    contact_name: str = Form(""),
    phone: str = Form(""),
    address: str = Form(""),
    user: CurrentUser = Depends(require_roles("admin")),
):
    try:
        services.create_supplier(code, name, contact_name, phone, address)
    except BusinessError as exc:
        return _redirect("/suppliers", error=str(exc))
    return _redirect("/suppliers", ok="供应商已创建")


@app.post("/suppliers/{supplier_id}/delete")
def supplier_delete(supplier_id: int, user: CurrentUser = Depends(require_roles("admin"))):
    try:
        services.delete_supplier(supplier_id)
    except BusinessError as exc:
        return _redirect("/suppliers", error=str(exc))
    return _redirect("/suppliers", ok="供应商已删除")


# --------------------------------------------------------------------------- #
# 入库单（D2）：草稿与确认两步走，库存变更只发生在确认时
# --------------------------------------------------------------------------- #
@app.get("/inbound", response_class=HTMLResponse)
def inbound_list(request: Request, user: CurrentUser = Depends(require_roles("admin", "operator"))):
    return _render(
        request,
        "inbound_list.html",
        {
            "orders": services.list_in_orders(),
            "error": request.query_params.get("error"),
            "ok": request.query_params.get("ok"),
        },
        user=user,
    )


@app.get("/inbound/new", response_class=HTMLResponse)
def inbound_new_page(request: Request, user: CurrentUser = Depends(require_roles("admin", "operator"))):
    return _render(
        request,
        "inbound_new.html",
        {
            "suppliers": services.list_suppliers(with_cost=user.is_admin()),
            "products": services.list_products(),
            "error": None,
            "rows": range(5),
            "token": idempotency.issue("inbound"),
        },
        user=user,
    )


@app.post("/inbound")
def inbound_create(
    request: Request,
    supplier_id: str = Form(...),
    remark: str = Form(""),
    product_id: list[str] = Form(default=[]),
    qty: list[str] = Form(default=[]),
    unit_price: list[str] = Form(default=[]),
    form_token: str = Form(""),
    user: CurrentUser = Depends(require_roles("admin", "operator")),
):
    if not idempotency.consume(form_token, "inbound"):
        return _render(
            request,
            "inbound_new.html",
            {
                "suppliers": services.list_suppliers(with_cost=user.is_admin()),
                "products": services.list_products(),
                "error": "该表单已提交过或已过期（防重复提交），请确认入库单是否已创建后再试",
                "rows": range(5),
                "token": idempotency.issue("inbound"),
            },
            user=user,
        )
    items = [
        {"product_id": p, "qty": q, "unit_price": u}
        for p, q, u in zip(product_id, qty, unit_price)
    ]
    try:
        order_id = services.create_in_order(
            supplier_id=supplier_id, remark=remark, items=items, operator_id=user.id
        )
    except BusinessError as exc:
        return _render(
            request,
            "inbound_new.html",
            {
                "suppliers": services.list_suppliers(with_cost=user.is_admin()),
                "products": services.list_products(),
                "error": str(exc),
                "rows": range(5),
                "token": idempotency.issue("inbound"),
            },
            user=user,
        )
    return _redirect("/inbound/%d" % order_id, ok="入库单已创建（草稿），确认后才会变更库存")


@app.get("/inbound/{order_id}", response_class=HTMLResponse)
def inbound_detail(
    request: Request, order_id: int, user: CurrentUser = Depends(require_roles("admin", "operator"))
):
    order = services.get_in_order(order_id)
    if order is None:
        return _redirect("/inbound", error="入库单不存在")
    return _render(
        request,
        "inbound_detail.html",
        {
            "order": order,
            "error": request.query_params.get("error"),
            "ok": request.query_params.get("ok"),
        },
        user=user,
    )


@app.post("/inbound/{order_id}/confirm")
def inbound_confirm(
    order_id: int, user: CurrentUser = Depends(require_roles("admin", "operator"))
):
    try:
        services.confirm_in_order(order_id, user.id)
    except BusinessError as exc:
        return _redirect("/inbound/%d" % order_id, error=str(exc))
    return _redirect("/inbound/%d" % order_id, ok="已确认：库存与流水已按单据更新")


@app.post("/inbound/{order_id}/cancel")
def inbound_cancel(
    order_id: int, user: CurrentUser = Depends(require_roles("admin", "operator"))
):
    try:
        services.cancel_in_order(order_id, user.id)
    except BusinessError as exc:
        return _redirect("/inbound/%d" % order_id, error=str(exc))
    return _redirect("/inbound/%d" % order_id, ok="单据已作废")


@app.post("/inbound/{order_id}/delete")
def inbound_delete(order_id: int, user: CurrentUser = Depends(require_roles("admin", "operator"))):
    try:
        services.delete_in_order(order_id)
    except BusinessError as exc:
        return _redirect("/inbound/%d" % order_id, error=str(exc))
    return _redirect("/inbound", ok="草稿单据已删除（明细级联删除）")


# --------------------------------------------------------------------------- #
# 出库单（D3）与退货入库（D4）
# --------------------------------------------------------------------------- #
@app.get("/outbound", response_class=HTMLResponse)
def outbound_list(request: Request, user: CurrentUser = Depends(require_roles("admin", "operator"))):
    return _render(
        request,
        "outbound_list.html",
        {
            "orders": services.list_out_orders(),
            "error": request.query_params.get("error"),
            "ok": request.query_params.get("ok"),
        },
        user=user,
    )


@app.get("/outbound/new", response_class=HTMLResponse)
def outbound_new_page(request: Request, user: CurrentUser = Depends(require_roles("admin", "operator"))):
    return _render(
        request,
        "outbound_new.html",
        {
            "products": services.list_products(),
            "error": None,
            "rows": range(5),
            "token": idempotency.issue("outbound"),
        },
        user=user,
    )


@app.post("/outbound")
def outbound_create(
    request: Request,
    order_type: str = Form("sale"),
    customer_name: str = Form(""),
    remark: str = Form(""),
    product_id: list[str] = Form(default=[]),
    qty: list[str] = Form(default=[]),
    unit_price: list[str] = Form(default=[]),
    form_token: str = Form(""),
    user: CurrentUser = Depends(require_roles("admin", "operator")),
):
    if not idempotency.consume(form_token, "outbound"):
        return _render(
            request,
            "outbound_new.html",
            {
                "products": services.list_products(),
                "error": "该表单已提交过或已过期（防重复提交），请确认出库单是否已创建后再试",
                "rows": range(5),
                "token": idempotency.issue("outbound"),
            },
            user=user,
        )
    items = [
        {"product_id": p, "qty": q, "unit_price": u} for p, q, u in zip(product_id, qty, unit_price)
    ]
    try:
        order_id = services.create_out_order(
            order_type=order_type, customer_name=customer_name, remark=remark,
            items=items, operator_id=user.id,
        )
    except BusinessError as exc:
        return _render(
            request,
            "outbound_new.html",
            {
                "products": services.list_products(),
                "error": str(exc),
                "rows": range(5),
                "token": idempotency.issue("outbound"),
            },
            user=user,
        )
    return _redirect("/outbound/%d" % order_id, ok="出库单已创建（草稿），确认后才会扣减库存")


@app.get("/outbound/{order_id}", response_class=HTMLResponse)
def outbound_detail(
    request: Request, order_id: int, user: CurrentUser = Depends(require_roles("admin", "operator"))
):
    order = services.get_out_order(order_id)
    if order is None:
        return _redirect("/outbound", error="出库单不存在")
    return _render(
        request,
        "outbound_detail.html",
        {
            "order": order,
            "error": request.query_params.get("error"),
            "ok": request.query_params.get("ok"),
        },
        user=user,
    )


@app.post("/outbound/{order_id}/confirm")
def outbound_confirm(order_id: int, user: CurrentUser = Depends(require_roles("admin", "operator"))):
    try:
        services.confirm_out_order(order_id, user.id)
    except BusinessError as exc:
        return _redirect("/outbound/%d" % order_id, error=str(exc))
    return _redirect("/outbound/%d" % order_id, ok="已确认：库存已扣减并写入流水")


@app.post("/outbound/{order_id}/cancel")
def outbound_cancel(order_id: int, user: CurrentUser = Depends(require_roles("admin", "operator"))):
    try:
        services.cancel_out_order(order_id, user.id)
    except BusinessError as exc:
        return _redirect("/outbound/%d" % order_id, error=str(exc))
    return _redirect("/outbound/%d" % order_id, ok="单据已作废")


@app.post("/outbound/{order_id}/delete")
def outbound_delete(order_id: int, user: CurrentUser = Depends(require_roles("admin", "operator"))):
    try:
        services.delete_out_order(order_id)
    except BusinessError as exc:
        return _redirect("/outbound/%d" % order_id, error=str(exc))
    return _redirect("/outbound", ok="草稿单据已删除（明细级联删除）")


@app.get("/inbound/return/{out_order_id}", response_class=HTMLResponse)
def return_new_page(
    request: Request, out_order_id: int, user: CurrentUser = Depends(require_roles("admin", "operator"))
):
    try:
        items = services.returnable_items(out_order_id)
        source = services.get_out_order(out_order_id)
    except BusinessError as exc:
        return _redirect("/outbound/%d" % out_order_id, error=str(exc))
    return _render(
        request,
        "return_new.html",
        {
            "source": source,
            "items": [i for i in items if i["remaining"] > 0],
            "error": None,
            "token": idempotency.issue("return"),
        },
        user=user,
    )


@app.post("/inbound/return")
def return_create(
    request: Request,
    source_out_order_id: str = Form(...),
    remark: str = Form(""),
    product_id: list[str] = Form(default=[]),
    qty: list[str] = Form(default=[]),
    form_token: str = Form(""),
    user: CurrentUser = Depends(require_roles("admin", "operator")),
):
    if not idempotency.consume(form_token, "return"):
        try:
            src = services.get_out_order(int(source_out_order_id))
            avail = [i for i in services.returnable_items(int(source_out_order_id)) if i["remaining"] > 0]
        except Exception:  # noqa: BLE001
            src, avail = None, []
        return _render(
            request,
            "return_new.html",
            {
                "source": src,
                "items": avail,
                "error": "该表单已提交过或已过期（防重复提交），请确认退货单是否已创建后再试",
                "token": idempotency.issue("return"),
            },
            user=user,
        )
    items = [{"product_id": p, "qty": q} for p, q in zip(product_id, qty)]
    try:
        order_id = services.create_return_order(
            source_out_order_id=source_out_order_id, items=items, remark=remark, operator_id=user.id
        )
    except BusinessError as exc:
        try:
            src = services.get_out_order(int(source_out_order_id))
            avail = [i for i in services.returnable_items(int(source_out_order_id)) if i["remaining"] > 0]
        except Exception:  # noqa: BLE001
            src, avail = None, []
        return _render(
            request,
            "return_new.html",
            {"source": src, "items": avail, "error": str(exc), "token": idempotency.issue("return")},
            user=user,
        )
    return _redirect("/inbound/%d" % order_id, ok="退货入库单已创建（草稿），确认后库存才会增加")


# --------------------------------------------------------------------------- #
# 统计看板（D6）与库存台账（D5）
# --------------------------------------------------------------------------- #
@app.get("/dashboard", response_class=HTMLResponse)
def dashboard_page(request: Request, user: CurrentUser = Depends(require_roles("admin", "operator"))):
    # 成本口径只给管理员（与供货价的列级隔离保持一致）
    stats = services.dashboard_stats(with_cost=user.is_admin())
    return _render(request, "dashboard.html", {"stats": stats}, user=user)


@app.get("/products/{product_id}/ledger", response_class=HTMLResponse)
def ledger_page(
    request: Request,
    product_id: int,
    date_from: str = "",
    date_to: str = "",
    page: int = 1,
    user: CurrentUser = Depends(require_roles("admin", "operator")),
):
    try:
        data = services.product_ledger(
            product_id, date_from=date_from, date_to=date_to, page=page
        )
    except BusinessError as exc:
        return _redirect("/products", error=str(exc))
    return _render(request, "ledger.html", data, user=user)


# --------------------------------------------------------------------------- #
# 商品详情（E6）：字段随角色变化
# --------------------------------------------------------------------------- #
@app.get("/products/{product_id}", response_class=HTMLResponse)
def product_detail_page(
    request: Request, product_id: int, user: CurrentUser = Depends(require_login)
):
    detail = services.product_detail(product_id, role_code=user.role_code)
    if detail is None:
        return templates.TemplateResponse(
            request,
            "error.html",
            {"user": user, "code": 404, "message": "商品不存在或已下架"},
            status_code=404,
        )
    exact_stock = user.role_code != "viewer"
    if not exact_stock:
        detail = services.project_stock(detail, exact_stock=False)
    similar = services.similar_products(product_id, role_code=user.role_code, top_k=5)
    return _render(
        request,
        "product_detail.html",
        {"p": detail, "exact_stock": exact_stock, "show_cost": user.is_admin(),
         "similar": similar["results"]},
        user=user,
    )


@app.get("/api/products/{product_id}/similar")
def api_similar(
    product_id: int,
    top_k: int = Query(default=5, ge=1, le=20),
    user: CurrentUser = Depends(require_login),
):
    try:
        payload = services.similar_products(product_id, role_code=user.role_code, top_k=top_k)
    except BusinessError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    payload["role"] = user.role_code
    return JSONResponse(payload)


# --------------------------------------------------------------------------- #
# F4：SQL 查询台（仅管理员；只执行预设查询，不接受自由 SQL）
# --------------------------------------------------------------------------- #
@app.get("/admin/query", response_class=HTMLResponse)
def query_console(
    request: Request,
    qid: str = "",
    user: CurrentUser = Depends(require_roles("admin")),
):
    all_presets = presets.load_presets()
    result = None
    error = None
    if qid:
        try:
            result = presets.run_preset(qid)
        except BusinessError as exc:
            error = str(exc)
        except Exception as exc:  # noqa: BLE001  查询本身出错也要给人话
            error = "查询执行失败：%s" % exc
    return _render(
        request,
        "query_console.html",
        {"presets": all_presets, "result": result, "error": error, "qid": qid},
        user=user,
    )


# --------------------------------------------------------------------------- #
# 统一异常页：未登录跳登录页；无权限给 403 页面（而不是 JSON 堆栈）
# --------------------------------------------------------------------------- #
@app.exception_handler(401)
async def on_401(request: Request, exc):  # noqa: ANN001
    return RedirectResponse("/login?next=%s" % request.url.path, status_code=302)


@app.exception_handler(Exception)
async def on_500(request: Request, exc):  # noqa: ANN001
    """兜底：未预料的异常也要给页面，不能把堆栈甩给用户（F3）。"""
    logger.exception("unhandled error on %s %s", request.method, request.url.path)
    user = current_user(request)
    if request.url.path.startswith("/api/"):
        return JSONResponse({"error": "服务器内部错误，已记录日志"}, status_code=500)
    return templates.TemplateResponse(
        request,
        "error.html",
        {"user": user, "code": 500, "message": "服务器处理该请求时出错，已记录日志"},
        status_code=500,
    )


@app.exception_handler(403)
async def on_403(request: Request, exc):  # noqa: ANN001
    user = current_user(request)
    # E6：越权尝试留痕——验收时能证明"拦截发生在服务端"，而不是前端藏了按钮
    logger.warning(
        "forbidden: user=%s role=%s %s %s",
        user.username if user else "-",
        user.role_code if user else "-",
        request.method,
        request.url.path,
    )
    return templates.TemplateResponse(
        request,
        "error.html",
        {"user": user, "code": 403, "message": "没有权限访问该页面"},
        status_code=403,
    )
