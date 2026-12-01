//! The Ctrl+X chord: m opens the model picker, c the settings, with tabs on or off; a jump letter
//! (`r` the PRs) comes before navigation mode's keys; other keys reach the rail.

use crossterm::event::KeyCode;
use vibe_rs::app::App;
use vibe_rs::focus::Focus;
use vibe_rs::rail::{self, Item};

use crate::rail::with_items;
use crate::support::{ctrl, message, press, redraw, send_key};

fn tabs_off() -> App {
    let mut app = App::default();
    vibe_rs::session_tabs::set_enabled(&mut app, false);
    app
}

#[test]
fn ctrl_x_m_opens_the_model_picker() {
    let mut app = App::default();
    send_key(&mut app, ctrl('x'));
    press(&mut app, KeyCode::Char('m'));
    assert!(app.model_picker.open);
    assert!(!app.session_tabs.chord, "the chord is spent");
}

#[test]
fn ctrl_x_c_opens_the_settings() {
    let mut app = App::default();
    send_key(&mut app, ctrl('x'));
    press(&mut app, KeyCode::Char('c'));
    assert!(app.config_screen.open);
}

#[test]
fn the_chord_keys_work_with_tabs_off() {
    let mut app = tabs_off();
    send_key(&mut app, ctrl('x'));
    assert!(!app.session_tabs.chord, "tabs are off: no tab chord");
    press(&mut app, KeyCode::Char('m'));
    assert!(app.model_picker.open);

    let mut app = tabs_off();
    send_key(&mut app, ctrl('x'));
    press(&mut app, KeyCode::Char('c'));
    assert!(app.config_screen.open);
}

#[test]
fn the_chord_is_one_key_only() {
    let mut app = App::default();
    send_key(&mut app, ctrl('x'));
    press(&mut app, KeyCode::Char('z'));
    press(&mut app, KeyCode::Char('m'));
    assert!(!app.model_picker.open, "m alone is just text");
    assert_eq!(app.chat_input.input, "m");
}

#[test]
fn with_tabs_off_a_rail_letter_still_follows_ctrl_x() {
    let mut app = with_items(true);
    vibe_rs::session_tabs::set_enabled(&mut app, false);
    send_key(&mut app, ctrl('x'));
    assert!(
        app.rail.letters,
        "with tabs off the rail still shows its letters"
    );
    press(&mut app, KeyCode::Char('d'));
    assert_eq!(vibe_rs::rail::window(&app), Some(Item::Plan));
}

/// A painted conversation whose newest item is a prompt, with a PR on the rail.
fn prompt_and_a_pr(tabs: bool) -> App {
    let pr = crate::artifacts_actions::pr(1, 10, serde_json::json!({}));
    let mut app = crate::artifacts_actions::app_with(vec![pr]);
    vibe_rs::session_tabs::set_enabled(&mut app, tabs);
    let history = vec![crate::support::message("u1", "user", "fix it")];
    let state = crate::support::session_state("s", history);
    app.view.transcript.load_snapshot(&state);
    redraw(&mut app);
    app
}

#[tokio::test]
async fn r_right_after_ctrl_x_opens_the_prs_and_never_rewinds() {
    for tabs in [true, false] {
        let mut app = prompt_and_a_pr(tabs);
        send_key(&mut app, ctrl('x'));
        redraw(&mut app);
        press(&mut app, KeyCode::Char('r'));
        assert_eq!(rail::open_item(&app), Some(Item::Prs), "tabs {tabs}");
        assert_ne!(app.focus(), Focus::Rewind, "tabs {tabs}: no rewind");
    }
}

#[tokio::test]
async fn once_in_navigation_mode_r_rewinds_the_prompt_again() {
    for tabs in [true, false] {
        let mut wired = crate::support::wired::Wired::ready();
        let mut app = prompt_and_a_pr(tabs);
        app.events = wired.app.events.take();
        wired.app = app;
        for key in [
            ctrl('x'),
            ctrl('x'),
            crate::support::key(KeyCode::Char('r')),
        ] {
            vibe_rs::event_loop::route_key(&mut wired.app, &wired.client, key);
            redraw(&mut wired.app);
        }
        assert_ne!(rail::open_item(&wired.app), Some(Item::Prs), "tabs {tabs}");
        let methods = wired.sent_methods().await;
        assert!(
            methods.contains(&"session/rewind/read".to_owned()),
            "tabs {tabs}: {methods:?}"
        );
    }
}

#[test]
fn an_arrow_right_after_ctrl_x_enters_navigation_mode_and_walks_it() {
    for tabs in [true, false] {
        let history = vec![
            message("u1", "user", "go"),
            message("a1", "assistant", "ok"),
        ];
        let mut app = crate::session_nav_support::conversation(history, false);
        vibe_rs::session_tabs::set_enabled(&mut app, tabs);
        send_key(&mut app, ctrl('x'));
        redraw(&mut app);
        press(&mut app, KeyCode::Up);
        redraw(&mut app);
        // The event loop's next frame: a key the tab chord held for it acts now.
        vibe_rs::ctrl_x::replay(&mut app, &crate::support::stub());
        assert!(vibe_rs::session_nav::active(&app), "tabs {tabs}");
        let cursor = crate::session_nav_support::cursor(&app).map(|(key, _)| key);
        assert_eq!(cursor.as_deref(), Some("u1"), "tabs {tabs}");
    }
}

#[test]
fn with_tabs_off_the_first_key_hints_no_copy_or_rewind_the_chord_and_letters_take() {
    let history = vec![
        message("u1", "user", "go"),
        message("a1", "assistant", "ok"),
    ];
    let mut app = crate::session_nav_support::conversation(history, false);
    vibe_rs::session_tabs::set_enabled(&mut app, false);
    send_key(&mut app, ctrl('x'));
    redraw(&mut app);
    let keys = |app: &App| -> Vec<&str> {
        let hints = vibe_rs::session_nav::hints(app).unwrap_or_default();
        hints.iter().map(|(key, _)| *key).collect()
    };
    assert!(
        !keys(&app).iter().any(|key| ["c", "m", "r"].contains(key)),
        "{:?}",
        keys(&app)
    );
    press(&mut app, KeyCode::Up);
    press(&mut app, KeyCode::Down);
    redraw(&mut app);
    assert!(keys(&app).contains(&"c"), "after a move c copies again");
}

#[test]
fn a_chord_key_after_a_modified_key_is_not_a_chord() {
    let mut app = tabs_off();
    send_key(&mut app, ctrl('x'));
    send_key(&mut app, ctrl('a'));
    press(&mut app, KeyCode::Char('p'));
    assert_eq!(app.chat_input.input, "p");
}
