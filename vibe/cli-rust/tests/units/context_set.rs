//! Fork feature: `/context set <tokens>` parses the size, writes the active model's window, and waits for idle while busy.

use std::sync::Arc;

use serde_json::{json, Value};
use tokio::sync::mpsc;
use vibe_rs::app::{App, Status};
use vibe_rs::commands::context_set::{
    compaction_threshold, model_path, outcome, parse_tokens, requested, set_args, THRESHOLD, USAGE,
    WINDOW,
};
use vibe_rs::commands::{deferred, submission, CommandEvent};
use vibe_rs::config;
use vibe_rs::server::Client;

use crate::feedback_support::notice_text;
use crate::support::settle;

#[test]
fn sizes_parse_as_plain_integers_or_k_and_m_suffixes_in_any_case() {
    for (input, tokens) in [
        ("1000000", 1_000_000),
        ("200000", 200_000),
        ("256k", 256_000),
        ("256K", 256_000),
        ("1m", 1_000_000),
        ("1M", 1_000_000),
        ("1.5m", 1_500_000),
        ("1.05k", 1_050),
        ("2.50M", 2_500_000),
        (" 64k ", 64_000),
        ("1", 1),
    ] {
        assert_eq!(parse_tokens(input), Ok(tokens), "{input}");
    }
}

#[test]
fn zero_negative_fractional_and_garbage_sizes_are_refused_with_the_usage() {
    for input in [
        "0",
        "0k",
        "0.0m",
        "-5",
        "-1m",
        "abc",
        "",
        "k",
        "1.5",
        "1.",
        ".5m",
        "1.0005k",
        "1kk",
        "1g",
        "1 000",
        "12a",
        "99999999999999999999",
        "18446744073709551615m",
    ] {
        let error = parse_tokens(input).expect_err(input);
        assert!(error.ends_with(USAGE), "{input}: {error}");
    }
    assert!(parse_tokens("0").unwrap_err().contains("at least 1 token"));
    assert!(parse_tokens("-5").unwrap_err().contains("must be positive"));
    assert!(parse_tokens("abc").unwrap_err().contains("\"abc\""));
}

#[test]
fn only_a_leading_set_word_is_the_subcommand() {
    assert_eq!(set_args("set 1m"), Some("1m"));
    assert_eq!(set_args("SET   256k "), Some("256k"));
    assert_eq!(set_args("set"), Some(""));
    assert_eq!(set_args(""), None);
    assert_eq!(set_args("settings"), None);
    assert_eq!(set_args("show set"), None);
}

#[test]
fn only_a_valid_context_set_counts_as_a_request() {
    assert_eq!(requested("/context", "/context set 256k"), Some(256_000));
    assert_eq!(requested("/context", "/CONTEXT Set 1M"), Some(1_000_000));
    assert_eq!(requested("/context", "/context"), None);
    assert_eq!(requested("/context", "/context set"), None);
    assert_eq!(requested("/context", "/context set abc"), None);
    assert_eq!(requested("/context", "/context set 1m extra"), None);
    assert_eq!(requested("/compact", "/compact set 1m"), None);
}

#[test]
fn model_paths_escape_the_alias_as_a_json_pointer_token() {
    assert_eq!(
        model_path("mistral-medium-3.5", WINDOW),
        "/models/mistral-medium-3.5/max_context_length"
    );
    assert_eq!(
        model_path("openrouter/gpt~5", THRESHOLD),
        "/models/openrouter~1gpt~05/auto_compact_threshold"
    );
}

#[test]
fn compaction_lands_as_late_as_the_window_allows() {
    // The Harness keeps min(24k, a quarter of the window) for the summary request.
    assert_eq!(compaction_threshold(1_000_000), 976_000);
    assert_eq!(compaction_threshold(256_000), 232_000);
    assert_eq!(compaction_threshold(96_000), 72_000);
    assert_eq!(compaction_threshold(20_000), 15_000);
    assert_eq!(compaction_threshold(1), 1);
}

#[test]
fn the_outcome_reports_the_new_window_or_the_layer_that_keeps_another() {
    let applied = json!({"runtime": {"contextWindow": 976_000}});
    assert_eq!(
        outcome("m", 1_000_000, &applied),
        "Context window of m set to 1M tokens (auto-compacts at 976k)."
    );
    assert_eq!(
        outcome("m", 256_000, &json!({})),
        "Context window of m set to 256k tokens (auto-compacts at 232k)."
    );
    let pinned = json!({"runtime": {"contextWindow": 128_000}});
    assert_eq!(
        outcome("m", 1_000_000, &pinned),
        "Saved 1M tokens for m, but a higher config layer keeps it compacting at 128k."
    );
}

struct Harness {
    app: App,
    client: Arc<Client>,
    frames: mpsc::UnboundedReceiver<Value>,
    _commands: mpsc::Receiver<CommandEvent>,
}

impl Harness {
    fn ready() -> Self {
        let mut app = App::default();
        app.session.session_id = Some("session".into());
        app.session.status = Status::Ready;
        app.model_picker.current_model = "openrouter/kimi".into();
        let (tx, commands) = mpsc::channel(8);
        app.command_tx = Some(tx);
        let (client, frames) = Client::stub_answering();
        Self {
            app,
            client: Arc::new(client),
            frames,
            _commands: commands,
        }
    }

    fn submit(&mut self, text: &str) {
        let (config_tx, _config_rx) = mpsc::channel::<config::Loaded>(1);
        self.app.chat_input.load_full_text(text.to_owned());
        submission::submit(&mut self.app, &self.client, &config_tx);
    }

    async fn sent(&mut self) -> Vec<Value> {
        settle().await;
        std::iter::from_fn(|| self.frames.try_recv().ok()).collect()
    }

    fn notice(&self) -> Option<&str> {
        notice_text(&self.app)
    }

    fn last_row(&self) -> String {
        let row = self.app.view.transcript.last_shown_row().cloned();
        let text = row
            .as_ref()
            .and_then(|row| row["content"][0]["text"].as_str());
        text.unwrap_or_default().to_owned()
    }
}

fn methods(frames: &[Value]) -> Vec<&str> {
    frames.iter().filter_map(|f| f["method"].as_str()).collect()
}

#[tokio::test]
async fn set_writes_the_active_models_window_to_the_config_and_the_session() {
    let mut harness = Harness::ready();

    harness.submit("/context set 1m");

    let frames = harness.sent().await;
    let write = frames
        .iter()
        .find(|f| f["method"] == "config/write")
        .expect("a config/write");
    let window = "/models/openrouter~1kimi/max_context_length";
    let threshold = "/models/openrouter~1kimi/auto_compact_threshold";
    assert_eq!(
        write["params"]["ops"],
        json!([
            {"op": "set", "path": window, "value": 1_000_000, "targetLayer": null},
            {"op": "set", "path": window, "value": 1_000_000, "targetLayer": "overrides"},
            {"op": "set", "path": threshold, "value": 976_000, "targetLayer": null},
            {"op": "set", "path": threshold, "value": 976_000, "targetLayer": "overrides"},
        ])
    );
    assert_eq!(write["params"]["sessionId"], "session");
    assert!(!harness.app.context_app.open);
}

#[tokio::test]
async fn plain_context_still_opens_the_breakdown() {
    let mut harness = Harness::ready();

    harness.submit("/context");

    assert!(harness.app.context_app.open);
    assert_eq!(methods(&harness.sent().await), vec!["session/context/read"]);
}

#[tokio::test]
async fn a_missing_or_bad_size_shows_the_usage_and_writes_nothing() {
    for (input, expected) in [
        ("/context set", USAGE.to_owned()),
        (
            "/context set 0",
            format!("The context window must be at least 1 token. {USAGE}"),
        ),
        (
            "/context set lots",
            format!("Invalid context window \"lots\". {USAGE}"),
        ),
    ] {
        let mut harness = Harness::ready();

        harness.submit(input);

        assert_eq!(harness.last_row(), expected, "{input}");
        assert!(harness.sent().await.is_empty(), "{input}");
        assert!(!harness.app.context_app.open, "{input}");
    }
}

#[tokio::test]
async fn without_an_active_model_nothing_is_written() {
    let mut harness = Harness::ready();
    harness.app.model_picker.current_model.clear();

    harness.submit("/context set 256k");

    assert_eq!(
        harness.last_row(),
        "No active model to set the context window for."
    );
    assert!(harness.sent().await.is_empty());
}

#[tokio::test]
async fn while_a_turn_runs_set_waits_for_idle_and_plain_context_opens_at_once() {
    let mut harness = Harness::ready();
    harness.app.session.active_turn_id = Some("turn".into());
    harness.app.session.status = Status::Generating {
        since: vibe_rs::clock::now(),
    };

    harness.submit("/context");
    assert!(harness.app.context_app.open);
    assert!(harness.app.deferred_command.is_none());
    harness.app.context_app.open = false;
    harness.sent().await;

    harness.submit("/context set 256k");
    assert_eq!(
        harness.app.deferred_command.as_deref(),
        Some("/context set 256k")
    );
    assert_eq!(
        harness.notice(),
        Some("/context set 256k will run when the current turn finishes")
    );
    assert!(harness.sent().await.is_empty());

    // A bad size is refused at once rather than scheduled.
    harness.submit("/context set nope");
    assert_eq!(
        harness.app.deferred_command.as_deref(),
        Some("/context set 256k")
    );

    harness.app.session.status = Status::Ready;
    harness.app.session.active_turn_id = None;
    let (config_tx, _rx) = mpsc::channel::<config::Loaded>(1);
    deferred::run_when_idle(&mut harness.app, &harness.client, &config_tx);

    assert!(harness.app.deferred_command.is_none());
    let frames = harness.sent().await;
    let write = frames
        .iter()
        .find(|f| f["method"] == "config/write")
        .expect("the scheduled write");
    assert_eq!(write["params"]["ops"][0]["value"], 256_000);
    assert_eq!(write["params"]["ops"][2]["value"], 232_000);
}
