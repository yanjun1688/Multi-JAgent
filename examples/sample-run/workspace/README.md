# DeskFlow · 内部 IT 服务台

DeskFlow 是一个可直接运行、测试和部署的轻量 IT 服务台示例。它把“提交工单 → 处理 → 解决 → 复盘”的流程做成一个安静、清晰的单页工作台，同时为自动化流水线提供真实的健康检查、测试和部署证据。

> 本工程由 Multi-JAgent 的多角色流水线生成：需求 → 产品 → UI → 前端 → 后端 → 测试 → 运维。

## 功能亮点

- **总览**：待处理 / 处理中 / 已解决、SLA 达标率、优先级队列、工单构成和最近动态。
- **工单管理**：按状态、优先级、分类、提交人和关键词组合筛选；服务端排序把活跃与高优工单放在前面。
- **工单全生命周期**：新建（含前后端校验）→ 开始处理 → 标记已解决 → 重新打开；可转交处理人。
- **评论协作**：每个工单都有按时间排序的进展记录，评论会刷新最近更新时间。
- **可访问性与响应式**：语义化表单、跳转链接、`aria-modal` 对话框、Escape 关闭、可见焦点、对减少动效偏好的支持，适配桌面与窄屏。
- **零外部资产**：没有前端构建链、CDN 或外部字体请求，离线也能完整加载。
- **SQLite 持久化**：首次启动自动写入 10 张真实感种子工单；重启不会重复写入。
- **工程证据**：46 个自动化测试、OpenAPI 文档、健康检查、Dockerfile、Compose、CI 与运行手册。

## 快速开始

要求 Python 3.11+。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8765
```

打开 <http://127.0.0.1:8765>。接口文档位于 <http://127.0.0.1:8765/api/docs>。

```powershell
python -m pytest tests -q
python deploy/smoke_test.py --base-url http://127.0.0.1:8765
```

### 容器方式

```powershell
docker compose up -d --build
# 打开 http://127.0.0.1:8765
docker compose logs -f deskflow
docker compose down
```

## API 一览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 健康检查，返回 `status: ok` |
| GET | `/api/tickets` | 列表；支持 `status` / `priority` / `category` / `requester` / `q` |
| POST | `/api/tickets` | 新建工单；`title`、`description` 必填 |
| GET | `/api/tickets/{id}` | 详情（含评论） |
| PATCH | `/api/tickets/{id}` | 更新 `status` / `priority` / `assignee`，至少一项 |
| POST | `/api/tickets/{id}/comments` | 新增评论（`body` 必填） |
| GET | `/api/stats` | 队列统计、优先级/分类分布、SLA 达标率 |

枚举：状态 `open` / `in_progress` / `resolved`；优先级 `low` / `medium` / `high` / `urgent`；分类 `account` / `hardware` / `network` / `software` / `other`。

SLA 口径：已解决工单从创建到解决耗时不超过其优先级时长（紧急 4h、高 8h、中 24h、低 48h）视为达标。达标率 = 达标数 / 已解决数，保留一位小数；暂无已解决工单时为 100%。

## 配置

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DESKFLOW_DB` | `data/deskflow.db`（相对启动目录） | SQLite 文件路径；测试通过 `create_app(db_path=...)` 注入临时库 |

## 项目结构

```text
app/
  main.py          FastAPI 工厂、数据模型、SQLite 访问与全部路由
  static/
    index.html     应用外壳与可访问性标记
    styles.css     完整视觉系统与响应式/动效降级规则
    app.js         无依赖 SPA：路由、筛选、弹窗、抽屉、评论、状态更新
tests/
  test_api.py      API 行为、校验、搜索转义、统计与 SLA
  test_ui.py       静态前端契约、可访问性、离线自包含
  test_acceptance.py  按 REQ/AC 编写的端到端验收场景
deploy/
  runbook.md       发布、监控、备份、回滚与排障手册
  smoke_test.py    只读冒烟脚本
Dockerfile / docker-compose.yml / .github/workflows/ci.yml
```

## 设计与边界

视觉上采用深松绿、暖纸白与柑橘黄绿作为重点色，用衬线数字和克制的网格带来“可呼吸的运营台”气质；视觉令牌、线框图与交互规范见生成流水线中的 `design-system.json`、`ui-spec.md` 和 `wireframe.html`。

当前为内部示例：不包含登录、RBAC、附件、通知和分页。SQLite 适合单实例演示，生产化应迁移到服务型数据库并接入统一身份。更多运维细节见 [deploy/runbook.md](deploy/runbook.md)。

> 文档中的测试数量以当前交付为准；实际执行的通过数、耗时与失败明细以流水线 QA 阶段生成的 `test-results.json` 和 `test-report.md` 为准。

## License

MIT
