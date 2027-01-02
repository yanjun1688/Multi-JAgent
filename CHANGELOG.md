# Changelog

## Unreleased — DeskFlow naming cleanup

- Removed the legacy DeskFlow proper noun and the `DESKFLOW_DB` environment variable from the platform code, tests and docs. The database override env var injected by the platform is now the neutral `MULTIJ_APP_DB`, and `deployment.py` writes its runtime database to `app.db` (was `deskflow.db`); `testing.py` keeps the `qa-import-v<n>.db` filename and only renames the env var.
- The QA report title is now the neutral `# 自动化测试报告`, and the `tickets_api` / `stats_api` smoke-probe comment in `DeploymentManager._run_smoke_checks` is reworded neutrally (they stay `optional=True`; no control-flow change).
- Test fixtures now use the model label `scripted-demo-v1` (was `scripted-deskflow-v1`); `docs/`, `scripts/demo.sh` and `.env.example` are DeskFlow-free, and the backlog cleanup item is marked done.
- Exception, on purpose: the historical run evidence under `examples/` (`run-summary.json`, `workspace/`, `artifacts/`, …) and the older release entries below are preserved verbatim as immutable records.
- Also fixed the context-pressure × cache-hit chart (BUG-CHART-01) shown in the console inspector.

## Unreleased — default to a two-level team

- Changed the default `max_subagent_depth` from `2` to `1` (both the `Settings` dataclass and `load_settings()` env fallback): the default team is now Main Agent → direct SubAgent(s). A SubAgent cannot spawn a grandchild unless the operator explicitly sets `MULTIJ_MAX_SUBAGENT_DEPTH=2` and the parent role allows nesting.
- Kept the recursive runtime test as an explicit opt-in (`make_settings(max_subagent_depth=2)`), and added a regression proving the default is depth 1 and a depth-1 `general` no longer receives `spawn_subagent`.
- Documented `MULTIJ_MAX_SUBAGENT_DEPTH=1` in `.env.example` and README.

## Unreleased — UI audit follow-up (2027-01-01)

- Fixed the `SubAgent 角色模板` → `查看协同成员` shortcut: `open-inspector-tab` now switches back to the chat workspace (and clears the member filter) before opening the inspector; previously the inspector state changed while the inspector was not rendered on the template page.
- Expanded `scripts/browser_smoke.py` from 21 to 35 Playwright/Chrome checks: shortcut returns to chat + opens the `协同成员` tab, role-template instance counts, chart neutral start-position line, every sidebar view (role templates, usage analytics, engineering regression, memory, project rules, MCP, settings, users, chat) renders without horizontal overflow, plus the existing X-Ray/chart/theme/files/permission/directive/mobile checks.
- Rewrote the top-level README for the separated architecture, current CLI/API, context/turn/step semantics, prompt layering, engineering-regression scope and validation commands; added the current screenshot at `docs/screenshots/dashboard-current.png`.

## Unreleased — plain-Q&A routing and isolated-workspace git status

- Main prompt now starts with an explicit task-type split: informational requests (knowledge Q&A, explanations, introductions, advice, translation, chat) answer directly in `finish_task.final_response` with no subagents and no write/test/artifact calls unless the user asked for a file; only delivery requests use the workspace/subagent workflow. The main user prompt and writer/general subagent prompts now also allow empty `files_changed` / `artifacts` and text-only replies. This addresses a real "introduce a novel" run that self-expanded into a writer+researcher workflow and wrote two markdown files without being asked.
- `/api/runs/{run_id}/git` no longer inherits the control repository's `.git` for automatically-created `runs/<id>/workspace` folders (they are gitignored isolated workspaces). The UI had shown `branch main`, `clean: true` for a plain writing run that made zero Git tool calls. Explicit repository workspaces still return Git status/diff as before.
- Prompt architecture cleanup after the official-practice survey: added `subagents/prompt_layers.py` (`PromptSection` + ordered composer) and split the main prompt into named layers (`main.identity`, `main.task_routing`, `main.subagent_catalog`, `main.collaboration_protocol`, `main.runtime_environment`, `context.project_rules`, `context.persistent_memory`, `context.skills_catalog`). Added `docs/prompt-and-eval-research.md` comparing DSH, Claude Code and Codex prompt layering/eval practices with sources.
- Chart/UX clarity: removed the misleading `⚡S1..S5` sub-agent markers (they overlapped, were sliced to five while claiming seven spans, and mapped subagents to main-call indexes); start positions are now a neutral text line with all members. `主对话` scope uses `T{turn}·S{step}` labels, `全部` scope uses global call `#n` labels; peak includes its point label; tooltips show per-call window/threshold; the legend says `协同成员 N 个`. Renamed the agent catalog to `SubAgent 角色模板` with counts as `当前 run 已派发 ×N` and linked it to `协同成员` instances. The eval page is labeled `工程回归评测` (not a model capability benchmark); eval research/recommendation is documented in `docs/prompt-and-eval-research.md`.

## Unreleased — Frontend/backend separation (breaking)

**Breaking:** the dashboard frontend is no longer served by the FastAPI process; it moved to a standalone `frontend/` Vite project and the backend is now API-only.

- **Breaking**: `GET /`, `GET /index.html` and `GET /static/*` are no longer served by the backend — they return 404 by contract (`src/multijagent/web/app.py` dropped `WEB_DIR`, `StaticFiles`/`FileResponse`, the `/static` mount and the `/` page route). Verify with `curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8787/`.
- **Breaking**: the dashboard UI now lives in the standalone `frontend/` project (Vite 7, native JS/CSS, no framework), migrated from `src/multijagent/web/static/` with `git mv` (history preserved); `src/multijagent/web/static/` no longer exists.
- **Breaking**: the built wheel no longer ships any frontend asset — `[tool.setuptools.package-data]` (`web/static/*`) and the coverage `omit = ["*/web/static/*"]` entry were removed; CI's `package` job now asserts the wheel is API-only (`create_app()` importable, `/api/health` present, `/` absent, no `web/static`).
- Added `frontend/`: `index.html` (app shell with `id="app"`), `src/main.js` (single ES-module entry importing `constants → inspector → views_workspace → users → app` in the original load order), `src/app.js`, `src/js/*.js`, `src/styles.css` (backdrop moved to the relative `./assets/home-backdrop.jpg`), `src/assets/home-backdrop.jpg`, `vite.config.js`, `scripts/check-syntax.mjs`, `package-lock.json`.
- `frontend/vite.config.js` proxies `/api` and `/openapi.json` to `MULTIJ_API_TARGET` (default `http://127.0.0.1:8787`) for both `vite dev` (127.0.0.1:5173) and `vite preview` (127.0.0.1:4173, also `MULTIJ_PREVIEW_API_TARGET`), with `changeOrigin: false`, `ws: false`, `timeout/proxyTimeout: 0` and buffering disabled for `text/event-stream` — keeping the session cookie (`multij_access`, HttpOnly + SameSite=strict) and SSE working same-origin.
- Build produces content-hashed assets: `dist/index.html` + `dist/assets/index-<hash>.js` + `dist/assets/style-<hash>.css` + `dist/assets/home-backdrop-<hash>.jpg`; `frontend/dist` and `frontend/node_modules` are git-ignored.
- Deployment: three-stage `Dockerfile` (`frontend-build` node:22-alpine → `frontend` nginx:1.27-alpine → `backend` python:3.12-slim, last stage stays the default `docker build .` target) plus `deploy/nginx/frontend.conf` (static hosting, `try_files ... /index.html`, `/api/` + `/openapi.json` reverse-proxied with `proxy_buffering off`, `proxy_redirect off`, no cookie rewriting, `/assets/` immutable, `index.html` no-store); `docker-compose.yml` now runs two services — `multijagent` (8787/8765) and `frontend` (**8080:80**, `depends_on: multijagent` healthy).
- CI (`quality`) replaces the old `node --check src/multijagent/web/static/**/*.js` with `setup-node@v4` (node 22) + `npm ci` (fallback `npm install`) + `npm run check` + `npm run build` + dist artifact assertions (`id="app"`, no `/static/`, no `/src/`, hashed bundles exist, `home-backdrop*.jpg` exists); `scripts/verify.ps1` / `verify.sh` do the same before pytest.
- Tests: new `tests/test_frontend_backend_separation.py` groups A–E (backend serves no pages; backend source/package carries no frontend asset; frontend project contract including the migrated XSS/a11y assertions on `frontend/src/app.js` / `styles.css`; `frontend/dist` build-output contract, skipped when dist is absent; SSE `text/event-stream` + `multij_access` cookie login flow). `tests/test_gates_and_web.py` renames its dashboard-asset test to `test_api_contract_is_intact`; `tests/test_v2_features.py` now expects 404 for `/` and `/static/app.js`.
- Docs: new `docs/frontend-backend-separation.md` (ADR + migration runbook + rollback); `README.md`, `ARCHITECTURE.md`, `docs/architecture.md` and `docs/security.md` updated for the new hosting model. `frontend/README.md` and `deploy/README.md` cover the frontend and operator views. `examples/` intentionally left untouched (historical run records).
- Unchanged by design: every `/api/*` endpoint (including the SSE path `/api/runs/{run_id}/events/stream`), the `multij_access` cookie name/flags, optional `MULTIJ_ACCESS_TOKEN` protection, and the generated-project convention `app/static/{index.html,styles.css,app.js}`.

## Unreleased — DSH-style token-metered context management (2027-01-01)

- Replaced the runtime's legacy character-budget compaction (`compact_history` / `prune_successful_write_rounds`) with a DeepSeek Harness 0.3-inspired context manager in `subagents/context_mgmt.py`:
  - usage-anchored token pressure (`ContextMeter`) with configurable window / headroom / threshold / retention;
  - deterministic head + marker + tail pruning for oversized tool results **only after** pressure reaches the trigger;
  - same-provider summary checkpoints (`<compacted-summary>`) replacing the oldest balanced span, keeping the recent tail verbatim and preserving tool-call/result pair boundaries;
  - append-only JSON archives under `runtime/context_compactions/` with originals, summary, before/after tokens and summary usage;
  - provider-classified context-window overflow recovery with bounded summary retry, plus token accounting for summary calls.
- Fixed the legacy compaction budget's image blind spot in the runtime measurement: image base64 is priced as a fixed per-image estimate, not as text characters.
- New configuration: `LLM_CONTEXT_WINDOW` / `LLM_COMPACTION_*` / `LLM_TOOL_PRUNE_*` / `LLM_CONTEXT_OVERFLOW_RETRIES` / `MULTIJ_CONTEXT_COMPACTION`. Legacy `LLM_HISTORY_CHAR_BUDGET` stays for backward-compatible helper APIs but is no longer read by `run_loop`.
- Added `docs/context-management.md` with the DSH source references, adapted flow, configuration and limits. The pre-existing v2 section in `docs/architecture.md` is marked as historical design.
- Added `tests/test_context_management_dsh.py` covering policy math, usage anchors, image pricing, tool pruning, summary replacement/archive, overflow recovery and provider error classification.
- After a real self-refactor run with compact-enabled follow-ups (3 tool prunes + 5 summary checkpoints), fixed billing analytics to include compaction summary usage (`get_usage_analytics` now reads `context_compacted.data.usage` and optional `summary_model`): the old totals included summary tokens via runs but omitted their cost/cache from by-model and totals. Also fixed cache-attribution wording/reasoning for appended system reminders vs prefix-breaking compaction, made the inspector use the configured context window instead of hard-coded 128k and include summary cost, and made CLI `dashboard --open` / `scripts/browser_smoke.py` point at `MULTIJ_FRONTEND_URL` (default 4173) instead of the API-only 8787 root. The live-run measurements and known heuristic accuracy limits are recorded in `docs/context-management.md` §7.
- Inspector chart follow-up: `llm_call` events and context snapshots now record the per-call `context_window_tokens` / threshold / retain values so historical points are not repriced by the current global window after a follow-up/config change. The frontend cache-break counter no longer treats every follow-up `turn=1` as a cold start (actual run: 5 breaks, not 4); the existing run's 184 events/snapshots were backfilled with their historical windows (1–136=524288, 137–184=160000).
- Turn/step vocabulary alignment: `llm_call.data` and snapshots now carry `turn_index` (outer user/follow-up/resume episode) and `step_in_turn`; the old `turn` field stays as a legacy alias for `step_in_turn`, while `step` remains the global snapshot sequence. `run_loop` derives the next `turn_index` from the agent's persisted snapshots (follow-up and `send_subagent_message` increment it). Messages now read “第 N 轮 · 第 M 步模型调用”, subagent totals say “步”, chart labels use `T{turn}·S{step}`, and X-Ray shows `Turn · Step · 快照 #`. The real run was backfilled (main turns 1/2/3 × 24 steps, 7 subagents each turn 1 × 16 steps).

## 2.0.0 — 2026-12-29

Product-hardening release driven by a real `deepseek-flash` run and a capability comparison with DeepSeek Harness 0.3.0-rc.5. The core seven-stage pipeline and tool contracts remain backward compatible.

### Model gateway

- Added `LLM_API_KEY`, `LLM_MODEL_NAME`, `LLM_BASE_URL` as first-class configuration names (with legacy `MULTIJ_*` aliases); `LLM_*` takes precedence and automatically selects the `openai` provider when `MULTIJ_PROVIDER` is unset.
- Real gateway verified against `https://api.deepseek.com` with `deepseek-flash` (chat + function calling + `/models`).
- Requests now carry `max_tokens`; `reasoning_content` / `finish_reason` are preserved; truncated tool arguments report an explicit `max_tokens` hint; `Retry-After` is honoured on 429/503; 400/413/422 errors get actionable guidance.
- `multijagent doctor --live` performs a read-only `/models` probe (no billable chat).

### Context, cost and reliability

- Context compaction now replaces a fully successful write-heavy tool round (assistant tool calls + matching tool results) with a plain `system` summary containing paths and sizes; failed writes are kept verbatim; when over `LLM_HISTORY_CHAR_BUDGET`, the oldest complete tool rounds are dropped as whole units. Tool-call arguments themselves are never rewritten into pseudo-content. This followed a real incident where a readable "content omitted" placeholder was copied back into `app/main.py`. Defense-in-depth rejects placeholder content at the workspace/artifact write layer and explicit omitted-parameter reuse in ToolBox. Every compression records a `context_compacted` audit event.
- Added a hard per-run token budget (`LLM_MAX_TOTAL_TOKENS`, default 2,000,000). Reaching it fails the run immediately without rework or fake deployment.
- Added cooperative cancellation for queued/running runs (`POST /api/runs/{id}/cancel`, `multijagent cancel`, dashboard button). Cancellation stops any deployed instance, persists a `cancelled` status and can later be continued with `resume`.
- Runs now record an owner PID (`worker_pid`) and `recover_interrupted()` only interrupts stale runs whose worker is no longer alive. Starting a second dashboard/CLI no longer sabotages a live worker in another process.
- `resume` accepts an optional operator note (`--note` / API `{"note": ...}`) that is injected from the resumed stage through all remaining stages (used to carry QA feedback after limits were raised).
- Deployment smoke is contract-generic: `health`, `homepage`, `openapi` (plus any non-optional check) are required; legacy DeskFlow-shaped `/api/tickets` and `/api/stats` probes are `optional` and can never mark an authenticated or differently-shaped app `unhealthy`. The devops gate mirrors that rule. The DemoProvider still records its 5 passing checks.
- Additive SQLite migrations for v1 databases: `cancel_requested`, `worker_pid`.

### Control plane and UX

- Server-Sent Events endpoint `GET /api/runs/{id}/events/stream`; the dashboard subscribes with EventSource and keeps polling as a fallback for near-real-time stage updates.
- Portable delivery bundle: `GET /api/runs/{id}/export` and `multijagent export RUN_ID` produce a zip with `run-summary.json`, every artifact version and the delivered workspace — excluding `.env` files, databases, logs, caches and other secrets/local state.
- Optional access protection: set `MULTIJ_ACCESS_TOKEN` to require an HttpOnly SameSite=Strict login cookie or `Authorization: Bearer` for all data routes; the dashboard shows a token gate and logout control. `/api/health` and `/api/ready` stay public for probes.
- Added `/api/ready`, hardened response headers (`nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Cache-Control: no-store` on APIs).
- Dashboard: cancel/continue actions, cancelled status and filter, export link, three editable real-model starter briefs, new budget/compaction facts in System, safer status copy.
- Added `scripts/browser_smoke.py` (optional Playwright extra) for real-browser checks with no mutation of demo data.

### Prompt and delivery quality

- Made frontend, backend, QA and DevOps prompts domain-generic: real tasks implement their own `contracts.md` instead of the DeskFlow ticket example; only the platform entry contract (`app.main:app`, static assets, `/api/health`, pytest, deploy) stays fixed.
- Added prompt guidance for concise, high-signal deliverables to reduce real-model time and token cost; Demo fixtures remain unchanged.
- Version bumped to `2.0.0`.

### Verification

- 15 new tests in `tests/test_v2_features.py` cover: export contents and secret exclusion, readiness headers, auth login/cookie/Bearer/logout, SSE replay/termination, cooperative cancellation, owner-aware recovery, legacy DB migration, token-budget hard stop, write-round pruning/failed-round preservation/whole-round compaction, placeholder and omitted-argument guards, APIRouter-style backend gate, `max_tokens`/`reasoning_content`/`Retry-After`, optional deployment probes and devops gate acceptance. `tests/test_live_gateway.py` is an opt-in real-gateway smoke (default skipped).
- Root suite final: 42 collected — **41 passed, 1 skipped** in 43.99s; `scripts/verify.ps1` exit 0 (ruff, compileall, node checks, pytest). DemoProvider end-to-end integration and rework tests remain green.
- Real `deepseek-flash` run `run-20261229-152613-3bb0d3`: completed 7/7 (40/40 gate checks), **47 passed** generated tests, 13 artifacts, 781 events, deployed at `http://127.0.0.1:8766` healthy, 6/6 delivered smoke checks. It consumed **13,085,507 tokens** (11,822,859 input + 1,262,648 output) over ~83m40s including retries. **Operator-assisted**: resume notes/limits, four small fixes/fixture timing, temp probe cleanup, and restoring completed stage state after the platform smoke false positive. Full disclosure is in README §1.1 and [examples/real-deepseek-flash-run/README.md](examples/real-deepseek-flash-run/README.md).
- See [README](README.md) and [Product maturity](docs/product-maturity.md) for the actual verification record and remaining gaps.

## 1.0.0 — 2026-12-29

Initial release: seven-role delivery pipeline, SQLite audit ledger, independent gates, bounded rework and resume, demo replay provider, OpenAI-compatible provider, dependency-free dashboard, DeskFlow reference delivery, 25 root tests and a verified 46-test example run.
