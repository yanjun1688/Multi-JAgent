# Multi-JAgent 前端（Vite 独立工程）

Multi-JAgent 的界面层。**已与后端彻底分离**：后端 `src/multijagent/web/` 只提供 `/api/*` 与
`/openapi.json`，不再托管任何页面或静态资源；本目录是唯一的前端来源，由 Vite 构建为 `dist/`
静态产物，通过**同源反向代理**对接 FastAPI 后端。

- 技术栈：原生 JS（ES module）+ 原生 CSS，无框架运行时；构建工具仅 `vite ^7`（devDependency）。
- 运行时依赖：Node.js 22（`node -v` / `npm -v` 需可用）。
- 产物不入库：`dist/`、`node_modules/` 均在 `frontend/.gitignore` 中忽略，按需构建。

> **重要预期行为**：后端 `GET /` 与 `GET /static/*` 现在返回 **404 是正常的**。
> 页面只由本工程（Vite dev/preview 或 nginx）提供。用 `curl http://127.0.0.1:8787/` 看到 404
> 不代表部署失败，请改访问前端端口（开发 5173 / 预览 4173 / 容器 8080）。

---

## 1. 目录结构

```
frontend/
├─ index.html                  # 应用壳：<div id="app"> 挂载点、首屏 boot 占位、主题预置脚本
├─ package.json                # type: module；scripts: dev / build / preview / check
├─ package-lock.json           # 依赖锁定（Dockerfile 有 lock 时走 npm ci）
├─ vite.config.js              # root=frontend；dev/preview 同源代理 /api 与 /openapi.json
├─ scripts/
│  └─ check-syntax.mjs         # 跨平台语法校验：对 src/**.js 与 vite.config.js 逐个 node --check
├─ src/
│  ├─ main.js                  # 唯一入口（ES module）
│  ├─ app.js                   # 应用主逻辑（路由、状态、视图渲染、API/SSE 调用）
│  ├─ js/
│  │  ├─ constants.js          # 常量、主题/文案、共享枚举
│  │  ├─ inspector.js          # 执行轨迹 / 事件检查器
│  │  ├─ views_workspace.js    # 工作区视图（文件、checkpoint、git、规则）
│  │  └─ users.js              # 用户与权限管理视图
│  ├─ styles.css               # 全部样式（黑白极简 + 日/夜主题，经 CSS 变量切换）
│  └─ assets/
│     └─ home-backdrop.jpg     # 首屏背景图（构建后落到 dist/assets/home-backdrop-<hash>.jpg）
└─ dist/                       # 构建产物（git 忽略）：index.html + assets/{js,css,jpg}
```

### 模块加载顺序（不要随意调整）

`src/main.js` 只做副作用导入，顺序严格等于改造前 `index.html` 中 5 个 `<script defer>` 的顺序：

```
constants → inspector → views_workspace → users → app
```

这 5 个文件都是 IIFE，彼此只通过 `window.MJ` 共享状态，没有顶层声明；ES module 的 `import`
按书写顺序同步求值，因此挂载顺序与改造前完全一致。新增模块文件时，请保持 IIFE 写法并在
`main.js` 里追加到正确位置（同时确认 `npm run check` 通过）。

---

## 2. 常用命令

在 `frontend/` 目录下执行：

| 命令 | 作用 |
| --- | --- |
| `npm install` | 安装依赖（仅 `vite`；已有 `node_modules` 可跳过） |
| `npm run dev` | 开发服务器：<http://127.0.0.1:5173>，热更新；`/api`、`/openapi.json` 代理到后端 |
| `npm run build` | 生产构建，产物输出到 `dist/`（`emptyOutDir`，会先清空旧产物） |
| `npm run preview` | 本地预览**构建产物**：<http://127.0.0.1:4173>，同样带 `/api` 代理 |
| `npm run check` | 语法校验：对 `src/**.js` 与 `vite.config.js` 逐个 `node --check` |

> `npm run check` 用 Node 脚本实现循环，因此在 Windows `cmd.exe` 与 bash 下行为一致，不依赖 shell 循环。

构建产物约定（`vite.config.js` 固定）：

```
dist/index.html                                   # 含 <div id="app">；不缓存，见 deploy/nginx/frontend.conf
dist/assets/index-<hash>.js                       # 页面与业务代码（~190 kB，单 chunk）
dist/assets/style-<hash>.css                      # 样式（cssCodeSplit: false，单文件）
dist/assets/home-backdrop-<hash>.jpg              # 背景图（assetsInlineLimit: 0，不内联）
```

构建后 `dist/index.html` 里应只出现 `/assets/...` 引用，**不得**出现 `/static/` 或 `/src/`；
`scripts/verify.ps1` / `scripts/verify.sh` 会自动断言这一点。

---

## 3. 后端地址（代理目标）

开发与预览都由 Vite 做**同源代理**，浏览器始终只访问前端这一个源，接口请求发到相对路径
`/api/...` 与 `/openapi.json`，由 Vite 转发给后端：

| 环境变量 | 生效范围 | 默认值 |
| --- | --- | --- |
| `MULTIJ_API_TARGET` | `npm run dev` 与 `npm run preview` | `http://127.0.0.1:8787` |
| `MULTIJ_PREVIEW_API_TARGET` | 仅 `npm run preview`（优先级高于 `MULTIJ_API_TARGET`） | 未设置时回退到 `MULTIJ_API_TARGET` |

Windows `cmd.exe` 示例（临时把后端指到 8791）：

```bat
set MULTIJ_API_TARGET=http://127.0.0.1:8791 && npm run dev
```

PowerShell 示例：

```powershell
$env:MULTIJ_API_TARGET = "http://127.0.0.1:8791"; npm run dev
```

只需影响 `preview` 时用 `MULTIJ_PREVIEW_API_TARGET`：

```bat
set MULTIJ_PREVIEW_API_TARGET=http://127.0.0.1:8791 && npm run preview
```

先启动后端（任选其一，见仓库根 `README.md`）：

```bat
py -3.11 -m multijagent dashboard --host 127.0.0.1 --port 8787
```

---

## 4. 生产部署（两条实际可执行路径）

### (a) 容器（推荐）

仓库根目录已提供三 stage `Dockerfile`（`frontend-build` → `frontend` → `backend`）与双服务
`docker-compose.yml`：

```bash
docker compose build
docker compose up -d
```

浏览器访问 <http://127.0.0.1:8080>。

- `frontend` 镜像 = `nginx:1.27-alpine`，静态托管 `/usr/share/nginx/html`（由 `frontend-build`
  阶段 `npm run build` 产出的 `dist/`），并把 `/api/` 与 `/openapi.json` 原样反代到
  `http://multijagent:8787`（同一 Docker 网络内的服务名）。
- 配置文件：`deploy/nginx/frontend.conf`。运维与排障细节见 [`../deploy/README.md`](../deploy/README.md)。
- 停止：`docker compose down`（加 `-v` 同时清理数据卷）。

### (b) 本地（不用容器）

后端跑在 8787，前端用 `vite preview` 托管真实构建产物并反代 `/api`：

```bat
rem 终端 1：后端
multijagent dashboard --host 127.0.0.1 --port 8787
```

```bat
rem 终端 2：前端
cd frontend
npm install
npm run build
npm run preview -- --port 4173
```

浏览器访问 <http://127.0.0.1:4173>。

> 说明：`vite preview` 只用于本地/内网验证；面向公网的部署请用方案 (a) 的 nginx，或把
> `frontend/dist` 交给任意静态服务器（nginx / Caddy）并自行把 `/api`、`/openapi.json`
> 反代到 8787，写法可直接复用 `deploy/nginx/frontend.conf`。

---

## 5. 为什么 Cookie 与 SSE 能正常工作

前端全程使用**相对路径**（`fetch('/api/...')`、`new EventSource('/api/runs/<id>/events/stream?after=<n>')`），
因此页面与接口始终同源 —— 开发/预览靠 Vite 代理，生产靠 nginx 反代。这一点决定了下面两条链路成立：

**登录 Cookie**（`POST /api/auth/login`，body `{"token": "<MULTIJ_ACCESS_TOKEN>"}`）

- 后端下发 `Set-Cookie: multij_access=<token>; HttpOnly; SameSite=Strict; Path=/; Max-Age=604800`。
- 浏览器只看到一个源（5173 / 4173 / 8080），`/api/*` 由同一个源转发到后端，所以 `SameSite=Strict`
  完全成立，Cookie 会随每个 `/api/*` 请求自动带上；`HttpOnly` 使其对页面 JS 不可见。
- 代理层刻意**保持同源语义**：`changeOrigin: false`（保留 Host，不把 Host 改写成后端地址）；
  nginx 侧 `proxy_pass http://multijagent:8787;` 不带 URI、不改写 `Set-Cookie`
  （不使用 `proxy_cookie_path/domain`）、`proxy_redirect off`，后端的 `Path=/` 原样回到浏览器。
- 若哪天把前端挂到与 API 不同的站点（不同域名/端口），`SameSite=Strict` 会失效，必须改成同源网关
  或调整 Cookie 策略 —— 请勿在跨站拓扑下直接照搬本配置。

**SSE（实时事件流）**

- 端点真实路径：`GET /api/runs/{run_id}/events/stream`（返回 `text/event-stream`，
  后端同时下发 `Cache-Control: no-cache, no-transform` 与 `X-Accel-Buffering: no`）。
- Vite 代理：对 `/api` 设置 `timeout: 0`、`proxyTimeout: 0`（长连接不超时），`ws: false`
  （本项目只用 SSE，不需 WebSocket 升级），并在 `proxyRes` 中为 `text/event-stream` 关闭缓冲、
  删除 `content-length`。
- nginx：`location /api/` 里 `proxy_buffering off; proxy_cache off; gzip off;`
  `proxy_read_timeout 3600s;`，`proxy_http_version 1.1` + 空 `Connection` 头。
- 结果是事件逐条送达浏览器，不会卡在代理缓冲区里等待 flush。

---

## 6. 路由与静态托管

- 前端使用 **hash 路由**（`#/runs/...` 之类），路径不会发到服务端，所以**不需要 history fallback**：
  任意静态服务器只要能返回 `index.html` 与 `assets/` 即可。
  （`deploy/nginx/frontend.conf` 里的 `try_files $uri $uri/ /index.html;` 只是兜底，不是必需。）
- 缓存策略请区分：`index.html` 不缓存（发布后立即拿到新壳），`/assets/*` 带 hash 可长期 immutable 缓存。

---

## 7. 改动前端后的自检清单

1. `npm run check` —— 语法校验通过（当前为 7 个文件：`src/main.js`、`src/app.js`、`src/js/*.js` ×4、`vite.config.js`）。
2. `npm run build` —— 构建成功，`dist/index.html` 含 `id="app"` 且只引用 `/assets/...`。
3. 仓库根执行 `.\scripts\verify.ps1`（Windows）或 `bash scripts/verify.sh`（Linux/macOS）：
   依次跑 ruff → compileall → 前端 check+build+dist 断言 → pytest。
4. 需要真实浏览器/接口联调时，按第 3、4 节启动后端与前端后手工验证登录与 SSE。
