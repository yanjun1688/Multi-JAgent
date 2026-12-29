# DeskFlow 运行手册（Runbook）

> 适用版本：1.0.0 · 维护角色：IT 服务台运维工程师 · 目标环境：单机 / 内部演示环境

## 1. 服务概览

DeskFlow 是一个内部 IT 服务台单页应用，由一个 FastAPI 进程同时提供 JSON API 与静态前端。数据持久化在本地 SQLite 文件中，无需外部数据库、缓存或 CDN。

| 项目 | 约定 |
| --- | --- |
| 应用入口 | `app.main:app`（ASGI） |
| 健康检查 | `GET /api/health`，HTTP 200 且 `status == "ok"` |
| 默认监听 | 本地 `127.0.0.1:8765`；容器内 `0.0.0.0:8000` |
| 数据文件 | 环境变量 `DESKFLOW_DB`，默认 `data/deskflow.db` |
| 交互文档 | `/api/docs`（Swagger UI） |
| 运行日志 | 标准输出 / 标准错误，由启动方收集 |
| 外部依赖 | 无（仅 Python 包依赖） |

## 2. 本地发布

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:DESKFLOW_DB = "data\deskflow.db"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8765
```

验收命令：

```powershell
Invoke-RestMethod http://127.0.0.1:8765/api/health
python deploy/smoke_test.py --base-url http://127.0.0.1:8765
python -m pytest tests -q
```

## 3. 容器发布

```powershell
docker compose up -d --build
docker compose ps
docker compose logs --tail 100 deskflow
python deploy/smoke_test.py --base-url http://127.0.0.1:8765
```

访问 `http://127.0.0.1:8765`。停止服务使用 `docker compose down`；命名卷 `deskflow-demo-data` 会保留数据。只有确认要清空数据时才执行 `docker compose down -v`。

镜像以非 root 用户 `deskflow` 运行，数据卷挂载在 `/data`。SQLite 文件及其所在目录必须对该用户可写。

## 4. 监控与告警建议

| 信号 | 建议阈值 | 处置 |
| --- | --- | --- |
| `/api/health` | 连续 3 次失败或超时 > 3s | 查看进程/容器状态与最近日志 |
| HTTP 5xx 比例 | 5 分钟内 > 1% | 回滚上一镜像，保留日志与数据库副本 |
| 首页加载 / API P95 | 持续 > 1s | 检查磁盘、SQLite 锁等待与主机负载 |
| 磁盘占用 | 数据卷使用率 > 80% | 扩容或归档旧工单后清理 |

建议可用性目标：工作时段 99.5%。当前为单实例 SQLite，不承诺高可用；生产化前应迁移到服务型数据库并增加多副本与备份策略。

## 5. 日志与排障

- 启动失败优先看端口占用：`Get-NetTCPConnection -LocalPort 8765`，或容器日志中是否出现 `address already in use`。
- `database is locked`：确认没有多个写入进程共享同一 SQLite 文件；当前设计为单 worker。
- 容器健康检查失败：`docker compose ps` 查看状态，再执行 `docker compose logs deskflow`；检查 `/data` 权限。
- 页面能打开但数据不更新：确认反向代理没有缓存 `/api/*`；直接调用 `/api/health` 与 `/api/stats` 判断是前端还是服务问题。
- 不要通过删除数据库文件“修复”问题；应先备份并保留现场。

## 6. 备份与恢复

备份（本地）：

```powershell
New-Item -ItemType Directory -Force backups | Out-Null
Copy-Item data\deskflow.db "backups\deskflow-$(Get-Date -Format yyyyMMdd-HHmmss).db"
```

容器部署可先停止写入再复制卷内文件：

```powershell
docker compose stop deskflow
docker run --rm -v deskflow-demo-data:/data -v "${PWD}:/backup" alpine cp /data/deskflow.db /backup/deskflow-backup.db
docker compose start deskflow
```

恢复：停止服务 → 将备份文件复制回 `DESKFLOW_DB` 指向的位置（容器为 `/data/deskflow.db`）→ 启动服务 → 运行健康检查和冒烟脚本。恢复会覆盖备份时间点之后的数据，操作前需确认。

## 7. 发布与回滚

1. 合并前必须通过 `python -m pytest tests -q` 与镜像构建。
2. 发布前记录当前镜像标签（如 `deskflow:1.0.0`）并做一次数据库备份。
3. 发布后执行 `python deploy/smoke_test.py --base-url <url>`，并检查首页、创建一张测试工单后关闭或重新打开。
4. 若 5xx、白屏或数据异常：停止新版本，切回上一个已验证镜像标签（把 `docker-compose.yml` 中 `image` 改为旧标签并执行 `docker compose up -d`）。当前版本没有自动数据库迁移；若新旧版本数据结构不兼容，先恢复发布前备份。
5. 记录故障时间、影响、处置与后续项，并保留日志和备份文件。

## 8. 数据、安全与已知边界

- 工单包含姓名、部门与问题描述，属于内部运营数据；不要将数据库文件提交到代码仓库或发送到外部。
- 当前版本**没有登录与 RBAC**。只应监听回环地址或部署在受控内网 / 身份感知反向代理之后；不要直接暴露到公网。
- SQLite 数据库文件是单点；本手册的备份是必要操作。
- 不接入邮件、IM、SSO、附件上传和审批流；这些属于后续迭代范围。
