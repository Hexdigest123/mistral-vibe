//! The Ctrl+X chord beyond tabs: m model, c config, s stash, p pop, t conversation mode; the
//! key right after Ctrl+X takes a rail jump letter before navigation mode's conversation keys.

use std::sync::Arc;

use crossterm::event::{KeyCode, KeyEvent, KeyModifiers};
use tokio::sync::mpsc;

use crate::app::App;
use crate::focus::Focus;
use crate::hints::{action, Hint};
use crate::rail::Item;
use crate::server::Client;
use crate::{config, conversation, model_picker, prompt_stash};

/// Armed by Ctrl+X while tabs are off; with tabs on, the tab chord holds the arm.
#[derive(Default)]
pub struct CtrlX {
    armed: bool,
    /// Ctrl+X just entered navigation mode: its next key is a jump letter before a conversation key.
    first: bool,
    /// The tab chord's fall-through key, held until a frame lists the conversation it entered.
    deferred: Option<KeyEvent>,
}

/// Every rail item, for its jump letter.
const ITEMS: [Item; 6] = [
    Item::Loops,
    Item::Agents,
    Item::Tasks,
    Item::Prs,
    Item::Goal,
    Item::Plan,
];

/// Ctrl+X entered navigation mode from outside it: the next key is the chord's or a jump letter's.
pub fn entered(app: &mut App) {
    app.ctrl_x.first = true;
}

/// Whether the key being handled is the first since Ctrl+X entered navigation mode; asking spends it.
pub fn take_first(app: &mut App) -> bool {
    std::mem::take(&mut app.ctrl_x.first)
}

/// The jump letter `key` is when it comes `first` after Ctrl+X: it outranks the conversation's
/// keys, so `r` opens the PRs and never rewinds.
pub fn first_letter(first: bool, key: &KeyEvent) -> Option<char> {
    let KeyCode::Char(letter) = key.code else {
        return None;
    };
    let jumps = ITEMS.iter().any(|item| item.letter() == letter);
    (first && jumps && key.modifiers.is_empty()).then_some(letter)
}

/// Hold `key` when the tab chord's fall-through just entered a conversation no frame has listed
/// yet: upstream's Ctrl+X draws the mode before its next key, so the key acts after the frame.
pub fn defer(app: &mut App, key: &KeyEvent) -> bool {
    let unlisted = crate::session_nav::active(app) && app.session_nav.items.is_empty();
    let acts_now = first_letter(true, key).is_some()
        || crate::rail::is_toggle_key(key)
        || key.code == KeyCode::Esc;
    let held = unlisted && !acts_now;
    if held {
        app.ctrl_x.deferred = Some(*key);
    }
    held
}

/// Run the key `defer` held, now that a frame listed the conversation; true when one ran.
pub fn replay(app: &mut App, client: &Arc<Client>) -> bool {
    let Some(key) = app.ctrl_x.deferred.take() else {
        return false;
    };
    if app.focus() == Focus::Rail {
        crate::rail::handle_key(app, client, &key);
    }
    true
}

/// Drop the conversation keys the next key does not reach: `c`/`m` while the chord holds them,
/// `r` while it is a jump letter.
pub fn drop_taken_hints(app: &App, hints: &mut Vec<Hint>) {
    let chord = app.ctrl_x.armed || app.session_tabs.chord;
    let letter = app.ctrl_x.first || app.rail.letters;
    hints.retain(|hint| match *hint {
        ("c", action::COPY) | ("m", action::COPY_MARKDOWN) => !chord,
        ("r", action::REWIND) => !letter,
        _ => true,
    });
}

enum Action {
    Model,
    Config,
    Stash,
    Pop,
    Conversation,
}

fn action(key: &KeyEvent) -> Option<Action> {
    if !key.modifiers.is_empty() {
        return None;
    }
    match key.code {
        KeyCode::Char('m') => Some(Action::Model),
        KeyCode::Char('c') => Some(Action::Config),
        KeyCode::Char('s') => Some(Action::Stash),
        KeyCode::Char('p') => Some(Action::Pop),
        KeyCode::Char('t') => Some(Action::Conversation),
        _ => None,
    }
}

/// Ctrl+X on the free composer with tabs off arms the chord; the rail still opens with its letters.
pub fn arm(app: &mut App, key: &KeyEvent) {
    let ctrl_x = key.modifiers == KeyModifiers::CONTROL && key.code == KeyCode::Char('x');
    if ctrl_x && !app.session_tabs.enabled && crate::input::composer_reachable(app) {
        app.ctrl_x.armed = true;
    }
}

/// Drop an armed chord, as a priority key does.
pub fn disarm(app: &mut App) {
    app.ctrl_x.armed = false;
    app.ctrl_x.first = false;
    app.ctrl_x.deferred = None;
}

/// An armed chord takes its key; true when the key ran an action. Any other key disarms it and goes on.
pub fn chord_key(
    app: &mut App,
    client: &Arc<Client>,
    config_tx: &mpsc::Sender<config::Loaded>,
    key: &KeyEvent,
) -> bool {
    let tabs = app.session_tabs.enabled && app.session_tabs.chord && app.focus() == Focus::Composer;
    let own = std::mem::take(&mut app.ctrl_x.armed);
    let Some(action) = action(key).filter(|_| tabs || own) else {
        return false;
    };
    app.session_tabs.chord = false;
    app.ctrl_x.first = false;
    if app.rail.focused {
        crate::rail::leave(app);
    }
    match action {
        Action::Model => model_picker::open_with_catalog_check(app, client),
        Action::Config => config::open(app, client, config_tx),
        Action::Stash => prompt_stash::stash_draft(app),
        Action::Pop => prompt_stash::pop(app),
        Action::Conversation => conversation::toggle(app, client),
    }
    true
}
