# DeskFlow 内部 IT 服务台

轻量的公司内部 IT 服务台：员工提交、检索与跟进 IT 工单；支持人员在统一工作台按优先级处理、协作评论并解决工单；服务台负责人查看队列与 SLA 概况。首期面向内部桌面浏览器（375px 宽度可用），数据本地持久化于 SQLite，单进程同源部署，不接入任何外部系统。

- 技术栈：Python 3.11+ / FastAPI / Uvicorn / SQLite + 原生 HTML/CSS/JS（无构建链、无 CDN、无外链字体）
- 契约源：`requirements/requirements.json`（REQ/AC/BR/NFR）与 `product/contracts.md`（实体、API、前端路由与 DOM 锚点）
- 运行手册：见 [`deploy/runbook.md`](deploy/runbook.md)

## 功能

| 能力 | 说明 |
| --- | --- |
| 身份与权限 | 本地账号 + PBKDF2 口令哈希 + HttpOnly Cookie 会话（7 天）；角色 `employee` / `agent` / `manager`，权限一律服务端校验，越权 403 且不泄露内容 |
| 提交工单 | 4 字段表单（标题 1–120、描述 10–4000、6 项分类、4 档优先级），提交即写入 `created` 活动事件 |
| 我的工单 | 固定 `scope=mine`，关键词搜索（标题/描述/工单号）、状态/分类/优先级筛选、分页（默认 20，上限 100） |
| 支持工作台 | 队列筛选（状态/优先级/分类/受理人/SLA 风险/关键词）+ 排序；受理（claim）、改优先级、指派、解决 |
| 协作 | 公开评论 + 仅 `agent`/`manager` 可见的内部备注（查询层按角色过滤，员工响应不含内部备注） |
| 状态机 | `new → in_progress → resolved → closed`，`resolved` 可由提交人重开回 `in_progress`（需原因）；`closed` 只读终态（写操作 409） |
| SLA | `urgent 1h/4h`、`high 4h/24h`、`medium 8h/48h`、`low 16h/72h`；`new` 计响应截止、`in_progress` 计解决截止；剩余 <25% 为临近、<0 为超期；改优先级按 `created_at` 重算两个截止时间 |
| 概览仪表盘 | 仅 `manager`：未关闭总量、按状态/优先级/分类分布、SLA 超期/临近、平均解决小时数、最近 7 天趋势；每项指标带下钻链接，其计数与列表 `total` 使用同一筛选函数 |

## 快速开始

```bash
# 1) 准备环境（Python 3.11 或 3.12）
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
python -m pip install -r requirements.txt

# 2) 启动（未设置 DESKFLOW_DB 时落 <workspace>/data/deskflow.db，自动建目录/建表/写演示账号）
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 3) 验证
curl -s http://127.0.0.1:8000/api/health
# {"status":"ok","version":"1.0.0","time":"..."}
```

浏览器打开 `http://127.0.0.1:8000/`，登录页会列出演示账号（口令统一 `deskflow123`）：

| 账号 | 显示名 | 角色 | 角色首页 |
| --- | --- | --- | --- |
| `zhang.min` | 张敏 | employee | `#/my-tickets` |
| `zhao.lei` | 赵磊 | employee | `#/my-tickets` |
| `li.wei` | 李伟 | agent | `#/workbench` |
| `wang.fang` | 王芳 | agent | `#/workbench` |
| `chen.jing` | 陈静 | manager | `#/overview` |

> 演示账号仅用于内部演示；正式使用前请修改种子逻辑或删除 `users` 中的演示行（见运行手册「安全边界」）。

## 测试与冒烟

```bash
# 自动化测试（每个用例 create_app(tmp_path/"x.db", seed=False) 隔离库，不触碰 data/）
python -m pytest tests -q          # 47 passed

# 只读冒烟（对运行中的实例；仅 GET 请求）
python deploy/smoke_test.py --base-url http://127.0.0.1:8000
# 全部 PASS 时退出码 0；任一项 FAIL 时退出码 1
```

冒烟检查项：`GET /api/health`（`status=ok`）、`GET /`（HTML 含 `id="app"`）、`GET /openapi.json`（含 `/api/health`）、`GET /static/styles.css`、`GET /static/app.js`、`GET /api/auth/demo-accounts`（演示账号目录结构与非空）。
浏览器/人工项见运行手册：375px 宽度无页面级横向滚动、键盘可完成 登录→提单→评论→受理→解决→关闭/重开、状态与优先级标签含中文文字（不只颜色）。

## API 摘要

前缀 `/api`，请求与响应均为 JSON；错误体统一 `{"error":{"code","message","fields"}}`（`message` 为中文）。

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/health` | 公开 | `{"status":"ok","version","time"}`，真实查询数据库 |
| POST | `/api/auth/login` | 公开 | `{username,password}` → `{user}` + `Set-Cookie: deskflow_session`；错误凭据 401 |
| POST | `/api/auth/logout` | 登录 | 删会话行并清 Cookie → `{"ok":true}` |
| GET | `/api/auth/me` | 登录 | `{user}` |
| GET | `/api/auth/demo-accounts` | 公开 | `{accounts:[{username,password,display_name,role}]}` |
| POST | `/api/tickets` | 登录 | 创建工单 → 201 `{ticket}` |
| GET | `/api/tickets` | 登录 | 列表 `{items,total,page,page_size}`；员工强制 `scope=mine` |
| GET | `/api/tickets/{code}` | 提交人或 staff | `{ticket,events,comments}`，内部备注按角色过滤 |
| GET/POST | `/api/tickets/{code}/comments` | 有详情访问权 | 评论列表 / 新建（`is_internal` 仅 staff）；写 `commented` 事件 |
| GET | `/api/tickets/{code}/events` | 有详情访问权 | 活动历史升序 |
| POST | `/api/tickets/{code}/claim` | agent/manager | `new → in_progress`；已被受理 409 |
| POST | `/api/tickets/{code}/priority` | agent/manager | `{priority}`，重算 SLA 截止 |
| POST | `/api/tickets/{code}/assign` | agent/manager | `{assignee_id \| null}` |
| POST | `/api/tickets/{code}/resolve` | agent/manager | `{resolution_note}`（≥5），`in_progress → resolved` |
| POST | `/api/tickets/{code}/close` | 仅提交人 | `resolved → closed` |
| POST | `/api/tickets/{code}/reopen` | 仅提交人 | `{reason}`（≥5），`resolved → in_progress` |
| GET | `/api/metrics/overview` | 仅 manager | `?days=7`（1–30），见 `contracts.md §2.5` |
| GET | `/api/users` | agent/manager | 指派浮层用户列表（不含口令哈希） |
| GET | `/openapi.json`、`/api/docs` | 公开 | OpenAPI 契约与文档页 |

列表查询参数：`scope` / `status`（`open` 表示 `status != closed`）/ `priority` / `category` / `assignee`（`me|unassigned|<id>`）/ `sla`（`near|breached|ok`）/ `q`（≤120）/ `sort` / `page` / `page_size`。非法枚举值 400 且 `fields` 指明参数名。完整字段与状态机见 `product/contracts.md`。

## 环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DESKFLOW_DB` | `<workspace>/data/deskflow.db` | SQLite 文件路径；父目录不存在时自动创建；`DELIVER` 优先级：`create_app(db_path)` 参数 > 环境变量 > 默认值 |

仅依赖以上一个环境变量；监听地址/端口由 uvicorn 参数（`--host` / `--port`）控制。

## Docker

```bash
# 构建（python:3.12-slim、非 root 用户、镜像内置 HEALTHCHECK）
docker build -t deskflow:local .

# 运行：宿主 8765 → 容器 8000，SQLite 落命名卷 /data
docker run -d --name deskflow -p 8765:8000 -v deskflow-data:/data deskflow:local
curl -s http://127.0.0.1:8765/api/health
python deploy/smoke_test.py --base-url http://127.0.0.1:8765

# 或使用 compose（build + 8765:8000 + 卷 + restart: unless-stopped + healthcheck）
docker compose up -d --build
docker compose ps            # STATUS 应显示 healthy
docker compose logs -f deskflow
```

镜像内 `DESKFLOW_DB=/data/deskflow.db`，数据目录由非 root 用户 `deskflow`（uid 1001）持有；备份与恢复见运行手册。

## 项目结构

```text
app/
  main.py            FastAPI 入口：create_app(db_path=None, *, seed=True) 与模块级 app
  core.py            枚举/状态机常量、SLA 目标、UTC ISO 工具、错误模型、口令哈希、SCHEMA、种子
  schemas.py         请求体校验模型（中文逐字段提示）
  filters.py         列表查询参数解析与校验
  services.py        SLA 唯一实现、行投影、评论/事件查询（按角色过滤 internal）
  queries.py         SQL 片段常量
  static/            index.html / styles.css / app.js（原生前端，同源托管）
tests/               pytest：test_api / test_acceptance / test_ui（+ conftest 隔离库）
deploy/              runbook.md（运行手册）、smoke_test.py（只读冒烟）
Dockerfile           python:3.12-slim 镜像
docker-compose.yml   单服务编排（8765→8000，/data 卷）
.github/workflows/ci.yml  push/PR：pytest（3.11/3.12 矩阵）+ 镜像构建与容器健康冒烟
requirements.txt     fastapi / uvicorn / pydantic / httpx / pytest
```

## 已知限制

- **无认证加固**：无 SSO、MFA、密码策略与找回流程；Cookie 在本地 HTTP 下不带 `Secure`；演示口令公开，仅可部署在可信内网。
- **单实例**：SQLite + 单进程，无水平扩展与高可用；备份/恢复需停写或使用 SQLite 在线备份。
- **SLA 按自然小时**：不做工作时间日历与节假日扣除；无邮件/IM 通知与告警。
- **范围外**：附件、知识库、满意度评价、导出、实时推送、全文检索（仅子串匹配）、跨页全局 SLA 排序。
- **前端**：桌面优先，375px 可用（≤640px 表格折卡片）；未做浏览器自动化视觉回归，像素级与 375px 复核依赖人工/冒烟。
- **`GET /api/users`**：已登录员工亦返回 200（仅非敏感字段，无口令哈希），与契约中「agent/manager」标注存在偏差，已记录在 `qa/test-plan.md`。

## 运维手册

发布步骤、验证命令、监控指标与阈值、日志排障、SQLite 备份恢复、回滚流程与安全边界见 **[`deploy/runbook.md`](deploy/runbook.md)**。
