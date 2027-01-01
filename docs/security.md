# 安全与可信边界

Multi-JAgent 的定位是**在本地/受控环境中运行的多 Agent 交付编排器**，不是面向公网的多租户平台。本文说明它实际提供的控制、不能保证的事情，以及下一步生产化需要补的项。

## 1. 资产与信任边界

需要保护的资产：

1. 模型 API Key（`.env` / 环境变量）。
2. 本机源码、运行目录与数据（`data/`、`runs/`）以及被交付应用的用户数据。
3. 宿主进程与文件系统：Agent 生成的代码/文档不可被默认为可信。
4. 交付决策的证据完整性：阶段通过、测试结果与部署记录不能被模型口头声明替代。

信任边界：

- **可信**：平台源码（`src/multijagent`）、平台提供的工具（ArtifactStore、Workspace、TestRunner、DeploymentManager）、审计事件写入。
- **半可信/不可信**：真实 LLM 的输出（工具参数、文件内容、Markdown/HTML 产物、brief）。生成的 DeskFlow 应用在本机以受控方式启动，但 Agent 生成的任意目标应用代码会作为 uvicorn 进程执行——这是交付目标的必要能力，也意味着**运行真实 LLM 生成的应用等价于执行模型生成代码**，应在隔离的本地/容器环境使用。
- **外部**：OpenAI 兼容网关。请求会把 brief、上游产物摘要/内容（由模型自行读取）发送到所配置的网关；不要在 brief 中放入不希望发送给该供应商的机密。

## 2. 平台已实施的控制

### 2.1 密钥处理

- API Key 仅从 `MULTIJ_API_KEY` 环境变量/`.env` 读取，由 Provider 在请求头发送；**不写入 SQLite、事件、产物、运行目录或 `/api/meta`**。`Settings.public_dict()` 仅返回 `api_key_configured: bool`；控制台只显示“已配置（不展示）”。
- `.env` 被根 `.gitignore` 与镜像 `.dockerignore` 排除；`.env.example` 仅含空占位。
- Provider 错误消息截断响应体、不回显请求头；401 时提示检查 Key 而不输出 Key。

### 2.2 文件与工具沙箱

- 无通用 shell 工具；角色只能调用阶段白名单工具（`tools/toolbox.py` / `pipeline.py`）。
- 工作区写入路径经 `resolve()` 后必须仍位于 `runs/<id>/workspace` 内；拒绝绝对路径、盘符、`..` 和越界。写入按角色目录白名单（frontend 仅 `app/static/`；backend 仅 `app/` 且不得覆盖 `app/static/`；QA 仅 `tests/`；DevOps 仅部署/文档路径）。
- 单个文件/产物 1.5 MB 上限，内容完整覆盖写入，临时后缀写入后原子 `replace`。
- 产物名限制为 `[A-Za-z0-9][A-Za-z0-9._-]{0,95}`，禁止目录分隔与 `..`。
- `run_tests` 只能由 QA 调用，命令与解释器由平台构造，不接受任意命令字符串；测试目录固定在 `<workspace>/tests`；子进程环境隔离测试导入用的 DB；时间上限 240 秒。
- `deploy_local` 只能由 DevOps 调用，固定 uvicorn ASGI 入口；端口经过校验并在进程级锁内选择；HTTP 健康与冒烟限定 localhost/配置的部署主机。

### 2.3 证据完整性

- Agent 的 `finish_stage(status="completed")` 不决定成功；`gates.py` 独立检查已持久化的文件/JSON/源码 AST/JUnit/部署记录。
- 测试统计完全来自平台 `TestRunner` 解析的真实 JUnit XML 与退出码；模型不能直接写入门禁所读的测试结果作为最终依据（即使写，也会被平台 `run_tests` 的覆盖与独立校验纠正；缺失系统生成的报告则不通过）。
- 每个阶段每次尝试使用独立版本目录 `v<n>`，失败/返工不会覆盖旧证据；审计事件只追加。
- 返工有硬预算；预算耗尽时运行失败且不会执行运维部署、不会产生健康假象。

### 2.4 前端与产物预览

- 控制台与示例应用均对动态插入 HTML 的 API/用户文本使用 `escapeHtml`；示例应用的多行文本用 `escapeMultiline`。
- 控制台自写 Markdown 渲染器先转义原始 HTML，再生成有限的受控标签（标题/列表/表格/代码/链接仅 http(s)），不执行脚本；链接带 `rel="noopener noreferrer"`。
- HTML 产物预览使用 `<iframe sandbox="">`（空 sandbox：禁止脚本、表单提交、同源访问等），不会在控制台源下执行生成页面脚本；源码视图始终转义。
- 示例应用静态前端不使用 `eval`、`new Function`，不依赖外部 CDN、字体、脚本或图片，因此没有第三方供应链资源。
- 测试/控制台默认仅监听 `127.0.0.1`。

### 2.5 容器与进程

- 应用容器的 Dockerfile 以非 root 用户 `multijagent` 运行；.dockerignore 排除 `.env`、`.git`、`data/`、`runs/`、本地虚拟环境与测试缓存；数据写入独立卷。
- 父项目本地部署的 uvicorn 子进程由平台跟踪；`multijagent stop <run_id>` 终止该实例并把最新部署记录标为 stopped；重跑会先终止旧实例。

## 3. 已知风险与剩余边界

| 风险 | 现状 | 建议 |
| --- | --- | --- |
| 控制台/示例应用无登录鉴权 | 默认仅回环监听；Docker Compose 明确将端口发布到宿主，仍无鉴权 | 不要直接暴露公网；置于带身份认证的反向代理/内网后；生产化增加认证、授权、CSRF、安全会话与速率限制 |
| 真实 LLM 生成的代码会执行 | uvicorn 作为当前用户/容器用户运行生成的 app；pytest 也会导入/执行生成代码与测试 | 在一次性 VM/容器/低权限用户与网络隔离中运行真实模型；限制可访问的宿主目录/凭据；不要在持有敏感凭据的主机上做不受信任生成；考虑把部署执行器放入隔离容器 |
| Prompt injection | brief、产物可能包含针对模型的恶意指令；平台不能保证真实模型不被诱导 | 工具白名单、目录策略与门禁是主要缓解；不要给模型更大工具面；对真实模型产出进行人工/隔离审查；把它们当作不可信代码 |
| HTML 产物在 sandbox iframe 中渲染 | 空 sandbox 禁止脚本与同源访问；仍可能出现钓鱼式视觉内容/外链图片 | 只在可信来源查看；生产化增加 CSP、图片代理/禁止远程图片、内容扫描 |
| XSS | 静态测试与代码审查覆盖了 `escapeHtml` 路径；真实模型可能生成带漏洞的交付物 | 真实 Provider 的产出应由额外安全审查/扫描与更严格门禁复核；控制台本身渲染逻辑仍需独立渗透测试 |
| SQLite 并发/损坏 | 单写入者、WAL、短连接；无自动备份 | 生产化迁移服务型 DB；做好备份与恢复演练 |
| 模型费用/数据外发 | 真实 LLM 的 brief 与读取的产物内容会发送到配置的供应商 | 选择合规网关、数据最小化、设置预算/速率限制、留意供应商日志政策 |
| 依赖供应链 | Python 运行时依赖 fastapi/uvicorn/httpx/pydantic 等和 dev 工具；版本为范围约束 | 生产化锁定哈希（lockfile）、依赖扫描、镜像签名；本仓库声明 `pip` 安装即可，未声称供应链审计 |
| 本地实例在机器重启后不自恢复 | 没有进程守护 | 生产化用 systemd/容器编排/Supervisor 托管；本平台定位演示与本地交付 |

## 4. 安全使用建议（Checklist）

- 运行 `demo`：无需任何密钥，可离线验证；这是首次使用推荐方式。
- 运行真实 LLM：
  1. 复制 `.env.example` → `.env`，只写入所需网关配置，确认 `.env` 不被提交。
  2. 明确告知模型网关会接收 brief 和产物内容；不要在 brief 粘贴密码、Token、客户敏感数据。
  3. 尽可能在一次性环境/容器中执行；不要以管理员/root 运行控制台；挂载卷只包含必需的运行目录。
  4. 将控制台放在内网或受认证代理后，不对公网发布 8787/8765；用防火墙限制来源。
  5. 人工审阅生成的交付物与部署内容后再用于生产；门禁不是安全认证或正确性的完整证明。
- CI：使用最小权限 `contents: read`；不要把真实 API Key 暴露给来自 fork 的 PR；当前 CI 不运行真实模型调用，仅跑 demo 闭环与单元/集成测试。
- 问题报告：不要在 issue/日志附上 API Key、完整生成的敏感 brief 或生产数据库；只提供脱敏的运行 id、阶段与错误消息。

## 5. 生产化加固路线

1. 认证与授权（OIDC/SSO）、租户隔离、CSRF 防护与审计账号。
2. Agent 执行隔离：工作区容器、网络 egress 策略、CPU/内存/磁盘配额、只读根文件系统；真实模型生成的目标应用在隔离环境中运行。
3. 安全门禁：Semgrep/依赖漏洞扫描、密钥扫描、安全头/CSP、HTML 消毒、SAST/DAST 作为可选的额外 gate 并阻止发布。
4. 密钥管理：由 secret manager 注入短期凭据、日志脱敏、按租户计费与配额。
5. 供应链：lockfile/哈希、SBOM、镜像扫描与签名、受保护分支与人工审批发布。
6. 存储与高可用：服务型 DB、队列、备份/恢复演练、可观测性（指标/追踪/审计日志导出）。

---

## v2.0 增补：访问保护、导出、预算与控制的安全语义

### 1. `MULTIJ_ACCESS_TOKEN` 是可选共享访问令牌，不是多用户 RBAC

- 默认空 = 保持原设计：只应绑定回环 `127.0.0.1`。**如果控制台监听任何非回环地址，必须设置强随机 `MULTIJ_ACCESS_TOKEN`。**
- 开启后，除 `/api/health`、`/api/ready`、`/api/auth/status`、`/api/auth/login` 外，所有 `/api/*`（包括 `/api/meta`、所有 run API、导出、SSE、`/api/docs`）要求 Bearer 或登录 Cookie。健康/就绪公开是负载均衡探针语义；`/openapi.json` 是 FastAPI 默认公开 schema，不含运行数据或密钥。
- Cookie：`multij_access`，HttpOnly、SameSite=Strict、Path=/、7 天 Max-Age；`Secure` 由 `MULTIJ_COOKIE_SECURE`（默认 `false`）控制 —— **HTTPS 部署必须置 `true`**，本地 http 验证保持 `false`（否则浏览器不落地 Cookie）。Cookie 直接保存配置的令牌值，与其他会话共享。令牌比较用 `hmac.compare_digest`。
- `POST /api/auth/login` 把 token 放 JSON body；错误统一 401 “访问令牌不正确”，不返回长度/前缀。没有逐步退避/锁定机制；公网部署需要反代限速、审计与 TLS。
- 同一令牌适合“单操作者/一个小团队的本机或内网控制台”。它**不提供**用户身份、各用户权限区分、会话撤销列表、令牌轮换、SSO/MFA、多租户隔离；离开回环或多人共享前应改用 OIDC/反代认证并做 RBAC。
- 前端登录门仅存 UI 状态，令牌由用户输入到 password input，POST 后由服务端 HttpOnly Cookie 持有；不写入 localStorage、meta、数据库、运行事件或错误日志。

### 2. 导出包的排除规则是安全边界

- 交付导出 ZIP 只包含脱敏摘要 + 平台接管且已版本化的产物 + `workspace/` 白名单树。
- 明确排除：`.env`/`.env.*`（但允许 `.env.example`）、`data/`、`*.db`、`*.log`、`*.pyc`、`__pycache__`、`.pytest_cache`、`.ruff_cache`、`.venv`、`node_modules`、`.git`、符号链接；上限 200MB（超过 413 不返回部分包）。
- 注意：若模型/运维违反了写入策略并把密钥写进普通源码/README/产物，导出不会识别任意密钥内容。**不要把真实密钥、客户隐私或未授权的生产数据作为 brief 发送给模型或写入工作区。**生成代码可能嵌有演示口令/种子数据，导出前应按业务要求审阅。
- 导出不包含 SQLite 运行数据库、服务 PID 文件或 runtime 日志；摘要移除 `workspace_path`（改为 `workspace_root:"workspace"`）。但**产物正文/测试报告是真实执行的原始输出**，pytest 警告等可能包含本机解释器/虚拟环境路径；外发前应人工审阅并按需脱敏，不要把它当作自动脱敏工具。

### 3. 取消、预算与恢复不会把未完成当完成

- 取消是协作式的：模型调用进行中无法立即中断 HTTP 请求，但返回后、每个工具执行前都会检查 DB 取消标志；取消 run 的当前阶段标 `cancelled`，不会继续到部署；若之前已部署，`_finish_cancelled` 会尽力 stop。取消事件与阶段状态是审计事实。
- Token 预算达到上限是硬停止：`_finish_budget_exceeded` 标当前阶段 token_budget 失败、停止已有部署、run `failed`，不进入返工循环，不会伪造部署。可用 `resume --note` 增加预算/修改后从最早未完成阶段继续（累计 Token 不清零）。
- `worker_pid` 的存活检查依赖同机 PID 语义；跨主机共享 SQLite 或 PID 复用不是支持场景（SQLite+进程内线程仅单机）。重启时只有 owner 已不存在的 run 才被标 interrupted，活着的 worker 不被误伤。
- 操作者恢复说明 `note` 写入从恢复起点到后续阶段的提示词和审计事件（预览前 300 字符及生效阶段列表），会发送给配置的模型网关；不要在 note 中填写密钥或敏感个人信息。

### 4. 真实运行发现的上下文/提示词风险

- 早期“省略占位符”被模型复制回文件。v2.0 最终实现不在工具历史里改写 assistant tool_call 参数；成功写入的完整工具轮次被替换为 `system` 摘要，失败轮次保持原文可修正。写入层仍拒绝明显占位符（≤1200 字符且含省略标记）作为额外防御。
- 历史压缩用字符数近似 token 预算，不是模型精确 tokenizer 计量；极端情况下最后一个完整轮次可能仍超预算（为保证 tool protocol 有效），或长文档/混合语言估算有偏差。硬 Token 预算基于网关返回的实际 `usage`（若网关不返回 usage，预算无法精确生效）。
- 系统/工具返回中来自模型的内容仍可能含提示词注入；工具沙箱与独立门禁降低但不能消除该风险。生成的应用代码和 Docker 配置仍需人工安全审阅；平台没有 SAST/SCA/DAST/OS 级沙箱（见 `docs/product-maturity.md` P0/P1 差距）。

### 5. 新端点暴露面总结

开启访问令牌前，本地 `/api/runs/{id}/export` 与 SSE 与原有 API 同级受回环信任保护。开启后遵循同一 401 校验；导出校验 run 存在后才读取产物；SSE 先 404 再进入流。`/api/auth/login`/`status` 是仅有的匿名 auth 接口；`/api/auth/logout` 自身要求已认证。

### 6. 前后端分离后的托管与代理边界（Multi-JAgent 自身）

- 后端 `src/multijagent/web/` **只提供 `/api/*` 与 `/openapi.json`**，不再托管任何页面：`GET /`、`GET /index.html`、`GET /static/*` 一律 404。登录门由独立前端工程 `frontend/` 在浏览器侧根据 `/api/auth/status` 与 401 响应渲染，不再依赖"后端返回静态壳页"。
- 前端产物（`frontend/dist`）由 Vite dev/preview 或 nginx 托管，`/api/` 与 `/openapi.json` 由**同源代理**转发到后端。代理层刻意不改写身份语义：`changeOrigin: false`（Vite）、nginx `proxy_pass` 不带 URI、**不使用** `proxy_cookie_path`/`proxy_cookie_domain`、`proxy_redirect off`。任何 `Set-Cookie` 改写或跨站拓扑都会削弱/破坏 `SameSite=Strict`，属于**不支持**的部署方式。
- 缓存与响应头由反向代理补齐：`/index.html` 不缓存（`no-store`），`/assets/*` 带内容 hash 可 `immutable` 长缓存；nginx 侧 `add_header` 不继承，需在每个 `location` 内重复声明 `X-Content-Type-Options: nosniff`、`Referrer-Policy`、`X-Frame-Options`。`/api/*` 仍由后端统一下发 `Cache-Control: no-store`（SSE 覆盖为 `no-cache, no-transform`）。
- 前端工程 `frontend/` 仍**不使用** `eval`/`new Function`、不引用任何 CDN/外链字体/外链脚本（契约测试持续断言），因此引入 Vite 构建链并未引入第三方运行时资源；`vite` 仅为 devDependency，不进产物运行时。
- 新增网络面：容器部署时前端 nginx 监听宿主 8080、后端 8787/8765。8080 一旦对外暴露，等同于把控制台入口对外暴露 —— 仍需 `MULTIJ_ACCESS_TOKEN`（或外层网关认证）+ TLS；不要把 `frontend` 服务暴露到公网而只保护 8787。
- 尚未验证项（如实记录）：`deploy/nginx/frontend.conf` 未在 nginx 容器内执行 `nginx -t`，SSE 穿透与 Cookie 落地未经真实 nginx 链路实测，`docker build` 未在改造环境中真实执行。详见 [docs/frontend-backend-separation.md](frontend-backend-separation.md) 第 11 节。
