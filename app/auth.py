"""认证与授权：会话、当前用户、角色守卫。

设计要点：
- 会话用 Starlette 的签名 Cookie（`itsdangerous`），**服务端不存会话表**；
  Cookie 里只放 user_id，其余每次按 id 查库，保证权限变更（停用/改角色）立即生效。
- 授权一律在**服务端**做：路由依赖 `require_roles(...)`；前端隐藏菜单只是体验。
- 口令见 `app/security.py`（scrypt），这里只做校验与改密。
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path

from fastapi import HTTPException, Request, status

from . import db
from .config import settings
from .security import hash_password, verify_password


def load_or_create_secret() -> str:
    """会话签名密钥：优先环境变量，其次从数据目录里的文件读取（首次自动生成）。

    放数据目录而不是写死在代码里：仓库是公开的，固定密钥等于没有签名。
    """
    raw = os.environ.get("DBLAB_SECRET")
    if raw:
        return raw
    secret_file = settings.data_dir.parent / ".session_secret"
    if secret_file.exists():
        return secret_file.read_text(encoding="utf-8").strip()
    value = secrets.token_hex(32)
    secret_file.parent.mkdir(parents=True, exist_ok=True)
    secret_file.write_text(value, encoding="utf-8")
    return value


class CurrentUser:
    __slots__ = ("id", "username", "full_name", "role_code", "role_name")

    def __init__(self, id: int, username: str, full_name: str, role_code: str, role_name: str):
        self.id = id
        self.username = username
        self.full_name = full_name
        self.role_code = role_code
        self.role_name = role_name

    def is_admin(self) -> bool:
        return self.role_code == "admin"

    def is_operator(self) -> bool:
        return self.role_code in ("admin", "operator")

    def __repr__(self) -> str:  # 便于日志
        return "CurrentUser(%s/%s)" % (self.username, self.role_code)


def fetch_user(user_id: int) -> CurrentUser | None:
    row = db.query_one(
        "SELECT u.id, u.username, u.full_name, u.is_active, r.code, r.name "
        "FROM users u JOIN roles r ON r.id = u.role_id WHERE u.id = %s",
        (user_id,),
    )
    if not row or not row[3]:  # 用户不存在或已停用
        return None
    return CurrentUser(id=row[0], username=row[1], full_name=row[2], role_code=row[4], role_name=row[5])


def authenticate(username: str, password: str) -> CurrentUser | None:
    """校验口令；成功返回用户，失败返回 None（不区分"用户不存在"与"口令错误"，避免枚举）。"""
    row = db.query_one(
        "SELECT id, password_hash, salt, is_active FROM users WHERE username = %s", (username,)
    )
    if not row or not row[3]:
        return None
    if not verify_password(password, row[1], row[2]):
        return None
    db.execute("UPDATE users SET last_login_at = NOW() WHERE id = %s", (row[0],))
    return fetch_user(int(row[0]))


def current_user(request: Request) -> CurrentUser | None:
    uid = request.session.get("uid")
    if not uid:
        return None
    return fetch_user(int(uid))


def require_login(request: Request) -> CurrentUser:
    """依赖：必须登录。未登录时抛 401（由 main 的异常处理转成跳转登录页）。"""
    user = current_user(request)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="请先登录", headers={"Location": "/login"}
        )
    return user


def require_roles(*roles: str):
    """依赖工厂：require_roles("admin")。"""

    def _dep(request: Request) -> CurrentUser:
        user = require_login(request)
        if roles and user.role_code not in roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="没有权限执行该操作")
        return user

    return _dep


def change_password(user: CurrentUser, old_password: str, new_password: str) -> None:
    row = db.query_one("SELECT password_hash, salt FROM users WHERE id = %s", (user.id,))
    if not row or not verify_password(old_password, row[0], row[1]):
        raise ValueError("原口令不正确")
    if len(new_password) < 8:
        raise ValueError("新口令至少 8 位")
    pwd_hash, salt = hash_password(new_password)
    db.execute(
        "UPDATE users SET password_hash = %s, salt = %s WHERE id = %s", (pwd_hash, salt, user.id)
    )


def reset_password(user_id: int, new_password: str) -> None:
    """管理员重置他人口令。"""
    if len(new_password) < 8:
        raise ValueError("新口令至少 8 位")
    pwd_hash, salt = hash_password(new_password)
    db.execute(
        "UPDATE users SET password_hash = %s, salt = %s WHERE id = %s", (pwd_hash, salt, user_id)
    )
