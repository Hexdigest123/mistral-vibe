"""Fork feature: `/context set` typed while a turn runs is scheduled, then writes the window once the turn ends."""

from __future__ import annotations

from e2e.app_server.events import assistant_msg, turn_completed, turn_started, user_msg
from e2e.app_server.scenario import Timeline, take_snapshot

handshake = {"config/write": {"runtime": {"contextWindow": 232_000}}}
request_methods = {"config/write"}
screen_contains = ("Context window of mistral-medium-3.5 set to 256k tokens (auto-compacts at 232k).", "/232k")
screen_excludes = ("cannot be queued", "will run when")

timeline: Timeline = [
    "hello\r",
    turn_started(),
    user_msg("hello"),
    assistant_msg("Working on it.", generation_status="in_progress"),
    turn_completed(),
    {"release_after": 4},
    # The turn still runs: the write waits, shown as a notice.
    "/context set 256k\r",
    take_snapshot("scheduled"),
    # The turn ends: the write runs by itself.
    {"release": 1},
]
