# DeskFlow 自动化测试报告

- **结论**：通过
- **执行时间**：2026-12-29T15:04:38Z（UTC）
- **命令**：`python -m pytest tests -q`
- **耗时**：8.52 秒
- **统计**：总计 46 · 通过 46 · 失败 0 · 错误 0 · 跳过 0
- **退出码**：0

## 用例明细

| 用例 | 结果 | 耗时(s) |
| --- | --- | --- |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_acceptance::test_ac_001_overview_metrics_reflect_current_queue` | 通过 | 0.116 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_acceptance::test_ac_002_search_and_filters_can_be_combined_and_cleared` | 通过 | 0.097 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_acceptance::test_ac_003_employee_submission_appears_at_top_of_its_priority_band` | 通过 | 0.12 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_acceptance::test_ac_004_ticket_moves_through_lifecycle_and_can_be_reopened` | 通过 | 0.161 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_acceptance::test_ac_005_collaboration_comments_are_visible_to_the_next_reader` | 通过 | 0.212 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_acceptance::test_ac_006_sla_is_measured_against_priority_targets` | 通过 | 0.134 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_acceptance::test_ac_007_interface_exposes_accessible_responsive_contract` | 通过 | 0.202 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_acceptance::test_ac_008_data_survives_an_application_restart_without_reseeding` | 通过 | 0.173 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_health_contract` | 通过 | 0.081 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_seeded_tickets_are_sorted_active_first` | 通过 | 0.07 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_filter_by_status_priority_category_and_requester[params0-TK-1042]` | 通过 | 0.079 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_filter_by_status_priority_category_and_requester[params1-TK-1041]` | 通过 | 0.078 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_filter_by_status_priority_category_and_requester[params2-TK-1041]` | 通过 | 0.088 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_filter_by_status_priority_category_and_requester[params3-TK-1040]` | 通过 | 0.08 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_filter_by_status_priority_category_and_requester[params4-TK-1042]` | 通过 | 0.09 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_filter_by_status_priority_category_and_requester[params5-TK-1034]` | 通过 | 0.087 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_search_matches_title_description_id_and_requester` | 通过 | 0.139 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_search_treats_like_wildcards_as_literal_characters` | 通过 | 0.09 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_invalid_filters_are_rejected` | 通过 | 0.088 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_create_ticket_defaults_and_persistence` | 通过 | 0.139 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_create_ticket_validation[overrides0]` | 通过 | 0.094 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_create_ticket_validation[overrides1]` | 通过 | 0.09 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_create_ticket_validation[overrides2]` | 通过 | 0.091 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_create_ticket_validation[overrides3]` | 通过 | 0.091 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_create_ticket_validation[overrides4]` | 通过 | 0.094 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_create_ticket_validation[overrides5]` | 通过 | 0.102 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_create_ticket_validation[overrides6]` | 通过 | 0.104 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_create_ticket_validation[overrides7]` | 通过 | 0.096 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_create_ticket_validation[overrides8]` | 通过 | 0.104 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_create_ticket_validation[overrides9]` | 通过 | 0.095 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_create_ticket_validation[overrides10]` | 通过 | 0.096 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_get_unknown_ticket_returns_404` | 通过 | 0.08 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_ticket_lifecycle_sets_and_clears_resolved_at` | 通过 | 0.195 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_patch_assignee_priority_and_reject_empty_or_unknown` | 通过 | 0.161 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_comments_are_persisted_counted_and_timestamped` | 通过 | 0.182 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_stats_counts_sla_and_distributions` | 通过 | 0.087 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_stats_follow_a_new_ticket_through_to_resolution` | 通过 | 0.152 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_api::test_openapi_and_swagger_docs_are_available` | 通过 | 0.137 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_ui::test_index_serves_the_application_shell` | 通过 | 0.076 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_ui::test_static_assets_are_served_with_correct_content_types` | 通过 | 0.094 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_ui::test_frontend_uses_real_api_endpoints_and_escapes_untrusted_text` | 通过 | 0.082 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_ui::test_frontend_has_dialog_keyboard_and_overlay_contracts` | 通过 | 0.078 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_ui::test_styles_define_focus_motion_and_responsive_rules` | 通过 | 0.084 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_ui::test_application_is_self_contained_for_offline_use` | 通过 | 0.103 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_ui::test_ui_copy_and_brand_are_present` | 通过 | 0.094 |
| `runs.run-20261229-150437-88f4d3.workspace.tests.test_ui::test_api_404_is_json_even_when_ui_routes_exist` | 通过 | 0.084 |

## 原始输出（末尾）

```text
..............................................                           [100%]
============================== warnings summary ===============================
..\..\..\.venv\Lib\site-packages\fastapi\testclient.py:1
  D:\Project\Multi-JAgent\.venv\Lib\site-packages\fastapi\testclient.py:1: StarletteDeprecationWarning: Using `httpx` with `starlette.testclient` is deprecated; install `httpx2` instead.
    from starlette.testclient import TestClient as TestClient  # noqa

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
```

> 本报告由 Multi-JAgent 的 `run_tests` 工具在真实执行 pytest 后自动生成，内容来自 JUnit XML 与进程输出。
