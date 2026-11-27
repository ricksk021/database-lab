"""口令散列与校验（标准库 scrypt，无第三方依赖）。

设计：
- 存储格式 `scrypt$n$r$p$<hex>`，参数随散列一起保存，将来调参不影响旧数据；
- 每个用户独立随机盐（16 字节），同一口令两次散列结果不同；
- 校验用 `hmac.compare_digest`，避免时序侧信道。

注：本模块在 B2（种子用户）阶段就提前落地，C1 阶段会在此基础上加 Session 与角色依赖。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

_SCRYPT_N = 2 ** 14  # 16384，约 16 MB 内存，单机足够
_SCRYPT_R = 8
_SCRYPT_P = 1
_DKLEN = 32


def hash_password(password: str, *, salt: str | None = None) -> tuple[str, str]:
    """返回 (password_hash, salt)。salt 为 hex 字符串。"""
    if not password:
        raise ValueError("口令不能为空")
    salt = salt or secrets.token_hex(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=bytes.fromhex(salt),
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_DKLEN,
    )
    return "scrypt$%d$%d$%d$%s" % (_SCRYPT_N, _SCRYPT_R, _SCRYPT_P, dk.hex()), salt


def verify_password(password: str, stored: str, salt: str) -> bool:
    """按存储里记录的参数重新计算并比对。"""
    try:
        algo, n_s, r_s, p_s, dk_hex = stored.split("$", 4)
    except ValueError:
        return False
    if algo != "scrypt":
        return False
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=bytes.fromhex(salt),
        n=int(n_s),
        r=int(r_s),
        p=int(p_s),
        dklen=len(bytes.fromhex(dk_hex)),
    )
    return hmac.compare_digest(dk.hex(), dk_hex)
