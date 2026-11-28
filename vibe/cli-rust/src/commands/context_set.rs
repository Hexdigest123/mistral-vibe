//! Fork feature (AGENTS.md "Fork features"): `/context set <tokens>` sets the active model's context window and compaction point.

use std::sync::Arc;

use serde_json::{json, Value};

use super::event::{spawn_session, CommandEvent};
use super::submission::new_message_id;
use crate::app::App;
use crate::config_write::{self, OVERRIDES_LAYER};
use crate::server::{Client, RuntimeSnapshot};
use crate::transcript::local;
use crate::utils::text::format_compact_count;

/// The `/context` subcommand word.
pub const SET: &str = "set";

pub const USAGE: &str = "Usage: /context set <tokens>, e.g. /context set 200000, 256k or 1m";

/// The value after `set` when the `/context` arguments start with it.
pub fn set_args(args: &str) -> Option<&str> {
    let (word, rest) = args.split_once(char::is_whitespace).unwrap_or((args, ""));
    word.eq_ignore_ascii_case(SET).then(|| rest.trim())
}

/// The window a valid `/context set <tokens>` input asks for; it waits for idle like a history rewrite.
pub fn requested(command: &str, value: &str) -> Option<u64> {
    let args = value.trim().split_once(char::is_whitespace)?.1.trim();
    (command == "/context")
        .then(|| set_args(args))
        .flatten()
        .and_then(|tokens| parse_tokens(tokens).ok())
}

/// Parse `200000`, `256k`, `1m` or `1.5m` (k = 1,000, m = 1,000,000, any case) into a token count.
pub fn parse_tokens(input: &str) -> Result<u64, String> {
    let text = input.trim().to_ascii_lowercase();
    let invalid = || format!("Invalid context window \"{}\". {USAGE}", input.trim());
    if text.starts_with('-') {
        return Err(format!("The context window must be positive. {USAGE}"));
    }
    let (number, unit, places) = match text.as_bytes().last() {
        Some(b'k') => (&text[..text.len() - 1], 1_000u64, 3),
        Some(b'm') => (&text[..text.len() - 1], 1_000_000, 6),
        _ => (text.as_str(), 1, 0),
    };
    // A fraction needs a suffix and may not split a token: `1.5m` is fine, `1.5` and `1.0005k` are not.
    let (whole, fraction) = match number.split_once('.') {
        Some((_, "")) => return Err(invalid()),
        Some(_) if unit == 1 => return Err(invalid()),
        Some((whole, fraction)) => (whole, fraction.trim_end_matches('0')),
        None => (number, ""),
    };
    let digits = |part: &str| part.bytes().all(|b| b.is_ascii_digit());
    if whole.is_empty() || !digits(whole) || !digits(fraction) || fraction.len() > places {
        return Err(invalid());
    }
    let scale = 10u64.pow(u32::try_from(fraction.len()).unwrap_or(0));
    let fraction_value = match fraction {
        "" => 0,
        part => part.parse::<u64>().map_err(|_| invalid())? * (unit / scale),
    };
    let tokens = whole
        .parse::<u64>()
        .ok()
        .and_then(|whole| whole.checked_mul(unit))
        .and_then(|tokens| tokens.checked_add(fraction_value))
        .ok_or_else(invalid)?;
    if tokens == 0 {
        return Err(format!(
            "The context window must be at least 1 token. {USAGE}"
        ));
    }
    Ok(tokens)
}

/// The highest compaction threshold a window allows: the Harness's `threshold_bounds(window).maximum`
/// (`completion_profile/bounds.py`, pinned by `tests/app_server/test_context_set.py`); the server checks it.
pub fn compaction_threshold(window: u64) -> u64 {
    // At least 1, so a window too small to use gets the server's reason rather than a zero-threshold error.
    (window - window.div_ceil(4).min(24_000)).max(1)
}

/// Save `tokens` as the active model's window, compacting as late as it allows, to the config and to this session.
pub fn set(app: &mut App, client: &Arc<Client>, value: &str) {
    let tokens = match value {
        "" => Err(USAGE.to_owned()),
        value => parse_tokens(value),
    };
    let alias = app.model_picker.current_model.clone();
    let tokens = match tokens {
        Ok(_) if alias.is_empty() => Err("No active model to set the context window for.".into()),
        tokens => tokens,
    };
    let tokens = match tokens {
        Ok(tokens) => tokens,
        Err(error) => {
            return local::add_command_error(&mut app.view.transcript, &new_message_id(), &error)
        }
    };
    let threshold = compaction_threshold(tokens);
    // Saved to the config, and to this session's layer so a session-only value cannot mask it.
    let ops = [
        (model_path(&alias, WINDOW), tokens),
        (model_path(&alias, THRESHOLD), threshold),
    ]
    .into_iter()
    .flat_map(|(path, value)| {
        let session =
            json!({"op": "set", "path": path, "value": value, "targetLayer": OVERRIDES_LAYER});
        [config_write::set_op(&path, value), session]
    })
    .collect();
    app.begin_command_loading();
    spawn_session(app, client, move |client, session_id| async move {
        match config_write::write(&client, &session_id, ops, "context window").await {
            Ok(answer) => {
                let text = outcome(&alias, tokens, &answer);
                CommandEvent::Runtime(answer, text)
            }
            Err(error) => CommandEvent::Error(format!("Failed to set the context window: {error}")),
        }
    });
}

pub const WINDOW: &str = "max_context_length";
pub const THRESHOLD: &str = "auto_compact_threshold";

/// The config path of `field` on model `alias`.
pub fn model_path(alias: &str, field: &str) -> String {
    let alias = alias.replace('~', "~0").replace('/', "~1");
    format!("/models/{alias}/{field}")
}

/// What the write did; the runtime's `contextWindow` is the compaction point the ctx gauge shows.
pub fn outcome(alias: &str, tokens: u64, answer: &Value) -> String {
    let wanted = format_compact_count(tokens);
    let threshold = compaction_threshold(tokens);
    let effective = RuntimeSnapshot::read(answer).map_or(0, |runtime| runtime.context_window);
    if effective == 0 || effective == threshold {
        let threshold = format_compact_count(threshold);
        return format!(
            "Context window of {alias} set to {wanted} tokens (auto-compacts at {threshold})."
        );
    }
    format!(
        "Saved {wanted} tokens for {alias}, but a higher config layer keeps it compacting at {}.",
        format_compact_count(effective)
    )
}
