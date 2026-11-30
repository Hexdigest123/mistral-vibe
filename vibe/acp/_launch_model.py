"""`vibe-acp --model <alias>`: the model an editor's agent starts its sessions on.

Fork feature (AGENTS.md "Fork features"). Every new session picks the alias
for itself only (the session's overrides layer, as `session_only` model picks
land), so it names any model the configuration offers (`[[models]]`,
`discover = true` providers, Claude Agent, catalog aliases) and never writes
the user's config.toml; a model the editor picks later replaces it.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from vibe.app_server._runtime_resources import ConfigResource


def launch_model_arg(value: str) -> str:
    """The `--model` argument: a non-blank alias."""
    alias = value.strip()
    if not alias:
        raise argparse.ArgumentTypeError("needs a model alias")
    return alias


async def start_on_launch_model(config: ConfigResource, alias: str) -> None:
    """Run this session on `alias`; a model the config does not offer fails it."""
    # Here, not at the top: the entrypoint imports this module to parse argv.
    from vibe.acp.exceptions import ConfigurationError
    from vibe.app_server.protocol import AppServerResponseError

    try:
        await config.write_model(model_alias=alias, session_only=True)
    except AppServerResponseError as exc:
        raise ConfigurationError(
            f"vibe-acp --model {alias}: {exc.error.message}"
        ) from exc
    except ValueError as exc:
        raise ConfigurationError(f"vibe-acp --model {alias}: {exc}") from exc
