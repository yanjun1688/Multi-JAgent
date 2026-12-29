# DeskFlow 自动化测试报告

- **结论**：通过
- **执行时间**：2026-12-29T16:43:58Z（UTC）
- **命令**：`python -m pytest tests -q`
- **耗时**：22.13 秒
- **统计**：总计 47 · 通过 47 · 失败 0 · 错误 0 · 跳过 0
- **退出码**：0

## 用例明细

| 用例 | 结果 | 耗时(s) |
| --- | --- | --- |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_001_employee_submits_ticket` | 通过 | 0.497 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_002_title_and_description_validation` | 通过 | 0.36 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_003_my_tickets_only_contains_own` | 通过 | 0.508 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_004_keyword_search_and_filters` | 通过 | 0.455 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_005_empty_state_returns_empty_list` | 通过 | 0.415 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_006_ticket_detail_exposes_progress` | 通过 | 0.542 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_007_other_employee_gets_403_without_content_leak` | 通过 | 0.468 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_008_workbench_queue_filters_and_default_sort` | 通过 | 0.612 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_009_claim_ticket_and_conflict` | 通过 | 0.626 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_010_priority_and_assign_change_visible_in_workbench` | 通过 | 0.773 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_011_comment_appears_with_author_and_event` | 通过 | 0.478 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_012_internal_note_visibility` | 通过 | 0.67 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_013_resolve_requires_note_and_sets_resolved` | 通过 | 0.621 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_014_requester_closes_or_reopens_and_closed_is_readonly` | 通过 | 0.907 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_015_overview_metrics_on_known_dataset` | 通过 | 0.766 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_016_metric_drill_matches_workbench_total` | 通过 | 1.078 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_017_demo_accounts_session_cookie_and_logout` | 通过 | 0.524 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_018_role_violations_return_403` | 通过 | 0.699 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_acceptance::test_ac_019_ac_020_bootstrap_new_db_and_restart_keeps_data` | 通过 | 0.664 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_health_and_openapi_expose_contract_paths` | 通过 | 0.255 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_unauthenticated_access_returns_401_with_error_body` | 通过 | 0.263 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_login_demo_accounts_session_cookie_and_logout` | 通过 | 0.381 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_passwords_are_hashed_and_never_echoed` | 通过 | 0.397 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_create_ticket_defaults_and_audit_event` | 通过 | 0.372 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_create_ticket_field_validation_returns_400` | 通过 | 0.337 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_list_defaults_pagination_and_page_size_clamp` | 通过 | 0.676 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_list_filters_search_and_priority_sort` | 通过 | 0.437 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_list_invalid_query_params_return_400_with_fields` | 通过 | 0.328 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_employee_scope_is_forced_to_mine` | 通过 | 0.45 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_ticket_detail_shape_and_list_item_projection` | 通过 | 0.37 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_detail_forbidden_for_other_employee_without_leakage` | 通过 | 0.388 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_claim_sets_state_and_conflict_keeps_assignee` | 通过 | 0.458 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_priority_change_is_staff_only_and_recalculates_sla` | 通过 | 0.39 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_assign_validates_target_and_updates_workbench_filter` | 通过 | 0.556 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_resolve_requires_in_progress_and_note_length` | 通过 | 0.402 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_comment_validation_and_audit_history` | 通过 | 0.323 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_internal_note_is_hidden_from_employee` | 通过 | 0.481 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_close_and_reopen_are_requester_only` | 通过 | 0.438 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_api::test_closed_ticket_is_read_only` | 通过 | 0.57 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_home_shell_anchors_and_role_nav_defaults` | 通过 | 0.279 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_static_assets_content_type_and_missing_asset_404` | 通过 | 0.246 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_no_external_resources_or_cdn` | 通过 | 0.002 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_app_js_escape_helpers_and_no_eval` | 通过 | 0.002 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_dialog_a11y_semantics_and_closed_readonly_copy` | 通过 | 0.001 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_styles_accessibility_and_responsive_tokens` | 通过 | 0.0 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_status_and_priority_labels_are_text_not_color_only` | 通过 | 0.001 |
| `runs.run-20261229-152613-3bb0d3.workspace.tests.test_ui::test_frontend_endpoints_and_hash_routes_match_real_api` | 通过 | 0.001 |

## 原始输出（末尾）

```text
...............................................                          [100%]
============================== warnings summary ===============================
..\..\..\.venv\Lib\site-packages\fastapi\testclient.py:1
  D:\Project\Multi-JAgent\.venv\Lib\site-packages\fastapi\testclient.py:1: StarletteDeprecationWarning: Using `httpx` with `starlette.testclient` is deprecated; install `httpx2` instead.
    from starlette.testclient import TestClient as TestClient  # noqa

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
```

> 本报告由 Multi-JAgent 的 `run_tests` 工具在真实执行 pytest 后自动生成，内容来自 JUnit XML 与进程输出。
