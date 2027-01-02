"""Sprint 2 · 记忆存储与索引核心（MEM-01/02/03 + PLAT-01 存储层）测试。

覆盖：
1. 旧库 ``memories`` 表平滑迁移（缺 ``last_used_at`` / ``use_count`` 两列）。
2. ``get_memory`` / ``touch_memory``（不改 ``updated_at``）。
3. ``list_memories`` 多词 AND 检索 + LIKE 元字符转义。
4. ``order="index"`` 的确定性排序。
5. ``build_memory_index`` 的确定性 / 预算 / 摘要 / 无正文全文。
6. ``add_event`` 的 trace_id 注入（显式 > 上下文，且不改调用方 dict）。
7. ``tool_idempotency`` 幂等键存储。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from multijagent.db import Database
from multijagent.memory import build_memory_index, format_memory_block
from multijagent.models import TaskBrief
from multijagent.tracing import current_trace_id, trace_context


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _set_updated_at(db_path: Path, mem_id: str, ts: str) -> None:
    """直接改 ``updated_at``：save_memory 只精确到秒，需要构造可控的排序样本。"""
    conn = sqlite3.connect(db_path, timeout=30.0)
    try:
        conn.execute("UPDATE memories SET updated_at = ? WHERE id = ?", (ts, mem_id))
        conn.commit()
    finally:
        conn.close()


def _memory(mem_id: str, content: str, category: str = "general", updated_at: str = "2027-01-02T03:04:05Z") -> dict:
    return {
        "id": mem_id,
        "scope": "global",
        "category": category,
        "content": content,
        "created_at": updated_at,
        "updated_at": updated_at,
        "last_used_at": None,
        "use_count": 0,
    }


def _make_run(db: Database, run_id: str = "run-sprint2") -> str:
    db.create_run(
        run_id=run_id,
        brief=TaskBrief(title="Sprint2 测试", description="记忆与幂等键存储层测试用 run。"),
        provider="demo",
        model="scripted-demo-v1",
        workspace_path=".",
    )
    return run_id


# --------------------------------------------------------------------------- #
# 1. 旧库迁移
# --------------------------------------------------------------------------- #
def test_legacy_memories_table_is_migrated_idempotently(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    try:
        # 旧版 schema：没有 last_used_at / use_count
        conn.execute(
            """
            CREATE TABLE memories (
                id TEXT PRIMARY KEY,
                scope TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'general',
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO memories (id, scope, category, content, created_at, updated_at) VALUES (?,?,?,?,?,?)",
            ("mem-legacy01", "global", "convention", "旧库遗留的一条记忆", "2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z"),
        )
        conn.commit()
    finally:
        conn.close()

    db = Database(db_path)
    with db._read() as live:  # noqa: SLF001 - 测试需要直查 PRAGMA
        columns = {row["name"] for row in live.execute("PRAGMA table_info(memories)").fetchall()}
    assert {"last_used_at", "use_count"} <= columns, f"迁移后仍缺列: {columns}"

    legacy = db.get_memory("mem-legacy01")
    assert legacy is not None
    assert legacy["content"] == "旧库遗留的一条记忆"
    assert legacy["use_count"] == 0
    assert legacy["last_used_at"] is None
    assert legacy["updated_at"] == "2026-01-02T00:00:00Z"

    # 迁移后的旧行可以被 touch，且不会因缺列报错
    touched = db.touch_memory("mem-legacy01")
    assert touched is not None and touched["use_count"] == 1
    assert touched["updated_at"] == "2026-01-02T00:00:00Z"
    db.close()

    # 重复初始化：幂等，不抛错，数据仍在
    db2 = Database(db_path)
    again = db2.get_memory("mem-legacy01")
    assert again is not None and again["use_count"] == 1
    assert again["last_used_at"]
    with db2._read() as live2:  # noqa: SLF001
        columns2 = {row["name"] for row in live2.execute("PRAGMA table_info(memories)").fetchall()}
    assert {"last_used_at", "use_count"} <= columns2
    db2.close()


# --------------------------------------------------------------------------- #
# 2. get_memory / touch_memory
# --------------------------------------------------------------------------- #
def test_get_and_touch_memory(tmp_path: Path) -> None:
    db = Database(tmp_path / "m.db")
    rec = db.save_memory(scope="global", content="使用 ruff check 做静态检查", category="convention")
    assert rec["use_count"] == 0
    assert rec["last_used_at"] is None
    original_updated_at = rec["updated_at"]

    fetched = db.get_memory(rec["id"])
    assert fetched is not None and fetched["id"] == rec["id"]

    first = db.touch_memory(rec["id"])
    assert first is not None
    assert first["use_count"] == 1
    assert first["last_used_at"] is not None
    # 关键：touch 绝不修改 updated_at（否则打乱索引顺序、击穿 KV-cache 前缀）
    assert first["updated_at"] == original_updated_at

    second = db.touch_memory(rec["id"])
    assert second is not None and second["use_count"] == 2
    third = db.touch_memory(rec["id"])
    assert third is not None and third["use_count"] == 3
    assert third["updated_at"] == original_updated_at

    # 通过 list 读回来也是 3 次
    listed = db.list_memories(scope="global", query="ruff")
    assert len(listed) == 1 and listed[0]["use_count"] == 3
    assert listed[0]["updated_at"] == original_updated_at

    # 不存在的 id
    assert db.get_memory("mem-does-not-exist") is None
    assert db.touch_memory("mem-does-not-exist") is None
    db.close()


# --------------------------------------------------------------------------- #
# 3. 多词 AND 检索 + LIKE 转义
# --------------------------------------------------------------------------- #
def test_multiword_and_search_chinese_and_english(tmp_path: Path) -> None:
    db = Database(tmp_path / "search.db")
    a = db.save_memory(scope="global", content="图表曲线缓存命中率口径", category="convention")
    b = db.save_memory(scope="global", content="缓存冷启动", category="pitfall")
    c = db.save_memory(scope="global", content="图表渲染", category="pitfall")
    e1 = db.save_memory(scope="global", content="the cache hit ratio is measured per run", category="general")
    e2 = db.save_memory(scope="global", content="cache warm up takes 3s", category="pitfall")

    hit = db.list_memories(scope="global", query="缓存 命中")
    assert [m["id"] for m in hit] == [a["id"]], "多词必须 AND：只有同时含两词的那条命中"

    cache_only = db.list_memories(scope="global", query="缓存")
    assert {m["id"] for m in cache_only} == {a["id"], b["id"]}

    zero = db.list_memories(scope="global", query="不存在词 缓存")
    assert zero == []

    en_hit = db.list_memories(scope="global", query="cache hit")
    assert [m["id"] for m in en_hit] == [e1["id"]]
    en_two = db.list_memories(scope="global", query="cache")
    assert {m["id"] for m in en_two} == {e1["id"], e2["id"]}

    # 带空格的整串不再是「一整条 LIKE」
    assert db.list_memories(scope="global", query="  缓存   命中  ") == hit

    # 分类也参与命中
    by_cat = db.list_memories(scope="global", query="pitfall 缓存")
    assert [m["id"] for m in by_cat] == [b["id"]]

    assert c["id"]  # c 仅用于保证样本集
    db.close()


def test_like_metacharacters_are_escaped(tmp_path: Path) -> None:
    db = Database(tmp_path / "escape.db")
    pct = db.save_memory(scope="global", content="命中率 100% 的统计口径", category="convention")
    plain = db.save_memory(scope="global", content="命中率 1000 的统计口径", category="convention")
    under = db.save_memory(scope="global", content="report_hit 前缀约定", category="convention")
    dash = db.save_memory(scope="global", content="reporthit 前缀约定", category="convention")

    # % 不是通配符：只能命中字面含 "100%" 的那条
    pct_hits = db.list_memories(scope="global", query="100%")
    assert {m["id"] for m in pct_hits} == {pct["id"]}
    assert plain["id"] not in {m["id"] for m in pct_hits}

    # 单独一个 "%" 也不应该命中所有行：只能命中字面含 % 的那一条
    single_pct = db.list_memories(scope="global", query="%")
    assert {m["id"] for m in single_pct} == {pct["id"]}
    assert len(single_pct) < 4, "LIKE 通配符未被转义，命中了全部行"

    # _ 不是通配符：report_hit 只命中带下划线的那条
    under_hits = db.list_memories(scope="global", query="report_hit")
    assert {m["id"] for m in under_hits} == {under["id"]}
    assert dash["id"] not in {m["id"] for m in under_hits}
    assert len(db.list_memories(scope="global")) == 4
    db.close()


# --------------------------------------------------------------------------- #
# 4. order="index" 确定性
# --------------------------------------------------------------------------- #
def test_order_index_is_deterministic_and_differs_from_updated(tmp_path: Path) -> None:
    db_path = tmp_path / "order.db"
    db = Database(db_path)
    # 打乱顺序插入：分类 + 时间交错，保证两种排序结果不同
    m_pit_old = db.save_memory(scope="global", content="pitfall old", category="pitfall")
    m_conv_new = db.save_memory(scope="global", content="convention new", category="convention")
    m_gen_mid = db.save_memory(scope="global", content="general mid", category="general")
    m_conv_old = db.save_memory(scope="global", content="convention old", category="convention")
    m_pit_new = db.save_memory(scope="global", content="pitfall new", category="pitfall")

    _set_updated_at(db_path, m_pit_old["id"], "2027-01-01T00:00:00Z")
    _set_updated_at(db_path, m_conv_new["id"], "2027-01-05T00:00:00Z")
    _set_updated_at(db_path, m_gen_mid["id"], "2027-01-03T00:00:00Z")
    _set_updated_at(db_path, m_conv_old["id"], "2027-01-02T00:00:00Z")
    _set_updated_at(db_path, m_pit_new["id"], "2027-01-04T00:00:00Z")
    db.close()

    db = Database(db_path)
    by_index = db.list_memories(scope="global", order="index")
    assert [(m["category"], m["updated_at"]) for m in by_index] == [
        ("convention", "2027-01-05T00:00:00Z"),
        ("convention", "2027-01-02T00:00:00Z"),
        ("general", "2027-01-03T00:00:00Z"),
        ("pitfall", "2027-01-04T00:00:00Z"),
        ("pitfall", "2027-01-01T00:00:00Z"),
    ]

    by_updated = db.list_memories(scope="global", order="updated")
    assert [m["updated_at"] for m in by_updated] == [
        "2027-01-05T00:00:00Z",
        "2027-01-04T00:00:00Z",
        "2027-01-03T00:00:00Z",
        "2027-01-02T00:00:00Z",
        "2027-01-01T00:00:00Z",
    ]
    assert [m["id"] for m in by_index] != [m["id"] for m in by_updated]
    # 默认 order 就是 updated
    assert [m["id"] for m in db.list_memories(scope="global")] == [m["id"] for m in by_updated]

    # 同一秒（updated_at 相同）时按 id 升序兜底，多次查询结果一致
    same = Database(tmp_path / "same.db")
    ids = [same.save_memory(scope="global", content=f"same-{i}", category="general")["id"] for i in range(6)]
    p = tmp_path / "same.db"
    for mid in ids:
        _set_updated_at(p, mid, "2027-02-02T02:02:02Z")
    runs = [[m["id"] for m in same.list_memories(scope="global", order="index")] for _ in range(3)]
    assert runs[0] == runs[1] == runs[2] == sorted(ids)
    same.close()
    db.close()


# --------------------------------------------------------------------------- #
# 5. build_memory_index
# --------------------------------------------------------------------------- #
def test_build_memory_index_is_byte_stable_and_bounded() -> None:
    memories = [
        _memory("mem-aaa", "第一条约定正文" * 3, "convention", "2027-01-02T03:04:05Z"),
        _memory("mem-bbb", "踩坑记录：缓存冷启动很慢", "pitfall", "2027-01-03T03:04:05Z"),
        _memory("mem-ccc", "第二条约定，使用 ruff", "convention", "2027-01-01T03:04:05Z"),
    ]
    memories[0]["use_count"] = 3

    first = build_memory_index(memories)
    second = build_memory_index(list(reversed(memories)))
    assert first == second, "同样的输入集合必须产出逐字节相同的索引（KV-cache 前缀稳定）"

    # 结构断言
    assert first.startswith("记忆索引（共 3 条 / 2 类；")
    assert "read_memory(id)" in first and "search_memory" in first
    # 分类字典序升序：convention 在 pitfall 之前
    assert first.index("[convention]") < first.index("[pitfall]")
    # 组内按 updated_at 降序
    assert first.index("mem-aaa") < first.index("mem-ccc")
    # 日期 + 使用次数
    assert "2027-01-02" in first and "用×3" in first
    # use_count == 0 时不出现 "用×0"
    assert "用×0" not in first

    # 空输入 -> 空字符串
    assert build_memory_index([]) == ""
    assert build_memory_index([{"id": "x", "content": "   "}]) == ""


def test_build_memory_index_respects_budget_and_per_category() -> None:
    body_words = "这是一段很长的记忆正文用来验证索引不会把全文塞进提示词里面去。" * 14
    memories = [
        {
            "id": f"mem-{i:04d}",
            "scope": "global",
            "category": ("alpha", "beta", "gamma")[i % 3],
            "content": body_words,
            "created_at": "2027-01-01T00:00:00Z",
            "updated_at": f"2027-01-{(i % 28) + 1:02d}T00:00:00Z",
            "last_used_at": None,
            "use_count": i % 4,
        }
        for i in range(60)
    ]

    text = build_memory_index(memories, max_chars=1200, per_category=5)
    assert len(text) <= 1200, f"索引超出预算: {len(text)}"
    assert "索引已按预算截断" in text
    assert "共 60 条" in text
    # 每类最多 per_category 条 + 「其余 N 条」提示
    assert text.count("mem-") <= 5 * 3
    assert "其余" in text and "条" in text
    per_block: dict[str, int] = {}
    current_cat: str | None = None
    for line in text.splitlines():
        if line.startswith("- ["):
            current_cat = line[3:].split("]", 1)[0]
            per_block[current_cat] = 1 if "mem-" in line else 0
        elif current_cat is not None and line.strip().startswith("mem-"):
            per_block[current_cat] += 1
    assert per_block and all(count <= 5 for count in per_block.values()), per_block
    # 摘要而不是全文：不应包含 500 字正文的原样字符串
    assert body_words[:120] not in text

    # 预算极紧时仍不超限
    tiny = build_memory_index(memories, max_chars=200, per_category=5)
    assert len(tiny) <= 200
    tight = build_memory_index(memories, max_chars=40, per_category=5)
    assert len(tight) <= 40

    # 充足预算下 per_category 生效并给出「其余 N 条」提示
    one_cat = [
        {
            "id": f"mem-c{i}",
            "category": "convention",
            "content": f"约定 {i}",
            "updated_at": f"2027-03-{i + 1:02d}T00:00:00Z",
            "use_count": 0,
        }
        for i in range(8)
    ]
    full = build_memory_index(one_cat, max_chars=4000, per_category=5)
    assert len(full) <= 4000
    assert "- [convention] 8 条：" in full
    assert "… 其余 3 条：用 search_memory 按关键词查找" in full
    assert sum(1 for line in full.splitlines() if "mem-c" in line) == 5
    assert "索引已按预算截断" not in full, "预算充足且未丢类别时不应出现预算截断提示"


def test_build_memory_index_tolerates_missing_fields() -> None:
    messy: list = [
        {"id": "mem-1"},  # 缺 content/category/updated_at
        {"id": "mem-2", "content": "有正文但缺分类与时间", "category": None, "updated_at": None, "use_count": None},
        {"id": "mem-3", "content": "use_count 非法", "category": "general", "use_count": "not-a-number"},
        {"content": "缺 id"},  # 缺 id
        "not-a-dict",  # 类型错误
        None,
    ]
    text = build_memory_index(messy)
    assert isinstance(text, str) and text
    assert "mem-2" in text
    assert "[general]" in text
    assert "用×" not in text  # 非法/0 计数不渲染
    # 单行摘要：换行被压平
    multiline = [{"id": "mem-ml", "category": "pitfall", "content": "第一行\n第二行\n第三行", "updated_at": "2027-05-06T00:00:00Z"}]
    ml_text = build_memory_index(multiline)
    body_lines = [ln for ln in ml_text.splitlines() if "mem-ml" in ln]
    assert len(body_lines) == 1 and "第二行" not in body_lines[0]
    # 超长摘要被截断到 ≤80 字符
    long_summary = [{"id": "mem-long", "category": "general", "content": "长" * 500}]
    long_text = build_memory_index(long_summary)
    assert "长" * 200 not in long_text
    entry = next(ln for ln in long_text.splitlines() if "mem-long" in ln)
    assert entry.count("长") <= 80


def test_format_memory_block_still_available_for_backward_compat() -> None:
    memories = [_memory("mem-1", "Prefer type hints", "preference"), _memory("mem-2", "Use ruff check", "convention")]
    block = format_memory_block(memories)
    assert "Prefer type hints" in block and "Use ruff check" in block
    assert "mem-1" in block


# --------------------------------------------------------------------------- #
# 6. add_event 的 trace_id
# --------------------------------------------------------------------------- #
def test_add_event_trace_id_from_context_and_explicit_override(tmp_path: Path) -> None:
    db = Database(tmp_path / "trace.db")
    run_id = _make_run(db)

    assert current_trace_id() is None
    plain = db.add_event(run_id, "run_started", "无 trace 上下文")
    assert "trace_id" not in plain["data"], "无 trace 上下文时 data 不应凭空出现 trace_id"

    with trace_context("abc123") as tid:
        assert tid == "abc123"
        ev = db.add_event(run_id, "tool_call", "带上下文的 trace")
    assert ev["data"]["trace_id"] == "abc123"

    # 显式参数覆盖上下文
    with trace_context("abc123"):
        explicit = db.add_event(run_id, "tool_call", "显式 trace", trace_id="zzz")
    assert explicit["data"]["trace_id"] == "zzz"

    # 无上下文时的显式 trace_id 同样生效
    outside = db.add_event(run_id, "tool_call", "上下文外显式 trace", trace_id="only-explicit")
    assert outside["data"]["trace_id"] == "only-explicit"

    # 调用方传入的 dict 不被就地修改；调用方自带的 trace_id 不被覆盖
    caller_data = {"note": "keep me"}
    ev2 = db.add_event(run_id, "note", "写入 payload", data=caller_data)
    assert caller_data == {"note": "keep me"}, "add_event 不得就地修改调用方传入的 dict"
    assert "trace_id" not in caller_data

    with trace_context("ctx-should-not-win"):
        own = {"trace_id": "caller-owned", "x": 1}
        ev3 = db.add_event(run_id, "note", "调用方自带 trace", data=own)
    assert ev3["data"]["trace_id"] == "caller-owned"
    assert ev3["data"]["x"] == 1
    assert ev2["data"] == {"note": "keep me"}

    # 落库后能读回
    fetched = db.get_events_after(run_id)
    by_msg = {item["message"]: item["data"] for item in fetched}
    assert by_msg["带上下文的 trace"] == {"trace_id": "abc123"}
    assert "trace_id" not in by_msg["无 trace 上下文"]
    db.close()


# --------------------------------------------------------------------------- #
# 7. 幂等键存储（PLAT-01）
# --------------------------------------------------------------------------- #
def test_idempotency_store_hit_miss_and_no_overwrite(tmp_path: Path) -> None:
    db = Database(tmp_path / "idem.db")

    assert db.get_idempotent_result("missing-key") is None
    assert db.get_idempotent_result("") is None

    key = "run-1:write_file:deadbeef"
    saved = db.save_idempotent_result(
        key,
        run_id="run-1",
        tool="write_file",
        args_hash="deadbeef",
        result={"ok": True, "path": "a.txt"},
    )
    assert saved["key"] == key
    assert saved["run_id"] == "run-1"
    assert saved["tool"] == "write_file"
    assert saved["args_hash"] == "deadbeef"
    assert saved["result"] == {"ok": True, "path": "a.txt"}
    assert saved["hit_count"] == 0
    assert saved["created_at"]

    hit1 = db.get_idempotent_result(key)
    assert hit1 is not None
    assert hit1["result"] == {"ok": True, "path": "a.txt"}
    assert hit1["hit_count"] == 1
    hit2 = db.get_idempotent_result(key)
    assert hit2 is not None and hit2["hit_count"] == 2
    assert hit2["created_at"] == saved["created_at"]

    # 同 key 重复 save：不覆盖，返回首次记录
    dup = db.save_idempotent_result(
        key,
        run_id="run-1",
        tool="write_file",
        args_hash="deadbeef",
        result={"ok": False, "path": "b.txt"},
    )
    assert dup["result"] == {"ok": True, "path": "a.txt"}, "同 key 已存在时不得覆盖首个结果"
    assert dup["created_at"] == saved["created_at"]
    assert db.get_idempotent_result(key)["result"] == {"ok": True, "path": "a.txt"}

    # 不同 run_id -> 不同 key，互不影响
    other_key = "run-2:write_file:deadbeef"
    other = db.save_idempotent_result(
        other_key,
        run_id="run-2",
        tool="write_file",
        args_hash="deadbeef",
        result={"ok": True, "path": "c.txt"},
    )
    assert other["result"] == {"ok": True, "path": "c.txt"}
    assert other["hit_count"] == 0
    assert db.get_idempotent_result(key)["result"]["path"] == "a.txt"
    assert db.get_idempotent_result(other_key)["result"]["path"] == "c.txt"

    # 空 key 拒绝写入
    with pytest.raises(ValueError):
        db.save_idempotent_result("  ", run_id="run-1", tool="t", args_hash="h", result={})
    db.close()
