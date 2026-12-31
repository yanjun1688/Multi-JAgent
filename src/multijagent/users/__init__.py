"""用户模块（P3）：数据模型、口令策略、会话解析、业务服务与 HTTP 路由。

对外统一出口，避免调用方（``web/app.py`` / ``service.py`` / 测试）深入子模块路径。
"""

from __future__ import annotations

from .models import USER_PUBLIC_PATHS, UserError, ensure_user_schema
from .routes import build_user_router
from .service import UserService
from .session import Principal, resolve_credential

__all__ = [
    "ensure_user_schema",
    "UserService",
    "resolve_credential",
    "Principal",
    "USER_PUBLIC_PATHS",
    "build_user_router",
    "UserError",
]
