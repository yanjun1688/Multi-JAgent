# DeskFlow 自动化测试报告

- **结论**：未通过
- **执行时间**：2026-12-29T16:03:16Z（UTC）
- **命令**：`python -m pytest tests -q`
- **耗时**：30.93 秒
- **统计**：总计 45 · 通过 33 · 失败 12 · 错误 0 · 跳过 0
- **退出码**：1

## 用例明细

| 用例 | 结果 | 耗时(s) |
| --- | --- | --- |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_001_submit_ticket_appears_in_my_tickets_and_workbench` | 通过 | 0.703 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_002_invalid_submit_returns_400_field_level_errors` | 通过 | 0.518 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_003_ac_004_ac_005_my_tickets_scope_search_and_empty_state` | 通过 | 0.769 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_006_detail_is_shared_source_of_truth` | 通过 | 0.513 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_007_other_employee_gets_403_without_any_content_leak` | 通过 | 0.682 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_008_workbench_defaults_and_filters` | 通过 | 0.775 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_009_claim_sets_assignee_and_second_claim_conflicts_409` | 通过 | 0.872 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_010_priority_and_assign_change_is_audited_and_filterable` | 通过 | 0.929 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_011_comment_appended_and_blank_rejected` | 失败 | 0.721 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_012_internal_note_never_reaches_employee_responses` | 通过 | 0.721 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_013_resolve_requires_note_of_five_chars` | 通过 | 0.661 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_014_close_readonly_and_reopen_returns_to_queue` | 失败 | 0.754 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_015_overview_reports_queue_and_sla_metrics` | 通过 | 0.898 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_016_metric_values_match_drill_down_list_totals` | 通过 | 1.202 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_017_demo_accounts_login_and_session_guard` | 通过 | 0.648 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_018_role_boundaries_enforced_server_side` | 通过 | 0.851 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_019_ac_020_bootstrap_new_db_and_restart_keeps_data` | 失败 | 0.847 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_health_and_openapi_expose_contract_paths` | 通过 | 0.458 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_unauthenticated_access_returns_401_with_error_body` | 通过 | 0.454 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_login_demo_accounts_session_cookie_and_logout` | 失败 | 0.47 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_passwords_are_hashed_and_never_echoed` | 失败 | 0.003 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_create_ticket_defaults_and_audit_event` | 通过 | 0.681 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_create_ticket_field_validation_returns_400` | 失败 | 0.59 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_list_defaults_pagination_and_page_size_clamp` | 通过 | 1.063 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_list_filters_search_and_priority_sort` | 通过 | 0.794 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_list_invalid_query_params_return_400_with_fields` | 通过 | 0.632 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_employee_scope_is_forced_to_mine` | 通过 | 0.884 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_ticket_detail_shape_and_list_item_projection` | 通过 | 0.664 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_detail_forbidden_for_other_employee_without_leakage` | 通过 | 0.687 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_claim_sets_state_and_conflict_keeps_assignee` | 通过 | 0.821 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_priority_change_is_staff_only_and_recalculates_sla` | 失败 | 0.649 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_assign_validates_target_and_updates_workbench_filter` | 失败 | 0.827 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_resolve_requires_in_progress_and_note_length` | 通过 | 0.785 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_comment_validation_and_audit_history` | 通过 | 0.609 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_internal_note_is_hidden_from_employee` | 通过 | 0.891 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_close_and_reopen_are_requester_only` | 通过 | 0.85 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_closed_ticket_is_read_only` | 失败 | 0.856 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_home_shell_anchors_and_role_nav_defaults` | 通过 | 0.446 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_static_assets_content_type_and_missing_asset_404` | 通过 | 0.45 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_no_external_resources_or_cdn` | 通过 | 0.002 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_app_js_escape_helpers_and_no_eval` | 失败 | 0.001 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_dialog_a11y_semantics_and_closed_readonly_copy` | 通过 | 0.001 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_styles_accessibility_and_responsive_tokens` | 失败 | 0.001 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_status_and_priority_labels_are_text_not_color_only` | 通过 | 0.001 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_frontend_endpoints_and_hash_routes_match_real_api` | 失败 | 0.001 |

## 失败与错误明细

- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_011_comment_appended_and_blank_rejected**：AssertionError: assert (False or 2 >= 3)  +  where False = any(<generator object test_ac_011_comment_appended_and_blank_rejected.<locals>.<genexpr> at 0x000002A12E54ED40>)  +  and   2 = len([{'id': 1, 'ticket_id': 1, 'action': 'created', 'actor': {'id': 1, 'display_name': '张敏', 'role': 'employee'}, ...}, {'id': 2, 'ticket_id': 1, 'action': 'commented', 'actor': {'id': 1, 'display_name': '张敏', 'role': 'employee'}, ...}])
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_014_close_readonly_and_reopen_returns_to_queue**：AssertionError: closed 工单 resolve 期望 409 实际 403 assert 403 == 409  +  where 403 = <Response [403 Forbidden]>.status_code
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_019_ac_020_bootstrap_new_db_and_restart_keeps_data**：AssertionError: 无法从响应中解析用户列表，实际键：['error']
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_login_demo_accounts_session_cookie_and_logout**：assert 401 == 400  +  where 401 = <Response [401 Unauthorized]>.status_code
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_passwords_are_hashed_and_never_echoed**：sqlite3.OperationalError: no such table: users
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_create_ticket_field_validation_returns_400**：AssertionError: title 非法应返回 400，实际 201: {"ticket":{"id":1,"code":"DF-000001","title":"","category":"硬件","priority":"low","status":"new","requester":{"id":1,"display_name":"张敏","role":"employee"},"requester_name":"张敏","assignee":null,"assign assert 201 == 400  +  where 201 = <Response [201 Created]>.status_code
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_priority_change_is_staff_only_and_recalculates_sla**：assert (500 == 400)  +  where 500 = <Response [500 Internal Server Error]>.status_code
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_assign_validates_target_and_updates_workbench_filter**：KeyError: '张敏'
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_closed_ticket_is_read_only**：AssertionError: closed 工单 /api/tickets/DF-000001/reopen 应返回 409，实际 403: {"error":{"code":"FORBIDDEN","message":"只有工单提交人可以重新打开工单","fields":{}}} assert 403 == 409  +  where 403 = <Response [403 Forbidden]>.status_code
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_app_js_escape_helpers_and_no_eval**：AssertionError: escapeHtml 未被广泛使用 assert 2 >= 5  +  where 2 = <built-in method count of str object at 0x000002A12C438EF0>('escapeHtml(')  +    where <built-in method count of str object at 0x000002A12C438EF0> = "/* DeskFlow 前端：原生 ES2020 + hash 路由 + 同源 API，无构建链、无外部资源。\n   契约源：product/contracts.md（§2 接口 / §3 前端锚点）、ui_design/desig...  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);\n  else boot();\n})();\n".count
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_styles_accessibility_and_responsive_tokens**：AssertionError: assert (':root' in '/* DeskFlow 样式 —— 令牌取自 ui-design/design-system.json（1.0.0）\n   方向：工单票据感（暖纸画布 + 深墨蓝主色 + 陶土橙唯一强调色），细边框分层，无渐变/玻璃拟态 */\n\... }\n  .skeleton { animation: none; }\n}\n\n@media print { .topbar, .toast-region, .error-banner { display: none; } }\n' and '--color-' in '/* DeskFlow 样式 —— 令牌取自 ui-design/design-system.json（1.0.0）\n   方向：工单票据感（暖纸画布 + 深墨蓝主色 + 陶土橙唯一强调色），细边框分层，无渐变/玻璃拟态 */\n\... }\n  .skeleton { animation: none; }\n}\n\n@media print { .topbar, .toast-region, .er... [truncated; full report in element text]
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_frontend_endpoints_and_hash_routes_match_real_api**：AssertionError: app.js 缺少状态动作 /claim assert '/claim' in "/* DeskFlow 前端：原生 ES2020 + hash 路由 + 同源 API，无构建链、无外部资源。\n   契约源：product/contracts.md（§2 接口 / §3 前端锚点）、ui_design/desig...  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);\n  else boot();\n})();\n"

## 原始输出（末尾）

```text
s = assets["js"]
        assert "escapeHtml" in js, "缺少 escapeHtml 转义函数"
>       assert js.count("escapeHtml(") >= 5, "escapeHtml 未被广泛使用"
E       AssertionError: escapeHtml 未被广泛使用
E       assert 2 >= 5
E        +  where 2 = <built-in method count of str object at 0x000002A12C438EF0>('escapeHtml(')
E        +    where <built-in method count of str object at 0x000002A12C438EF0> = "/* DeskFlow 前端：原生 ES2020 + hash 路由 + 同源 API，无构建链、无外部资源。\n   契约源：product/contracts.md（§2 接口 / §3 前端锚点）、ui_design/desig...  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);\n  else boot();\n})();\n".count

tests\test_ui.py:139: AssertionError
_______________ test_styles_accessibility_and_responsive_tokens _______________

assets = {'html': '<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n  <meta charset="utf-8">\n  <meta name="viewport" content="wid...me': {...}, 'password': {...}}, 'additionalProperties': False, 'type': 'object', 'title': 'LoginPayload'}, ...}}}, ...}

    def test_styles_accessibility_and_responsive_tokens(assets):
        css = assets["css"]
        assert ":focus-visible" in css, "缺少可见焦点样式（NFR-005）"
        assert "prefers-reduced-motion" in css, "缺少 reduced-motion 适配"
        assert re.search(r"max-width:\s*640px", css), "缺少 640px 窄屏折卡片断点（NFR-006）"
        assert re.search(r"max-width:\s*1023px", css), "缺少桌面/平板断点"
        assert "overflow-wrap" in css and re.search(r"min-width:\s*0", css), "缺少防横向溢出规则"
        assert ".sr-only" in css, "缺少 sr-only 工具类"
        assert "[data-status" in css and "[data-priority" in css and "[data-sla" in css, (
            "状态/优先级/SLA 语义选择器缺失"
        )
        assert "44px" in css, "窄屏点击目标应 ≥44px"
        # 令牌：主题变量集中声明
>       assert ":root" in css and "--color-" in css
E       AssertionError: assert (':root' in '/* DeskFlow 样式 —— 令牌取自 ui-design/design-system.json（1.0.0）\n   方向：工单票据感（暖纸画布 + 深墨蓝主色 + 陶土橙唯一强调色），细边框分层，无渐变/玻璃拟态 */\n\... }\n  .skeleton { animation: none; }\n}\n\n@media print { .topbar, .toast-region, .error-banner { display: none; } }\n' and '--color-' in '/* DeskFlow 样式 —— 令牌取自 ui-design/design-system.json（1.0.0）\n   方向：工单票据感（暖纸画布 + 深墨蓝主色 + 陶土橙唯一强调色），细边框分层，无渐变/玻璃拟态 */\n\... }\n  .skeleton { animation: none; }\n}\n\n@media print { .topbar, .toast-region, .error-banner { display: none; } }\n')

tests\test_ui.py:177: AssertionError
___________ test_frontend_endpoints_and_hash_routes_match_real_api ____________

assets = {'html': '<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n  <meta charset="utf-8">\n  <meta name="viewport" content="wid...me': {...}, 'password': {...}}, 'additionalProperties': False, 'type': 'object', 'title': 'LoginPayload'}, ...}}}, ...}

    def test_frontend_endpoints_and_hash_routes_match_real_api(assets):
        js = assets["js"]
        for endpoint in FRONTEND_ENDPOINTS:
            assert endpoint in js, f"app.js 未调用 {endpoint}"
        for action in ("/claim", "/priority", "/assign", "/resolve", "/close", "/reopen", "/comments"):
>           assert action in js, f"app.js 缺少状态动作 {action}"
E           AssertionError: app.js 缺少状态动作 /claim
E           assert '/claim' in "/* DeskFlow 前端：原生 ES2020 + hash 路由 + 同源 API，无构建链、无外部资源。\n   契约源：product/contracts.md（§2 接口 / §3 前端锚点）、ui_design/desig...  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);\n  else boot();\n})();\n"

tests\test_ui.py:200: AssertionError
============================== warnings summary ===============================
..\..\..\.venv\Lib\site-packages\fastapi\testclient.py:1
  D:\Project\Multi-JAgent\.venv\Lib\site-packages\fastapi\testclient.py:1: StarletteDeprecationWarning: Using `httpx` with `starlette.testclient` is deprecated; install `httpx2` instead.
    from starlette.testclient import TestClient as TestClient  # noqa

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ===========================
FAILED tests\test_acceptance.py::test_ac_011_comment_appended_and_blank_rejected
FAILED tests\test_acceptance.py::test_ac_014_close_readonly_and_reopen_returns_to_queue
FAILED tests\test_acceptance.py::test_ac_019_ac_020_bootstrap_new_db_and_restart_keeps_data
FAILED tests\test_api.py::test_login_demo_accounts_session_cookie_and_logout
FAILED tests\test_api.py::test_passwords_are_hashed_and_never_echoed - sqlite...
FAILED tests\test_api.py::test_create_ticket_field_validation_returns_400 - A...
FAILED tests\test_api.py::test_priority_change_is_staff_only_and_recalculates_sla
FAILED tests\test_api.py::test_assign_validates_target_and_updates_workbench_filter
FAILED tests\test_api.py::test_closed_ticket_is_read_only - AssertionError: c...
FAILED tests\test_ui.py::test_app_js_escape_helpers_and_no_eval - AssertionEr...
FAILED tests\test_ui.py::test_styles_accessibility_and_responsive_tokens - As...
FAILED tests\test_ui.py::test_frontend_endpoints_and_hash_routes_match_real_api
```

> 本报告由 Multi-JAgent 的 `run_tests` 工具在真实执行 pytest 后自动生成，内容来自 JUnit XML 与进程输出。
