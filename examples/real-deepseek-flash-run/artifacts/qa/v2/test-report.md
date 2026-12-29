# DeskFlow 自动化测试报告

- **结论**：未通过
- **执行时间**：2026-12-29T16:24:50Z（UTC）
- **命令**：`python -m pytest tests -q`
- **耗时**：30.08 秒
- **统计**：总计 50 · 通过 38 · 失败 12 · 错误 0 · 跳过 0
- **退出码**：1

## 用例明细

| 用例 | 结果 | 耗时(s) |
| --- | --- | --- |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_001_submit_ticket_appears_in_my_tickets_and_workbench` | 通过 | 0.735 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_002_invalid_submit_returns_400_field_level_errors` | 通过 | 0.511 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_003_ac_004_ac_005_my_tickets_scope_search_and_empty_state` | 通过 | 0.767 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_006_detail_is_shared_source_of_truth` | 通过 | 0.504 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_007_other_employee_gets_403_without_any_content_leak` | 通过 | 0.671 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_008_workbench_defaults_and_filters` | 通过 | 0.746 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_009_claim_sets_assignee_and_second_claim_conflicts_409` | 通过 | 0.748 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_010_priority_and_assign_change_is_audited_and_filterable` | 通过 | 0.915 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_011_comment_appended_and_blank_rejected` | 失败 | 0.731 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_012_internal_note_never_reaches_employee_responses` | 通过 | 0.663 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_013_resolve_requires_note_of_five_chars` | 通过 | 0.737 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_014_close_readonly_and_reopen_returns_to_queue` | 通过 | 0.933 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_015_overview_reports_queue_and_sla_metrics` | 通过 | 0.95 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_016_metric_values_match_drill_down_list_totals` | 通过 | 1.343 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_017_demo_accounts_login_and_session_guard` | 失败 | 0.498 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_018_role_boundaries_enforced_server_side` | 通过 | 0.835 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_019_ac_020_bootstrap_new_db_and_restart_keeps_data` | 失败 | 0.838 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_health_and_openapi_expose_contract_paths` | 通过 | 0.482 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_unauthenticated_access_returns_401_with_error_body` | 通过 | 0.488 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_login_demo_accounts_session_cookie_and_logout` | 失败 | 0.532 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_passwords_are_hashed_and_never_echoed` | 失败 | 0.004 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_create_ticket_defaults_and_audit_event` | 通过 | 0.643 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_create_ticket_field_validation_returns_400` | 失败 | 0.644 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_list_defaults_pagination_and_page_size_clamp` | 通过 | 1.035 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_list_filters_search_and_priority_sort` | 通过 | 0.821 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_list_invalid_query_params_return_400_with_fields` | 通过 | 0.543 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_employee_scope_is_forced_to_mine` | 通过 | 0.761 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_ticket_detail_shape_and_list_item_projection` | 通过 | 0.592 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_detail_forbidden_for_other_employee_without_leakage` | 通过 | 0.766 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_claim_sets_state_and_conflict_keeps_assignee` | 通过 | 0.773 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_priority_change_is_staff_only_and_recalculates_sla` | 失败 | 0.633 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_assign_validates_target_and_updates_workbench_filter` | 通过 | 0.9 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_resolve_requires_in_progress_and_note_length` | 通过 | 0.545 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_comment_validation_and_audit_history` | 通过 | 0.33 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_internal_note_is_hidden_from_employee` | 通过 | 0.518 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_close_and_reopen_are_requester_only` | 通过 | 0.447 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_closed_ticket_is_read_only` | 通过 | 0.522 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_probe_tmp::test_probe_ticket_title_empty` | 失败 | 0.316 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_probe_tmp::test_probe_priority_invalid` | 失败 | 0.366 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_probe_tmp::test_probe_login_wrong_password` | 失败 | 0.279 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_probe_tmp::test_probe_comment_events` | 失败 | 0.4 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_probe_tmp::test_probe_users_endpoint` | 失败 | 0.394 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_home_shell_anchors_and_role_nav_defaults` | 通过 | 0.286 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_static_assets_content_type_and_missing_asset_404` | 通过 | 0.286 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_no_external_resources_or_cdn` | 通过 | 0.002 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_app_js_escape_helpers_and_no_eval` | 通过 | 0.002 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_dialog_a11y_semantics_and_closed_readonly_copy` | 通过 | 0.001 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_styles_accessibility_and_responsive_tokens` | 通过 | 0.001 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_status_and_priority_labels_are_text_not_color_only` | 通过 | 0.001 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_frontend_endpoints_and_hash_routes_match_real_api` | 通过 | 0.002 |

## 失败与错误明细

- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_011_comment_appended_and_blank_rejected**：AssertionError: assert (False or 2 >= 3)  +  where False = any(<generator object test_ac_011_comment_appended_and_blank_rejected.<locals>.<genexpr> at 0x0000011986106E30>)  +  and   2 = len([{'id': 1, 'ticket_id': 1, 'action': 'created', 'actor': {'id': 1, 'display_name': '张敏', 'role': 'employee'}, ...}, {'id': 2, 'ticket_id': 1, 'action': 'commented', 'actor': {'id': 1, 'display_name': '张敏', 'role': 'employee'}, ...}])
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_017_demo_accounts_login_and_session_guard**：assert 400 == 401  +  where 400 = <Response [400 Bad Request]>.status_code
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_019_ac_020_bootstrap_new_db_and_restart_keeps_data**：AssertionError: 无法从响应中解析用户列表，实际键：['error']
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_login_demo_accounts_session_cookie_and_logout**：assert 400 == 401  +  where 400 = <Response [400 Bad Request]>.status_code
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_passwords_are_hashed_and_never_echoed**：sqlite3.OperationalError: no such table: users
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_create_ticket_field_validation_returns_400**：AssertionError: title 非法应返回 400，实际 201: {"ticket":{"id":1,"code":"DF-000001","title":"","category":"硬件","priority":"low","status":"new","requester":{"id":1,"display_name":"张敏","role":"employee"},"requester_name":"张敏","assignee":null,"assign assert 201 == 400  +  where 201 = <Response [201 Created]>.status_code
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_priority_change_is_staff_only_and_recalculates_sla**：assert (500 == 400)  +  where 500 = <Response [500 Internal Server Error]>.status_code
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_probe_tmp::test_probe_ticket_title_empty**：AssertionError: PROBE ticket_empty -> 400 {"error":{"code":"VALIDATION_ERROR","message":"标题不能为空","fields":{"title":"标题不能为空"}}}
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_probe_tmp::test_probe_priority_invalid**：AssertionError: PROBE priority_invalid -> 400 {"error":{"code":"VALIDATION_ERROR","message":"请选择有效的优先级","fields":{"priority":"请选择有效的优先级"}}}
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_probe_tmp::test_probe_login_wrong_password**：AssertionError: PROBE login_wrong -> 400 {"error":{"code":"INVALID_CREDENTIALS","message":"用户名或密码不正确","fields":{"username":"用户名或密码不正确","password":"用户名或密码不正确"}}}
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_probe_tmp::test_probe_comment_events**：AssertionError: PROBE comments -> first=201 second=201 events=[('created', '张敏'), ('commented', '张敏'), ('commented', '李伟')] comments=2
- **runs.run-20261229-152613-3bb0d3.workspace.tests.test_probe_tmp::test_probe_users_endpoint**：AssertionError: PROBE users -> anon=401 {"error":{"code":"UNAUTHENTICATED","message":"请先登录后再访问","fields":{}}} \| emp=403 {"error":{"code":"FORBIDDEN","message":"只有支持工程师或服务台负责人可以执行该操作","fields":{}}} \| pw=deskflow123

## 原始输出（末尾）

```text
, "category": "硬件", "priority": "low",
        })
>       raise AssertionError(f"PROBE ticket_empty -> {resp.status_code} {resp.text[:300]}")
E       AssertionError: PROBE ticket_empty -> 400 {"error":{"code":"VALIDATION_ERROR","message":"标题不能为空","fields":{"title":"标题不能为空"}}}

tests\test_probe_tmp.py:13: AssertionError
_________________________ test_probe_priority_invalid _________________________

clients = <function clients.<locals>._make at 0x000001198764AFC0>

    def test_probe_priority_invalid(clients):
        emp = clients(EMPLOYEE)
        agent = clients(AGENT)
        code = create_ticket(emp)["code"]
        resp = agent.post(f"/api/tickets/{code}/priority", json={"priority": "blocker"})
>       raise AssertionError(f"PROBE priority_invalid -> {resp.status_code} {resp.text[:300]}")
E       AssertionError: PROBE priority_invalid -> 400 {"error":{"code":"VALIDATION_ERROR","message":"请选择有效的优先级","fields":{"priority":"请选择有效的优先级"}}}

tests\test_probe_tmp.py:21: AssertionError
_______________________ test_probe_login_wrong_password _______________________

clients = <function clients.<locals>._make at 0x00000119872D6B60>

    def test_probe_login_wrong_password(clients):
        anon = clients()
        resp = anon.post("/api/auth/login", json={"username": EMPLOYEE, "password": "wrong-password"})
>       raise AssertionError(f"PROBE login_wrong -> {resp.status_code} {resp.text[:300]}")
E       AssertionError: PROBE login_wrong -> 400 {"error":{"code":"INVALID_CREDENTIALS","message":"用户名或密码不正确","fields":{"username":"用户名或密码不正确","password":"用户名或密码不正确"}}}

tests\test_probe_tmp.py:27: AssertionError
__________________________ test_probe_comment_events __________________________

clients = <function clients.<locals>._make at 0x0000011987727560>

    def test_probe_comment_events(clients):
        emp = clients(EMPLOYEE)
        agent = clients(AGENT)
        code = create_ticket(emp)["code"]
        first = emp.post(f"/api/tickets/{code}/comments", json={"body": "员工补充说明第一条"})
        second = agent.post(f"/api/tickets/{code}/comments", json={"body": "工程师回复说明第二条"})
        detail = emp.get(f"/api/tickets/{code}").json()
        summary = [(e.get("action"), e.get("actor", {}).get("display_name")) for e in detail["events"]]
>       raise AssertionError(
            f"PROBE comments -> first={first.status_code} second={second.status_code} "
            f"events={summary} comments={len(detail['comments'])}"
        )
E       AssertionError: PROBE comments -> first=201 second=201 events=[('created', '张敏'), ('commented', '张敏'), ('commented', '李伟')] comments=2

tests\test_probe_tmp.py:38: AssertionError
__________________________ test_probe_users_endpoint __________________________

clients = <function clients.<locals>._make at 0x00000119876E4A40>

    def test_probe_users_endpoint(clients):
        anon = clients()
        emp = clients(EMPLOYEE)
        a = anon.get("/api/users")
        e = emp.get("/api/users")
>       raise AssertionError(
            f"PROBE users -> anon={a.status_code} {a.text[:150]} | emp={e.status_code} {e.text[:150]} | pw={DEMO_PASSWORD}"
        )
E       AssertionError: PROBE users -> anon=401 {"error":{"code":"UNAUTHENTICATED","message":"请先登录后再访问","fields":{}}} | emp=403 {"error":{"code":"FORBIDDEN","message":"只有支持工程师或服务台负责人可以执行该操作","fields":{}}} | pw=deskflow123

tests\test_probe_tmp.py:49: AssertionError
============================== warnings summary ===============================
..\..\..\.venv\Lib\site-packages\fastapi\testclient.py:1
  D:\Project\Multi-JAgent\.venv\Lib\site-packages\fastapi\testclient.py:1: StarletteDeprecationWarning: Using `httpx` with `starlette.testclient` is deprecated; install `httpx2` instead.
    from starlette.testclient import TestClient as TestClient  # noqa

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ===========================
FAILED tests\test_acceptance.py::test_ac_011_comment_appended_and_blank_rejected
FAILED tests\test_acceptance.py::test_ac_017_demo_accounts_login_and_session_guard
FAILED tests\test_acceptance.py::test_ac_019_ac_020_bootstrap_new_db_and_restart_keeps_data
FAILED tests\test_api.py::test_login_demo_accounts_session_cookie_and_logout
FAILED tests\test_api.py::test_passwords_are_hashed_and_never_echoed - sqlite...
FAILED tests\test_api.py::test_create_ticket_field_validation_returns_400 - A...
FAILED tests\test_api.py::test_priority_change_is_staff_only_and_recalculates_sla
FAILED tests\test_probe_tmp.py::test_probe_ticket_title_empty - AssertionErro...
FAILED tests\test_probe_tmp.py::test_probe_priority_invalid - AssertionError:...
FAILED tests\test_probe_tmp.py::test_probe_login_wrong_password - AssertionEr...
FAILED tests\test_probe_tmp.py::test_probe_comment_events - AssertionError: P...
FAILED tests\test_probe_tmp.py::test_probe_users_endpoint - AssertionError: P...
```

> 本报告由 Multi-JAgent 的 `run_tests` 工具在真实执行 pytest 后自动生成，内容来自 JUnit XML 与进程输出。
