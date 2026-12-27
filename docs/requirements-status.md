# Requirements status

Each requirement from the Software Requirements Specification (draft 0.1) for this MVP.

- **Done** means it is implemented and a test shows it. Tests named `e2e` drive real Chrome, and the rest run in `pytest`.
- **Partial** says what is missing.
- **Not done** means it is out of this MVP.

Claude Opus 5.5 has been run live on Anthropic's API, and Gemini on Vertex AI has answered real questions in hand testing, without a scored run. No other provider has been run live, including Claude on Vertex AI and the Gemini API, so anything marked "fake server" ran against the real SDK and a local server speaking the provider's wire format.

## Page capture

| ID | Priority | Status | Evidence or gap |
|---|---|---|---|
| CAP-1 | MUST | Done | `test_examples.py` reads every example, none annotated |
| CAP-2 | MUST | Done | `test_probe_reads_a_real_grid_filter_and_sort` (e2e), `test_table_reports_filter_sort_selection_and_hidden_columns` |
| CAP-3 | MUST | Done | `test_capture.py`, plus `ui.pyplot` line data and `ui.mermaid`, which were optional |
| CAP-4 | SHOULD | Done | `test_snapshot_is_built_when_the_user_asks_not_before` |
| CAP-5 | SHOULD, prov. | Done | `test_probe_reads_real_chart_zoom_and_legend` (e2e). Spike S1's formal bake-off against DOM and screenshots was not run |
| CAP-6 | SHOULD | Done | `[kind-id]` on each entry, or your own with `describe(id=)` |
| CAP-7 | MUST | Done | [visibility-policy.md](visibility-policy.md), `test_visibility_policy_*`, `test_inactive_tabs_are_read_by_default_and_marked_as_not_on_screen`, `test_collapsed_expansions_and_carousel_slides_are_read_by_default_too`, `test_carousels_and_collapsed_sections_are_read_and_their_sources_open_them` (e2e), `test_other_tabs_are_read_with_the_filters_left_on_them_and_a_source_opens_its_tab` (e2e) |
| CAP-8 | MAY | Done, not run on a real model | Off unless `screenshots=` is passed: `test_screenshots_are_off_by_default_and_nothing_mentions_them`. Offered only for allowed elements on screen, to models that take images: `test_look_at_is_offered_for_unreadable_widgets_on_screen_only`, `test_look_at_needs_a_model_that_takes_images`. Real widgets captured in Chrome, with withheld parts painted over: `test_screenshots_capture_real_widgets_with_withheld_parts_painted_over` (e2e). Wire formats against local servers: `test_anthropic_gets_the_image_inside_the_tool_result`, `test_openai_gets_the_image_in_a_user_message_after_the_tool_message`, `test_gemini_gets_the_image_in_the_function_response_from_gemini_3` |
| CAP-9 | SHOULD | Done | `serializer=`, `json_serializer` |

## Context size and budget

| ID | Priority | Status | Evidence or gap |
|---|---|---|---|
| CTX-1 | MUST | Done | `test_budget_holds_for_random_shapes`, and `test_live_budget_holds` against the real token counting endpoint. The budget uses an estimate unless `count_tokens=` is given |
| CTX-2 | MUST | Done | `test_large_table_is_a_summary_plus_a_visible_notice`, `tools.py` |
| CTX-3 | SHOULD | Done | `test_long_series_is_narrated_from_python_statistics` |
| CTX-4 | MUST | Done | `test_a_long_session_does_not_grow_without_limit` |
| CTX-5 | SHOULD | Done | Example 09, including `available` as a function |

## Assistant panel

| ID | Priority | Status | Evidence or gap |
|---|---|---|---|
| UI-1 | MUST | Done | Every example, and `test_quickstart_*` (e2e) |
| UI-2 | MUST | Done | `test_panel_makes_room_for_a_host_right_drawer` (e2e) |
| UI-3 | MUST | Done | `test_host_css_cannot_reach_the_panel_and_panel_css_cannot_reach_the_host` (e2e). While open with `push=True`, a small stylesheet moves the page's right edge. `push=False` removes it |
| UI-4 | MUST | Done | `test_stop_button_cancels_the_stream_and_closes_the_engine` (e2e), `test_progress_heartbeat_during_silence` |
| UI-5 | SHOULD | Done | The same e2e test, and the engine's `finally` runs |
| UI-6 | SHOULD | Done | "What the assistant saw", used by most e2e tests |
| UI-7 | SHOULD | Done, lightly tested | Source chips work and cited IDs are checked against the snapshot. All 30 live answers cited a source. Saying "not on this page" comes from the system prompt, and was seen on a real model but not measured at scale |

## Developer integration

| ID | Priority | Status | Evidence or gap |
|---|---|---|---|
| DEV-1 | MUST, prov. | Done | Example 01. Assumption A2 still needs real apps from other developers |
| DEV-2 | MUST | Done | [models.md](models.md), examples 07 and 11. Vertex AI with a project and location, for Claude and Gemini, tested on a fake server, and Gemini on Vertex AI also by hand against Google Cloud: `test_claude_on_vertex_uses_the_project_region_and_no_api_key`, `test_gemini_on_vertex_uses_the_project_and_location` |
| DEV-3 | MUST, prov. | Done | Example 04, `test_script_mode_gets_a_panel_per_client` and `test_root_function_app_follows_sub_page_navigation` (e2e). The shared auto-index page no longer exists in NiceGUI 3 |
| DEV-4 | SHOULD | Done | `test_exact_system_prompt_override` |
| DEV-5 | SHOULD | Done | `test_usage_hook_cost_and_session_limits`. Limits are per session, so they reset on reload |
| DEV-6 | SHOULD | Partial | [versioning.md](versioning.md) is written, and CI with the pre-release job has passed on GitHub. CI does not run on a schedule, so a new NiceGUI release goes unnoticed until the next push. Releases publish through `.github/workflows/release.yml` ([releasing.md](releasing.md)), which published 0.4.0 and 0.5.0 to PyPI |

## Engines

| ID | Priority | Status | Evidence or gap |
|---|---|---|---|
| ENG-1 | MUST | Done | `engine.py`, `test_engines.py`. Cancellation closes the iterator |
| ENG-2 | SHOULD | Done | `test_async_generator_of_str`, example 06 |
| ENG-3 | MUST | Done | Live on Claude Opus 5.5, including tool rounds. OpenAI, Gemini and Vertex AI on a fake server only. Uses provider SDKs and no agent framework |
| ENG-4 | SHOULD, prov. | Done, not run live | `AdkEngine` in `engines/adk.py`, [engines.md](engines.md), example 11. `test_adk.py` runs the real ADK runner with a scripted model, and ADK's own Gemini class against a fake server. No ADK type reaches the UI layer. `LangGraphEngine` in `engines/langgraph.py` is the second framework through the same contract: `test_langgraph.py` runs the real LangGraph with a scripted model, example 17 |
| ENG-5 | SHOULD | Done, fake server | `test_local_model_through_an_openai_compatible_endpoint`. Not run against real Ollama |
| ENG-6 | MAY, prov. | Done, not measured | `CouncilEngine` in `engines/council.py`: actor, critic and mediator, on any provider. `test_council.py` checks the flow with scripted models. Built ahead of spike S3 at the owner's request, so whether it improves answers is unknown |
| ENG-7 | SHOULD | Done | `test_events.py` maps every event onto `ag-ui-protocol` |
| ENG-8 | MAY | Not done | |

## Page actions

Added after the SRS, from the design in [#22](https://github.com/axnsantana/glimpse-ai/issues/22). Tests are in `test_actions.py` unless named otherwise.

| ID | Priority | Status | Evidence or gap |
|---|---|---|---|
| ACT-1 | MUST | Done | Off unless `actions=` is passed, and the prompt keeps saying the page is read-only: `test_the_prompt_says_the_page_is_read_only_unless_there_are_actions`. Schemas from type hints, checked at setup: `test_schema_comes_from_type_hints_and_docstring`, `test_unsupported_types_fail_at_setup_not_on_a_question` |
| ACT-2 | MUST | Done | View actions run at once and are recorded: `test_a_view_action_runs_without_asking_and_is_recorded`, `test_actions_view_runs_at_once_and_the_approval_card_runs_only_what_was_allowed` (e2e) |
| ACT-3 | MUST | Done | Approval owned by the server, with frozen arguments, a random id, a timeout and deny on stop: `test_an_action_that_needs_approval_waits_and_runs_the_approved_arguments`, `test_only_the_open_card_can_be_answered`, `test_no_answer_in_time_counts_as_no`, `test_stopping_the_answer_while_a_card_is_open_runs_nothing`, `test_waiting_for_approval_does_not_count_as_engine_silence` |
| ACT-4 | MUST | Done | Availability, the cap per answer, argument checks and safe failures: `test_an_action_that_becomes_unavailable_while_the_card_is_open_does_not_run`, `test_actions_per_answer_are_capped`, `test_bad_arguments_never_reach_the_function`, `test_a_failing_action_tells_the_model_without_internals` |
| ACT-5 | SHOULD | Done | The page is read again after an action, and history, the inspector and `on_action` record it: `test_the_read_tools_see_the_page_after_an_action`, `test_the_model_is_told_what_else_an_action_changed`, `test_history_records_what_was_done_even_without_an_answer` |
| ACT-6 | MUST | Done | The direct, ADK, LangGraph and custom engines go through the same approval step: `test_the_direct_engine_runs_actions_through_the_gate`, `test_actions_reach_your_agent_and_keep_their_approval_step` (test_adk.py and test_langgraph.py), example 12. The council only reads in this version: `test_the_council_only_reads` |
| ACT-7 | SHOULD | Done | Built-in view actions with Undo, for `ui.aggrid`, `ui.echart`, `ui.plotly`, `ui.leaflet` and sections: `test_view_actions_open_the_tab_filter_sort_zoom_and_undo_in_a_real_browser` (e2e), `test_view_actions_are_offered_only_where_they_fit`, `test_an_action_can_offer_undo_once`, `test_maps_get_zoom_map_and_report_where_they_are`. For `ui.table`, search and sort: `test_controls_and_plain_tables_change_in_a_real_browser` (e2e) |
| ACT-8 | SHOULD | Done | The assistant sets page controls, asking first unless the control is marked: `test_controls.py`, `test_controls_and_plain_tables_change_in_a_real_browser` (e2e), example 12 |

Not yet measured: how often a real model acts when it should, and stays still when the user only asks a question. That needs action tasks in the reference set and a live run.

## Security and privacy

| ID | Priority | Status | Evidence or gap |
|---|---|---|---|
| SEC-1 | MUST | Done | `test_10_two_users_never_see_each_other`, `test_two_real_browser_tabs_stay_separate` (e2e), `test_no_conversation_or_page_state_at_module_level` |
| SEC-2 | MUST | Done | `test_exfiltration_attempt_loads_nothing_and_renders_nothing_active` (e2e) watches the network |
| SEC-3 | SHOULD | Done | `test_every_partial_chunk_is_safe` |
| SEC-4 | MUST | Done | Fencing, `test_page_content_cannot_close_its_fence`. Claude Opus 5.5 flagged the injection in example 08 and did not follow it, in a single try. This limits injection and does not prevent it. See [security.md](security.md) |
| SEC-5 | MUST | Done | `test_sensitive_inputs_are_withheld_by_default`, `test_exclude_fields_removes_table_columns_everywhere` |
| SEC-6 | MUST | Done | [security.md](security.md), example 09 |
| SEC-7 | SHOULD | Done | `test_redaction_runs_on_every_string_before_any_engine`, [data-flow.md](data-flow.md) |
| SEC-8 | MUST | Done | Calls run on the server, and the browser gets sanitized blocks only |
| SEC-9 | MUST | Done | No `ui.markdown` for output. Minimum NiceGUI 3.19.0, checked against all 24 published advisories |
| SEC-10 | MUST | Done | No Glimpse service exists |
| OBS-1 | SHOULD | Done | Opt-in OpenTelemetry, [observability.md](observability.md). `test_telemetry.py`, including `test_by_default_no_text_from_the_page_the_user_or_the_model_is_recorded`, and example 13 |

## Non-functional

| ID | Priority | Status | Evidence or gap |
|---|---|---|---|
| NFR-1 | MUST | Done | NiceGUI is the only required dependency, and `test_core_does_not_import_nicegui_or_any_provider` checks the imports, including ADK, google-genai and Google auth |
| NFR-2 | SHOULD | Done | Heartbeats, cancel on close and a reconnect test exist. Tested behind nginx with default timeouts: see [deploying.md](deploying.md) |
| NFR-3 | MUST | Done | `test_concurrent_sessions_*` |
| NFR-4 | SHOULD, prov. | Partial | `test_snapshot_does_not_block_the_event_loop` applies a smoke limit on 300,000 rows. Numeric targets wait for S1 |
| NFR-5 | SHOULD, prov. | Partial | 30 questions in `test_fidelity.py`, plus 4 live questions about other tabs, slides and collapsed sections. Whether the facts reach the model is tested in every run. Claude Opus 5.5 scored 30/30 live, and 4/4 on the other-section questions, in one run with a simple substring scorer and the probe off. Pass thresholds wait for spike S1 |
| NFR-6 | SHOULD | Done | `test_only_the_adapter_mentions_nicegui` |
| NFR-7 | SHOULD | Done | [nicegui-internals.md](nicegui-internals.md), `test_no_private_nicegui_attributes` |
| NFR-8 | MUST | Done | `docs/` |
| NFR-9 | SHOULD | Done | `test_failure_cases.py` |

## Open issues from the SRS

| # | Issue | Outcome |
|---|---|---|
| 1 | Check the Gemini research against the requirements | Read. Most of it agrees. See the differences below |
| 2 | The initial idea note was not read | Read. It adds nothing that changes the requirements |
| 3 | The license was not chosen | The repository already has MIT |
| 4 | Numeric targets for latency, budget and accuracy | Still waiting for spikes S0 and S1. The default budget of 16,000 tokens is a starting point |
| 5 | Minimum NiceGUI and Python versions | NiceGUI 3.19.0, Python 3.11. Supports NiceGUI 4 |
| 6 | Visibility policy | [visibility-policy.md](visibility-policy.md) |

### Where this differs from the Gemini research

- **It recommends Pydantic AI for the direct engine.** The SRS asks for near-zero dependencies and no required agent framework (NFR-1, ENG-3), so the direct engine uses provider SDKs as optional extras.
- **It stores history in `app.storage.tab`.** Glimpse keeps it on the client connection, and copies it to `app.storage.tab` only with `keep_history=True` (#15), as text, and never when tab storage is in Redis. `history=` (#61) saves conversations to a folder or a bucket.
- **Its probe example reads rows from the browser.** Glimpse reads row indices instead, because a large reply over Socket.IO can drop the connection, and the server already has the rows.
