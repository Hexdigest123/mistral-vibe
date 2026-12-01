# Mistral Vibe

[![PyPI Version](https://img.shields.io/pypi/v/mistral-vibe)](https://pypi.org/project/mistral-vibe)
[![Python Version](https://img.shields.io/badge/python-3.12%2B-blue)](https://www.python.org/downloads/release/python-3120/)
[![CI Status](https://github.com/mistralai/mistral-vibe/actions/workflows/ci.yml/badge.svg)](https://github.com/mistralai/mistral-vibe/actions/workflows/ci.yml)
[![License](https://img.shields.io/github/license/mistralai/mistral-vibe)](https://github.com/mistralai/mistral-vibe/blob/main/LICENSE)

```
██████████████████░░
██████████████████░░
████  ██████  ████░░
████    ██    ████░░
████          ████░░
████  ██  ██  ████░░
██      ██      ██░░
██████████████████░░
██████████████████░░
```

Mistral Vibe is an open-source coding agent for your terminal. Describe what you want, and it reads your code, edits files and runs commands, asking before it does anything risky.

**What changes in this fork?**

- Clipboard image paste on Linux (see [Linux clipboard image paste](#linux-clipboard-image-paste)): `Ctrl+V` or `/paste-image` attaches the clipboard image, including image files copied in a file manager
- Vision fallback for blind models (see [Vision fallback for image reads](#vision-fallback-for-image-reads)): an active model without vision that reads an image with `read_file` gets the `vision_model`'s description of it
- Custom provider tag \[provider\] with automatic discovery of the provider's models (see [Provider model auto-discovery](#provider-model-auto-discovery))
  - Also auto-discovers Mistral's model catalog, since `mistral-large-4` is still listed with a 400k max context window, which is simply false
- FZF search in every long list: `/model`, `/config`, `/resume`, `/mcp` and `/plugins` (see [FZF search](#fzf-search))
- Session tabs (see [Session tabs](#session-tabs)): several sessions in one window, switched with `Ctrl+X` then `1-9`, a click on the tab bar, or `/tab`, even while a turn runs
- More `Ctrl+X` chord keys (see [Ctrl+X chords and prompt stash](#ctrlx-chords-and-prompt-stash)): `m` model picker, `c` settings, `s` stash the draft, `p` pop it, `t` conversation mode (WIP, heavily unreliable — see [Conversation mode](#conversation-mode-wip))
- Prompt stash (see [Ctrl+X chords and prompt stash](#ctrlx-chords-and-prompt-stash)): `/stash`, `/stash list` and `/pop`, last in first out, like OpenCode
- TTFT and tok/s in the bottom bar (see [TTFT and TPS](#ttft-and-tps)): time to first token and tokens per second next to the usage and context gauges, like OpenCode's TUI
- `/context set <tokens>` (see [Setting the context window](#setting-the-context-window)): set the active model's context window at any time, e.g. `/context set 1m` or `/context set 256k`
- models.dev fallback for unknown context windows (see [Setting the context window](#setting-the-context-window)): for any provider, a model whose window nothing else knows takes the one [models.dev](https://models.dev) lists instead of a 262,144-token guess. On by default (`models_dev_fallback`)
- On Linux, child processes Vibe starts (MCP stdio servers, hooks, background processes) carry `PR_SET_PDEATHSIG`, so the kernel kills them if the app-server dies — no more orphaned `node`/shell processes after a `SIGKILL`
- Builds to `vibes` instead of `vibe` (for my personal testing); `make build` first asks which optional features to bundle (see [Building `vibes`](#building-vibes))
- `vibes-acp`, an ACP agent for editors (slop.nvim, Zed, JetBrains, avante.nvim) built from this checkout, with every model `vibes` has, custom and discovered models included; `vibes-acp --model <alias>` picks the model (see [ACP agent for editors](#acp-agent-for-editors-vibes-acp)). Optional: the `acp` build feature, off by default
- Claude Agent provider (see [Claude Agent provider](#claude-agent-provider)): run Claude models in Vibe through your own Claude Code login, like OpenCode's "Claude Agent", with Vibe's tools and permissions. Optional: off by default, and only in builds with the `claude-agent` feature
- Optional telemetry kill switch `disable_all_telemetry` (see [Telemetry kill switch](#telemetry-kill-switch)): **off by default**, so installing this fork changes nothing; when you enable it, ALL telemetry is disabled and locally stored telemetry is deleted. It is flagged DANGEROUS in the settings (ban risk, see below)

**Where to find the settings**

- In the CLI: `/config` opens the settings screen (type `/` to search, e.g. `/telemetry`); every setting can also be edited there and is written to `~/.vibe/config.toml`. Settings are grouped into sections (Popular, Fork features, Models, Subagents, MCP & connectors, Appearance, Telemetry & logging, …) and shown by readable name (`Max concurrent subagents`); search matches both that name and the raw key (`max_concurrent_subagents`), and the editor shows the key so you can find it in the TOML. This fork's own settings (`disable_all_telemetry`, `enable_session_tabs`, `claude_agent_enabled`, …) get a "Fork features" section at the top
- Or edit the TOML directly: `~/.vibe/config.toml` (user-wide) or `.vibe/config.toml` in a trusted project
- `/model` lists the models, with fzf search and `/model refresh`

**FZF search**

`/model`, `/config` (setting rows and long choice lists like `active_model`), `/resume`, `/mcp` and `/plugins` all search with fzf's algorithm, case-insensitive. Every space-separated term must match, and `'exact`, `^prefix`, `suffix$` and `!not` work; `/model` matches across display name, alias, id and provider, so `openrouter gpt` finds OpenRouter's GPT models.

**Linux clipboard image paste**

`Ctrl+V` in the composer or `/paste-image` attaches the clipboard image as `[Image #N]` (PNG, JPEG, WebP and GIF are accepted), stored under `$TMPDIR/vibe-pasted-images/`. Image files copied in a file manager (`file://` URIs) attach the same way. On Linux the paste asks `wl-paste`/`xclip` what is on offer when they are installed and falls back to the native X11/Wayland clipboard otherwise — no `wl-clipboard` or `xclip` required. When the clipboard offers both text and an image (office apps), `Ctrl+V` attaches the image.

**Vision fallback for image reads**

When the active model has no vision support but reads an image with `read_file`, the `builtin:image_describe` hook replaces the image bytes with the `vision_model`'s description (subagents inherit it). It fixes the case where the agent — or a subagent — decides on its own to read an image, e.g. a Playwright screenshot it saved or an image it found with `find`/`ls`: upstream only describes pasted/`@`-mentioned images, so such a read would otherwise come back as an `[Image]` placeholder, mojibake or a binary-read error. The `vision_model` may sit on another provider than the active model:

```toml
# ~/.vibe/config.toml
active_model = "mistral-large-4"   # blind: reads images via the fallback

[vision_model]                     # may sit on another provider
name = "mistral-large-4-0"
provider = "mistral"
alias = "vision"
supports_images = true             # required
```

**Provider model auto-discovery**

Flag a provider with `discover = true` and Vibe lists every model its `/models` endpoint offers in `/model` and `/config`'s `active_model`. Lists are fetched once per boot, cached in `/tmp/vibe-<uid>/discovered-models.json` (a private per-user directory, emptied on reboot), and `/model refresh` refetches them. Explicit `[[models]]` entries win field by field.

```toml
# ~/.vibe/config.toml
[[providers]]
name = "openrouter"
api_base = "https://openrouter.ai/api/v1"
api_key_env_var = "OPENROUTER_API_KEY"
discover = true  # list every model GET {api_base}/models returns

[[providers]]
name = "mistral"
api_base = "https://api.mistral.ai/v1"
api_key_env_var = "MISTRAL_API_KEY"
discover = true  # also auto-discovers Mistral's model catalog
```

**Ctrl+X chords and prompt stash**

`Ctrl+X` starts a chord on the prompt; the next key picks the action. The status rail's jump letters work as that key too (`o` loops, `a` agents, `b` tasks, `r` PRs, `g` goal, `d` todo list; `r` always opens PRs there). Any other key enters upstream's navigation mode, where `c` copy, `m` copy as markdown and `r` rewind work once you have moved:

- `m` opens the model picker, `c` opens the settings (`/config`)
- `s` stashes the draft (the prompt is cleared), `p` pops the latest stashed prompt at the cursor
- `t` starts or stops conversation mode (WIP — see [Conversation mode](#conversation-mode-wip))
- `1-9`, `n`, `w` switch, open and close session tabs (needs `enable_session_tabs`, on by default); with tabs off the other chord keys still work

The stash is a last-in, first-out stack kept for the life of the process (shared by all tabs):

- `/stash <text>` stashes the text, `/stash list` shows every stash newest first, `/pop` takes the latest one back (also at the cursor when the prompt has text)
- `Ctrl+S` keeps its own single-slot swap and does not touch this stack

**Conversation mode (WIP)**

> **WIP — heavily unreliable.** Dropped sessions, broken audio and crashes are expected. Conversation mode is **not bundled by default**: a `make build` install only includes it when you explicitly opt in to the `voice-agents` feature (see [Building `vibes`](#building-vibes)).

Turn it on with `conversation_mode_enabled` in `/voice`, then `Ctrl+X` `t` starts a hands-free voice conversation with a Mistral voice agent. The agent hands tasks to the coding agent (`run_task`/`wait_for_task`/`cancel_task`), and those prompts run through the ordinary queue, so approvals and smart-approve apply; the previous approval policy is restored when the conversation ends. The voice session is hosted by the app server and starts only when you enter the mode.

**Claude Agent provider**

Use Anthropic's Claude models from Vibe without switching harnesses. Like OpenCode's Claude Agent provider, Vibe runs **your own installed `claude` program** (Claude Code) through the Claude Agent SDK, with whatever login it has: a Claude subscription, an API key or a cloud account. Vibe never reads your Claude credentials.

1. Install Claude Code and sign in once: `claude auth login`.
2. Build with the feature: `FEATURES=claude-agent make build` (or pick it in the `make build` chooser; from a source checkout, `uv sync --extra claude-agent`). It is **off by default** and adds only the SDK's Python code, not its bundled CLI.
3. Turn on `claude_agent_enabled` in `/config` (Fork features), or:

```toml
# ~/.vibe/config.toml
claude_agent_enabled = true
```

A `claude-agent` provider then appears in `/model` with every model your Claude Code offers (listed from its own model list, with each model's effort levels and context window; `/model refresh` lists them again). A model without its own `auto_compact_threshold` compacts as late as its window allows (976K on a 1M model) instead of at the generic 256K.

- **Vibe stays in charge.** Claude Code's built-in tools, settings files, CLAUDE.md, hooks, skills and MCP servers are all off. Claude sees Vibe's tools (as `mcp__vibe__<tool>`), and every call runs through Vibe's approvals, permissions and hooks. Vibe's history, compaction, subagents, session tabs and `/rewind` work as with any model.
- One Claude Code process per session, kept running between turns so the prompt cache is reused, stopped after 5 idle minutes and resumed on the next message. History Claude has not seen (another model's turns, a compaction summary) is sent once as a checkpoint.
- Titles and other side calls run as one-off Claude Code calls without tools. Cost shows as $0 (the discovered models carry no prices); set prices on the model in `[[models]]` if you pay per token.
- `VIBE_CLAUDE_PATH` points at a `claude` program elsewhere on your machine.
- **Terms.** Anthropic's Agent SDK documentation says third-party developers may not offer claude.ai login or rate limits in their products without approval. Check that your plan's terms allow this use. An API key login (`ANTHROPIC_API_KEY` for Claude Code) is billed per token.

**Session tabs**

Open several sessions side by side in one window. When more than one tab is open, a tab bar shows above the conversation:

- `/tab new` opens a fresh session in a new tab (opening a session from `/sessions` opens it as a new tab too)
- `Ctrl+X` then `1-9` jumps to a numbered tab, `n` opens a new tab, `w` closes the active one; a click on a tab switches to it, a middle click closes it
- `/tab next|prev|close [N]|N` does the same from the prompt
- Each tab keeps its conversation, scroll position and draft while another tab is active (only the active tab is attached)
- Tab actions run at once, even while a turn runs: the turn keeps running in the background and the tab shows `●` while it runs, `!` while it waits for your answer and `✓` once it ended while you were away (the mark clears when you switch back; the background tabs are polled every few seconds, and only while one of them runs). Switching back to a tab whose turn still runs re-attaches it live
- A tab nothing was run in (no prompt) is dropped from the bar when you leave it, as the server drops its empty session; a tab whose session no longer exists is removed instead of erroring
- Slash commands follow the same rule: `/clear`, `/compact`, `/rewind`, `/resume` and `/retry` rewrite the history the running turn reads, so typed during a turn they are scheduled (one at a time, shown as a notice) and run when the turn ends (`Esc` cancels); every other command (`/config`, `/model`, `/tab`, `/mcp`, …) runs at once

Tabs are **on by default**; hide the tab bar and disable the keys with:

```toml
# ~/.vibe/config.toml  (or toggle `enable_session_tabs` in /config)
enable_session_tabs = false
```

**TTFT and TPS**

The bottom bar shows the current (or last) turn's generation pace after the context gauge: `0.8s ttft · 20.0 tok/s`. TTFT is measured from the turn starting to the first streamed token; tok/s is the output tokens divided by the time from the first to the last streamed token — while streaming it is estimated from the streamed characters (chars/4), and the exact completion token count replaces it once the turn's stats arrive.

**Setting the context window**

`/context set <tokens>` sets the active model's context window: a plain number (`1000000`) or a `k`/`m` suffix (`256k`, `1m`, `1.5m`; k = 1,000, m = 1,000,000). It saves `max_context_length` and moves `auto_compact_threshold` as close to the window as Vibe allows (the window minus room for the summary, at most 24k: `1m` compacts at 976k) on that model's entry in `~/.vibe/config.toml`, and applies both to the current session at once. The ctx gauge, `/context` and auto-compaction all follow. Typed while a turn runs, it is applied when the turn ends. Plain `/context` still shows the breakdown.

When you set no window, Vibe takes it from the provider's model catalogue (Mistral, Anthropic) or its own table of known models. If neither knows the model, Vibe looks it up on [models.dev](https://models.dev) as a last resort, instead of guessing 262,144 tokens. It fetches `https://models.dev/api.json` at most once per boot (a plain request with no user data, cached in `/tmp/vibe-<uid>/models-dev.json`) and never retries a failed fetch in the same process. Claude Agent models use it before their 1M default. Turn it off with `models_dev_fallback = false` (in `/config` under Fork features); off sends no request to models.dev.

**Building `vibes`**

`make build` builds the Rust TUI and the PyInstaller app-server from source and offers to install them as `~/.local/bin/vibes`. Before building it asks which optional features to bundle: `voice-agents` (conversation mode, WIP), `claude-agent` (the [Claude Agent provider](#claude-agent-provider)) and `acp` (the [`vibes-acp` editor agent](#acp-agent-for-editors-vibes-acp)), all off by default, so a plain build includes none of them. Decide without asking with `make features` or `FEATURES=a,b|all|none make build`; the choice is kept in `.build-features.json`. New optional features are one entry in `pyinstaller/build_features.py`.

**ACP agent for editors (`vibes-acp`)**

Pick `acp` in the `make build` chooser (or `FEATURES=acp,claude-agent make build`) and the build also installs `~/.local/bin/vibes-acp`: this checkout's `vibe-acp`, an [Agent Client Protocol](https://agentclientprotocol.com) agent for slop.nvim, Zed, JetBrains, avante.nvim and other ACP clients, bundling the other features you chose. It reads the same `~/.vibe/config.toml` as `vibes`, so its model list is the one `/model` shows: your custom `[[models]]`, every `discover = true` provider's models and, with `claude_agent_enabled`, the Claude Agent models. Each option is labelled `<id> (<provider>)`.

`vibes-acp --model <alias>` starts every new session on that model, using any alias `/model` lists. It is a session-only pick, never written to `config.toml`, and an alias Vibe does not offer fails the session with the list of available models. The editor can still switch models. For example, in slop.nvim:

```lua
ai = { agents = { vibe = { cmd = { "vibes-acp", "--model", "mistral-large-4" } } } },
edit = { agent = "vibe" },
```

More editors are in [docs/acp-setup.md](docs/acp-setup.md); use `vibes-acp` as the command.

**Telemetry kill switch**

Vibe sends telemetry to Mistral when you use a Mistral API key or sign-in: usage/tool events to `api.mistral.ai/v1/datalake/events`, crash reports to Sentry (`*.ingest.sentry.io`), OpenTelemetry traces to `/telemetry/v1/traces` (with `enable_otel = true`), and GrowthBook A/B evals to `experiments.mistral.services`.

The kill switch disables **all** of it, regardless of `enable_telemetry`:

```toml
# ~/.vibe/config.toml  (or toggle `disable_all_telemetry` in /config)
disable_all_telemetry = true
```

- **Off by default** (`false`), so installing this fork does not change what is sent and cannot get you banned on its own.
- **Preventive today**: a default install sends no telemetry at all — the channels above only flow with a Mistral API key or sign-in (`enable_telemetry` itself defaults to on, but without Mistral credentials there is nothing to send to) — and the kill switch is off, so right now it changes nothing. It is a guarantee for the future: if telemetry ever becomes default-on or new channels are added, arming it keeps every one of them off.
- **DANGEROUS when enabled**: it is flagged red in `/config` and warns on save. Disabling telemetry may violate the Terms of Service and can get your account banned.
- When enabled, Vibe stops sending all of the above and **deletes the telemetry it stored on disk** (the GrowthBook eval caches under `~/.vibe/` and telemetry payload lines in `~/.vibe/logs/vibe.log`).
- A project's `.vibe/config.toml` or an agent profile can turn the kill switch **on** for its sessions but never off: their `disable_all_telemetry = false` is ignored, same rule as `enable_telemetry`.

**Irremovable telemetry.** Anything already delivered to Mistral's servers cannot be removed from the client: datalake events, Sentry crash reports and GrowthBook experiment assignments already sent, plus the API request, authentication and billing logs your API key generates no matter what (those exist independently of telemetry). The kill switch only stops future collection.

**Blocking at the firewall.** The kill switch already stops these client-side; to also block them network-wide (e.g. for other tools on the machine), block by host, since TLS hides URL paths (SNI-based filtering only matters if you must keep some paths on a shared host):

- `experiments.mistral.services` — GrowthBook experiment evals (safe to block entirely)
- `*.ingest.sentry.io` and regional variants `*.ingest.us.sentry.io`, `*.ingest.eu.sentry.io` — Sentry crash-report ingest (safe to block entirely)
- `api.mistral.ai` — hosts the telemetry paths `/v1/datalake/events` and `/telemetry/*`, but also the chat/completions API itself; block the whole host only with a self-hosted `api_base`, otherwise block just those paths through a TLS-terminating proxy

DNS sinkhole example (`/etc/hosts` works for exact hosts; use Pi-hole/AdGuard or a firewall for the `*.ingest.sentry.io` wildcard):

```
0.0.0.0 experiments.mistral.services
```

**Contribute**

- Just open a pull request and I will review it as soon as possible

**Contact**

[me@h3x.to](mailto:me@h3x.to)
[pierre@merckel.dev](mailto:pierre@merckel.dev)
