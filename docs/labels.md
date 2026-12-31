# Labels: the panel in your language

The assistant answers in the language of the question. The panel's own texts, such as "New chat" and "Allow", are in English until you replace them:

```python
glimpse.attach(
    title='Asistente',
    labels={
        'question_placeholder': 'Pregunta sobre esta página',
        'new_chat': 'Nuevo chat',
        'approve_title': '¿Permitir que el asistente haga esto? {action}',
    },
)
```

To choose by user, pass a function. It runs when the page is built, inside the page, so it can read `app.storage.user` or the browser's language:

```python
glimpse.attach(labels=lambda: SPANISH if app.storage.user.get('language') == 'es' else {})
```

- Any text you leave out stays in English.
- Words in braces are filled in. You can move them or leave them out, but not add others.
- An unknown name raises an error, so a typo does not go unnoticed. New versions may add names, and do not rename them without a note in the changelog.
- Labels are shown as plain text, so HTML in them does nothing.
- Logs, telemetry, `on_action` and what the model reads stay in English.

Not covered: `title=`, `suggestions=` and your own actions, which you already name; the answers of the offline demo engine, which are English only; messages from a custom engine; and the raw data in "What the assistant saw".

`glimpse.LABELS` holds every name with its English text. These are all of them.

## The panel

Buttons, hints and headings.

| Name | English |
|---|---|
| `ask` | Ask |
| `open_panel` | Open {title} |
| `new_chat` | New chat |
| `close` | Close |
| `resize` | Resize the panel |
| `resize_hint` | Drag to resize. Double-click to reset. |
| `empty` | Ask about anything on this page. The assistant reads the page when you send your question. |
| `empty_agent` | Connect an agent to let it read this page. What it does shows here. |
| `question_placeholder` | Ask about this page |
| `question` | Your question |
| `send` | Send |
| `stop` | Stop |
| `send_waiting` | This question is waiting for the connection to the server. |
| `send_failed` | This question did not reach the server. Send it again to retry. |
| `send_restored` | This question was not sent before the page reloaded. Send it when you are ready. |
| `send_busy` | The assistant is still working on another question. Send this one when it is done. |
| `follow_ups` | Suggested follow-up questions |
| `sources` | Sources: |
| `show_source` | Show {source} on the page |
| `old_source` | From an earlier version of the page |
| `copy` | Copy answer |
| `copied` | Copied |
| `copy_failed` | Could not copy |
| `good_answer` | Good answer |
| `bad_answer` | Bad answer |
| `comment_placeholder` | Add a comment (optional) |
| `comment` | Comment on this answer |
| `send_comment` | Send comment |
| `feedback_thanks` | Thanks for your feedback. |
| `feedback_failed` | Your feedback could not be sent. |
| `action_done` | Done |
| `action_undone` | Undone |
| `action_declined` | Declined |
| `action_expired` | Not approved in time |
| `action_failed` | Failed |
| `action_unavailable` | Not available |
| `action_limit` | Not run |
| `undo` | Undo |
| `undo_action` | Undo: {action} |
| `approve_title` | Allow the assistant to: {action}? |
| `approve` | Allow |
| `decline` | Don't allow |
| `history` | History |
| `history_empty` | No saved conversations on this page yet. |
| `history_loading` | Loading… |
| `history_back` | Back |
| `history_delete` | Delete |
| `history_delete_this` | Delete: {title} |
| `history_confirm` | Delete for good? |
| `inspector` | What the assistant saw |
| `inspector_empty` | The page was not captured for this answer. |
| `inspector_tokens` | {tokens} of {budget} budget tokens, estimated. |
| `inspector_no_budget` | {tokens} tokens, estimated. No budget limit. |
| `inspector_dropped` | {count} older message(s) were left out to fit the budget. |
| `inspector_usage` | Model reported {input} in{cached}, {output} out{cost}. |
| `inspector_cached` | ({tokens} from cache) |
| `inspector_tools` | Tools used: |
| `inspector_actions` | Actions: |
| `inspector_approved` | (approved by the user) |
| `inspector_images` | Images sent: |
| `inspector_image` | Image of {source} |
| `inspector_system_prompt` | System prompt: |
| `inspector_context` | Developer context: |
| `inspector_page` | Page state sent: |
| `agent` | Agent |
| `agent_connect` | Connect an agent |
| `agent_connected` | Agent connected |
| `agent_disconnect` | Disconnect |

## Progress, notes and errors

What the assistant says about its own work. Names that start with `setup_` are errors in how the app is set up, which its developer usually sees first.

| Name | English |
|---|---|
| `reading` | Reading the page |
| `thinking` | Thinking |
| `reading_more` | Reading more of the page ({tool}) |
| `working` | Working ({tool}) |
| `still_working` | Still working, {seconds}s so far |
| `waiting_approval` | Waiting for your approval |
| `agent_is_working` | {agent} is working |
| `drafting` | Drafting an answer |
| `reviewing` | Checking the draft against the page |
| `revising` | Revising the answer |
| `settling` | Settling the final answer |
| `stopped` | Stopped. |
| `images_removed` | {count} image(s) in this answer were removed for safety. |
| `links_disabled` | {count} link(s) in this answer were disabled for safety. |
| `undo_failed` | Could not undo: {action}. |
| `declined_question` | The model declined to answer this question. |
| `cut_off` | This answer was cut off because it reached the output limit. |
| `filtered` | The model provider filtered this answer. |
| `invalid_tool_call` | The model sent an invalid tool call. |
| `no_answer` | The assistant finished without writing an answer. |
| `history_failed` | Your conversations could not be loaded. |
| `history_delete_failed` | The conversation could not be deleted. |
| `not_saved` | This conversation could not be saved. |
| `no_longer_saved` | This conversation was deleted, so it is no longer saved. |
| `error` | The assistant could not answer. |
| `error_details` | The assistant could not answer. The details are in the server log. |
| `error_agent` | The agent could not answer. The details are in the server log. |
| `error_empty` | The assistant finished without writing an answer. Please try again. |
| `error_timeout` | The assistant took too long to answer. |
| `error_paused` | The assistant paused to ask something, which this panel cannot show. |
| `error_usage_limit` | This session has reached its usage limit, so the assistant cannot answer more questions. |
| `error_cost_limit` | This session has reached its spending limit, so the assistant cannot answer more questions. |
| `error_busy` | The model is busy right now. Please try again in a moment. |
| `error_rate_limit` | The model provider is rate limiting this app. Please try again shortly. |
| `error_model_limit` | The model's usage limit has been reached. Please try again later. |
| `error_provider` | The model provider had a temporary problem. Please try again in a moment. |
| `error_provider_status` | The model provider returned an error ({code}). |
| `error_unreachable` | The server could not reach the model provider. |
| `error_invalid_tool_call` | The model sent an invalid tool call. Please try again. |
| `setup_no_model` | No model is configured. Set ANTHROPIC_API_KEY or OPENAI_API_KEY on the server, or pass model= to glimpse.attach(). |
| `setup_no_key` | No API key is configured on the server. Set {variable}. |
| `setup_no_project` | No Google Cloud project is configured on the server. Set GOOGLE_CLOUD_PROJECT, or pass project= to glimpse.attach(). |
| `setup_google_credentials` | The server has no usable Google Cloud credentials. Run "gcloud auth application-default login", or set GOOGLE_APPLICATION_CREDENTIALS. |
| `setup_rejected` | The model provider rejected the {what} configured on the server. |
| `setup_refused` | The model provider refused access with the credentials configured on the server. |
| `setup_model_not_found` | The model configured on the server was not found. |
| `setup_vertex_auth` | Claude on Vertex AI needs Google auth on the server. Run: {command} |
| `setup_not_installed` | {package} is not installed on the server. Run: {command} |
| `setup_prompt_too_large` | This assistant is misconfigured: its system prompt is too large for its token budget. |
| `demo_banner` | Offline demo mode: no model is connected. Answers come from simple rules over the page. Set ANTHROPIC_API_KEY on the server to use a real model. |
| `part_page` | Page |
| `part_history` | History |
| `part_question` | Question |
| `part_context` | Developer context |
| `part_system` | System prompt and tools |
| `agent_working` | An agent is working on this page |
| `agent_read_page` | Read the page |
| `agent_used_on` | Used {tool} on {element} |
| `agent_used` | Used {tool} |
| `agent_undone` | Undone: {action}. |
| `connect_intro` | Paste one of these into your agent. It then works on the tab you used last. |
| `connect_other_clients` | Claude Desktop, Cursor and other clients (JSON) |
| `connect_privacy` | The agent sees this page as you do, and can use the actions this app allows. Changes beyond the view still ask you here first. What it reads goes to the agent's own model provider. |
| `connect_token` | Keep the token private: it lets an agent on this computer use this browser's pages. Disconnect ends it. |
| `connect_tab_only` | This pairing is for this tab only, and ends when you reload it. |

## Inside an answer

What stands in place of something that was removed for safety.

| Name | English |
|---|---|
| `image_removed_named` | [image removed: {name}] |
| `image_removed` | [image removed] |
| `link_removed_host` | (link to {host} removed) |
| `link_removed` | (link removed) |

## Built-in actions

Only for the actions of `view_actions=`. Your own actions show the `label=` you gave them.

| Name | English |
|---|---|
| `action_filter_table` | Filter a table |
| `action_clear_table_filters` | Clear table filters |
| `action_sort_table` | Sort a table |
| `action_search_table` | Search a table |
| `action_zoom_chart` | Zoom a chart |
| `action_zoom_map` | Move a map |
| `action_set_series_visible` | Show or hide a series |
| `action_open_section` | Open a section |
| `action_pad_chart` | Add a chart |
| `action_pad_table` | Add a table |
| `action_pad_text` | Add a text |
| `action_pad_remove` | Remove an item |
| `action_set_control` | Set {control} |
| `action_set_control_details` | This changes a control on the page, as if you had done it yourself. |

## Arguments of built-in actions

Shown under an answer and on the approval card.

| Name | English |
|---|---|
| `argument_element_id` | element |
| `argument_column` | column |
| `argument_op` | condition |
| `argument_value` | value |
| `argument_values` | values |
| `argument_text` | text |
| `argument_descending` | high to low |
| `argument_from_value` | from |
| `argument_to_value` | to |
| `argument_start` | start |
| `argument_end` | end |
| `argument_latitude` | latitude |
| `argument_longitude` | longitude |
| `argument_zoom` | zoom |
| `argument_series` | series |
| `argument_visible` | visible |
| `argument_title` | title |
| `argument_item_id` | item |
| `yes` | yes |
| `no` | no |

## The scratch pad

The area of `scratch_pad=`, on the page itself.

| Name | English |
|---|---|
| `pad_empty` | Ask the assistant for a chart, a table or a summary, and it appears here. |
| `pad_title` | Made by the assistant |
| `pad_clear` | Clear |
| `pad_remove` | Remove: {title} |
| `pad_made` | By the assistant, from {source}. {time} |
| `pad_written` | Written by the assistant. {time} |
| `pad_limited` | Showing {count} of {total}. |
| `pad_no_value` | (empty) |
| `pad_rows` | Rows |
| `pad_sum` | {column} (sum) |
| `pad_mean` | {column} (average) |
| `pad_median` | {column} (median) |
| `pad_min` | {column} (lowest) |
| `pad_max` | {column} (highest) |
| `pad_count` | {column} (count) |
| `pad_distinct` | {column} (different values) |
