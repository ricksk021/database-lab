"""防重复提交（D7）：一次性表单令牌。

为什么不用"把令牌存进 session"：
  双击提交时，两个请求携带的是**同一份 Cookie**（服务端新 Cookie 还没回到浏览器），
  如果只在 session 里比对，两个请求会同时通过。所以令牌必须放在**服务端的一次性集合**里，
  第一个请求把它 pop 掉，第二个请求就找不到它了。

实现要点：
  - 进程内 dict + 线程锁；单 worker 部署（嵌入式库本身也只能单进程），够用；
  - 带 TTL（默认 10 分钟）与容量上限，避免长期运行后无限增长；
  - 令牌只与"作用域"绑定（如 inbound/outbound），不绑定用户——消费时校验作用域即可。

注意：这是"防手滑重复提交"，不是"重放攻击防护"（那需要绑定用户与请求内容签名）。
"""

from __future__ import annotations

import secrets
import threading
import time

TTL_SECONDS = 600
MAX_TOKENS = 2000

_lock = threading.Lock()
_tokens: dict[str, tuple[str, float]] = {}


def _purge_locked(now: float) -> None:
    expired = [k for k, (_, exp) in _tokens.items() if exp < now]
    for key in expired:
        _tokens.pop(key, None)


def issue(scope: str) -> str:
    """签发一个一次性令牌（渲染表单时调用）。"""
    token = secrets.token_urlsafe(18)
    now = time.time()
    with _lock:
        if len(_tokens) >= MAX_TOKENS:
            _purge_locked(now)
            if len(_tokens) >= MAX_TOKENS:
                # 极端情况下直接清空：这些令牌只用于防重复提交，丢了最多让用户重填一次
                _tokens.clear()
        _tokens[token] = (scope, now + TTL_SECONDS)
    return token


def consume(token: str, scope: str) -> bool:
    """消费令牌：第一次返回 True，之后（重复提交/过期/伪造）返回 False。"""
    if not token:
        return False
    now = time.time()
    with _lock:
        item = _tokens.pop(token, None)
    if item is None:
        return False
    token_scope, expires_at = item
    return token_scope == scope and expires_at >= now


def stats() -> dict:
    """便于测试与运维观察（当前存活令牌数）。"""
    now = time.time()
    with _lock:
        alive = sum(1 for _, exp in _tokens.values() if exp >= now)
        return {"alive": alive, "total": len(_tokens)}
