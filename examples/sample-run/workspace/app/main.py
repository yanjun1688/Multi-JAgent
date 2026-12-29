"""DeskFlow API: a compact, dependency-light internal IT service desk.

The application is intentionally delivered as a single importable module so the
whole demo can be started with ``uvicorn app.main:app`` and exercised in tests
through ``create_app(db_path=...)``.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, status as http_status
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

APP_NAME = "DeskFlow"
APP_VERSION = "1.0.0"
STATIC_DIR = Path(__file__).resolve().parent / "static"
DEFAULT_DB_PATH = Path(__file__).resolve().parents[1] / "data" / "deskflow.db"

Priority = Literal["low", "medium", "high", "urgent"]
Category = Literal["account", "hardware", "network", "software", "other"]
TicketStatus = Literal["open", "in_progress", "resolved"]

PRIORITIES: tuple[str, ...] = ("low", "medium", "high", "urgent")
CATEGORIES: tuple[str, ...] = ("account", "hardware", "network", "software", "other")
STATUSES: tuple[str, ...] = ("open", "in_progress", "resolved")
SLA_HOURS = {"urgent": 4, "high": 8, "medium": 24, "low": 48}


# --------------------------------------------------------------------------- models
class TicketCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=4, max_length=80)
    description: str = Field(min_length=10, max_length=1000)
    priority: Priority = "medium"
    category: Category = "other"
    requester: str = Field(default="陈予安", min_length=2, max_length=30)
    assignee: str = Field(default="待分配", min_length=2, max_length=30)

    @field_validator("title", "description", "requester", "assignee")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("不能为空白")
        return value.strip()


class TicketUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    status: TicketStatus | None = None
    priority: Priority | None = None
    assignee: str | None = Field(default=None, min_length=2, max_length=30)

    @field_validator("assignee")
    @classmethod
    def _assignee_not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("处理人不能为空白")
        return value.strip() if value is not None else None

    @model_validator(mode="after")
    def _at_least_one_change(self) -> TicketUpdate:
        if all(value is None for value in self.model_dump().values()):
            raise ValueError("至少需要提供一个可更新字段")
        return self


class CommentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    author: str = Field(default="陈予安", min_length=2, max_length=30)
    body: str = Field(min_length=1, max_length=500)

    @field_validator("author", "body")
    @classmethod
    def _comment_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("评论内容不能为空白")
        return value.strip()


class CommentOut(BaseModel):
    id: int
    ticket_id: str
    author: str
    body: str
    created_at: str


class TicketOut(BaseModel):
    id: str
    title: str
    description: str
    priority: str
    category: str
    status: str
    requester: str
    assignee: str
    created_at: str
    updated_at: str
    resolved_at: str | None = None
    comment_count: int = 0


class TicketDetail(TicketOut):
    comments: list[CommentOut] = Field(default_factory=list)


class StatsOut(BaseModel):
    total: int
    open: int
    in_progress: int
    resolved: int
    resolved_today: int
    urgent_open: int
    sla_rate: float
    by_priority: dict[str, int]
    by_category: dict[str, int]


# --------------------------------------------------------------------------- time helpers
def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# --------------------------------------------------------------------------- database helpers
def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _initialize_database(db_path: Path, *, seed: bool = True) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    schema = """
    CREATE TABLE IF NOT EXISTS tickets (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        description TEXT NOT NULL,
        priority TEXT NOT NULL,
        category TEXT NOT NULL,
        status TEXT NOT NULL,
        requester TEXT NOT NULL,
        assignee TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        resolved_at TEXT
    );
    CREATE TABLE IF NOT EXISTS comments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ticket_id TEXT NOT NULL,
        author TEXT NOT NULL,
        body TEXT NOT NULL,
        created_at TEXT NOT NULL,
        FOREIGN KEY (ticket_id) REFERENCES tickets(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_comments_ticket ON comments(ticket_id, id);
    """
    with closing(_connect(db_path)) as conn:
        conn.executescript(schema)
        if seed and conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0:
            _seed_database(conn)
        conn.commit()


def _seed_database(conn: sqlite3.Connection) -> None:
    now = _now()
    seeds = [
        {
            "id": "TK-1042",
            "title": "财务共享盘登录后一直提示无权限",
            "description": "今天上午开始，输入域账号登录财务共享盘后页面提示「您没有访问该资源的权限」，重启电脑和更换浏览器都没有解决。下午需要提交月结报表，比较紧急。",
            "priority": "urgent",
            "category": "account",
            "status": "open",
            "requester": "陈予安",
            "assignee": "林哲",
            "created_ago": timedelta(hours=1, minutes=12),
            "updated_ago": timedelta(minutes=30),
            "comments": [
                ("陈予安", "已尝试清理浏览器缓存，仍然复现。", timedelta(minutes=66)),
                ("林哲", "正在核对 AD 安全组，预计 30 分钟内同步权限。", timedelta(minutes=31)),
            ],
        },
        {
            "id": "TK-1041",
            "title": "VPN 连接成功但无法访问内网",
            "description": "在家连接公司 VPN 显示已建立连接，但打不开内网 Wiki 和 GitLab，ping 内网地址也超时，影响今晚的版本发布。",
            "priority": "urgent",
            "category": "network",
            "status": "in_progress",
            "requester": "梁可",
            "assignee": "周淼",
            "created_ago": timedelta(hours=2, minutes=5),
            "updated_ago": timedelta(minutes=25),
            "comments": [
                ("梁可", "使用的是 Windows 客户端 5.2 版本。", timedelta(hours=1, minutes=50)),
                ("周淼", "已复现，正在检查分流路由，请暂时使用备用入口。", timedelta(minutes=25)),
            ],
        },
        {
            "id": "TK-1040",
            "title": "三楼会议室 Wi-Fi 频繁掉线",
            "description": "三楼「远山」会议室连接 Corp-WiFi 后每 5-10 分钟断线一次，视频会议无法正常进行。",
            "priority": "high",
            "category": "network",
            "status": "open",
            "requester": "顾清",
            "assignee": "待分配",
            "created_ago": timedelta(hours=3),
            "updated_ago": timedelta(hours=1, minutes=20),
            "comments": [("顾清", "手机和笔记本都会掉线，其他会议室正常。", timedelta(hours=2, minutes=40))],
        },
        {
            "id": "TK-1039",
            "title": "Figma 桌面客户端安装申请",
            "description": "因项目协作需要，请协助在办公电脑上安装 Figma 桌面客户端，并确认可以正常登录团队工作区。",
            "priority": "medium",
            "category": "software",
            "status": "open",
            "requester": "苏禾",
            "assignee": "林哲",
            "created_ago": timedelta(hours=5),
            "updated_ago": timedelta(hours=4),
            "comments": [],
        },
        {
            "id": "TK-1038",
            "title": "外接显示器间歇性黑屏",
            "description": "通过扩展坞连接 27 寸显示器时，每隔几分钟黑屏 2-3 秒后恢复，直接连接 HDMI 线时正常。",
            "priority": "high",
            "category": "hardware",
            "status": "in_progress",
            "requester": "沈念",
            "assignee": "许宁",
            "created_ago": timedelta(hours=7),
            "updated_ago": timedelta(hours=1, minutes=10),
            "comments": [
                ("沈念", "已更换扩展坞电源，问题仍偶发。", timedelta(hours=2)),
                ("许宁", "已准备替换用扩展坞，今天下午上门更换。", timedelta(hours=1, minutes=10)),
            ],
        },
        {
            "id": "TK-1037",
            "title": "新员工邮箱与日历权限开通",
            "description": "下周一有两位新同事入职，需要提前开通部门邮箱、共享日历和通讯录权限。",
            "priority": "medium",
            "category": "account",
            "status": "in_progress",
            "requester": "罗一舟",
            "assignee": "待分配",
            "created_ago": timedelta(hours=10),
            "updated_ago": timedelta(hours=2),
            "comments": [("罗一舟", "入职名单已通过邮件发送给服务台。", timedelta(hours=8))],
        },
        {
            "id": "TK-1036",
            "title": "设计部共享盘无法访问",
            "description": "设计部多位同事反馈无法打开共享盘，提示网络路径不存在，影响素材交付。",
            "priority": "high",
            "category": "network",
            "status": "resolved",
            "requester": "顾清",
            "assignee": "周淼",
            "created_ago": timedelta(hours=12),
            "updated_ago": timedelta(hours=5),
            "comments": [
                ("周淼", "确认是文件服务器 SMB 会话异常，正在重启服务。", timedelta(hours=6, minutes=20)),
                ("周淼", "服务已恢复，共享盘可以正常访问，请协助确认。", timedelta(hours=5)),
            ],
        },
        {
            "id": "TK-1035",
            "title": "打印机队列卡住无法出纸",
            "description": "四楼公共打印机任务一直显示「正在打印」，但打印机没有出纸，取消任务也无响应。",
            "priority": "medium",
            "category": "hardware",
            "status": "resolved",
            "requester": "陈予安",
            "assignee": "林哲",
            "created_ago": timedelta(days=1, hours=4),
            "updated_ago": timedelta(days=1),
            "comments": [("林哲", "已清理卡纸并重启打印后台处理程序。", timedelta(days=1))],
        },
        {
            "id": "TK-1034",
            "title": "申请数据分析平台只读权限",
            "description": "因季度运营分析需要，申请开通数据分析平台的只读账号，用于查询汇总报表。",
            "priority": "low",
            "category": "account",
            "status": "resolved",
            "requester": "罗一舟",
            "assignee": "许宁",
            "created_ago": timedelta(days=2),
            "updated_ago": timedelta(days=1),
            "comments": [("许宁", "权限已开通并邮件通知，工单关闭。", timedelta(days=1))],
        },
        {
            "id": "TK-1033",
            "title": "前台访客 Wi-Fi 无法获取地址",
            "description": "访客手机连接 Guest-WiFi 后一直停留在「正在获取 IP 地址」，无法打开网络认证页面。",
            "priority": "medium",
            "category": "network",
            "status": "resolved",
            "requester": "苏禾",
            "assignee": "周淼",
            "created_ago": timedelta(days=3),
            "updated_ago": timedelta(days=1),
            "comments": [("周淼", "DHCP 地址池已扩容，现已恢复。", timedelta(days=1))],
        },
    ]
    for seed in seeds:
        created_at = now - seed["created_ago"]
        updated_at = now - seed["updated_ago"]
        resolved_at = None
        if seed["status"] == "resolved":
            resolved_at = _iso(updated_at)
        conn.execute(
            """
            INSERT INTO tickets (id, title, description, priority, category, status, requester, assignee,
                                 created_at, updated_at, resolved_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                seed["id"],
                seed["title"],
                seed["description"],
                seed["priority"],
                seed["category"],
                seed["status"],
                seed["requester"],
                seed["assignee"],
                _iso(created_at),
                _iso(updated_at),
                resolved_at,
            ),
        )
        for author, body, ago in seed["comments"]:
            conn.execute(
                "INSERT INTO comments (ticket_id, author, body, created_at) VALUES (?, ?, ?, ?)",
                (seed["id"], author, body, _iso(now - ago)),
            )


def _ticket_dict(row: sqlite3.Row) -> dict:
    comment_count = row["comment_count"] if "comment_count" in row.keys() else 0
    return {
        "id": row["id"],
        "title": row["title"],
        "description": row["description"],
        "priority": row["priority"],
        "category": row["category"],
        "status": row["status"],
        "requester": row["requester"],
        "assignee": row["assignee"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "resolved_at": row["resolved_at"],
        "comment_count": int(comment_count),
    }


def _comment_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "ticket_id": row["ticket_id"],
        "author": row["author"],
        "body": row["body"],
        "created_at": row["created_at"],
    }


def _ticket_detail(conn: sqlite3.Connection, ticket_id: str) -> dict | None:
    row = conn.execute(
        """
        SELECT t.*, (SELECT COUNT(*) FROM comments c WHERE c.ticket_id = t.id) AS comment_count
        FROM tickets t WHERE t.id = ?
        """,
        (ticket_id,),
    ).fetchone()
    if row is None:
        return None
    ticket = _ticket_dict(row)
    ticket["comments"] = [
        _comment_dict(item)
        for item in conn.execute(
            "SELECT * FROM comments WHERE ticket_id = ? ORDER BY id", (ticket_id,)
        ).fetchall()
    ]
    return ticket


# --------------------------------------------------------------------------- application factory
def create_app(db_path: str | Path | None = None, *, seed: bool = True) -> FastAPI:
    configured = db_path or os.getenv("DESKFLOW_DB") or DEFAULT_DB_PATH
    database_path = Path(configured).expanduser()
    if not database_path.is_absolute():
        database_path = (Path.cwd() / database_path).resolve()
    _initialize_database(database_path, seed=seed)

    app = FastAPI(
        title="DeskFlow API",
        version=APP_VERSION,
        description="DeskFlow 内部 IT 服务台：工单、评论、SLA 统计与静态前端。",
        docs_url="/api/docs",
        redoc_url=None,
    )
    app.state.db_path = database_path

    def list_ticket_rows(
        *,
        status: TicketStatus | None = None,
        priority: Priority | None = None,
        category: Category | None = None,
        requester: str | None = Query(default=None, max_length=30),
        q: str | None = None,
    ) -> list[dict]:
        clauses = ["1 = 1"]
        params: list[object] = []
        if status is not None:
            clauses.append("t.status = ?")
            params.append(status)
        if priority is not None:
            clauses.append("t.priority = ?")
            params.append(priority)
        if category is not None:
            clauses.append("t.category = ?")
            params.append(category)
        if requester is not None and requester.strip():
            clauses.append("t.requester = ?")
            params.append(requester.strip())
        term = (q or "").strip()
        if term:
            escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like = f"%{escaped}%"
            clauses.append(
                "(t.title LIKE ? ESCAPE '\\' OR t.description LIKE ? ESCAPE '\\' OR t.id LIKE ? ESCAPE '\\' "
                "OR t.requester LIKE ? ESCAPE '\\' OR t.assignee LIKE ? ESCAPE '\\')"
            )
            params.extend([like, like, like, like, like])
        sql = f"""
            SELECT t.*, (SELECT COUNT(*) FROM comments c WHERE c.ticket_id = t.id) AS comment_count
            FROM tickets t
            WHERE {' AND '.join(clauses)}
            ORDER BY CASE t.status WHEN 'open' THEN 0 WHEN 'in_progress' THEN 1 ELSE 2 END,
                     CASE t.priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,
                     t.updated_at DESC, t.id DESC
        """
        with closing(_connect(database_path)) as conn:
            return [_ticket_dict(row) for row in conn.execute(sql, params).fetchall()]

    @app.get("/api/health", tags=["system"])
    def health() -> dict:
        with closing(_connect(database_path)) as conn:
            conn.execute("SELECT 1").fetchone()
        return {"status": "ok", "service": "deskflow", "version": APP_VERSION, "time": _iso(_now())}

    @app.get("/api/tickets", response_model=list[TicketOut], tags=["tickets"])
    def list_tickets(
        status: TicketStatus | None = None,
        priority: Priority | None = None,
        category: Category | None = None,
        requester: str | None = Query(default=None, max_length=30),
        q: str | None = Query(default=None, max_length=120),
    ) -> list[dict]:
        return list_ticket_rows(status=status, priority=priority, category=category, requester=requester, q=q)

    @app.post("/api/tickets", response_model=TicketDetail, status_code=http_status.HTTP_201_CREATED, tags=["tickets"])
    def create_ticket(payload: TicketCreate) -> dict:
        now = _iso(_now())
        with closing(_connect(database_path)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            highest = conn.execute(
                "SELECT MAX(CAST(SUBSTR(id, 4) AS INTEGER)) FROM tickets WHERE id LIKE 'TK-%'"
            ).fetchone()[0]
            next_number = int(highest or 1042) + 1
            ticket_id = f"TK-{next_number:04d}"
            conn.execute(
                """
                INSERT INTO tickets (id, title, description, priority, category, status, requester, assignee,
                                     created_at, updated_at, resolved_at)
                VALUES (?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, NULL)
                """,
                (
                    ticket_id,
                    payload.title,
                    payload.description,
                    payload.priority,
                    payload.category,
                    payload.requester,
                    payload.assignee,
                    now,
                    now,
                ),
            )
            conn.commit()
            detail = _ticket_detail(conn, ticket_id)
        assert detail is not None
        return detail

    @app.get("/api/tickets/{ticket_id}", response_model=TicketDetail, tags=["tickets"])
    def get_ticket(ticket_id: str) -> dict:
        with closing(_connect(database_path)) as conn:
            detail = _ticket_detail(conn, ticket_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="工单不存在")
        return detail

    @app.patch("/api/tickets/{ticket_id}", response_model=TicketDetail, tags=["tickets"])
    def update_ticket(ticket_id: str, payload: TicketUpdate) -> dict:
        changes = {key: value for key, value in payload.model_dump(exclude_unset=True).items() if value is not None}
        now = _iso(_now())
        with closing(_connect(database_path)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
            if current is None:
                raise HTTPException(status_code=404, detail="工单不存在")
            new_status = changes.get("status", current["status"])
            resolved_at = current["resolved_at"]
            if new_status == "resolved" and current["status"] != "resolved":
                resolved_at = now
            elif new_status != "resolved":
                resolved_at = None
            conn.execute(
                """
                UPDATE tickets SET status = ?, priority = ?, assignee = ?, resolved_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    new_status,
                    changes.get("priority", current["priority"]),
                    changes.get("assignee", current["assignee"]),
                    resolved_at,
                    now,
                    ticket_id,
                ),
            )
            conn.commit()
            detail = _ticket_detail(conn, ticket_id)
        assert detail is not None
        return detail

    @app.post(
        "/api/tickets/{ticket_id}/comments",
        response_model=CommentOut,
        status_code=http_status.HTTP_201_CREATED,
        tags=["tickets"],
    )
    def add_comment(ticket_id: str, payload: CommentCreate) -> dict:
        now = _iso(_now())
        with closing(_connect(database_path)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            exists = conn.execute("SELECT 1 FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
            if exists is None:
                raise HTTPException(status_code=404, detail="工单不存在")
            cursor = conn.execute(
                "INSERT INTO comments (ticket_id, author, body, created_at) VALUES (?, ?, ?, ?)",
                (ticket_id, payload.author, payload.body, now),
            )
            conn.execute("UPDATE tickets SET updated_at = ? WHERE id = ?", (now, ticket_id))
            conn.commit()
            row = conn.execute("SELECT * FROM comments WHERE id = ?", (cursor.lastrowid,)).fetchone()
        assert row is not None
        return _comment_dict(row)

    @app.get("/api/stats", response_model=StatsOut, tags=["tickets"])
    def stats() -> dict:
        now = _now()
        with closing(_connect(database_path)) as conn:
            counts = {
                row["status"]: int(row["count"])
                for row in conn.execute("SELECT status, COUNT(*) AS count FROM tickets GROUP BY status").fetchall()
            }
            all_tickets = conn.execute("SELECT priority, status, created_at, resolved_at FROM tickets").fetchall()
        by_priority = {key: 0 for key in PRIORITIES}
        by_category = {key: 0 for key in CATEGORIES}
        with closing(_connect(database_path)) as conn:
            for row in conn.execute("SELECT priority, category FROM tickets").fetchall():
                by_priority[row["priority"]] = by_priority.get(row["priority"], 0) + 1
                by_category[row["category"]] = by_category.get(row["category"], 0) + 1
        resolved_total = 0
        resolved_in_sla = 0
        resolved_today = 0
        for row in all_tickets:
            if row["status"] != "resolved" or not row["resolved_at"]:
                continue
            resolved_total += 1
            resolved_at = _parse_iso(row["resolved_at"])
            created_at = _parse_iso(row["created_at"])
            if resolved_at.date() == now.date():
                resolved_today += 1
            if (resolved_at - created_at) <= timedelta(hours=SLA_HOURS[row["priority"]]):
                resolved_in_sla += 1
        sla_rate = round(resolved_in_sla / resolved_total * 100, 1) if resolved_total else 100.0
        return {
            "total": len(all_tickets),
            "open": counts.get("open", 0),
            "in_progress": counts.get("in_progress", 0),
            "resolved": counts.get("resolved", 0),
            "resolved_today": resolved_today,
            "urgent_open": sum(
                1 for row in all_tickets if row["priority"] == "urgent" and row["status"] != "resolved"
            ),
            "sla_rate": sla_rate,
            "by_priority": by_priority,
            "by_category": by_category,
        }

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", media_type="text/html")

    return app


app = create_app()
