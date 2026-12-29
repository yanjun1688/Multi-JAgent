# DeskFlow 运行手册（Runbook）

适用版本：1.0.0　｜　入口：`app.main:app`　｜　存储：单文件 SQLite
契约源：`product/contracts.md` §5（部署契约）、`requirements/requirements.json` NFR-001~007。

## 1. 拓扑与前置条件

- 单进程 Python 服务（FastAPI + uvicorn），同源托管 `app/static/` 前端，无构建链、无外部依赖（无数据库/缓存/邮件/IM/对象存储）。
- 唯一持久化文件：SQLite，默认 `<workspace>/data/deskflow.db`，可用环境变量 `DESKFLOW_DB` 覆盖；首次启动自动建目录、建表、写 5 个演示账号（口令 `deskflow123`：`zhang.min`/`zhao.lei` employee，`li.wei`/`wang.fang` agent，`chen.jing` manager）。
- Windows 宿主机注意：验证命令用 `python deploy/smoke_test.py`，`curl` 用 git-bash 或 PowerShell 的 `Invoke-WebRequest` 均可；不要用 WSL 路径混写 `DESKFLOW_DB`。

## 2. 本地发布（无容器）

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

- 平台化部署一律通过 Multi-JAgent 的 `deploy_local` 工具启动（平台按 `python -m uvicorn app.main:app` 启动、选空闲端口、轮询 `/api/health` 并做首页/OpenAPI 冒烟，结果写入 `deployment.json`）。**不要在应用代码或脚本里自行起服务或写 pid 文件。**
- 换端口：`--port 8123`；换端口时用 `--base-url` 同步冒烟地址。

## 3. 容器发布

```bash
# 单容器
docker build -t deskflow:local .
docker run -d --name deskflow -p 8765:8000 -v deskflow-data:/data \
  -e DESKFLOW_DB=/data/deskflow.db deskflow:local

# 或使用 compose（宿主 8765 → 容器 8000，卷 deskflow-data:/data）
docker compose up -d --build
```

镜像要点：`python:3.12-slim`；非 root 用户 `deskflow`（uid 1001）；仅安装 `requirements.txt` 并复制 `app/`；`EXPOSE 8000`；内置 `HEALTHCHECK` 调用 `/api/health`；`CMD` 为 `uvicorn app.main:app --host 0.0.0.0 --port 8000`。`/data` 必须可写（非 root 场景下挂载卷若属主为 root，需 `chown -R 1001:1001 <volume>`）。

## 4. 部署后验证（每次发布必做）

```bash
curl -fsS http://127.0.0.1:8000/api/health                     # 期望 {"status":"ok",...}
curl -fsS http://127.0.0.1:8000/ | grep -q 'id="app"'          # 首页含 #app
curl -fsS http://127.0.0.1:8000/openapi.json | python -c "import json,sys; print('/api/health' in json.load(sys.stdin)['paths'])"
python deploy/smoke_test.py --base-url http://127.0.0.1:8000   # 6 项只读检查，全 PASS 退出码 0
docker inspect --format '{{.State.Health.Status}}' deskflow     # 容器场景期望 healthy
```

`deploy/smoke_test.py` 全部为只读 GET：`/api/health`、`/`、`/openapi.json`、`/static/styles.css`、`/static/app.js`、`/api/auth/demo-accounts`（假设实例以默认 `seed=True` 启动）。

人工/浏览器补充项（自动化测试未覆盖真实浏览器）：375px 宽度下 `body` 无横向滚动（≤640px 表格折卡片）；键盘可完成 登录→提单→评论→受理→解决→关闭/重开，dialog 打开后焦点进入、Tab 循环、Esc 关闭并回到触发按钮；状态/优先级/SLA 标签含中文文字而非仅颜色。

## 5. 监控指标与阈值

| 指标 | 采集方式 | 告警阈值（建议） |
| --- | --- | --- |
| 存活 | `GET /api/health`（2xx 且 `status=ok`）| 连续 3 次失败 / 2 分钟内即告警（这是唯一的自动存活判据）|
| 健康检查延迟 | `/api/health` 响应时间 | p95 > 1s 持续 5 分钟（本接口真实查 users 表）|
| 5xx 比例 | 反向代理/uvicorn 访问日志 | 5 分钟窗口 > 1% |
| 队列积压 | 负责人登录后 `GET /api/metrics/overview` 的 `open_total` | 持续 > 50 或 24h 内增长 > 50% |
| SLA 超期/临近 | 同上 `sla_breached` / `sla_near` | `sla_breached` > 0 当日必须有人处置；`sla_near` 连续 2 小时 > 5 |
| 平均解决时长 | 同上 `avg_resolve_hours` | 高于对应优先级目标 1.5 倍 |
| 数据文件 | `data/deskflow.db` 大小与所在磁盘余量 | 磁盘可用 < 20% 或库文件 > 2GB |

可用性目标（单实例、无冗余）：工作时段（09:00–19:00）可用性 ≥ 99%，月度 ≥ 99%；**这是尽力目标，不是带赔偿承诺的 SLA**。业务侧 SLA（urgent 1h/4h、high 4h/24h、medium 8h/48h、low 16h/72h 首次响应/解决）按**自然小时**计算（UTC 存储、展示本地化），不含工作日历暂停。

## 6. 日志与排障

日志全部走 stdout/stderr：本地直接看终端；容器 `docker logs -f --tail 200 deskflow`。uvicorn 默认记录访问日志与 Python 异常栈。

| 现象 | 定位 | 处置 |
| --- | --- | --- |
| 启动即退出、`address already in use` | 端口被占用 | 换 `--port` 或 `--base-url` 同步验证；部署环境改用 `deploy_local` 让平台选空闲端口 |
| `/api/health` 返回 503 `SERVICE_UNAVAILABLE` | 数据库不可读写 | 检查 `DESKFLOW_DB` 路径存在、目录可写（容器内 `/data` 属主 `1001:1001`）、磁盘余量 |
| 启动报 `sqlite3.OperationalError: unable to open database file` | 父目录不存在或权限不足 | 确认路径可创建：`mkdir -p $(dirname $DESKFLOW_DB)` 并赋写权限 |
| 首页 200 但提示「前端静态资源缺失」 | `app/static/index.html` 未随镜像复制 | 检查构建上下文未被 `.dockerignore` 误排除 `app/static`；重新 `docker build` |
| `/static/*` 200 但样式错乱 | 浏览器缓存旧 `styles.css` | 硬刷新；确认响应 `Content-Type` 为 `text/css` |
| 登录提交返回 400 `INVALID_CREDENTIALS` | 口令不匹配 | 演示口令 `deskflow123`；库被自定义口令覆盖时用 SQLite 客户端核对 `users.username` 是否存在 |
| 反复被踢回 `#/login`（401） | 会话过期/被清理（session TTL 7 天，登录时会清理过期行） | 重新登录；核对系统时钟（会话比较基于 UTC ISO 字符串） |
| 操作返回 409 `TICKET_CLOSED` | closed 为只读终态 | 正常行为；需变更则新建工单 |
| 操作返回 409 `ALREADY_CLAIMED` | 工单已有受理人 | 用 `assign` 改派，或与首位受理人协作 |
| 员工看不到某些评论 | 内部备注按角色在查询层过滤 | 正常行为（AC-012），不要绕过接口直接查库 |
| 容器 `Health.Status=unhealthy` | HEALTHCHECK 失败 | `docker logs deskflow` 看栈；确认进程监听 8000 且 `/data` 可写 |

## 7. SQLite 备份与恢复

备份（损坏风险低：用 SQLite 在线 backup API，可在服务运行时执行）：

```bash
python - <<'PY'
import datetime, pathlib, sqlite3
src = pathlib.Path("data/deskflow.db")                      # 容器内为 /data/deskflow.db
out = pathlib.Path("data/backups") / f"deskflow-{datetime.datetime.now(datetime.timezone.utc):%Y%m%dT%H%M%SZ}.db"
out.parent.mkdir(parents=True, exist_ok=True)
with sqlite3.connect(src) as s, sqlite3.connect(out) as d:
    s.backup(d)
print(out)
PY
```

- 建议节奏：每日 1 次全量 + 每周保留 4 份；RPO ≤ 24h，RTO ≤ 30 分钟。
- 备份后校验：`python -c "import sqlite3;c=sqlite3.connect('data/backups/<file>.db');print(c.execute('select count(*) from tickets').fetchone())"`。

恢复：

```bash
# 1) 停服务（本地 Ctrl-C；容器 docker compose stop / docker stop deskflow）
# 2) 清掉 WAL/SHM 残留并用备份覆盖
rm -f data/deskflow.db-wal data/deskflow.db-shm
cp data/backups/deskflow-<ts>.db data/deskflow.db
# 3) 重新启动并验证
python -m uvicorn app.main:app --port 8000
python deploy/smoke_test.py --base-url http://127.0.0.1:8000
```

不要用 `cp data/deskflow.db` 的方式做热备份（WAL 下的拷贝可能不一致），必须用上面的 backup API 或先停服务。

## 8. 发布与回滚

- 发布：拉取目标版本 → `docker build -t deskflow:<tag> .`（或 podman 等价命令）→ 停旧容器（数据在 `/data` 卷，保留）→ 用同一卷启动新标签 → 执行 §4 全部验证 → 记录 `deployment.json` 与变更摘要。
- 回滚：停新容器 → 用上一个镜像标签以同一 `/data` 卷启动 → 跑 §4 验证。数据层无破坏性迁移（建表语句全部 `CREATE TABLE IF NOT EXISTS`），因此回滚镜像即可；若版本间写入了不兼容数据，则停服务后按 §7 从发布前备份恢复。
- 发布门禁：`python -m pytest tests -q` 全绿 + `deploy_local` 返回 `status=healthy` 且首页/OpenAPI 冒烟通过 + `deploy/smoke_test.py` 6/6 PASS。
- 变更通知：内部发布，最小通知面为 IT 服务台值班人；demo 账号口令若变更须同步「登录页演示账号」说明。

## 9. 安全边界与已知限制

安全边界：
- 无 SSO/MFA/外部 IdP，本地账号 + PBKDF2 口令哈希（120000 轮）+ `deskflow_session` Cookie（`HttpOnly; SameSite=Lax; Path=/`，本地 http 未加 `Secure`）。**不得暴露到公网**，仅在受信内网/本机使用；对外需在反向代理补 TLS、认证与访问控制。
- 权限一律服务端校验（403/409 先于数据读取）；内部备注与 `visibility=internal` 事件在查询层按角色过滤；任何响应、日志、错误体不得输出 `password_hash` 或明文口令（`/api/auth/demo-accounts` 的演示口令是唯一例外）。
- 演示账号口令公开可见，属于演示数据，不是生产凭据。
- 无速率限制/登录失败锁定；反向代理或网关侧补限流与告警。

已知限制：
- 单实例、单写者：SQLite 单文件，不支持多副本水平扩展；容器扩到 >1 副本会出现写冲突，不支持 `docker compose up --scale deskflow=2`。
- SLA 时间为自然小时，非工作日历；`resolved` 关闭前不计超期（`risk=none`），每天仅在队列口径中被统计为 `by_status.resolved`。
- 工单列表不支持跨页全局 SLA 排序（先排序再按 `sla` 过滤，`total` 始终与过滤结果一致）。
- 范围外（明确不做）：邮件/IM 通知、附件、知识库、满意度、报表导出、实时推送、多语言。
- 无数据库内定期清理任务：过期 session 只在登录时清理，`sessions` 表可能缓慢增长，必要时手工清理 `DELETE FROM sessions WHERE expires_at <= '<UTC ISO>'`。
- 未做真实浏览器驱动的像素级视觉回归；375px 与键盘可达性由人工冒烟兜底（见 §4）。
