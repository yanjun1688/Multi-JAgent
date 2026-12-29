"""惰性兼容层（历史遗留模块）。

DeskFlow 的列表筛选与概览口径只有一处实现：``app/main.py`` 的 ``query_tickets()``
与 ``build_overview()``（契约 contracts.md §2.2/§2.5，RISK-04 单一口径，AC-016 依赖）。
本模块不再保存任何 SQL 或 SLA 逻辑，只做惰性转发，避免出现第二套口径。

注意：转发在属性访问时才导入 ``app.main``，因此 ``import app.queries`` 本身不会触发
模块级 ``app = create_app()`` 的默认建库副作用。新代码请直接使用 ``app.main``。
"""

from __future__ import annotations

from typing import Any

_EXPORTS = (
    "query_tickets",
    "build_overview",
    "get_db",
    "current_user",
    "staff_user",
    "manager_user",
    "user_public",
)


def __getattr__(name: str) -> Any:
    if name in _EXPORTS:
        from . import main as _main

        return getattr(_main, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
