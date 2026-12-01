"""`c` copies the newest answer as shown; `m` copies its Markdown source."""

from __future__ import annotations

from e2e.app_server.events import assistant_msg, turn_completed, turn_started, user_msg
from e2e.app_server.scenario import Timeline

_CTRL_X = "\x18"
_ANSWER = "## Fix\n\nThe token **refreshes** before the retry."

timeline: Timeline = [
    "fix it\r",
    turn_started(),
    user_msg("fix it"),
    assistant_msg(_ANSWER),
    turn_completed(),
    _CTRL_X,
    # Fork feature (AGENTS.md "Fork features"): the key after Ctrl+X is the chord's; a second Ctrl+X enters the mode.
    _CTRL_X,
    "m",
]
expected_clipboard = _ANSWER
