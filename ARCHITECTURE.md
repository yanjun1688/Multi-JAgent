# Multi-JAgent 系统架构说明（Architecture）

Multi-JAgent 是一个支持动态 SubAgent 编排、多轮协同、本地工作区直连与全链路可观测的智能体研发与办公交付平台。

## 1. 总体分层架构

```
+-------------------------------------------------------------------------+
|  Frontend (frontend/ · Vite 独立工程，独立构建，独立部署)               |
|   - index.html          应用壳（#app 挂载点、主题预置、inline favicon） |
|   - src/main.js         唯一入口，按序副作用导入 5 个模块               |
|   - src/app.js          主壳层、路由、状态、SSE 流式渲染、事件分发      |
|   - src/styles.css      全部样式（主题变量、响应式、无障碍）            |
|   - src/js/{constants,inspector,views_workspace,users}.js  各功能模块   |
|   - src/assets/*        背景图等静态资源（构建后带内容 hash）           |
|   - vite.config.js      dev 5173 / preview 4173，/api 同源代理 → 8787   |
+------------------------------------+------------------------------------+
                                     | REST + Server-Sent Events (SSE)
                                     | （同源代理：Vite dev/preview 或 nginx）
+------------------------------------v------------------------------------+
|  API & Service Layer (src/multijagent/web/app.py, service.py)           |
|   - FastAPI 控制面路由（会话、文件、MCP、记忆、项目规则、评测、账单）   |
|   - 纯 API：不再托管静态资源（GET / 、GET /static/* 返回 404）          |
|   - RunService 业务编排、项目发现、后台任务生命周期管理                 |
+------------------------------------+------------------------------------+
                                     |
+------------------------------------v------------------------------------+
|  Multi-Agent Runtime & Safety Harness (src/multijagent/subagents/)      |
|   - harness.py          Agent Harness 四层安全宪法、硬拦截与注入隔离    |
|   - profiles.py         角色画像、主/子代理系统提示词组装               |
|   - runtime.py          SubAgentOrchestrator / SubAgentRuntime 调度循环 |
|   - streaming.py        LLM 流式 delta 聚合与多模态输入构建             |
|   - telemetry.py        Token 估算与上下文构成桶（System/User/History） |
|   - compaction.py       上下文迟滞压缩与写工具轮次裁剪                  |
|   - tools.py            作用域工具执行器（含 Harness 门禁与审批门）     |
+------------------------------------+------------------------------------+
                                     |
+------------------------------------v------------------------------------+
|  Providers, Tools & Persistence                                         |
|   - providers/          LLMProvider 抽象与 OpenAI-Compatible 流式实现   |
|   - mcp_client.py       MCP (HTTP/SSE/Stdio) 配置持久化、鉴权与连通探测 |
|   - tools/git_ops.py    Worktree 隔离合并与带 TTL 缓存的 Git 状态检查   |
|   - checkpoints.py      文件快照与逆序单调回滚                            |
|   - evals.py            真实 LLM 驱动的基准评测与失败任务收集回归       |
|   - db.py / storage.py  SQLite (WAL + 只读/写分离) 与工作区路径沙盒     |
+-------------------------------------------------------------------------+
```

## 2. Agent Harness 四层安全机制（`subagents/harness.py`）

为防止 LLM 幻觉、越权操作或外部提示词注入破坏用户本地环境，所有主代理与子代理统一受 `AgentHarness` 约束：

1. **指令优先级宪法（`HARNESS_CONSTITUTION`）**：
   - `Agent Harness 安全宪法 > 平台系统提示词 > 项目规则 (AGENTS.md) > 用户指令 > 外部不可信数据`。
2. **执行前硬性安全门禁（`evaluate_tool_call`）**：
   - 即使在 `full_access` 模式下，仍硬拦截破坏性系统/磁盘命令（`HRN-DESTRUCTIVE-CMD`）、远程管道执行（`HRN-PIPE-TO-SHELL`）、敏感凭据外传（`HRN-EXFILTRATION`）、敏感系统/密钥路径（`HRN-SENSITIVE-PATH`）及删除工作区根目录（`HRN-DELETE-ROOT`）。
3. **不可信输出隔离（`sanitize_untrusted_output`）**：
   - 对 `web_fetch`、`web_search` 与 `mcp__*` 返回内容包裹 `<untrusted_tool_output>` 标签，并检测常见 Prompt Injection 指令。
4. **连续安全拦截熔断（`MAX_CONSECUTIVE_HARNESS_BLOCKS = 3`）**：
   - 任一代理连续触发 3 次硬拦截，调度循环立即触发 `circuit_breaker` 终止执行。

## 3. 用户与权限子系统（`src/multijagent/users/`）

### 3.1 模块结构

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 子包导出（路由工厂与权限常量） |
| `models.py` | 数据契约：DDL（`users`/`user_sessions`/`user_audit_logs`）、幂等加列迁移 `ensure_user_schema(conn)`、角色与权限矩阵（`ROLES`/`USER_STATUSES`/`ROLE_PERMISSIONS`/`permissions_for_role`）、公开路径常量 `USER_PUBLIC_PATHS`、输出裁剪 |
| `passwords.py` | PBKDF2-HMAC 加盐口令哈希与校验 |
| `session.py` | 会话创建/校验/吊销，`resolve_credential`（凭据 → `Principal`） |
| `service.py` | 业务编排：注册/登录/锁定、用户 CRUD、改密、API Key 轮换、会话与审计查询 |
| `routes.py` | FastAPI 路由注册：`/api/users/*` 自助 + `/api/admin/users/*` 管理，路由级权限校验 |
| `frontend/src/js/users.js` | 控制台「用户权限」视图（侧栏 `data-nav="users"`）；前端已独立为顶层 `frontend/` Vite 工程，后端只提供 `/api/*`（见 [docs/frontend-backend-separation.md](docs/frontend-backend-separation.md)） |

### 3.2 请求鉴权链路

```
HTTP 请求
  -> 访问控制中间件（开放模式：MULTIJ_ACCESS_TOKEN 为空时全放行；
     公开路径 USER_PUBLIC_PATHS = /api/users/register、/api/users/login）
  -> resolve_credential：共享令牌 Bearer -> X-API-Key（mja_ / 兼容 mj_）-> multij_access 会话 Cookie
  -> Principal（user / role / permissions / 认证方式；共享令牌不绑定具体用户记录）
  -> 路由级权限校验：user.self.* 自助；/api/admin/users* 需 user.manage.read 或 user.manage.write，缺权限 403
  -> service 层执行 + 审计写入 user_audit_logs
```

### 3.3 数据表增量

- `users`：在原 7 列（`id`/`username`/`role`/`department`/`password_hash`/`api_key_hash`/`created_at`）之上**只做加法**补列——`display_name`、`email`、`status`、`updated_at`、`last_login_at`、`failed_login_count`、`locked_until`、`api_key_prefix`、`api_key_rotated_at`、`password_changed_at`（`USER_COLUMN_MIGRATIONS`，全部带默认值，旧库平滑升级）。
- `user_sessions`：`token_hash` 唯一、`expires_at`/`revoked_at`/`last_seen_at`、`user_agent`/`ip`，外键 `ON DELETE CASCADE`。
- `user_audit_logs`：`actor_id`/`actor_name`/`actor_role`、`action`、`target_id`/`target_name`、`result`、`detail_json`、`ip`。
- 迁移入口：`ensure_user_schema(conn)` 幂等执行（`CREATE TABLE IF NOT EXISTS` + 逐列 `ALTER TABLE` + `CREATE INDEX IF NOT EXISTS`），并在 `db._initialize()` 内调用，因此升级既有数据库无需手工脚本。

### 3.4 设计约束：共享令牌向后兼容

`MULTIJ_ACCESS_TOKEN` 是 v2 已有的单令牌访问保护。用户模块不替换它，而是把「共享令牌」与「账号会话 / API Key」作为并列凭据来源接入同一条 `resolve_credential` 链路；令牌为空且无账号体系时进入开放模式（全放行、`GET /api/users/me` 返回 `user: null`）。原因是既有部署、CI 脚本与离线 Demo 都依赖共享令牌（或无鉴权）行为，必须零改动继续可用；新部署可只用账号体系运行。
