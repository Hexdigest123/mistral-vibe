"""An input refused during a turn leaves the input and its cursor untouched."""

from __future__ import annotations

from e2e.app_server.events import assistant_msg, turn_started, user_msg
from e2e.app_server.scenario import Timeline

# Fork feature (AGENTS.md "Fork features"): slash commands run during a turn, a shell command is refused.
screen_contains = ("! echxo",)
screen_excludes = ("! xecho",)
timeline: Timeline = [
    "first\r",
    turn_started(),
    user_msg("first"),
    assistant_msg("Working on it."),
    {"release": 4},
    "!echo",
    "\x1b[D",
    "\r",
    "x",
]
