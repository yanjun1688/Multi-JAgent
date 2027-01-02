# 改动流程（审计 → 改动 → 合并）

> 适用场景：项目在自我迭代，需要按 [`docs/product-backlog.md`](product-backlog.md) 的条目**一条一条**改。
> 目标：每一次改动都**可追溯**（能对回一个 ID）、**可验证**（有门禁证据）、**可回滚**（一个提交就能退回去）。

---

## 0. 一句话原则

**一次改动 = 一个 ID → 一次审计 → 一个分支（或 worktree）→ 一个小提交 → 一次门禁 → 一次独立复审 → 一次文档状态更新。**

不允许出现"一口气改 10 条"的提交：出问题回滚不掉，复审也审不动。

---

## 1. 流程与门禁（G0–G6）

| 门禁 | 动作 | 产出 | 通过标准 |
|---|---|---|---|
| **G0 领取** | 从 backlog 选 1 条（建议按 Wave 1 顺序，先 P0 且 S/M 级） | 一句"要改什么、改完什么算好" | 条目的 `验收` 那一栏能直接当验收单 |
| **G1 审计** | 见 §2 三查 | **影响面清单**（要改的文件/函数/调用方/契约断言/数据与迁移） | 证据行号仍然成立；影响面没有漏掉调用方 |
| **G2 基线** | 建分支或 worktree，跑一次基线（先定向、必要时全量） | 基线结果（pass/fail 数字） | 基线绿（若已红，先记录、不夹带修复） |
| **G3 实现** | 局部编辑，最小改动；新增测试与实现同一提交 | diff + 新增用例 | 只动了影响面清单里的文件；无整文件重写 |
| **G4 自检** | ruff → compileall →（前端）`npm run check` + `npm run build` + dist 断言 → 定向 pytest → 全量 pytest | 命令与真实输出 | 全绿；新用例先失败后通过（能证明确实在测新行为） |
| **G5 复审** | **独立复审**（换一个 reviewer 子代理，不看实现过程、只看 diff + 验收标准） | 复审意见（阻塞项 / 建议项） | 无阻塞项；有阻塞项则回 G3，不跳过 |
| **G6 合并与留痕** | 提交 → 合入主分支 → 更新 backlog `状态` 与 `PR/提交` → 必要时更新 CHANGELOG | 1 个提交 + 1 处文档状态变更 | 提交信息带 ID；文档状态与实际一致 |

---

## 2. 审计怎么做（G1 的三查，缺一不可）

### 查 1：证据还成立吗
backlog 里的 `文件:行号` 会随提交漂移。**以符号名（函数/类/常量）为准，行号只是索引**：
- 用 `grep_search` 按符号名定位，确认行号是否移动；
- 若代码结构已变（函数被拆/合并），**先在 backlog 更新证据**，再动手；
- 若问题已经不存在（别人已经修了），把该条标 `已废弃（已修复于 <提交>）`，不写代码。

> 例：`SEC-05` 的证据是 `tools/testing.py:71` 的 `os.environ.copy()` —— 应以"`testing.py` 里构造子进程 env 的那一行"为准，而不是死认 71。

### 查 2：影响面（谁在用它）
- **调用方**：改函数签名必须 grep 全部调用点（例：`db.add_tokens` 的调用点 `db.py:1506`）；
- **契约面**：`tests/test_frontend_backend_separation.py` 里有对源码文本的字符串断言（`:138-207`）和对文件名/图片名的断言（`:195-206`、`:209-229`）——**改前端形态或资源名时，先改这些断言**，否则第一条就红；
- **前后端契约**：改 `/api/*` 响应结构 → 需要同步 `frontend/src/**` 与 `docs/frontend-backend-separation.md`；
- **数据面**：碰 `db.py` 就要交代迁移是否幂等、旧库能否打开、是否需要降级路径。

### 查 3：风险面（三问）
1. **会不会影响正在跑的实例？**（8787 / 5173 / 5180 上若有服务在跑，改 `db.py`、`service.py`、`cli.py` 不会立刻生效，但**重启后**才生效 —— 我不会自动重启）
2. **会不会破坏兼容性？**（既有 API、DB 旧库、旧 `runs/` 目录、`examples/sample-run/` 快照）
3. **会不会扩大权限或外泄面？**（涉及 `sandbox.py`、`harness.py`、`checkpoints.py`、`web/app.py` 认证中间件的改动，一律按"安全敏感"对待：改动必须让默认更保守，不是更松）

---

## 3. 改动纪律（G3）

**必须**：
- 优先 `edit_file` 局部替换；**禁止整文件重写**大文件（`db.py` 65KB、`service.py` 68KB、`subagents/runtime.py` 96KB、`tools.py` 46KB）；
- 新增行为**必须同时带测试**，且新测试要先能证明"改之前会失败"；
- 多文件/多任务并行时，按写边界切分给不同子代理，**写范围不重叠**；同仓库并行时用 Git worktree 隔离后合并；
- 环境变量新增一律走 `config.py` 的三处（字段 / 读取 / `public_dict()`），并在 `.env.example` 与 README 的环境变量表里同步。

**禁止**：
- 改 `.env`、`data/`、`runs/`、`examples/`（真实数据与快照）；
- 启动/停止/重启 8787、5173、5180 上已有服务；
- `git push`（除你明确授权）；
- 删除或改写既有测试断言来"让它通过"（要改必须先说明理由，并在提交信息里写明"契约变更"）；
- 把 `MULTIJ_ACCESS_TOKEN` 之类的真实密钥写进任何文件、日志或报告。

---

## 4. 合并与留痕（G6）

- **一个 ID 一个提交**，信息格式：`fix(SEC-05): 三处子进程 env 改用 build_sanitized_env`（`fix/feat/refactor/test/docs` + ID + 一句话）；
- 分支命名：`sec-05-env-sanitize` 这种 `条目ID-短描述`；
- 提交前 `git status` 确认：**只有本条目相关的文件**、无临时脚本（`.tmp_*`）、`frontend/dist` 与 `node_modules` 未被跟踪；
- 合并后立刻更新 `docs/product-backlog.md`：`状态` → `已完成`，`PR/提交` 填提交哈希或分支名；**同时把该条的 `证据` 行号刷新一遍**（这是 backlog 不退化的关键）；
- 影响用户可见行为/新增环境变量的条目，补一行 `CHANGELOG.md`。

---

## 5. 回滚

| 层级 | 手段 | 适用 |
|---|---|---|
| 单条目 | `git revert <commit>`（一个 ID 一个提交 → 干净回退） | 绝大多数情况 |
| 数据库 | 本项目 SQLite 迁移范式是 `PRAGMA table_info` + `ALTER TABLE ... ADD COLUMN`（`db.py:435-450`），**只增不删** | 不要写 `DROP COLUMN`；回滚代码后旧代码会忽略新列，旧库仍可打开 |
| 前端产物 | `frontend/dist` 是构建产物不入库；回滚源码后重跑 `npm run build` 即可 | 前端问题 |
| 平台层面 | 项目自身的 `checkpoints.py`（文件 checkpoint / 一键回滚）与 `ApprovalManager`（HITL 审批）是**给被生成的工程用的**，不是给我改本项目用的 | 别混用 |

**回滚也必须过一遍 G4**：回退提交后再跑一次定向 + 全量，确认回到绿色基线。

---

## 6. 自修改（self-modification）的三个额外风险

项目本身在自我迭代，改它自己时有三件事要特别小心：

1. **运行中的实例 vs 磁盘代码**：8787 上跑的是旧代码（进程内已加载）。改 `db.py`/`service.py` 属于"改磁盘不动进程"，**新代码要重启才生效**——我不会替你重启；你要生效就自己重启，或告诉我可以重启。
2. **不要用平台改平台同一条链路**：不要在用多 Agent run 生成代码的同时，去改 `subagents/runtime.py`、`service.py` 这些正在被该 run 使用的文件。要么先停 run，要么在**独立 worktree**里改，最后再合并 —— 否则会出现"改到一半被自己加载"的诡异现象。
3. **DB 与 `runs/` 兼容性**：迁移只增不删、旧库必须能直接打开（每次改 `db.py` 都加一个"旧库打开"的用例），`examples/sample-run/` 之类历史快照不能被新代码读崩。

---

## 7. 每次要跑的检查（G4 命令清单）

```powershell
# 最小集（任何条目都跑）
.\.venv\Scripts\python.exe -m ruff check src tests
.\.venv\Scripts\python.exe -m compileall -q src

# 涉及前端（frontend/**）时
cd frontend; npm run check; npm run build

# 定向用例（按条目相关文件挑）
.\.venv\Scripts\python.exe -m pytest tests\test_frontend_backend_separation.py -q

# 收口（合并前必须全量）
.\scripts\verify.ps1
```

> 说明：`verify.ps1` 会跑全量 pytest，串行约 1–3 分钟。**合并前必须全量**；实现过程中允许只跑定向以省时间，但要在 G4 记录里写清"只跑了定向"。

---

## 8. 我需要你给的三项授权（每次开始时确认一次即可）

| 授权 | 默认值 | 说明 |
|---|---|---|
| ① 是否新建分支 / 提交 | 默认：**建分支 + 提交，但只在本地** | 想直接在主分支上改也可以，我会说清风险 |
| ② 是否允许 `git push` | 默认：**不允许** | 需要时你明说 |
| ③ 是否允许改既有测试断言 | 默认：**只允许在"契约确实变了"时改，且必须在提交信息与我的汇报里写明** | 防止"改测试让代码过" |

---

## 9. 单个条目的执行记录卡（我会按这个格式汇报）

```text
ID: SEC-05
审计: 证据 tools/testing.py:71 仍成立；调用方 0（三处独立 os.environ.copy）
影响面: testing.py / deployment.py / mcp_client.py + 新增 1 个单测
改动: 3 处替换 + 新增 tests/test_hardening.py::test_child_env_scrubbed
自检: ruff ✅ / compileall ✅ / pytest 定向 3 passed / 全量 128 passed, 2 skipped
复审: reviewer 子代理无阻塞项（1 条建议：顺带覆盖 git_ops.py → 记入 backlog）
合并: commit a1b2c3d  fix(SEC-05): ...
留痕: backlog SEC-05 → 已完成（证据行号已刷新）
回滚: git revert a1b2c3d
```

---

## 10. 与 backlog 的衔接

- `docs/product-backlog.md` 是**唯一待办源**，不另开清单；
- 每条改完不仅勾状态，**还要刷新证据行号**；
- 若审计发现原条目判断有误（比如"其实已经有了"），优先**修文档**而不是硬写代码——`agent-improvement-roadmap-v2.md` §1 就记录了上一版两条被证伪的判断（usage 已采集、cache 命中率已统计），这类修正比多写代码更值钱。
