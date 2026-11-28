"""Fork feature: `/context set` without a size, or with zero or garbage, shows the usage and writes nothing."""

from __future__ import annotations

from e2e.app_server.scenario import Timeline

request_methods = {"config/write"}

timeline: Timeline = ["/context set\r", "/context set 0\r", "/context set -2k\r", "/context set lots\r"]

screen_contains = (
    "Usage: /context set <tokens>, e.g. /context set 200000, 256k or 1m",
    "The context window must be at least 1 token.",
    "The context window must be positive.",
    'Invalid context window "lots".',
)
screen_excludes = ("Context window of",)
