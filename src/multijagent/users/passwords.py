"""密码哈希、强度校验与防枚举哑哈希。

哈希实现直接复用 ``Database._hash_secret`` / ``_verify_secret``（PBKDF2-SHA256，
120k 轮），保证与既有 ``users.password_hash`` 存量数据完全兼容。
"""

from __future__ import annotations

from typing import Final

from ..db import Database

MIN_PASSWORD_LENGTH: Final[int] = 10
MAX_PASSWORD_LENGTH: Final[int] = 128

#: 常见弱口令（小写比较），命中即拒绝。
COMMON_PASSWORDS: Final[frozenset[str]] = frozenset(
    {
        "123456",
        "1234567",
        "12345678",
        "123456789",
        "1234567890",
        "password",
        "password1",
        "password123",
        "passw0rd",
        "qwerty",
        "qwerty123",
        "abc123456",
        "111111111",
        "000000000",
        "admin123",
        "admin1234",
        "admin123456",
        "root123456",
        "iloveyou",
        "letmein123",
        "welcome123",
        "changeme123",
        "multijagent",
    }
)


class PasswordPolicyError(ValueError):
    """密码不满足安全策略。"""


_DUMMY_HASH: str | None = None


def hash_password(password: str) -> str:
    """生成 ``salt:dk`` 形式的密码哈希。"""
    return Database._hash_secret(password)


def verify_password(password: str, stored: str) -> bool:
    """校验明文密码与存量哈希；空哈希恒为 False。"""
    if not stored or ":" not in stored:
        return False
    return Database._verify_secret(password, stored)


def dummy_verify(password: str) -> None:
    """对固定哑哈希跑一次 PBKDF2。

    用于"用户名不存在"分支，抹平与"密码错误"分支的耗时差异，避免用户名枚举。
    """
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = Database._hash_secret("multijagent-dummy-secret")
    Database._verify_secret(password or "", _DUMMY_HASH)


def validate_password(
    password: str,
    *,
    username: str = "",
    min_length: int = MIN_PASSWORD_LENGTH,
) -> None:
    """密码强度策略：长度、字符种类、常见弱口令、与用户名不得雷同。

    不满足时抛出 :class:`PasswordPolicyError`（中文文案）。
    """
    secret = password or ""
    if len(secret) < min_length:
        raise PasswordPolicyError(f"密码长度至少 {min_length} 位")
    if len(secret) > MAX_PASSWORD_LENGTH:
        raise PasswordPolicyError(f"密码长度不得超过 {MAX_PASSWORD_LENGTH} 位")
    if secret.strip() != secret:
        raise PasswordPolicyError("密码首尾不能包含空白字符")

    classes = 0
    if any(ch.islower() for ch in secret):
        classes += 1
    if any(ch.isupper() for ch in secret):
        classes += 1
    if any(ch.isdigit() for ch in secret):
        classes += 1
    if any(not ch.isalnum() for ch in secret):
        classes += 1
    if classes < 3:
        raise PasswordPolicyError("密码需包含大写字母、小写字母、数字、符号中的至少三类")

    lowered = secret.lower()
    if lowered in COMMON_PASSWORDS:
        raise PasswordPolicyError("密码过于常见，请更换更复杂的口令")
    if len(set(secret)) <= 3:
        raise PasswordPolicyError("密码字符重复度过高")

    clean_user = (username or "").strip().lower()
    if clean_user and len(clean_user) >= 3 and clean_user in lowered:
        raise PasswordPolicyError("密码不得包含用户名")
    if lowered in {"multijagent", "multij-agent"}:
        raise PasswordPolicyError("密码不得与产品名相同")


def password_strength_report(password: str, *, username: str = "") -> dict[str, object]:
    """返回策略检查结果（供路由回显，不抛异常）。"""
    try:
        validate_password(password, username=username)
    except PasswordPolicyError as exc:
        return {"ok": False, "reason": str(exc)}
    return {"ok": True, "reason": ""}
