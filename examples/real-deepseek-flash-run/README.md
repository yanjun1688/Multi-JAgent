# 真实 deepseek-flash 运行快照（操作者协助收敛）

本目录是运行 `run-20261229-152613-3bb0d3` 的脱敏交付快照，由 `multijagent export` 导出后收录：

- 任务：DeskFlow 内部 IT 服务台（内置 demo brief）
- 模型：`deepseek-flash` via `https://api.deepseek.com`（`LLM_*` 配置，OpenAI 兼容工具调用）
- 时间：2026-12-29 23:26:13 → 2026-12-30 00:49:53（Asia/Shanghai，约 83 分 40 秒，含恢复与等待）
- 结果：**completed，7/7 阶段，40/40 门禁通过**
- 生成工程测试：**47 passed / 0 failed / 0 errors / 0 skipped**；`deploy/smoke_test.py` 6/6
- 部署：`http://127.0.0.1:8766`（本地运行实例；机器重启后不会自动恢复）
- 审计：781 条事件；产物 13 个最新版本（所有版本在 `artifacts/`）
- Token：input 11,822,859 + output 1,262,648 = **13,085,507**（含所有恢复、返工、重试；按网关定价计费）
- 阶段尝试：需求 1、产品 1、UI 2、前端 4、后端 10、QA 3、运维 2

## 重要披露

**这不是一次零干预的全自动首跑。** 真实模型主导生成了代码/文档/测试，但操作者在下述环节介入以完成验证：

1. 多次 `resume --note` 注入 QA 反馈/事故说明并调高模型限制（最终 output 上限 131072、临时总预算 15,000,000、45 turns、600s timeout）。
2. 根据 QA 失败直接修复了少量生成缺陷/测试夹具：错误口令登录 401、评论活动事件 `note`、`seed=False` 时演示账号目录为空、`test_passwords...` 的 fixture 先初始化数据库；删除了一个 QA 临时探针测试。
3. 平台旧部署冒烟（硬编码未登录 `/api/tickets`、`/api/stats` 为必需）误报，触发错误返工；修复平台为可选业务探针并加测试后，操作者恢复了 product..qa 的已完成状态，最终从 DevOps 继续完成。

上述操作者说明、事件、尝试次数与全部失败都在 `run-summary.json` 的 `events` / `stages` 以及根项目 `docs/architecture.md`、`CHANGELOG.md` 中记录。平台根因（上下文压缩设计、可选冒烟探针）已修复并有回归测试。请勿把本快照宣称成“无人干预一次通过”。

## 目录

```text
README.txt                     导出器生成的说明
run-summary.json               脱敏摘要：runs/stages/checks/artifacts/events/brief/meta（无 workspace_path）
artifacts/<stage>/v<n>/...     所有版本的产物（需求、产品、UI、QA 报告/JUnit、部署记录）
workspace/                     最终交付工程源码（app/、tests/、deploy/、Dockerfile、README 等）
workspace/tests/               47 个真实 pytest 用例
```

生成工程的运行说明见 [workspace/README.md](workspace/README.md) 与 [workspace/deploy/runbook.md](workspace/deploy/runbook.md)。本地演示账号（仅本地）为 `zhang.min` / `li.wei` / `chen.jing` 等 5 个，口令 `deskflow123`；请勿把带演示口令的实例暴露公网。

## 复核（在解压后的本目录）

```powershell
Set-Location .\workspace
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest tests -q
# 启动后本地访问（默认 http://127.0.0.1:8000）：
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8766
.\.venv\Scripts\python.exe deploy\smoke_test.py --base-url http://127.0.0.1:8766
```

该导出排除了 `.env`、SQLite runtime、`data/`、日志、缓存与网关；但 `artifacts/qa/v*/test-report.md`、`test-output.txt` 的 pytest 警告可能包含执行环境的本机路径（例如 `.venv\Lib\site-packages\...`），这是审计输出原文，不包含 API Key。正式外发前请按需脱敏这些警告行。

根说明：[README](../../README.md) · [架构与实验记录](../../docs/architecture.md) · [产品成熟度对标](../../docs/product-maturity.md) · [安全边界](../../docs/security.md)
