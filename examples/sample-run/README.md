# 示例运行 · DeskFlow 内部 IT 服务台

这是 2026-12-29 在本机通过 `python -m multijagent run --demo --port 8765` 实际跑通的完整示例快照：

| 项目 | 结果 |
| --- | --- |
| 运行 id | `run-20261229-150437-88f4d3` |
| Provider / 模型 | `demo` / `scripted-deskflow-v1`（离线剧本回放，不调用外部模型） |
| 开始 → 完成 | 2026-12-29 23:04:37 → 23:04:50（Asia/Shanghai，约 13 秒） |
| 7 个阶段 | 需求 → 产品 → UI → 前端 → 后端 → 测试 → 运维，全部第 1 次尝试通过 |
| 门禁检查 | 40 项全部通过（7 + 6 + 6 + 5 + 4 + 5 + 7） |
| 真实测试 | **46 通过 / 46 总计**，失败 0、错误 0、跳过 0；耗时 8.52 秒（`pytest 9.0.3`，Python 3.11.9） |
| 证据产物 | 13 个（需求 2、产品 3、UI 3、QA 4、部署 1） |
| 审计事件 | 51 条 |
| 本地部署 | `http://127.0.0.1:8765`，uvicorn 进程 pid 15732，健康 + 首页 + OpenAPI + tickets + stats 共 5/5 冒烟通过 |

> 运行快照是某一时刻的副本；实时状态以 `data/multijagent.db`、`runs/<run_id>/` 和运行中的控制台/示例应用为准。重启机器后，本地已部署实例不会自动恢复（运行记录与产物仍在，可在控制台点击恢复或重新运行）。

## 目录

```text
examples/sample-run/
  run-summary.json            # 该次运行的阶段、检查、产物元数据与事件（去除本机绝对路径）
  artifacts/
    requirements/v1/          # 需求规格与 JSON 契约
    product/v1/               # 产品方案、backlog、接口契约
    ui_design/v1/             # 设计令牌、UI 规范、线框图
    qa/v1/                    # 测试计划、原始输出、JUnit 结果、测试报告
    devops/v1/deployment.json # 真实本地部署记录（URL、端口、pid、检查、延迟）
  workspace/                  # 被交付并实际运行的 DeskFlow 工程源码
    app/main.py               # FastAPI + SQLite 后端（同源托管静态前端）
    app/static/               # 无依赖单页前端：HTML / CSS / JS
    tests/                    # 46 个 pytest 用例
    Dockerfile / docker-compose.yml / .github/workflows/ci.yml
    deploy/runbook.md / deploy/smoke_test.py
    README.md                 # 示例工程自身的说明
```

## 直接运行快照中的示例工程

```powershell
cd examples\sample-run\workspace
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8765
```

打开 <http://127.0.0.1:8765>。验证：

```powershell
python -m pytest tests -q
python deploy/smoke_test.py --base-url http://127.0.0.1:8765
```

也可以直接看已记录的证据：

- [测试报告](artifacts/qa/v1/test-report.md)
- [测试计划](artifacts/qa/v1/test-plan.md)
- [需求规格](artifacts/requirements/v1/requirements.md)
- [产品方案](artifacts/product/v1/product.md)
- [UI 设计规范](artifacts/ui_design/v1/ui-spec.md)
- [部署记录](artifacts/devops/v1/deployment.json)
- [示例工程运行手册](workspace/deploy/runbook.md)

## 说明

- 本快照由 DemoProvider 驱动：模型“决策”是预先编排的工具调用，但所有文件写入、校验、测试子进程、本地部署、健康检查与事件持久化都由真实平台组件执行。它不是一次真实大模型的调用记录，也不消耗 Token。
- 要交付自己的需求，请配置任意 OpenAI 兼容 Provider（见根目录 README 的“接入真实 LLM”）。
- 截图与更完整的说明见根目录 [README](../../README.md) 与 [docs/screenshots](../../docs/screenshots/)。
