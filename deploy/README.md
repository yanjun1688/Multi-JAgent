# Multi-JAgent 部署手册（运维视角）

本目录承载**部署侧**配置与运行手册。前端与后端已彻底分离：前端是顶层 `frontend/` 独立工程
（Vite 构建为 `dist/`），后端 `src/multijagent/web/` 只提供 `/api/*` 与 `/openapi.json`，
**不再托管页面**（`GET /`、`GET /static/*` 返回 404 属预期）。

- `deploy/nginx/frontend.conf` —— 前端镜像内的 nginx 站点配置（静态托管 + 同源反代）。
- `Dockerfile`（仓库根） —— 三 stage：`frontend-build`（node:22-alpine）→ `frontend`
  （nginx:1.27-alpine）→ `backend`（python:3.12-slim，最后一个 stage 即默认 target）。
- `docker-compose.yml`（仓库根） —— 双服务：`multijagent`（8787 / 8765）+ `frontend`（8080→80）。

---

## 1. 拓扑

```
                    ┌──────────────────────────────┐
                    │  浏览器（唯一入口的源）      │
                    │  http://<host>:8080/         │
                    └───────────────┬──────────────┘
                                    │  同一个源，无跨域
                       ┌────────────▼─────────────┐
                       │  frontend 容器            │
                       │  nginx:1.27-alpine        │
                       │  宿主 8080 → 容器 80      │
                       │                          │
                       │  /            → /usr/share/nginx/html  (dist/)
                       │  /assets/*    → 同上，immutable 长缓存
                       │  /index.html  → 同上，不缓存
                       │  /api/        ─┐
                       │  /openapi.json ─┤ 原样透传（不重写 URI，不改 Set-Cookie）
                       └────────────────┼─────────┘
                                        │  http://multijagent:8787（compose 内部 DNS）
                       ┌────────────────▼─────────┐
                       │  multijagent 容器         │
                       │  FastAPI + uvicorn        │
                       │  宿主 8787 → 容器 8787    │  ← /api/*（含 SSE）
                       │  宿主 8765 → 容器 8765    │  ← deploy 服务
                       │  GET / 、/static/* → 404  │  ← 预期行为，不是故障
                       └──────────────────────────┘
```

静态资源构建链：`frontend/` → `frontend-build` stage（`npm ci`/`npm install` + `npm run build`）
→ `/app/frontend/dist` → `COPY --from=frontend-build` 到 `frontend` 镜像的
`/usr/share/nginx/html`。

---

## 2. 启动与停止

### 路径 A：容器（推荐）

```bash
# 在仓库根目录
docker compose build                 # 构建两个镜像：multijagent（backend target）+ multijagent-frontend（frontend target）
docker compose up -d                 # frontend 依赖 multijagent 的 healthcheck，随后才启动 nginx
docker compose ps                    # 两个服务都应为 healthy / running
docker compose logs -f frontend      # 查看 nginx 访问/错误日志
docker compose logs -f multijagent   # 查看 API 日志
```

访问 <http://127.0.0.1:8080>；API 也可直连 <http://127.0.0.1:8787>。

停止 / 清理：

```bash
docker compose down                  # 停止并删除容器（保留数据卷）
docker compose down -v               # 额外删除数据卷 multijagent-data / multijagent-runs（会丢数据，慎用）
```

> 只需要 API 时也可以单独起后端：`docker compose up -d multijagent`。
> 只想构建默认后端镜像（与改造前一致的行为）：`docker build -t multi-jagent:1.0.0 .`
> （Dockerfile 最后一个 stage 是 `backend`）。

### 路径 B：本地进程（不用容器）

```bat
rem 终端 1：后端（PowerShell / cmd 均可）
multijagent dashboard --host 127.0.0.1 --port 8787
```

```bat
rem 终端 2：前端（托管真实构建产物并反代 /api）
cd frontend
npm install
npm run build
npm run preview -- --port 4173
```

访问 <http://127.0.0.1:4173>。用完在各自终端 `Ctrl+C` 停止。
（若后端端口不是 8787，先 `set MULTIJ_API_TARGET=http://127.0.0.1:<port>` 再 `npm run preview`。）

### 路径 C：任意静态服务器 + 反代

把 `frontend/dist` 整体交给已有的 nginx / Caddy，并对 `/api/` 与 `/openapi.json` 反代到
后端 8787，其余配置要点与 `deploy/nginx/frontend.conf` 相同（`proxy_buffering off`、
`proxy_redirect off`、不改写 `Set-Cookie`、`index.html` 不缓存、`/assets/` immutable）。

---

## 3. 健康检查

```bash
# 后端直连
curl http://127.0.0.1:8787/api/health          # {"status":"ok","service":"multijagent","version":"..."}
curl http://127.0.0.1:8787/api/ready           # 200 + database:"ok"；DB 异常时 503 + status:"degraded"

# 经前端代理（8080）
curl -I http://127.0.0.1:8080/                 # 200，Content-Type: text/html
curl -s http://127.0.0.1:8080/openapi.json     # 与直连 8787 得到同一份 OpenAPI 文档
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8080/api/health   # 200
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8787/            # 404 ← 预期
```

**`GET /` 的归属**：`http://127.0.0.1:8080/` 由 nginx 返回 `index.html`（200）；
`http://127.0.0.1:8787/` 由 FastAPI 返回 404 —— 后端不再托管前端，这是设计如此。
`/api/health`、`/api/ready` 是公开端点（即使设置了 `MULTIJ_ACCESS_TOKEN` 也无需登录），可直接用于探活。

容器自带 healthcheck：`multijagent` 探 `/api/health`，`frontend` 探 `http://127.0.0.1/`，
间隔 30s、超时 4s、重试 3 次；`frontend` 通过 `depends_on: condition: service_healthy`
等待后端健康后再启动。

---

## 4. 手工验证 SSE 与登录 Cookie

以下占位符请替换为实际值，**不要把真实 token 写进脚本或提交进仓库**。

### 4.1 SSE 事件流

`<run_id>` 用真实运行 ID（可先 `curl http://127.0.0.1:8080/api/runs?limit=1` 取一个）：

```bash
curl -N http://127.0.0.1:8080/api/runs/<run_id>/events/stream
# 需要鉴权时（open 模式下不需要）：
curl -N -H "Authorization: Bearer <MULTIJ_ACCESS_TOKEN>" \
     http://127.0.0.1:8080/api/runs/<run_id>/events/stream
```

期望：响应头 `Content-Type: text/event-stream`，事件按 `id: <n>` / `data: <json>` 逐条**立即**打印
（`-N` 关闭 curl 自身缓冲）。若一直空白不打印，见第 6 节排障。

### 4.2 登录 Cookie（`multij_access`）

```bash
curl -i -c cookies.txt -X POST -H "Content-Type: application/json" \
     -d "{\"token\":\"<MULTIJ_ACCESS_TOKEN>\"}" \
     http://127.0.0.1:8080/api/auth/login
```

期望响应头包含：

```
Set-Cookie: multij_access=<...>; HttpOnly; Max-Age=604800; Path=/; SameSite=strict
```

随后带上 Cookie 调受保护接口：

```bash
curl -b cookies.txt http://127.0.0.1:8080/api/meta
curl -b cookies.txt http://127.0.0.1:8080/api/auth/status
```

期望 `200`。`cookies.txt` 含明文凭据，验证完请删除，且不要入库（`.gitignore` 未覆盖它，请勿提交）。

> 若 `MULTIJ_ACCESS_TOKEN` 留空（默认），服务处于 open 模式：不校验令牌、`/api/auth/login`
> 直接返回 `{"ok":true,"required":false}` 且不下发 Cookie，所有 `/api/*` 免登录可访问。

相关环境变量：`MULTIJ_ACCESS_TOKEN`（空 = open 模式）、`MULTIJ_COOKIE_SECURE`（默认 `false`，
HTTPS 部署时必须设为 `true`）、`MULTIJ_HOST` / `MULTIJ_PORT`（默认 8787）、`MULTIJ_HOME`。

---

## 5. 缓存与响应头约定

| 路径 | 缓存策略 | 说明 |
| --- | --- | --- |
| `/index.html`（以及 `/` 回落到的 index） | `Cache-Control: no-cache, no-store, must-revalidate` | 保证发布后立刻拿到引用新 hash 的新壳 |
| `/assets/*` | `expires 1y` + `Cache-Control: public, immutable` | 文件名带内容 hash，可安全长期缓存 |
| `/api/*` | 后端 `/api/` 响应统一 `Cache-Control: no-store` | 数据面不缓存；SSE 另有 `no-cache, no-transform` |
| 安全响应头 | `X-Content-Type-Options: nosniff`、`Referrer-Policy: same-origin`、`X-Frame-Options: SAMEORIGIN` | nginx `location` 内若写了 `add_header` 需重复声明（nginx 不继承） |

---

## 6. 故障排查

| 现象 | 可能原因 | 处理 |
| --- | --- | --- |
| `http://host:8080/` 返回 **404** | `dist/` 没进镜像（`frontend-build` 构建失败或产物路径变了），或 nginx `root` 指错 | `docker compose logs frontend` 看 nginx error log；`docker run --rm --entrypoint ls multi-jagent-frontend:1.0.0 -l /usr/share/nginx/html` 确认有 `index.html` 与 `assets/`；核对 `deploy/nginx/frontend.conf` 的 `root /usr/share/nginx/html;` |
| 8080 返回 **403 Forbidden** | `root` 目录权限/属主异常，或 `index.html` 缺失导致 nginx 尝试列目录被拒 | 同上检查镜像内文件与权限（nginx worker 需可读）；确认 `index index.html;` 存在 |
| 页面能开但静态资源 **404** | `dist/index.html` 引用的 `/assets/*` 在镜像里不存在（缓存了旧 `index.html`） | 强刷浏览器；确认 `index.html` 走 `no-store`；`curl -s http://host:8080/ | grep -oE '/assets/[^"]+'` 与容器内 `/usr/share/nginx/html/assets` 对比 |
| 页面仍是**旧资源/旧界面** | 浏览器或中间代理缓存了旧 `index.html` | 确认 `location = /index.html` 的 `no-store` 生效（`curl -I http://host:8080/index.html`）；必要时清浏览器缓存/CDN |
| **SSE 卡住**、只有最后一次性吐出，或长时间空白 | 代理层缓冲未关闭，或超时太短 | 后端响应头须含 `X-Accel-Buffering: no`；nginx `location /api/` 须有 `proxy_buffering off; proxy_cache off; gzip off;` 且 `proxy_read_timeout 3600s;`；客户端用 `curl -N`；检查中间还有没有其它代理/CDN 在缓冲；Vite 侧确认 `timeout: 0` / `proxyTimeout: 0` |
| `/api/*` 返回 **401** | 设置了 `MULTIJ_ACCESS_TOKEN` 但请求没带 Cookie/Bearer | 先 `curl -i http://host:8080/api/auth/status` 看 `required/authenticated`；确认登录后浏览器里 `multij_access` 是否落地（DevTools → Application → Cookies，应见 `HttpOnly`、`Path=/`、`SameSite=Strict`）；命令行可先用 `-H "Authorization: Bearer <token>"` 验证连通性；open 模式请把 `MULTIJ_ACCESS_TOKEN` 置空 |
| 登录返回 200 但 Cookie **不落地** | `Secure` 属性和实际协议不匹配：HTTPS 下没设 `MULTIJ_COOKIE_SECURE=true`，或 HTTP 下误设为 `true` | HTTPS 部署设 `MULTIJ_COOKIE_SECURE=true`；纯 HTTP 本地验证保持默认 `false`；同时确认浏览器与后端之间没有把 Cookie 拦掉的跨站跳转 |
| 前端和 API **不同源**导致 Cookie/SSE 异常 | 前端与 API 分属不同域名/端口（跨站），`SameSite=Strict` 失效 | 恢复同源拓扑（由 nginx 反代 `/api`，浏览器只访问一个源）；不要通过 `proxy_cookie_path/proxy_cookie_domain` 硬改 Cookie |
| `docker compose up` 后 frontend **一直不启动** | `multijagent` 未通过 healthcheck（`depends_on: condition: service_healthy`） | `docker compose ps` / `docker compose logs multijagent`；手动 `curl http://127.0.0.1:8787/api/health`；确认 8787 未被宿主机其它进程占用 |
| 端口冲突（8080 / 8787 / 8765） | 宿主机已有服务占用 | 改 `docker-compose.yml` 的 `ports` 左侧宿主机端口；本地进程改 `--port` 并同步 `MULTIJ_API_TARGET` |

---

## 7. 发布后最小验证清单

1. `curl -I http://127.0.0.1:8787/api/health` → 200。
2. `curl -I http://127.0.0.1:8080/` → 200 且 `Content-Type: text/html`。
3. `curl -s http://127.0.0.1:8080/openapi.json | head` → 非空（代理链路通）。
4. `curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8787/` → **404（预期）**。
5. 浏览器打开 <http://127.0.0.1:8080> 首屏正常；开启鉴权时登录后刷新仍在线（Cookie 生效）。
6. 触发一个 run，观察事件流实时刷新（SSE 不被缓冲）。
