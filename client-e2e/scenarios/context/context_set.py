"""Fork feature: `/context set 1m` saves the window and the latest compaction point; the ctx gauge follows."""

from __future__ import annotations

from e2e.app_server.scenario import Timeline

handshake = {"config/write": {"runtime": {"contextWindow": 976_000}}}
request_methods = {"config/write", "session/context/read"}

timeline: Timeline = ["/context set 1m\r"]

screen_contains = (
    "Context window of mistral-medium-3.5 set to 1M tokens (auto-compacts at 976k).",
    "/976k",
)
screen_excludes = ("Invalid context window", "Usage: /context set")
