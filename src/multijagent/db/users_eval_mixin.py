"""Legacy users, usage analytics, and evaluation cases persistence mixin."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid
from typing import Any

from .helpers import _loads, utc_now


class UsersEvalMixin:
    @staticmethod
    def _hash_secret(secret: str, salt_hex: str | None = None) -> str:
        salt = bytes.fromhex(salt_hex) if salt_hex else os.urandom(16)
        dk = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, 120_000)
        return f"{salt.hex()}:{dk.hex()}"

    @classmethod
    def _verify_secret(cls, secret: str, stored: str) -> bool:
        if ":" not in stored:
            return False
        salt_hex, _ = stored.split(":", 1)
        return hmac.compare_digest(cls._hash_secret(secret, salt_hex), stored)

    def create_user(
        self,
        *,
        username: str,
        password: str,
        role: str = "member",
        department: str = "研发部",
    ) -> dict[str, Any]:
        clean_user = (username or "").strip()
        if not clean_user or len(clean_user) > 64:
            raise ValueError("用户名长度需在 1-64 之间")
        if len(password or "") < 6:
            raise ValueError("密码至少需要 6 个字符")
        if role not in {"admin", "member", "viewer"}:
            raise ValueError("角色仅支持 admin / member / viewer")
        uid = f"usr-{uuid.uuid4().hex[:8]}"
        api_key = f"mj_{uuid.uuid4().hex}"
        pw_hash = self._hash_secret(password)
        key_hash = hashlib.sha256(api_key.encode("utf-8")).hexdigest()
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO users (id, username, role, department, password_hash, api_key_hash, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (uid, clean_user, role, (department or "研发部").strip() or "研发部", pw_hash, key_hash, now),
            )
            row = conn.execute(
                "SELECT id, username, role, department, created_at FROM users WHERE id = ?",
                (uid,),
            ).fetchone()
            assert row is not None
            return {**dict(row), "api_key": api_key}

    def list_users(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, username, role, department, created_at FROM users ORDER BY created_at DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def authenticate_user(self, username: str, password: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE username = ?", (username.strip(),)).fetchone()
            if row is None or not self._verify_secret(password, row["password_hash"]):
                return None
            return {
                "id": row["id"],
                "username": row["username"],
                "role": row["role"],
                "department": row["department"],
                "created_at": row["created_at"],
            }

    def find_user_by_api_key(self, api_key: str) -> dict[str, Any] | None:
        key_hash = hashlib.sha256((api_key or "").strip().encode("utf-8")).hexdigest()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, username, role, department, created_at FROM users WHERE api_key_hash = ?",
                (key_hash,),
            ).fetchone()
            return dict(row) if row is not None else None

    def set_run_owner(self, run_id: str, owner_id: str, department: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE runs SET owner_id = ?, department = ?, updated_at = ? WHERE id = ?",
                (owner_id or "local", department or "研发部", utc_now(), run_id),
            )

    # --------------------------------------------------- analytics & evals
    def get_usage_analytics(self) -> dict[str, Any]:
        with self._connect() as conn:
            run_rows = conn.execute(
                "SELECT id, status, model, department, input_tokens, output_tokens FROM runs"
            ).fetchall()
            llm_rows = conn.execute(
                """
                SELECT e.run_id, e.type AS event_type, e.data_json, r.model AS run_model, r.department AS run_dept
                FROM events e
                JOIN runs r ON r.id = e.run_id
                WHERE e.type IN ('llm_call', 'context_compacted')
                """
            ).fetchall()
            tool_rows = conn.execute(
                "SELECT data_json FROM events WHERE type = 'tool_call'"
            ).fetchall()

        total_runs = len(run_rows)
        completed_runs = sum(1 for r in run_rows if r["status"] == "completed")
        failed_runs = sum(1 for r in run_rows if r["status"] == "failed")
        total_tokens = sum(int(r["input_tokens"] or 0) + int(r["output_tokens"] or 0) for r in run_rows)

        dept_map: dict[str, dict[str, Any]] = {}
        for r in run_rows:
            dept = str(r["department"] or "研发部")
            bucket = dept_map.setdefault(dept, {"department": dept, "runs": 0, "tokens": 0, "cost_usd": 0.0, "cost_cny": 0.0})
            bucket["runs"] += 1
            bucket["tokens"] += int(r["input_tokens"] or 0) + int(r["output_tokens"] or 0)

        model_map: dict[str, dict[str, Any]] = {}
        total_cost_usd = 0.0
        total_cost_cny = 0.0
        total_savings_usd = 0.0
        total_savings_cny = 0.0
        sum_prompt = 0
        sum_cached = 0

        for lr in llm_rows:
            d = _loads(lr["data_json"], {})
            if lr["event_type"] == "context_compacted":
                # Compaction summary calls are real, billed LLM calls whose usage is
                # recorded inside the context_compacted event instead of as an
                # llm_call step (they must not pollute the context-xray timeline).
                if d.get("phase") != "summary" or not isinstance(d.get("usage"), dict):
                    continue
                usage = d["usage"]
                pt = int(usage.get("prompt_tokens") or 0)
                ct = int(usage.get("cached_tokens") or 0)
                ot = int(usage.get("completion_tokens") or 0)
                cusd = float(usage.get("cost_usd") or 0.0)
                ccny = float(usage.get("cost_cny") or (cusd * 7.25))
                sav = float(usage.get("cached_savings_usd") or 0.0)
                sav_cny = float(usage.get("cached_savings_cny") or (sav * 7.25))
                mname = str(d.get("summary_model") or lr["run_model"] or "unknown")
            else:
                pt = int(d.get("prompt_tokens") or 0)
                ct = int(d.get("cached_tokens") or 0)
                ot = int(d.get("completion_tokens") or 0)
                cusd = float(d.get("cost_usd") or 0.0)
                ccny = float(d.get("cost_cny") or (cusd * 7.25))
                sav = float(d.get("cached_savings_usd") or 0.0)
                sav_cny = float(d.get("cached_savings_cny") or (sav * 7.25))
                mname = str(lr["run_model"] or "unknown")

            sum_prompt += pt
            sum_cached += ct
            total_cost_usd += cusd
            total_cost_cny += ccny
            total_savings_usd += sav
            total_savings_cny += sav_cny

            dept = str(lr["run_dept"] or "研发部")
            if dept in dept_map:
                dept_map[dept]["cost_usd"] += cusd
                dept_map[dept]["cost_cny"] += ccny

            mb = model_map.setdefault(
                mname,
                {"model": mname, "calls": 0, "tokens": 0, "prompt_tok": 0, "cached_tok": 0, "cost_usd": 0.0, "cost_cny": 0.0},
            )
            mb["calls"] += 1
            mb["tokens"] += pt + ot
            mb["prompt_tok"] += pt
            mb["cached_tok"] += ct
            mb["cost_usd"] += cusd
            mb["cost_cny"] += ccny

        tool_total = len(tool_rows)
        tool_failed = sum(1 for tr in tool_rows if _loads(tr["data_json"], {}).get("ok") is False)

        by_department = [
            {**v, "cost_usd": round(v["cost_usd"], 4), "cost_cny": round(v["cost_cny"], 4)}
            for v in sorted(dept_map.values(), key=lambda x: x["tokens"], reverse=True)
        ]
        by_model = [
            {
                "model": v["model"],
                "calls": v["calls"],
                "tokens": v["tokens"],
                "cost_usd": round(v["cost_usd"], 4),
                "cost_cny": round(v["cost_cny"], 4),
                "avg_cache_hit_pct": round((v["cached_tok"] / v["prompt_tok"]) * 100, 1) if v["prompt_tok"] > 0 else 0.0,
            }
            for v in sorted(model_map.values(), key=lambda x: x["tokens"], reverse=True)
        ]

        return {
            "total_runs": total_runs,
            "completed_runs": completed_runs,
            "failed_runs": failed_runs,
            "success_rate": round((completed_runs / total_runs) * 100, 1) if total_runs > 0 else 0.0,
            "total_tokens": total_tokens,
            "total_cost_usd": round(total_cost_usd, 4),
            "total_cost_cny": round(total_cost_cny, 4),
            "total_cached_savings_usd": round(total_savings_usd, 4),
            "total_cached_savings_cny": round(total_savings_cny, 4),
            "avg_cache_hit_pct": round((sum_cached / sum_prompt) * 100, 1) if sum_prompt > 0 else 0.0,
            "tool_total": tool_total,
            "tool_failed": tool_failed,
            "tool_failure_rate": round((tool_failed / tool_total) * 100, 1) if tool_total > 0 else 0.0,
            "by_department": by_department,
            "by_model": by_model,
        }

    def save_eval_run(self, report: dict[str, Any]) -> dict[str, Any]:
        eid = str(report.get("id") or f"eval-{uuid.uuid4().hex[:8]}")
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO eval_runs (
                    id, suite, total_cases, passed_cases, pass_rate, avg_duration_ms,
                    avg_cache_hit, total_cost_usd, details_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    str(report.get("suite") or "default"),
                    int(report.get("total_cases") or 0),
                    int(report.get("passed_cases") or 0),
                    float(report.get("pass_rate") or 0.0),
                    int(report.get("avg_duration_ms") or 0),
                    float(report.get("avg_cache_hit") or 0.0),
                    float(report.get("total_cost_usd") or 0.0),
                    json.dumps(report.get("cases") or [], ensure_ascii=False),
                    now,
                ),
            )
            return {**report, "id": eid, "created_at": now}

    def list_eval_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._read() as conn:
            rows = conn.execute(
                "SELECT * FROM eval_runs ORDER BY created_at DESC LIMIT ?",
                (max(1, min(int(limit), 100)),),
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "suite": r["suite"],
                    "total_cases": r["total_cases"],
                    "passed_cases": r["passed_cases"],
                    "pass_rate": r["pass_rate"],
                    "avg_duration_ms": r["avg_duration_ms"],
                    "avg_cache_hit": r["avg_cache_hit"],
                    "total_cost_usd": r["total_cost_usd"],
                    "cases": _loads(r["details_json"], []),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def list_eval_cases(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._read() as conn:
            rows = conn.execute(
                "SELECT * FROM eval_cases ORDER BY created_at DESC LIMIT ?",
                (max(1, min(int(limit), 200)),),
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "source_run_id": r["source_run_id"],
                    "name": r["name"],
                    "description": r["description"],
                    "permission_mode": r["permission_mode"],
                    "original_status": r["original_status"],
                    "original_error": r["original_error"],
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def collect_failed_runs_as_eval_cases(self, limit: int = 50) -> dict[str, Any]:
        now = utc_now()
        added = 0
        with self._connect() as conn:
            existing_rows = conn.execute("SELECT source_run_id FROM eval_cases WHERE source_run_id IS NOT NULL").fetchall()
            existing_ids = {str(r["source_run_id"]) for r in existing_rows}
            failed_rows = conn.execute(
                """
                SELECT id, title, task_json, permission_mode, status, error
                FROM runs
                WHERE status IN ('failed', 'interrupted', 'cancelled')
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (max(1, min(int(limit), 200)),),
            ).fetchall()
            for r in failed_rows:
                run_id = str(r["id"])
                if run_id in existing_ids:
                    continue
                brief = _loads(r["task_json"], {})
                desc = str((brief.get("description") if isinstance(brief, dict) else "") or r["title"] or run_id).strip()
                name = str(r["title"] or run_id).strip()[:120]
                perm = str(r["permission_mode"] or "workspace_write")
                orig_status = str(r["status"] or "failed")
                orig_err = str(r["error"] or "")[:500]
                case_id = f"ec-{uuid.uuid4().hex[:8]}"
                conn.execute(
                    """
                    INSERT INTO eval_cases (
                        id, source_run_id, name, description, permission_mode,
                        original_status, original_error, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (case_id, run_id, name, desc, perm, orig_status, orig_err, now),
                )
                existing_ids.add(run_id)
                added += 1
        all_cases = self.list_eval_cases(limit=200)
        return {"collected": added, "total_cases": len(all_cases), "cases": all_cases}

    def delete_eval_case(self, case_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM eval_cases WHERE id = ?", (case_id,))
            return cur.rowcount > 0

    def get_token_totals(self, run_id: str) -> dict[str, int]:
        with self._read() as conn:
            row = conn.execute(
                "SELECT input_tokens, output_tokens FROM runs WHERE id = ?", (run_id,)
            ).fetchone()
            if row is None:
                return {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
            return {
                "input_tokens": int(row["input_tokens"]),
                "output_tokens": int(row["output_tokens"]),
                "total_tokens": int(row["input_tokens"]) + int(row["output_tokens"]),
            }

