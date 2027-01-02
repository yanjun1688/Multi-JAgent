# ADR：前后端分离（独立 `frontend/` Vite 工程 + 纯 API 后端）

- **状态**：已实施（含破坏性契约变更）
- **范围**：Multi-JAgent **自身**的控制台/工作台（dashboard）前端宿主方式。本文**不涉及** Multi-JAgent 生成的"目标项目"交付物约定（生成项目仍按 `app/static/{index.html,styles.css,app.js}` 交付，见 [docs/architecture.md](architecture.md) 第 5/13.8 节，不受本次改造影响）。
- **改动面**：`frontend/`（新增）、`src/multijagent/web/`、`pyproject.toml`、`Dockerfile`、`docker-compose.yml`、`deploy/nginx/frontend.conf`（新增）、`.github/workflows/ci.yml`、`scripts/verify.ps1` / `scripts/verify.sh`、`tests/`
- **配套文档**：[frontend/README.md](../frontend/README.md)（前端视角）、[deploy/README.md](../deploy/README.md)（运维/排障视角）、[ARCHITECTURE.md](../ARCHITECTURE.md)、[docs/architecture.md](architecture.md)

---

## 1. 背景与问题

改造前，Multi-JAgent 的控制台前端以"包内静态目录"的形式寄生在 Python 包里：

- `src/multijagent/web/app.py` 用 `app.mount("/static", StaticFiles(directory=WEB_DIR))` 挂载 `src/multijagent/web/static/`，并用 `@app.get("/")` 返回 `FileResponse(index.html)`。
- 前端是 5 个手写 `<script defer>` + 1 个 `styles.css` + 1 张背景图，**无构建链、无内容指纹**。
- `pyproject.toml` 通过 `[tool.setuptools.package-data]` 把 `web/static/*` 打进 wheel；coverage 用 `omit = ["*/web/static/*"]` 跳过这些资源。
- 部署上前后端是**同一个容器、同一个进程、同一个端口**：任何一次前端改动都要重新构建 Python 镜像并重启 API 进程。

由此产生四个具体问题：

1. **无缓存指纹**：`/static/app.js`、`/static/styles.css` 名字稳定，浏览器/中间代理只能靠 `no-cache` 或协商缓存，发布后要么拿到旧资源、要么每次全量回源；无法使用 `immutable` 长缓存。
2. **前后端耦合部署**：前端无法独立发布、独立回滚，也无法在 CDN 或独立静态服务器上托管；后端进程承担了与自己无关的静态文件 I/O。
3. **包体积与职责泄漏**：wheel 里塞进了 600KB+ 的背景图和 200KB 级的 JS/CSS，`multijagent` CLI 用户被迫下载一份界面；Python 包边界（"只提供 API 与编排"）与前端资产混在一起。
4. **工具链缺失**：没有 JS 语法/构建门禁（只有 CI 里一条 `node --check src/multijagent/web/static/**/*.js`），没有产物契约断言，改动只能在浏览器里"肉眼看"。

---

## 2. 决策

**把前端拆成顶层独立工程 `frontend/`，后端退化为纯 API 服务，两者通过同源反向代理组合。**

具体决策：

| 项 | 决策 | 理由 |
| --- | --- | --- |
| 前端源码位置 | 顶层 `frontend/`，用 `git mv` 从 `src/multijagent/web/static/` 迁移 | 保留 git 历史；与 Python 包彻底解耦；`frontend/` 有自己的 `package.json`、`.gitignore`、`README.md` |
| 前端技术栈 | **保持原生 JS（IIFE）+ 原生 CSS，不引入框架** | 应用逻辑是 132KB 级单文件 `app.js`，5 个模块通过 `window.MJ` 共享状态；引入框架等于重写，风险与收益不匹配 |
| 构建工具 | **仅 `vite ^7`（devDependency）** | Vite 在这里只做两件事：打包（加内容 hash、CSS 单文件、静态资源落盘）+ dev/preview 服务器；不引入任何运行时依赖 |
| 模块入口 | `frontend/src/main.js` 作为唯一 ES module 入口，按原 `index.html` 的 `<script defer>` 顺序副作用导入 | 保证挂载顺序与改造前完全一致（`constants → inspector → views_workspace → users → app`） |
| 后端 | **删除所有页面与静态托管**：`WEB_DIR`、`StaticFiles`/`FileResponse`、`app.mount("/static")`、`@app.get("/")` 全部移除 | 后端只负责 `/api/*` 与 `/openapi.json`；`GET /`、`GET /index.html`、`GET /static/*` 一律 404 |
| 打包 | 删除 `[tool.setuptools.package-data]` 中的 `web/static/*` 与 coverage `omit` | wheel 不再携带任何前端资源 |
| 组合方式 | 三种同源代理：Vite dev(5173) / Vite preview(4173) / nginx(容器 8080) | 浏览器始终只面对一个源，`SameSite=Strict` Cookie 与 SSE 直接可用，前端代码里全部使用相对路径 `/api/...` |
| 容器 | `Dockerfile` 三 stage（`frontend-build` → `frontend` → `backend`），`docker-compose.yml` 双服务 | 前端镜像与后端镜像独立；**`backend` 是最后一个 stage**，`docker build .` 的默认行为与改造前一致 |

---

## 3. 目标架构

```text
                          浏览器（只面对一个源）
                     ┌──────────────────────────────┐
                     │  开发：http://127.0.0.1:5173 │  (vite dev)
                     │  预览：http://127.0.0.1:4173 │  (vite preview)
                     │  容器：http://127.0.0.1:8080 │  (nginx)
                     └───────────────┬──────────────┘
                                     │
              ┌──────────────────────┴───────────────────────┐
              │  / 、/index.html 、/assets/*                 │  静态：frontend/dist
              │    → Vite dev/preview 直接提供 dist/ 或源文件  │
              │    → nginx: root /usr/share/nginx/html        │
              ├──────────────────────────────────────────────┤
              │  /api/* 、/openapi.json                      │  代理（同源、原样透传）
              │    Vite: changeOrigin=false, timeout 0        │
              │    nginx: proxy_pass http://multijagent:8787; │
              └──────────────────────┬───────────────────────┘
                                     │
                     ┌───────────────▼────────────────┐
                     │  FastAPI（纯 API）             │
                     │  src/multijagent/web/app.py    │
                     │  127.0.0.1:8787 / 容器 8787    │
                     │  GET / 、/static/* → 404       │
                     └────────────────────────────────┘
```

容器拓扑（`docker compose up -d`）：

```text
浏览器 → frontend(nginx, 宿主 8080 → 容器 80) ──/api/*,/openapi.json──▶ multijagent(FastAPI, 8787)
                                              └─ 静态 /usr/share/nginx/html (dist/)
```

---

## 4. 目录结构与文件职责

### 4.1 新增前端工程 `frontend/`

| 路径 | 职责 |
| --- | --- |
| `frontend/package.json` | `name: multi-jagent-frontend`、`type: module`、`private: true`、`version: 2.0.0`；scripts：`dev`(vite)、`build`(vite build)、`preview`(vite preview)、`check`(node scripts/check-syntax.mjs)；devDependencies 仅 `vite ^7` |
| `frontend/package-lock.json` | 依赖锁定；Dockerfile 有 lock 时走 `npm ci`，CI 的 npm cache 也依赖它存在 |
| `frontend/index.html` | 应用外壳：`<div id="app">` + 首屏 boot 占位、主题初始化内联脚本、data-URI favicon；`<link rel="stylesheet" href="/src/styles.css">` + `<script type="module" src="/src/main.js">`；**无任何外链/CDN** |
| `frontend/src/main.js` | 唯一入口；按 `constants → inspector → views_workspace → users → app` 顺序副作用导入（等价于旧 `index.html` 中 5 个 `<script defer>` 的顺序） |
| `frontend/src/app.js` | 应用主逻辑（约 132KB 单文件，IIFE，通过 `window.MJ` 共享状态）：路由、状态、视图渲染、API/SSE 调用、`renderAuthGate` |
| `frontend/src/js/constants.js` | 全局常量、SVG 图标、脱敏/格式化工具 |
| `frontend/src/js/inspector.js` | 右侧「执行轨迹」面板、Diff、缓存趋势图表 |
| `frontend/src/js/views_workspace.js` | 账单/评测/记忆/项目规则/MCP/运行安全视图 |
| `frontend/src/js/users.js` | 控制台「用户权限」视图（侧栏 `data-nav="users"`） |
| `frontend/src/styles.css` | 全部样式（日/夜主题、响应式、`prefers-reduced-motion`）；背景图改为相对路径 `./assets/home-backdrop.jpg`，由 Vite 打包加 hash |
| `frontend/src/assets/home-backdrop.jpg` | 首屏背景图（构建后落为 `dist/assets/home-backdrop-<hash>.jpg`） |
| `frontend/scripts/check-syntax.mjs` | 跨平台语法校验：对 `src/**.js` 与 `vite.config.js` 逐个 `node --check`（Windows cmd 与 bash 行为一致，不依赖 shell 循环） |
| `frontend/vite.config.js` | `root`=frontend、`base: '/'`、`build.outDir='dist'`、`emptyOutDir`、`cssCodeSplit: false`、`assetsInlineLimit: 0`、产物命名 `assets/[name]-[hash].js\|css\|[extname]`；`server` 127.0.0.1:5173、`preview` 127.0.0.1:4173，两者都把 `/api` 与 `/openapi.json` 代理到 `MULTIJ_API_TARGET`（默认 `http://127.0.0.1:8787`，preview 还可用 `MULTIJ_PREVIEW_API_TARGET`），`changeOrigin: false`、`ws: false`、`timeout/proxyTimeout: 0`，并对 `text/event-stream` 关闭缓冲 |
| `frontend/.gitignore` | 忽略 `dist/`、`node_modules/` |
| `frontend/README.md` | 前端视角的使用、代理环境变量、常见自检清单 |

构建产物（`frontend/dist/`，git 忽略）：`index.html` + `assets/index-<hash>.js` + `assets/style-<hash>.css` + `assets/home-backdrop-<hash>.jpg`；产物内 `/src/*` 已被重写为 `/assets/*`，**不含 `/static/`**。

### 4.2 后端变化

| 文件 | 变化 |
| --- | --- |
| `src/multijagent/web/app.py` | 删除 `WEB_DIR`、`StaticFiles`/`FileResponse` 导入、`app.mount("/static", ...)`、`@app.get("/")`；API 路由、鉴权中间件、SSE、安全响应头均保持 |
| `src/multijagent/web/static/` | **目录已删除**（用 `git mv` 迁移到 `frontend/`） |
| `pyproject.toml` | 删除 `[tool.setuptools.package-data]`（原打包 `web/static/*`）与 coverage 的 `omit = ["*/web/static/*"]` |

### 4.3 部署与门禁变化

| 文件 | 变化 |
| --- | --- |
| `Dockerfile` | 三 stage：`frontend-build`(node:22-alpine, `npm ci`（无 lock 回退 `npm install`）+ `npm run build`) → `frontend`(nginx:1.27-alpine, 拷贝 `dist` 到 `/usr/share/nginx/html` + `deploy/nginx/frontend.conf`, EXPOSE 80, wget healthcheck) → `backend`(python:3.12-slim, 纯 API，**最后一个 stage 即默认 target**) |
| `deploy/nginx/frontend.conf` | 静态托管 + `try_files $uri $uri/ /index.html`；`/api/` 与 `/openapi.json` 反代到 `http://multijagent:8787`；`/assets/` 1 年 immutable、`= /index.html` no-store；安全头 nosniff / Referrer-Policy / X-Frame-Options |
| `docker-compose.yml` | 双服务：`multijagent`（`build.target: backend`，8787/8765，env 与命名卷不变）；`frontend`（`build.target: frontend`，**8080:80**，`depends_on: multijagent` healthy，`restart: unless-stopped`，wget healthcheck） |
| `.github/workflows/ci.yml` | `quality` job 去掉旧的 `node --check src/multijagent/web/static/**/*.js`，改为 `setup-node@v4`(node 22) + `npm ci`（无 lock 回退 `npm install`）+ `npm run check` + `npm run build` + dist 产物断言；`package` job 改为反向断言 wheel 只装 API |
| `scripts/verify.ps1` / `verify.sh` | 把旧的 `node --check src/multijagent/web/static/...` 循环替换为 `npm --prefix frontend install`（仅缺 `node_modules` 时）/ `npm run check` / `npm run build` + dist 产物断言；ruff / compileall / pytest 不变 |

---

## 5. 契约变更

### 5.1 破坏性变更清单（Breaking）

| # | 旧行为 | 新行为 | 影响与迁移 |
| --- | --- | --- | --- |
| B1 | `GET /` 返回 `index.html`（`text/html`） | **404** | 任何把 `http://host:8787/` 当控制台入口的脚本/书签/探针都要改为访问前端端口（5173 / 4173 / 8080） |
| B2 | `GET /static/*` 提供 `app.js`/`styles.css`/`index.html`/背景图 | **404** | 旧文档、旧截图脚本、外部书签失效；静态资源只能从 `frontend/dist`（或等价静态托管）取 |
| B3 | wheel 内含 `multijagent/web/static/*` | wheel **不含任何前端资源** | `pip install multi-jagent` 后只有 API/CLI；需要界面时必须部署 `frontend/` 产物 |
| B4 | 前端无构建步骤 | 必须先 `npm install && npm run build`（已提供 `package-lock.json`） | 本地/CI/镜像三条路径均已接入；`dist/` 不入库 |
| B5 | 单一服务单端口部署 | 部署单元变为两个：静态前端 + API（compose 8080 / 8787） | 只跑后端时没有任何页面，这是设计如此 |

**不变**（改造后仍然是正确用法，属于"看起来像坏了但不是"的部分）：

- SSE 端点路径仍是 **`GET /api/runs/{run_id}/events/stream`**（返回 `text/event-stream`，心跳 keep-alive，终态发 `event: stream_end`）。注意完整路径是 `/api/runs/{run_id}/events/stream`，不是 `/events`。
- 登录 Cookie 名仍是 **`multij_access`**（`HttpOnly`、`SameSite=strict`、`Path=/`），登录端点仍是 `POST /api/auth/login`。
- `MULTIJ_ACCESS_TOKEN` 开启时，除公开端点（`/api/health`、`/api/ready`、`/api/auth/login`、`/api/auth/status` 与用户模块公开端点）外，`/api/*` 仍需 Cookie 或 Bearer；`/api/users/*`、`/api/admin/users*` 由路由层自行鉴权。
- `MULTIJ_COOKIE_SECURE=true` 的 `Secure` 语义不变（HTTPS 下必须置 true）。

### 5.2 保持不变的 API 面

| 端点 | 说明 |
| --- | --- |
| `GET /api/health` | 健康检查，公开 |
| `GET /api/ready` | DB/provider/version 就绪探针，DB 异常 503，公开 |
| `GET /api/meta` | 安全配置、demo brief、角色定义、统计 |
| `GET /api/runs` / `POST /api/runs` / `GET /api/runs/{id}` | 运行列表/启动/详情 |
| `POST /api/runs/{id}/resume` / `/cancel` / `/stop` / `/followup` / `/export` | 运行控制与导出 |
| `GET /api/runs/{id}/events/stream` | SSE 实时事件流 |
| `GET /api/runs/{id}/files`、`GET /api/artifacts/{id}` | 工作区文件与产物内容 |
| `GET/POST /api/auth/*` | `status` / `login` / `logout` |
| `/api/users/*`、`/api/admin/users*` | 用户与权限模块（路由级鉴权） |
| `GET /api/docs`、`GET /openapi.json` | Swagger UI 与 OpenAPI schema |

> 契约测试 A 组额外加严了一条：**OpenAPI 里所有 path 都必须以 `/api/` 开头**，即不允许再出现 `/` 或 `/static/{path}`。

---

## 6. 关键设计点

### 6.1 Cookie 能继续工作：保持严格同源

- 前端全部使用**相对路径**（`fetch('/api/...')`、`new EventSource('/api/runs/<id>/events/stream?after=<n>')`），页面与接口始终同源。
- Vite 代理：`changeOrigin: false` —— 保留前端 Host，不把 Host 改写成后端地址；`SameSite=Strict` 的判定与 `Set-Cookie` 的 `Path=/` 都不受影响。
- nginx：`proxy_pass http://multijagent:8787;` **不带 URI**（原样透传、不重写路径），**不使用** `proxy_cookie_path` / `proxy_cookie_domain` 改写 Cookie，且 `proxy_redirect off`。
- HTTPS 部署时由 `MULTIJ_COOKIE_SECURE=true` 让后端下发 `Secure`；不要在 HTTP 下误开，否则浏览器不落地 Cookie。
- **拓扑约束**：如果哪天把前端挂到与 API 不同域名/端口（跨站），`SameSite=Strict` 会失效，必须改成同源网关，或重新设计 Cookie 策略。

### 6.2 SSE 穿透（不被代理缓冲）

- 后端：`StreamingResponse(media_type="text/event-stream")`，响应头带 `Cache-Control: no-cache, no-transform` 与 `X-Accel-Buffering: no`。
- Vite：`/api` 代理设置 `timeout: 0`、`proxyTimeout: 0`（长连接不超时）、`ws: false`（本项目只用 SSE），并在 `proxyRes` 中当 `content-type` 含 `text/event-stream` 时关闭缓冲、删除 `content-length`。
- nginx：`proxy_buffering off; proxy_cache off; gzip off; proxy_read_timeout 3600s;` + `proxy_http_version 1.1` + 空 `Connection` 头。
- 客户端侧：`curl -N` 关闭自身缓冲；前端保留 1.4s 轮询作为断线/代理不支持 SSE 的兜底。

### 6.3 静态资源缓存策略

| 路径 | 策略 | 原因 |
| --- | --- | --- |
| `/assets/*` | 1 年 + `immutable` | 文件名自带内容 hash，内容变则名字变，可安全长期缓存 |
| `= /index.html`（含 `/` 回落） | `no-cache, no-store, must-revalidate` | 保证发布后立刻拿到引用新 hash 的新壳 |
| `/api/*` | 后端统一 `Cache-Control: no-store`（SSE 自行覆盖为 no-cache/no-transform） | 数据面不缓存 |
| 安全头 | `X-Content-Type-Options: nosniff`、`Referrer-Policy`、`X-Frame-Options` | 与后端响应头策略一致；nginx 的 `add_header` 不继承，需在 location 内重复声明 |

### 6.4 hash 路由：不需要 history fallback

前端使用 hash 路由（`#/runs/...`），路径片段不会发到服务端，所以任意静态服务器只要能返回 `index.html` 与 `assets/` 即可工作。`deploy/nginx/frontend.conf` 里的 `try_files $uri $uri/ /index.html;` 只是兜底（未知路径回到应用壳），不是历史回退必需项。

---

## 7. 运行手册

> 下方 `npm` 命令在 Windows `cmd.exe`、PowerShell 与 bash 下均可执行；`curl` 命令在容器内/CI 的 bash 下执行，Windows 请用 `curl.exe` 或 PowerShell `Invoke-WebRequest`。

### 7.1 开发

**路径 1：前端 dev server + 后端 8787（推荐日常开发）**

```bat
rem 终端 1：后端（纯 API）
.\.venv\Scripts\python.exe -m multijagent dashboard --host 127.0.0.1 --port 8787
```

```bat
rem 终端 2：前端
cd frontend
npm install
npm run dev
```

浏览器访问 <http://127.0.0.1:5173>。`/api` 与 `/openapi.json` 由 Vite 同源代理到 8787。后端端口不是 8787 时：

```bat
set MULTIJ_API_TARGET=http://127.0.0.1:8791 && npm run dev
```

**路径 2：构建产物 + preview（贴近生产的本地验证）**

```bat
cd frontend
npm install
npm run build
npm run preview -- --port 4173
```

浏览器访问 <http://127.0.0.1:4173>（同样带 `/api` 代理，可用 `MULTIJ_PREVIEW_API_TARGET` 单独覆盖 preview 的后端地址）。

### 7.2 生产

**(a) 容器（推荐）**

```bash
docker compose build
docker compose up -d
```

- 前端：<http://127.0.0.1:8080>（nginx，`8080` → 容器 `80`）
- API 直连：<http://127.0.0.1:8787>
- 只起后端：`docker compose up -d multijagent`
- 停止：`docker compose down`（`-v` 同时删数据卷，慎用）

**(b) 不用容器：静态服务器 + 反向代理**

把 `frontend/dist` 整体交给已有 nginx / Caddy，并在同站点内把 `/api/` 与 `/openapi.json` 反代到后端 8787，配置要点与 `deploy/nginx/frontend.conf` 相同（`proxy_buffering off`、`proxy_redirect off`、不改写 `Set-Cookie`、`index.html` 不缓存、`/assets/` immutable）。任何满足"返回 `index.html` + `assets/` 并反代 `/api`"的静态服务器都可用；详细排障见 [deploy/README.md](../deploy/README.md)。

### 7.3 验证命令

```bash
# 后端 API（直连 8787）
curl -s http://127.0.0.1:8787/api/health
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8787/api/ready
curl -s http://127.0.0.1:8787/openapi.json

# 后端不再托管前端 —— 期望 404（这是新契约，不是故障）
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8787/
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8787/index.html
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8787/static/app.js

# 前端（经 nginx 8080，或 preview 4173）
curl -I http://127.0.0.1:8080/
curl -s http://127.0.0.1:8080/openapi.json
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8080/api/health
```

SSE 与登录 Cookie 的手工验证（含 `Set-Cookie: multij_access=...; HttpOnly; SameSite=strict` 的期望输出、`cookies.txt` 用完即删）见 [deploy/README.md](../deploy/README.md) 第 4 节，此处不重复。

---

## 8. 测试与门禁

### 8.1 新增契约测试 `tests/test_frontend_backend_separation.py`

按 A–E 五组组织（只读断言，不执行 npm/docker）：

| 组 | 覆盖内容 |
| --- | --- |
| **A 后端不再托管前端** | `GET /`、`/index.html`、`/static/*`（app.js / styles.css / index.html）全部 404；API 契约（`/api/health` status=ok、`/api/ready` 200、`/api/meta`、`/api/docs`、`/openapi.json`）；OpenAPI paths 只含 `/api/*` |
| **B 后端源码/包不含前端资源** | `src/multijagent/web/static` 不存在；`app.py` 不含 `StaticFiles` / `FileResponse` / `WEB_DIR` / `index.html`；`pyproject.toml` 不含 `web/static` |
| **C 前端工程契约** | `package.json`（scripts/devDependencies）、`vite.config.js`（代理、`MULTIJ_API_TARGET`、`changeOrigin`、`preview`）、`index.html`（`id="app"`、`/src/main.js`、`type="module"`、无 `/static/`、无外链）、`main.js` 导入顺序；**原有前端安全与可访问性断言完整迁移到 `frontend/src/app.js` / `frontend/src/styles.css`**：`escapeHtml`、`sandbox=""`、`renderMarkdown`、无 `eval`/`new Function`、无 CDN 外链、`:focus-visible`、`@media (max-width: 680px)`、`prefers-reduced-motion`、`.artifact-drawer` 等 |
| **D 构建产物契约** | `frontend/dist/index.html` 引用带 hash 的 `/assets/*.js\|css`、无 `/static/`、无 `/src/`，且 `dist/assets` 下 js / css / `home-backdrop*.jpg` 产物真实存在（**`dist/` 未构建时该组 skip**） |
| **E 运行时链路** | SSE 端点 `/api/runs/{id}/events/stream` 返回 `text/event-stream`；Cookie 登录链路（`multij_access`，`HttpOnly`、`SameSite=strict`，带 Cookie 可访问受保护 API，登出后回 401），且登录前后 `/`、`/static/app.js` 始终 404 |

同步更新的既有测试：

- `tests/test_gates_and_web.py`：原 `test_dashboard_assets_are_self_contained_and_safe` → `test_api_contract_is_intact`（只断言 API 契约：`/api/health`、`/api/ready`、`/api/meta`、`/api/docs`、`/openapi.json`）。
- `tests/test_v2_features.py::test_optional_access_token_protects_api_and_supports_login_cookie`：`/` 与 `/static/app.js` 的断言改为 404。

### 8.2 CI 变化（`.github/workflows/ci.yml`）

- `quality` job：删除 `node --check src/multijagent/web/static/**/*.js`；新增 `actions/setup-node@v4`（node 22）→ `npm ci`（无 lock 回退 `npm install`，`cache` 仅在 lock 存在时启用）→ `npm run check` → `npm run build` → dist 产物断言（含 `id="app"`、不含 `/static/`、不含 `/src/`、hash 资源文件真实存在、存在 `home-backdrop*.jpg`）。
- `package` job：改为"Verify wheel ships API only"——反向断言 wheel 不含 `web/static` 且不含 `index.html`、`create_app()` 可导入、路由表里不含 `/` 但含 `/api/health`。

### 8.3 本地校验脚本

`scripts/verify.ps1`（Windows，纯 ASCII）与 `scripts/verify.sh`（bash）顺序执行：

```text
ruff check src tests
→ python -m compileall -q src
→ npm --prefix frontend install（仅当前端 node_modules 缺失）
→ npm --prefix frontend run check
→ npm --prefix frontend run build
→ dist 产物断言（id="app"、无 /static/、无 /src/、hash 资源存在、js/css/home-backdrop 非空）
→ python -m pytest tests -q
```

---

## 9. 迁移映射表（旧路径 → 新路径）

`git mv` 保留了文件历史（`git log --follow frontend/src/app.js` 可追到旧路径）。

| 旧路径 | 新路径 | 说明 |
| --- | --- | --- |
| `src/multijagent/web/static/index.html` | `frontend/index.html` | 外壳；脚本引用从 5 个 `<script defer src="/static/js/*.js">` 改为 `<script type="module" src="/src/main.js">`，样式引用改为 `/src/styles.css` |
| `src/multijagent/web/static/app.js` | `frontend/src/app.js` | 内容基本不变（仍是 IIFE + `window.MJ`） |
| `src/multijagent/web/static/styles.css` | `frontend/src/styles.css` | 背景图从 `/static/assets/home-backdrop.jpg`（类绝对路径）改为相对 `./assets/home-backdrop.jpg`，由 Vite 重写为 `assets/home-backdrop-<hash>.jpg` |
| `src/multijagent/web/static/js/constants.js` | `frontend/src/js/constants.js` | 同上，通过 `main.js` 导入 |
| `src/multijagent/web/static/js/inspector.js` | `frontend/src/js/inspector.js` | 同上 |
| `src/multijagent/web/static/js/views_workspace.js` | `frontend/src/js/views_workspace.js` | 同上 |
| `src/multijagent/web/static/js/users.js` | `frontend/src/js/users.js` | 同上 |
| `src/multijagent/web/static/assets/home-backdrop.jpg` | `frontend/src/assets/home-backdrop.jpg` | 构建后 `dist/assets/home-backdrop-<hash>.jpg` |
| （无） | `frontend/package.json`、`package-lock.json`、`vite.config.js`、`scripts/check-syntax.mjs`、`.gitignore`、`README.md` | 新增工程文件 |
| `app.mount("/static", StaticFiles(...))` + `@app.get("/")` | 已删除 | 后端不再提供任何页面 |

> 提醒：本文映射的是 **Multi-JAgent 自身**的前端。Multi-JAgent 生成的"目标项目"仍按 `app/static/{index.html,styles.css,app.js}` 交付，相关文档段落保持不变。

---

## 10. 回滚方案（简述）

如需退回"后端同源托管静态前端"的旧形态（仅在紧急情况下推荐）：

1. `src/multijagent/web/app.py`：恢复 `WEB_DIR = Path(__file__).parent / "static"`，重新 `app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")` 与 `@app.get("/")` 返回 `FileResponse(WEB_DIR / "index.html")`。
2. 把前端资产放回包内：`frontend/index.html` → `src/multijagent/web/static/index.html`（脚本引用改回 5 个 `<script defer src="/static/js/*.js">` + `/static/styles.css`），`frontend/src/{app.js,js/*.js,styles.css}` → `src/multijagent/web/static/` 对应位置，`frontend/src/assets/home-backdrop.jpg` → `static/assets/`，并把 `styles.css` 的背景图路径改回 `/static/assets/...`。
3. `pyproject.toml`：恢复 `[tool.setuptools.package-data]` 的 `web/static/*`（含 `static/*/*`）与 coverage 的 `omit = ["*/web/static/*"]`。
4. 回滚对应测试与门禁：`tests/test_frontend_backend_separation.py` 的 A/B 组、`tests/test_v2_features.py` 的 404 断言、`tests/test_gates_and_web.py::test_api_contract_is_intact`、CI 的 dist 断言与 wheel 反向断言都要一并回退，否则门禁必然失败。
5. 容器侧：`docker-compose.yml` 去掉 `frontend` 服务（或让它仅做静态托管而不再需要的反代），`Dockerfile` 的 `frontend`/`frontend-build` stage 可保留但不再被 compose 引用。

---

## 11. 残留风险与后续建议

**尚未验证（如实记录，不夸大）**

1. **`nginx -t` 未在容器内执行**：`deploy/nginx/frontend.conf` 是手写并按语法规范审阅的，但尚未在 `nginx:1.27-alpine` 里跑过真实语法校验。建议首次构建 `frontend` 镜像后执行 `docker run --rm -v <conf>:/etc/nginx/conf.d/default.conf nginx:1.27-alpine nginx -t`，或直接看 `docker compose logs frontend`。
2. **`docker build` 未真实执行**：本次改造环境中 Docker daemon 不可用，三 stage 镜像（尤其是 `npm ci` 能否在 node:22-alpine 内成功）只经过静态审阅。CI 与首个可用 Docker 环境必须补跑 `docker compose build`。
3. **SSE 与 Cookie 的 nginx 路径未经真机验证**：`proxy_buffering off` / `proxy_redirect off` / 不改写 `Set-Cookie` 的行为，目前只有契约测试与 Vite 侧的配置断言，尚无"经 nginx 真实转发后的 SSE 逐条到达 + `multij_access` 落地"的实测证据。
4. **`frontend/dist` 当前未入库（已 gitignore）**：在未执行 `npm run build` 的检出里，契约测试 D 组会 skip。CI 与 `scripts/verify.*` 已把"构建 + 断言"串在 pytest 之前，因此门禁不依赖 skip 行为。
5. **`vite.config.js` 的代理配置是静态文本断言**：`changeOrigin: false`、`timeout: 0`、`preview` 代理等只有字符串存在性检查，无法证明真实代理行为正确；需要靠人工/浏览器联调。
6. **`frontend/.gitignore` 与根 `.gitignore` 需保持一致**：`dist/`、`node_modules/` 都在忽略范围内，若将来放宽，注意不要把构建产物提交入库。

**结构性后续建议**

7. **前端仍是经典 IIFE，未 ES 模块化**：`app.js` 是一个约 132KB 的单文件，5 个模块只通过 `window.MJ` 共享状态。Vite 目前只承担"打包 + hash + dev server"的角色。后续若要做真正的按需拆分/类型检查，需要先把 IIFE 改成 ES module 并显式 import/export —— 这是一次独立的重构，不属于本次迁移。
8. **前端尚无单元测试**：当前前端质量靠 `npm run check`（语法）、dist 产物断言、契约测试里的源码文本断言，以及人工浏览器走查保证。可以引入 `vitest` 对纯函数（`escapeHtml`、格式化、路由解析）做单测，但会引入第二份 JS 依赖树，需要权衡。
9. **无 CSP**：`index.html` 目前有内联主题初始化脚本，因此无法直接上严格 CSP；若要加 CSP，需把该内联脚本外移或使用 hash/nonce（nginx 侧 `add_header Content-Security-Policy`）。
10. **跨站拓扑不受支持**：任何把前端与 API 分到不同域名/端口的部署都会破坏 `SameSite=Strict` Cookie 与同源假设，需要重新设计（见 6.1）。这一点应写进部署评审清单。
11. **`examples/` 目录刻意保留旧描述**：`examples/` 是历史运行记录（含旧 `app/static/*` 描述），本次不回改，属于审计证据。

---

## 验证记录

本机（Windows / Python 3.11 `.venv` / Node 22）实测摘要。涉及 Vite 构建产物一律写成通配形式（如 `dist/assets/index-[hash].js`、`dist/assets/style-[hash].css`，命名规则见 `frontend/vite.config.js` 的 `assetFileNames: 'assets/[name]-[hash][extname]'` / `entryFileNames: 'assets/[name]-[hash].js'`），本文档不记录任何写死的 hash 文件名。

### 1. 静态配置校验

- `docker-compose.yml`：顶层键只有 `services` 与 `volumes`。
- `multijagent` 服务：`build.target: backend`，暴露 `8787:8787` 与 `8765:8765`，带 `healthcheck`（`urllib.request.urlopen('http://127.0.0.1:8787/api/health')`）。
- `frontend` 服务：`build.target: frontend`，端口映射 `8080:80`，`depends_on: multijagent: condition: service_healthy`。
- `.github/workflows/ci.yml`：jobs 为 `quality`（10 steps：checkout → setup-python → pip install → ruff → setup-node → npm install → `npm run check` → `npm run build` → dist 产物断言 → `pytest`）与 `package`（3 steps：checkout → setup-python → 构建 wheel 并在隔离环境断言"后端只出 API"）。
- `Dockerfile` 的 stage 为 `frontend-build` / `frontend` / `backend`，compose 中两个 `target` 都能在 Dockerfile 中一一对上；最后一个 stage 是 `backend`，单独 `docker build .` 行为不变。
- `deploy/nginx/frontend.conf` 存在且被 Dockerfile `COPY deploy/nginx/frontend.conf /etc/nginx/conf.d/default.conf` 引入；反代目标指向 `multijagent:8787`（`proxy_pass http://multijagent:8787;`，不带 URI 部分，不做路径重写）；`root /usr/share/nginx/html;` 与 `COPY --from=frontend-build /app/frontend/dist /usr/share/nginx/html` 匹配；`location /api/` 内含 `proxy_buffering off`、`gzip off`，`location /` 内含 `try_files $uri $uri/ /index.html`（SSE 不缓冲 + SPA fallback）。

### 2. 容器工具链

- `docker --version` → 28.1.1；`docker compose version` → v2.35.1-desktop.1。
- `docker compose config -q` → **退出码 0**（compose 文件语法与变量插值合法）。
- `docker info` 失败：`DockerDesktopLinuxEngine` 命名管道不存在，Docker daemon 未启动。

### 3. 后端 8787 实测

- `GET /api/health` → 200；`GET /api/ready` → 200；`GET /api/auth/status` → 200，body 为 `{"required":false,"authenticated":true}`；`GET /openapi.json` → 200。
- `/openapi.json` 列出 60 条 path，全部以 `/api/` 开头，**没有** `/`。
- `GET /`、`GET /index.html`、`GET /static/app.js` → 均 **404**（后端不再托管页面，属预期行为）。

### 4. 前端经代理实测（Vite preview + 代理端口 5180）

- 本机 4173 被系统拒绝监听（EACCES），实测改用 `--port 5180`；默认配置仍是 4173，换机器/换端口不影响架构结论。
- `GET /` → 200 且返回 `index.html`（含 `id="app"`，**不含** `/static/` 与 `/src/` 引用）；页面引用的构建产物 JS/CSS（`dist/assets/*-[hash].js|css`）均 200。
- 经代理访问 `/api/health`、`/api/ready`、`/api/auth/status`、`/openapi.json` → 均 200；`/api/runs` → 200 且返回 JSON 数组。
- `GET /index.html` → 200、`GET /static/app.js` → 200（后者由 SPA fallback 回落到 `index.html`，不是旧静态资源）。

### 5. SSE（不缓冲验证）

- `GET /api/runs/{run_id}/events/stream` 直连 8787 与经 5180 代理 → 均 200。
- 两端响应头一致：`content-type: text/event-stream; charset=utf-8`、`cache-control: no-cache, no-transform`、`x-accel-buffering: no`、`transfer-encoding: chunked`。
- 两端口均能实时读到 `event: live_delta`，且两个连接的 `seq` 起点不同 → 代理层未做整包缓冲（否则不会各自从不同位置开始流式到达）。

### 6. 鉴权

- 当前环境 `MULTIJ_ACCESS_TOKEN` 未设置：`POST /api/auth/login` → 200，`{"ok":true,"required":false}`，且响应**没有** `Set-Cookie`（符合"未开启鉴权"的预期）。
- 401（缺少/错误 token）与 `multij_access` Cookie 下发链路目前由 `tests/test_frontend_backend_separation.py` 的 E 组单测覆盖，**未做开启态实机验证**。

### 7. 用户复跑

- `scripts/verify.ps1` → exit 0。
- 全量 pytest → **126 passed, 2 skipped**。

### 8. 未验证与剩余风险

1. **Docker daemon 未启动** → 未执行 `docker build`、`docker compose up`、`nginx -t`；镜像构建、nginx 配置语法与容器间 `multijagent:8787` 解析都还没有实机证据。
2. **CI 未在 GitHub 远端执行**，包括 `setup-node` 的 `cache: ${{ hashFiles('frontend/package-lock.json') != '' && 'npm' || '' }}` 表达式行为。
3. **鉴权开启态 401 未实机验证**（仅单测覆盖）。
4. **SSE 只在 Vite 代理路径下验证**，未在 nginx `proxy_buffering off` 路径下复测（两者结论不可互相替代）。
