"""列表筛选/排序参数的解析与校验（contracts.md §2.3）。"""

from __future__ import annotations

from typing import Any

from .core import (
    CATEGORIES,
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    MAX_QUERY_LEN,
    PRIORITIES,
    SLA_FILTERS,
    SORTS,
    STATUS_FILTERS,
    ApiError,
)


def _text(raw: dict, key: str) -> str:
    value = raw.get(key)
    return "" if value is None else str(value).strip()


def parse_filters(raw: dict[str, Any], user: dict) -> dict:
    """把 query string 解析成内部筛选字典；非法值一次性以 400 VALIDATION_ERROR 返回。"""
    fields: dict[str, str] = {}

    scope = _text(raw, "scope").lower()
    if scope == "":
        scope = "mine" if user["role"] == "employee" else "all"
    if scope not in ("mine", "all"):
        fields["scope"] = "scope 仅支持 mine 或 all"
        scope = "all"
    if user["role"] == "employee":
        scope = "mine"  # 员工只能看自己的工单（BR-01）

    status = _text(raw, "status").lower() or "open"
    if status not in STATUS_FILTERS:
        fields["status"] = "status 仅支持 open、new、in_progress、resolved、closed"
        status = "open"

    priority = _text(raw, "priority").lower()
    if priority and priority not in PRIORITIES:
        fields["priority"] = "请选择有效的优先级"
        priority = ""

    category = _text(raw, "category")
    if category and category not in CATEGORIES:
        fields["category"] = "请选择有效的工单分类"
        category = ""

    raw_assignee = _text(raw, "assignee")
    assignee: Any = ""
    if raw_assignee:
        if raw_assignee in ("me", "unassigned"):
            assignee = raw_assignee
        elif raw_assignee.isdigit() and int(raw_assignee) >= 1:
            assignee = int(raw_assignee)
        else:
            fields["assignee"] = "assignee 仅支持 me、unassigned 或用户 ID"

    sla = _text(raw, "sla").lower()
    if sla and sla not in SLA_FILTERS:
        fields["sla"] = "sla 仅支持 ok、near 或 breached"
        sla = ""

    q = _text(raw, "q")
    if len(q) > MAX_QUERY_LEN:
        fields["q"] = "搜索词不能超过 120 个字符"
        q = q[:MAX_QUERY_LEN]

    sort = _text(raw, "sort").lower()
    if not sort:
        sort = "updated_desc" if scope == "mine" else "priority_created"
    elif sort not in SORTS:
        fields["sort"] = "sort 仅支持 priority_created、updated_desc、created_asc、created_desc"
        sort = "priority_created"

    page = 1
    raw_page = _text(raw, "page")
    if raw_page:
        try:
            page = int(raw_page)
        except ValueError:
            fields["page"] = "页码必须为不小于 1 的整数"
            page = 1
        else:
            if page < 1:
                fields["page"] = "页码必须为不小于 1 的整数"
                page = 1

    page_size = DEFAULT_PAGE_SIZE
    raw_size = _text(raw, "page_size")
    if raw_size:
        try:
            page_size = int(raw_size)
        except ValueError:
            fields["page_size"] = "每页条数必须为 1–100 的整数"
            page_size = DEFAULT_PAGE_SIZE
        else:
            if page_size < 1:
                fields["page_size"] = "每页条数必须为 1–100 的整数"
                page_size = DEFAULT_PAGE_SIZE
            elif page_size > MAX_PAGE_SIZE:
                page_size = MAX_PAGE_SIZE

    if fields:
        first = next(iter(fields.values()))
        raise ApiError(400, "VALIDATION_ERROR", first, fields)

    return {
        "scope": scope,
        "status": status,
        "priority": priority,
        "category": category,
        "assignee": assignee,
        "sla": sla,
        "q": q,
        "sort": sort,
        "page": page,
        "page_size": page_size,
    }


def base_filters(**overrides: Any) -> dict:
    """构造默认筛选字典，供概览指标复用同一查询口径（AC-016）。"""
    filters = {
        "scope": "all",
        "status": "open",
        "priority": "",
        "category": "",
        "assignee": "",
        "sla": "",
        "q": "",
        "sort": "priority_created",
        "page": 1,
        "page_size": DEFAULT_PAGE_SIZE,
    }
    filters.update(overrides)
    return filters
