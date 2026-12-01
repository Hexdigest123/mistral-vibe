"""On a truecolor theme the focused rail item takes the hovered button tint, like the model name and the context gauge."""

from __future__ import annotations

import json

from e2e.app_server.config import FIXTURE_PATH
from e2e.app_server.scenario import Timeline, take_snapshot
from scenarios.rail._fixtures import CTRL_X, DOWN, SETUP, handshake as _rail_handshake

env = {"VIBE_THEME": "mistral-dark"}
# Session tabs off: with them on, Ctrl+X arms the tab chord first; this scenario
# takes Ctrl+X's upstream path into navigation mode.
_runtime = json.loads(json.dumps(json.loads(FIXTURE_PATH.read_text())["handshake"]["runtime/read"]))
_runtime["runtime"]["config"]["enableSessionTabs"] = False
_runtime["runtime"]["config"]["theme"] = "mistral-dark"
handshake = {
    **_rail_handshake,
    "config/read": {"config": {"theme": "mistral-dark", "enableSessionTabs": False}},
    "runtime/read": _runtime,
}

timeline: Timeline = [*SETUP, CTRL_X, DOWN, take_snapshot()]

screen_contains = ("◐ 1 agent · ▪ 2 tasks · ▶ goal 4m · ≡ 1/3",)
