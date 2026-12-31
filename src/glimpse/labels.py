"""Every text the panel shows that Glimpse wrote, so that attach(labels=...) can replace it.

The rest of the code writes English. The texts are swapped where a turn leaves for the browser, so logs, telemetry,
the conversation history and what the model reads stay the same in every language.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

BROWSER_LABELS = MappingProxyType({
    # The panel itself. panel.js asks for these by name.
    'ask': 'Ask',
    'open_panel': 'Open {title}',
    'new_chat': 'New chat',
    'close': 'Close',
    'resize': 'Resize the panel',
    'resize_hint': 'Drag to resize. Double-click to reset.',
    'empty': 'Ask about anything on this page. The assistant reads the page when you send your question.',
    'empty_agent': 'Connect an agent to let it read this page. What it does shows here.',
    'question_placeholder': 'Ask about this page',
    'question': 'Your question',
    'send': 'Send',
    'stop': 'Stop',
    'send_waiting': 'This question is waiting for the connection to the server.',
    'send_failed': 'This question did not reach the server. Send it again to retry.',
    'send_restored': 'This question was not sent before the page reloaded. Send it when you are ready.',
    'send_busy': 'The assistant is still working on another question. Send this one when it is done.',
    'follow_ups': 'Suggested follow-up questions',
    # Under an answer.
    'sources': 'Sources:',
    'show_source': 'Show {source} on the page',
    'old_source': 'From an earlier version of the page',
    'copy': 'Copy answer',
    'copied': 'Copied',
    'copy_failed': 'Could not copy',
    'good_answer': 'Good answer',
    'bad_answer': 'Bad answer',
    'comment_placeholder': 'Add a comment (optional)',
    'comment': 'Comment on this answer',
    'send_comment': 'Send comment',
    'feedback_thanks': 'Thanks for your feedback.',
    'feedback_failed': 'Your feedback could not be sent.',
    # Actions.
    'action_done': 'Done',
    'action_undone': 'Undone',
    'action_declined': 'Declined',
    'action_expired': 'Not approved in time',
    'action_failed': 'Failed',
    'action_unavailable': 'Not available',
    'action_limit': 'Not run',
    'undo': 'Undo',
    'undo_action': 'Undo: {action}',
    'approve_title': 'Allow the assistant to: {action}?',
    'approve': 'Allow',
    'decline': "Don't allow",
    # Saved conversations, with history=.
    'history': 'History',
    'history_empty': 'No saved conversations on this page yet.',
    'history_loading': 'Loading…',
    'history_back': 'Back',
    'history_delete': 'Delete',
    'history_delete_this': 'Delete: {title}',
    'history_confirm': 'Delete for good?',
    # What the assistant saw.
    'inspector': 'What the assistant saw',
    'inspector_empty': 'The page was not captured for this answer.',
    'inspector_tokens': '{tokens} of {budget} budget tokens, estimated.',
    'inspector_no_budget': '{tokens} tokens, estimated. No budget limit.',
    'inspector_dropped': '{count} older message(s) were left out to fit the budget.',
    'inspector_usage': 'Model reported {input} in{cached}, {output} out{cost}.',
    'inspector_cached': ' ({tokens} from cache)',
    'inspector_tools': 'Tools used:',
    'inspector_actions': 'Actions:',
    'inspector_approved': '(approved by the user)',
    'inspector_images': 'Images sent:',
    'inspector_image': 'Image of {source}',
    'inspector_system_prompt': 'System prompt:',
    'inspector_context': 'Developer context:',
    'inspector_page': 'Page state sent:',
    # Connecting an outside agent, with mcp=.
    'agent': 'Agent',
    'agent_connect': 'Connect an agent',
    'agent_connected': 'Agent connected',
    'agent_disconnect': 'Disconnect',
})

SERVER_LABELS = MappingProxyType({
    # Progress.
    'reading': 'Reading the page',
    'thinking': 'Thinking',
    'reading_more': 'Reading more of the page ({tool})',
    'working': 'Working ({tool})',
    'still_working': 'Still working, {seconds}s so far',
    'waiting_approval': 'Waiting for your approval',
    'agent_is_working': '{agent} is working',
    'drafting': 'Drafting an answer',
    'reviewing': 'Checking the draft against the page',
    'revising': 'Revising the answer',
    'settling': 'Settling the final answer',
    # Notes under an answer.
    'stopped': 'Stopped.',
    'images_removed': '{count} image(s) in this answer were removed for safety.',
    'links_disabled': '{count} link(s) in this answer were disabled for safety.',
    'undo_failed': 'Could not undo: {action}.',
    'declined_question': 'The model declined to answer this question.',
    'cut_off': 'This answer was cut off because it reached the output limit.',
    'filtered': 'The model provider filtered this answer.',
    'invalid_tool_call': 'The model sent an invalid tool call.',
    'no_answer': 'The assistant finished without writing an answer.',
    # Saved conversations.
    'history_failed': 'Your conversations could not be loaded.',
    'history_delete_failed': 'The conversation could not be deleted.',
    'not_saved': 'This conversation could not be saved.',
    'no_longer_saved': 'This conversation was deleted, so it is no longer saved.',
    # Errors.
    'error': 'The assistant could not answer.',
    'error_details': 'The assistant could not answer. The details are in the server log.',
    'error_agent': 'The agent could not answer. The details are in the server log.',
    'error_empty': 'The assistant finished without writing an answer. Please try again.',
    'error_timeout': 'The assistant took too long to answer.',
    'error_paused': 'The assistant paused to ask something, which this panel cannot show.',
    'error_usage_limit': 'This session has reached its usage limit, so the assistant cannot answer more questions.',
    'error_cost_limit': 'This session has reached its spending limit, so the assistant cannot answer more questions.',
    'error_busy': 'The model is busy right now. Please try again in a moment.',
    'error_rate_limit': 'The model provider is rate limiting this app. Please try again shortly.',
    'error_model_limit': "The model's usage limit has been reached. Please try again later.",
    'error_provider': 'The model provider had a temporary problem. Please try again in a moment.',
    'error_provider_status': 'The model provider returned an error ({code}).',
    'error_unreachable': 'The server could not reach the model provider.',
    'error_invalid_tool_call': 'The model sent an invalid tool call. Please try again.',
    # Errors that say how the app is set up. Whoever installs the app usually sees these first.
    'setup_no_model': 'No model is configured. Set ANTHROPIC_API_KEY or OPENAI_API_KEY on the server, '
                      'or pass model= to glimpse.attach().',
    'setup_no_key': 'No API key is configured on the server. Set {variable}.',
    'setup_no_project': 'No Google Cloud project is configured on the server. '
                        'Set GOOGLE_CLOUD_PROJECT, or pass project= to glimpse.attach().',
    'setup_google_credentials': 'The server has no usable Google Cloud credentials. Run "gcloud auth '
                                'application-default login", or set GOOGLE_APPLICATION_CREDENTIALS.',
    'setup_rejected': 'The model provider rejected the {what} configured on the server.',
    'setup_refused': 'The model provider refused access with the credentials configured on the server.',
    'setup_model_not_found': 'The model configured on the server was not found.',
    'setup_vertex_auth': 'Claude on Vertex AI needs Google auth on the server. Run: {command}',
    'setup_not_installed': '{package} is not installed on the server. Run: {command}',
    'setup_prompt_too_large': 'This assistant is misconfigured: its system prompt is too large for its token budget.',
    'demo_banner': 'Offline demo mode: no model is connected. Answers come from simple rules over the page. '
                   'Set ANTHROPIC_API_KEY on the server to use a real model.',
    # The parts of a request, in "What the assistant saw".
    'part_page': 'Page',
    'part_history': 'History',
    'part_question': 'Question',
    'part_context': 'Developer context',
    'part_system': 'System prompt and tools',
    # What an outside agent did, and how to connect one.
    'agent_working': 'An agent is working on this page',
    'agent_read_page': 'Read the page',
    'agent_used_on': 'Used {tool} on {element}',
    'agent_used': 'Used {tool}',
    'agent_undone': 'Undone: {action}.',
    'connect_intro': 'Paste one of these into your agent. It then works on the tab you used last.',
    'connect_other_clients': 'Claude Desktop, Cursor and other clients (JSON)',
    'connect_privacy': 'The agent sees this page as you do, and can use the actions this app allows. Changes beyond the '
                       "view still ask you here first. What it reads goes to the agent's own model provider.",
    'connect_token': "Keep the token private: it lets an agent on this computer use this browser's pages. "
                     'Disconnect ends it.',
    'connect_tab_only': 'This pairing is for this tab only, and ends when you reload it.',
})

NOTE_LABELS = MappingProxyType({
    # Inside an answer, where something was taken out.
    'image_removed_named': '[image removed: {name}]',
    'image_removed': '[image removed]',
    'link_removed_host': ' (link to {host} removed)',
    'link_removed': ' (link removed)',
})

BUILTIN_ACTION_LABELS = MappingProxyType({
    'action_filter_table': 'Filter a table',
    'action_clear_table_filters': 'Clear table filters',
    'action_sort_table': 'Sort a table',
    'action_search_table': 'Search a table',
    'action_zoom_chart': 'Zoom a chart',
    'action_zoom_map': 'Move a map',
    'action_set_series_visible': 'Show or hide a series',
    'action_open_section': 'Open a section',
    'action_pad_chart': 'Add a chart',
    'action_pad_table': 'Add a table',
    'action_pad_text': 'Add a text',
    'action_pad_remove': 'Remove an item',
    'action_set_control': 'Set {control}',
    'action_set_control_details': 'This changes a control on the page, as if you had done it yourself.',
})

ARGUMENT_LABELS = MappingProxyType({
    # Their names under an answer and on the approval card. Your own actions use the names you gave.
    'argument_element_id': 'element',
    'argument_column': 'column',
    'argument_op': 'condition',
    'argument_value': 'value',
    'argument_values': 'values',
    'argument_text': 'text',
    'argument_descending': 'high to low',
    'argument_from_value': 'from',
    'argument_to_value': 'to',
    'argument_start': 'start',
    'argument_end': 'end',
    'argument_latitude': 'latitude',
    'argument_longitude': 'longitude',
    'argument_zoom': 'zoom',
    'argument_series': 'series',
    'argument_visible': 'visible',
    'argument_title': 'title',
    'argument_item_id': 'item',
    'yes': 'yes',
    'no': 'no',
})

PAD_LABELS = MappingProxyType({
    # The scratch pad, an area of the page that the assistant fills.
    'pad_empty': 'Ask the assistant for a chart, a table or a summary, and it appears here.',
    'pad_title': 'Made by the assistant',
    'pad_clear': 'Clear',
    'pad_remove': 'Remove: {title}',
    'pad_made': 'By the assistant, from {source}. {time}',
    'pad_written': 'Written by the assistant. {time}',
    'pad_limited': 'Showing {count} of {total}.',
    'pad_no_value': '(empty)',
    # Names of calculated columns.
    'pad_rows': 'Rows',
    'pad_sum': '{column} (sum)',
    'pad_mean': '{column} (average)',
    'pad_median': '{column} (median)',
    'pad_min': '{column} (lowest)',
    'pad_max': '{column} (highest)',
    'pad_count': '{column} (count)',
    'pad_distinct': '{column} (different values)',
})

LABELS = MappingProxyType(
    {**BROWSER_LABELS, **SERVER_LABELS, **NOTE_LABELS, **BUILTIN_ACTION_LABELS, **ARGUMENT_LABELS, **PAD_LABELS})
"""Every name that labels= accepts, with its English text. Words in braces are filled in."""

_PLACEHOLDER = re.compile(r'\{(\w+)\}')


def _pattern(text: str) -> re.Pattern[str]:
    parts = _PLACEHOLDER.split(text)
    return re.compile(''.join(f'(?P<{part}>.+)' if index % 2 else re.escape(part) for index, part in enumerate(parts)),
                      re.DOTALL)


def _index(labels: Mapping[str, str]) -> tuple[dict[str, str], list[tuple[str, re.Pattern[str]]]]:
    return ({text: name for name, text in labels.items() if '{' not in text},
            [(name, _pattern(text)) for name, text in labels.items() if '{' in text])


_SERVER, _NOTES, _ACTIONS = _index(SERVER_LABELS), _index(NOTE_LABELS), _index(BUILTIN_ACTION_LABELS)


class Labels:
    """The panel's texts for one user: English, with the app's own in place of some."""

    def __init__(self, texts: Mapping[str, str] | None = None) -> None:
        texts = dict(texts or {})
        unknown = sorted(str(name) for name in texts if name not in LABELS)
        if unknown:
            raise ValueError(f'Unknown labels: {", ".join(unknown)}. The names are in docs/labels.md.')
        for name, text in texts.items():
            if not isinstance(text, str):
                raise TypeError(f'The label {name!r} must be a string, got {text!r}.')
            extra = set(_PLACEHOLDER.findall(text)) - set(_PLACEHOLDER.findall(LABELS[name]))
            if extra:
                raise ValueError(f'The label {name!r} has unknown words in braces: {", ".join(sorted(extra))}. '
                                 f'The English text is {LABELS[name]!r}.')
        self.changed = bool(texts)
        self._texts = {**LABELS, **texts}

    def get(self, name: str, /, **values: Any) -> str:
        return _PLACEHOLDER.sub(lambda match: str(values.get(match.group(1), '')), self._texts[name])

    def for_browser(self) -> dict[str, str]:
        return {name: self._texts[name] for name in BROWSER_LABELS}

    def _swap(self, text: str, index: tuple[dict[str, str], list[tuple[str, re.Pattern[str]]]]) -> str:
        if not self.changed or not text:
            return text
        exact, patterns = index
        if text in exact:
            return self.get(exact[text])
        for name, pattern in patterns:
            match = pattern.fullmatch(text)
            if match:
                return self.get(name, **match.groupdict())
        return text

    def say(self, text: str) -> str:
        """A text Glimpse wrote in English, in the app's words. Any other text, such as a custom engine's, is unchanged."""
        return self._swap(text, _SERVER)

    def action(self, label: str) -> str:
        """The name of a built-in action. Never call it for the app's own actions, which the app already named."""
        return self._swap(label, _ACTIONS)

    def argument(self, name: str) -> str:
        return self._texts.get(f'argument_{name}', name.replace('_', ' '))

    def blocks(self, value: Any) -> Any:
        """An answer's sanitized blocks, with the notes that Glimpse put in them swapped. The model's words stay."""
        if not self.changed:
            return value
        if isinstance(value, list):
            return [self.blocks(item) for item in value]
        if not isinstance(value, dict):
            return value
        if value.get('t') == 'note':
            return {**value, 'v': self._swap(value['v'], _NOTES)}
        return {key: self.blocks(item) if isinstance(item, list) else item for key, item in value.items()}


ENGLISH = Labels()
