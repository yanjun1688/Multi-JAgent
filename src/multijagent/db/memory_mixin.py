"""Persistent memory and tool idempotency persistence mixin."""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

from .helpers import _loads, utc_now


class MemoryMixin:
    def save_memory(self, *, scope: str, content: str, category: str = "general") -> dict[str, Any]:
        clean = (content or "").strip()
        if not clean:
            raise ValueError("记忆内容不能为空")
        clean_scope = (scope or "global").strip() or "global"
        clean_cat = (category or "general").strip()[:40] or "general"
        mem_id = f"mem-{uuid.uuid4().hex[:8]}"
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO memories (id, scope, category, content, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (mem_id, clean_scope, clean_cat, clean[:4000], now, now),
            )
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (mem_id,)).fetchone()
            assert row is not None
            return dict(row)

    @staticmethod
    def _memory_public(row: sqlite3.Row) -> dict[str, Any]:
        """Row -> memory dict；对旧库缺列（未迁移的 ``last_used_at`` / ``use_count``）做兜底。"""
        item = dict(row)
        item.setdefault("last_used_at", None)
        if not item.get("use_count"):
            item["use_count"] = int(item.get("use_count") or 0)
        return item

    @staticmethod
    def _like_pattern(term: str) -> str:
        """把检索词转成 LIKE 模式：转义 ``\\`` / ``%`` / ``_``，用户输入一律按字面匹配。"""
        escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return f"%{escaped}%"

    def get_memory(self, memory_id: str) -> dict[str, Any] | None:
        """按 id 取单条记忆（``read_memory(id)`` 工具的按需读全文入口）。"""
        with self._read() as conn:
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        return self._memory_public(row) if row is not None else None

    def touch_memory(self, memory_id: str) -> dict[str, Any] | None:
        """累加命中计数 / 最近使用时间；**绝不修改 ``updated_at``**。

        修改 ``updated_at`` 会打乱 ``build_memory_index`` 的排序并击穿 KV-cache 前缀，
        因此使用统计单独放在 ``last_used_at`` / ``use_count`` 两列。
        """
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE memories SET last_used_at = ?, use_count = COALESCE(use_count, 0) + 1 WHERE id = ?",
                (utc_now(), memory_id),
            )
            if not cur.rowcount:
                return None
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        return self._memory_public(row) if row is not None else None

    def list_memories(
        self,
        *,
        scope: str | None = None,
        query: str = "",
        limit: int = 50,
        order: str = "updated",
    ) -> list[dict[str, Any]]:
        """列出记忆。

        * ``order="updated"``（默认，历史行为）：按 ``updated_at DESC``。
        * ``order="index"``：确定性排序 ``category ASC, updated_at DESC, id ASC``，供
          :func:`multijagent.memory.build_memory_index` 生成字节级稳定的提示词前缀。
        * ``query``：按空白切词后做 **多词 AND**（每个词都需命中 content 或 category），
          词内 ``%`` / ``_`` / ``\\`` 已转义；中文走 CJK 子串语义（不引入 FTS）。
        """
        terms = [term for term in str(query or "").split() if term]
        with self._read() as conn:
            clauses: list[str] = []
            params: list[Any] = []
            if scope:
                clauses.append("(scope = 'global' OR scope = ?)")
                params.append(scope.strip())
            for term in terms:
                clauses.append(r"(content LIKE ? ESCAPE '\' OR category LIKE ? ESCAPE '\')")
                like = self._like_pattern(term)
                params.extend([like, like])
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            order_by = "category ASC, updated_at DESC, id ASC" if order == "index" else "updated_at DESC"
            params.append(max(1, min(int(limit), 200)))
            rows = conn.execute(
                f"SELECT * FROM memories {where} ORDER BY {order_by} LIMIT ?",
                tuple(params),
            ).fetchall()
            return [self._memory_public(r) for r in rows]

    def delete_memory(self, memory_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
            return bool(cur.rowcount)

    # ------------------------------------------------ PLAT-01 tool idempotency
    def get_idempotent_result(self, key: str) -> dict[str, Any] | None:
        """查幂等键；命中即累加 ``hit_count`` / 刷新 ``last_hit_at``，未命中返回 ``None``。"""
        clean_key = str(key or "").strip()
        if not clean_key:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM tool_idempotency WHERE idempotency_key = ?", (clean_key,)
            ).fetchone()
            if row is None:
                return None
            hit_count = int(row["hit_count"] or 0) + 1
            now = utc_now()
            conn.execute(
                "UPDATE tool_idempotency SET hit_count = ?, last_hit_at = ? WHERE idempotency_key = ?",
                (hit_count, now, clean_key),
            )
        return {
            "key": row["idempotency_key"],
            "run_id": row["run_id"],
            "tool": row["tool"],
            "args_hash": row["args_hash"],
            "result": _loads(row["result_json"], {}),
            "created_at": row["created_at"],
            "hit_count": hit_count,
        }

    def save_idempotent_result(
        self,
        key: str,
        *,
        run_id: str,
        tool: str,
        args_hash: str,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        """写入幂等结果；**同 key 已存在时不覆盖**，直接返回首次写入的记录。"""
        clean_key = str(key or "").strip()
        if not clean_key:
            raise ValueError("幂等键不能为空")
        payload = result if isinstance(result, dict) else {"result": result}
        result_json = json.dumps(payload, ensure_ascii=False, default=str)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO tool_idempotency
                    (idempotency_key, run_id, tool, args_hash, result_json, created_at, hit_count, last_hit_at)
                VALUES (?, ?, ?, ?, ?, ?, 0, NULL)
                ON CONFLICT(idempotency_key) DO NOTHING
                """,
                (clean_key, run_id, tool, args_hash, result_json, utc_now()),
            )
            row = conn.execute(
                "SELECT * FROM tool_idempotency WHERE idempotency_key = ?", (clean_key,)
            ).fetchone()
        assert row is not None
        return {
            "key": row["idempotency_key"],
            "run_id": row["run_id"],
            "tool": row["tool"],
            "args_hash": row["args_hash"],
            "result": _loads(row["result_json"], {}),
            "created_at": row["created_at"],
            "hit_count": int(row["hit_count"] or 0),
        }

