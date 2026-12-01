//! A reasoning trace: its `Thinking`/`Thought` row, folding its text.

use ratatui::style::Modifier;
use ratatui::text::{Line, Span};

use super::bordered::{body_width, prefix, BORDER_WIDTH};
use crate::selection::{fold, Fold};
use crate::ui::markdown::LinkedLines;
use crate::ui::{icons, pulse, theme};

pub(super) fn push_reasoning(
    lines: &mut LinkedLines,
    text: &str,
    in_progress: bool,
    local: bool,
    expanded: bool,
    pulse_frame: usize,
    width: u16,
) {
    let marker = if in_progress {
        pulse::glyph(pulse_frame).to_string()
    } else if local {
        "■".to_string()
    } else {
        icons::THOUGHT.to_string()
    };
    let label = if in_progress { "Thinking" } else { "Thought" };
    let style = theme::muted_style();
    // The icon carries the fold state on every theme: muted folded, bold unfolded.
    let marker_style = if !in_progress && !local && expanded {
        theme::text(theme::foreground()).add_modifier(Modifier::BOLD)
    } else {
        style
    };
    lines.push(Line::from(vec![
        Span::styled(format!("{marker} "), marker_style),
        Span::styled(label, style),
    ]));
    if !expanded {
        return;
    }
    // The text sits in the border a tool result sits in, `└` closing it.
    let rows: Vec<_> = text
        .lines()
        .flat_map(|line| fold::wrap_hard(line, body_width(width) as usize))
        .collect();
    let last = rows.len().saturating_sub(1);
    for (index, (row, gap)) in rows.into_iter().enumerate() {
        let row = Line::from(vec![
            prefix(index == last, style),
            Span::styled(row.to_string(), style),
        ]);
        lines.push_folded(row, Fold::hung(gap, BORDER_WIDTH));
    }
}
