"""SQLite schema DDL and idempotent column migrations."""

from __future__ import annotations


class SchemaMixin:
    def _initialize(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    task_json TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    status TEXT NOT NULL,
                    current_stage TEXT,
                    error TEXT,
                    workspace_path TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    updated_at TEXT NOT NULL,
                    finished_at TEXT,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    worker_pid INTEGER,
                    final_response TEXT NOT NULL DEFAULT '',
                    messages_json TEXT NOT NULL DEFAULT '[]',
                    permission_mode TEXT NOT NULL DEFAULT 'workspace_write',
                    meta_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE TABLE IF NOT EXISTS artifacts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    stage_id TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1,
                    name TEXT NOT NULL,
                    title TEXT NOT NULL,
                    media_type TEXT NOT NULL,
                    path TEXT NOT NULL,
                    size INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE (run_id, stage_id, version, name),
                    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    ts TEXT NOT NULL,
                    type TEXT NOT NULL,
                    stage_id TEXT,
                    agent TEXT,
                    message TEXT NOT NULL,
                    data_json TEXT NOT NULL DEFAULT '{}',
                    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_runs_created ON runs(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_artifacts_run ON artifacts(run_id, stage_id);
                CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id, id);

                -- 每次 LLM 调用的 usage 账本（成本归因 / Prometheus 指标的唯一事实来源）。
                -- 故意不加 FOREIGN KEY：旧库与 DELETE 顺序都不该因账本行而失败。
                CREATE TABLE IF NOT EXISTS llm_calls (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    event_id INTEGER,
                    agent_id TEXT,
                    is_subagent INTEGER NOT NULL DEFAULT 0,
                    kind TEXT NOT NULL DEFAULT 'turn',
                    step INTEGER NOT NULL DEFAULT 0,
                    turn INTEGER NOT NULL DEFAULT 0,
                    turn_index INTEGER NOT NULL DEFAULT 0,
                    provider TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    cached_tokens INTEGER NOT NULL DEFAULT 0,
                    cache_miss_tokens INTEGER NOT NULL DEFAULT 0,
                    reasoning_tokens INTEGER NOT NULL DEFAULT 0,
                    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    cost_usd REAL NOT NULL DEFAULT 0,
                    cost_cny REAL NOT NULL DEFAULT 0,
                    cached_savings_usd REAL NOT NULL DEFAULT 0,
                    usage_source TEXT NOT NULL DEFAULT 'provider',
                    ts TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_llm_calls_run ON llm_calls(run_id, id);
                CREATE INDEX IF NOT EXISTS idx_llm_calls_model_ts ON llm_calls(model, ts);

                -- Append-only user/assistant transcript. ``runs.messages_json`` is the
                -- rolling LLM context and is rewritten by compaction; it must never be
                -- used as the visible conversation history.
                CREATE TABLE IF NOT EXISTS conversation_turns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    ts TEXT,
                    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_conversation_turns_run ON conversation_turns(run_id, id);

                CREATE TABLE IF NOT EXISTS subagents (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    parent_id TEXT,
                    agent_type TEXT NOT NULL,
                    role TEXT NOT NULL,
                    task TEXT NOT NULL,
                    write_scope_json TEXT NOT NULL DEFAULT '[]',
                    depth INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'queued',
                    summary TEXT NOT NULL DEFAULT '',
                    reply TEXT NOT NULL DEFAULT '',
                    files_changed_json TEXT NOT NULL DEFAULT '[]',
                    artifacts_json TEXT NOT NULL DEFAULT '[]',
                    messages_json TEXT NOT NULL DEFAULT '[]',
                    turns INTEGER NOT NULL DEFAULT 0,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT,
                    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS subagent_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    subagent_id TEXT NOT NULL,
                    ts TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    sender TEXT NOT NULL,
                    recipient TEXT NOT NULL,
                    content TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE,
                    FOREIGN KEY (subagent_id) REFERENCES subagents(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_subagents_run ON subagents(run_id, created_at);
                CREATE INDEX IF NOT EXISTS idx_subagents_run_status ON subagents(run_id, status);
                CREATE INDEX IF NOT EXISTS idx_subagent_messages_run ON subagent_messages(run_id, subagent_id, id);

                -- MEM-01/02/03：SQLite 单一事实源 + 轻量索引。
                -- ``last_used_at`` / ``use_count`` 只由 touch_memory 维护，永远不改
                -- ``updated_at``，从而保证 build_memory_index 的排序前缀稳定（KV-cache）。
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    scope TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'general',
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_used_at TEXT,
                    use_count INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_memories_scope ON memories(scope, updated_at DESC);

                -- PLAT-01 存储层：工具调用幂等键（同 key 不覆盖，命中只累加 hit_count）。
                CREATE TABLE IF NOT EXISTS tool_idempotency (
                    idempotency_key TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    tool TEXT NOT NULL,
                    args_hash TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    hit_count INTEGER NOT NULL DEFAULT 0,
                    last_hit_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_tool_idempotency_run ON tool_idempotency(run_id);

                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    username TEXT UNIQUE NOT NULL,
                    role TEXT NOT NULL DEFAULT 'member',
                    department TEXT NOT NULL DEFAULT '研发部',
                    password_hash TEXT NOT NULL,
                    api_key_hash TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS eval_runs (
                    id TEXT PRIMARY KEY,
                    suite TEXT NOT NULL,
                    total_cases INTEGER NOT NULL,
                    passed_cases INTEGER NOT NULL,
                    pass_rate REAL NOT NULL,
                    avg_duration_ms INTEGER NOT NULL,
                    avg_cache_hit REAL NOT NULL,
                    total_cost_usd REAL NOT NULL,
                    details_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS eval_cases (
                    id TEXT PRIMARY KEY,
                    source_run_id TEXT UNIQUE,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    permission_mode TEXT NOT NULL DEFAULT 'workspace_write',
                    original_status TEXT NOT NULL,
                    original_error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )
            # 防虚报第一层：结构化任务账本（Layer 1 / Task Ledger）。
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS run_tasks (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    acceptance_criteria TEXT NOT NULL DEFAULT '',
                    evidence TEXT NOT NULL DEFAULT '',
                    blocked_reason TEXT NOT NULL DEFAULT '',
                    position INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_run_tasks_run ON run_tasks(run_id, position, created_at)"
            )
            # Additive, idempotent migration for databases created before v2.0 / subagent mode.
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(runs)").fetchall()}
            if "cancel_requested" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN cancel_requested INTEGER NOT NULL DEFAULT 0")
            if "worker_pid" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN worker_pid INTEGER")
            if "final_response" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN final_response TEXT NOT NULL DEFAULT ''")
            if "messages_json" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN messages_json TEXT NOT NULL DEFAULT '[]'")
            if "permission_mode" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN permission_mode TEXT NOT NULL DEFAULT 'workspace_write'")
            if "owner_id" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'local'")
            if "department" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN department TEXT NOT NULL DEFAULT '研发部'")
            # 自我迭代：usage 账本聚合列（缓存命中 token / 成本 / 同步时间戳）。
            if "cached_tokens" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN cached_tokens INTEGER NOT NULL DEFAULT 0")
            if "cost_usd" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN cost_usd REAL NOT NULL DEFAULT 0")
            if "usage_synced_at" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN usage_synced_at TEXT")
            # MEM-01/03：旧库 memories 表平滑升级（缺列补列，重复执行幂等）。
            memory_columns = {row["name"] for row in conn.execute("PRAGMA table_info(memories)").fetchall()}
            if "last_used_at" not in memory_columns:
                conn.execute("ALTER TABLE memories ADD COLUMN last_used_at TEXT")
            if "use_count" not in memory_columns:
                conn.execute("ALTER TABLE memories ADD COLUMN use_count INTEGER NOT NULL DEFAULT 0")
            # 用户模块（P3）幂等建表 / 旧 7 列 users 表平滑升级。
            from ..users.models import ensure_user_schema

            ensure_user_schema(conn)

