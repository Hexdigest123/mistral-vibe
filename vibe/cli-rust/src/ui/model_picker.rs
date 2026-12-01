//! `/model` picker bottom-app: title, search row, the model list (Default row, `›` on the
//! current choice, each model's provider dimmed), and a hint.

use ratatui::layout::Rect;
use ratatui::Frame;

use super::browser_box::{GUTTER, SCROLLBAR_GUTTER};
use super::theme::{self, on_bg};
use super::{hint_line, list_cursor, popup_box, scrollbar, search_field};
use crate::app::App;
use crate::hints::{self, action, key, Hint};
use crate::model_picker::{is_current, is_default_row, model_at, option_count};
use crate::mouse::MouseTarget;

const HINTS: &[Hint] = &[
    hints::NAVIGATE,
    hints::SEARCH,
    (key::ENTER, action::SAVE),
    ("s", action::SESSION_ONLY),
    hints::CANCEL,
];

const TITLE: &str = "Select Model";

/// Rows around the list: 2 borders, title, search, blank, margin-top, help.
const CHROME_ROWS: u16 = 7;

/// Draw the whole screen with the picker replacing the input box; the chat
/// shrinks to make room for the bottom-app.
pub fn draw(app: &mut App, f: &mut Frame, area: Rect) {
    // The box grows one row when the footer hints wrap, so the last hint stays visible.
    let footer = crate::search_field::hints(
        app.model_picker.search.focused,
        !app.model_picker.search.query.is_empty(),
        HINTS,
    );
    let height = box_height(app, area.height) + hint_line::extra(&footer, area.width);
    let kind = super::bottom_app::Kind::Model;
    super::bottom_app::draw(app, f, area, height, kind, draw_box);
}

/// Visible option rows: `min(all models + Default, 50vh)`, so typing never resizes the box.
fn visible_rows(app: &App, area_height: u16) -> usize {
    (area_height as usize / 2).min(app.model_picker.models.len() + 1)
}

fn box_height(app: &App, area_height: u16) -> u16 {
    visible_rows(app, area_height) as u16 + CHROME_ROWS
}

fn draw_box(app: &mut App, f: &mut Frame, area: Rect) {
    if area.height < CHROME_ROWS {
        return;
    }
    // Fork feature (AGENTS.md "Fork features"): the fzf picker keeps its popup-colored border.
    popup_box::frame(f, area, on_bg::popup_border());
    let title_end = popup_box::title(f, area, TITLE);
    let (bx, by, w, h) = (area.x, area.y, area.width, area.height);
    if app.model_picker.checks_in_flight > 0 {
        let style = on_bg::muted();
        let room = (bx + w).saturating_sub(title_end + 2) as usize;
        let label = format!("  · {}", crate::model_picker::CHECKING_LABEL);
        f.buffer_mut()
            .set_stringn(title_end, by + 1, label, room, style);
    }

    draw_search(app, f, Rect::new(bx + 3, by + 2, w.saturating_sub(6), 1));

    let search = &app.model_picker.search;
    let footer = crate::search_field::hints(search.focused, !search.query.is_empty(), HINTS);
    let chrome = CHROME_ROWS + hint_line::extra(&footer, w);
    let visible = h.saturating_sub(chrome) as usize;
    let top = by + 4;
    let total = option_count(app);
    let list_area = Rect::new(bx + 1, top, w.saturating_sub(2), visible as u16);
    // Without overflow there is no scrollbar gutter, so the options span one
    // column further right (Textual `OptionList` option width).
    let has_scrollbar = total > visible;
    let gutter = if has_scrollbar {
        SCROLLBAR_GUTTER
    } else {
        GUTTER
    };
    let options = Rect::new(bx + 3, top, w.saturating_sub(gutter), visible as u16);
    let offset = app.model_picker.list.layout_rows(total, options);
    crate::mouse::register_region(app, list_area, MouseTarget::ModelPicker);
    if total == 0 {
        let style = theme::dim(theme::text_muted()).bg(theme::background());
        f.buffer_mut().set_stringn(
            options.x + 2,
            top,
            "No matching models",
            options.width as usize,
            style,
        );
    }

    for (row, i) in (offset..total).take(visible).enumerate() {
        let y = top + row as u16;
        draw_option(
            app,
            f,
            Rect {
                y,
                height: 1,
                ..options
            },
            i,
        );
    }

    let target = MouseTarget::ModelPicker;
    scrollbar::column(app, f, target, bx + w - 4, options, total, offset);

    let search = &app.model_picker.search;
    let help = crate::search_field::hints(search.focused, !search.query.is_empty(), HINTS);
    hint_line::draw_above(f, bx + 2, by + h - 2, w.saturating_sub(4), &help);
}

/// The search row under the title; the field owns its clicks.
fn draw_search(app: &mut App, f: &mut Frame, row: Rect) {
    let input = search_field::draw_row(
        f,
        row,
        &app.model_picker.search,
        "Search models",
        app.view.cursor_on,
        theme::background(),
    );
    app.model_picker.search.area = input;
    crate::mouse::register_region(app, input, MouseTarget::ModelPicker);
    let field = (input.y, input.x, input.right().saturating_sub(1));
    app.view.bottom_app_selection_chrome.push(field);
}

/// One option row: the `›`/blank marker, the label, and (row 0) the dim hint.
fn draw_option(app: &App, f: &mut Frame, row: Rect, i: usize) {
    let is_hl = i == app.model_picker.list.selected();
    let current = is_current(app, i);
    let (x, y) = (row.x, row.y);
    // A highlighted row is bold across the whole option (block cursor); a current-but-unhighlighted row bolds only its label.
    let (_, name_style, dim) = list_cursor::marked_row(f, row, is_hl, current);
    let (label, hint) = match (is_default_row(app, i), model_at(app, i)) {
        (true, _) => (
            "Default",
            format!("  (currently {})", app.model_picker.default_display_name),
        ),
        (false, Some(model)) if model.provider.is_empty() => {
            (model.display_name.as_str(), String::new())
        }
        (false, Some(model)) => (model.display_name.as_str(), format!("  {}", model.provider)),
        (false, None) => return,
    };
    let room = row.width.saturating_sub(2) as usize;
    let (end, _) = f
        .buffer_mut()
        .set_stringn(x + 2, y, label, room, name_style);
    let room = (row.right()).saturating_sub(end) as usize;
    f.buffer_mut().set_stringn(end, y, hint, room, dim);
}
