# Changelog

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
