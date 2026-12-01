//! Fork feature (AGENTS.md "Fork features"): every image type the session takes (PNG, JPEG, WebP,
//! GIF, each stored under its own extension), the Linux read order that puts the image before the
//! text on every paste key, and the native X11/Wayland clipboard without `wl-paste` or `xclip`.

use super::clipboard::LinuxContent;
#[cfg(all(unix, not(target_os = "macos")))]
use super::parse::{uri_list, Clip};
use super::PNG_MAGIC;

/// The clipboard image types the session takes, best first.
pub const IMAGE_TYPES: &[&str] = &[
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/webp",
    "image/gif",
];
/// How file managers offer copied files.
#[cfg(all(unix, not(target_os = "macos")))]
pub const URI_LIST: &str = "text/uri-list";

/// The extension an image is stored under, from its magic bytes; `None` for types the session cannot take.
pub fn image_extension(data: &[u8]) -> Option<&'static str> {
    let webp = data.get(..4) == Some(b"RIFF") && data.get(8..12) == Some(b"WEBP");
    match data {
        _ if data.starts_with(PNG_MAGIC) => Some("png"),
        [0xff, 0xd8, 0xff, ..] => Some("jpg"),
        _ if data.starts_with(b"GIF87a") || data.starts_with(b"GIF89a") => Some("gif"),
        _ if webp => Some("webp"),
        _ => None,
    }
}

/// The first of `IMAGE_TYPES` among the offered `types`.
pub fn best_image_type<S: AsRef<str>>(types: &[S]) -> Option<&'static str> {
    IMAGE_TYPES.iter().copied().find(|wanted| {
        types
            .iter()
            .any(|offered| offered.as_ref().trim().eq_ignore_ascii_case(wanted))
    })
}

/// The Linux read order: copied files, then an offered image in any of `IMAGE_TYPES`, then the
/// text, so the image wins over the text on every paste key.
pub fn contents(
    files: Option<LinuxContent>,
    types: &[&str],
    text: Option<LinuxContent>,
) -> Vec<LinuxContent> {
    let image = best_image_type(types).map(|_| LinuxContent::Image);
    [files, image, text].into_iter().flatten().collect()
}

/// The local files of a `text/uri-list`; comments and other schemes are skipped.
#[cfg(all(unix, not(target_os = "macos")))]
pub fn parse_uri_list(list: &str) -> Vec<std::path::PathBuf> {
    uri_list(list)
}

/// Runs a clipboard tool and returns its non-empty stdout, bounded by the read timeout.
#[cfg(all(unix, not(target_os = "macos")))]
pub fn capture_with_timeout(command: &mut std::process::Command) -> Option<Vec<u8>> {
    match super::process::capture(command, super::READ_TIMEOUT) {
        super::process::Ran::Output(data) if !data.is_empty() => Some(data),
        _ => None,
    }
}

/// The native clipboard (X11, Wayland data-control): files, else the image as PNG, else the text; `None` when it cannot be opened.
#[cfg(target_os = "linux")]
pub fn native(text: bool) -> Option<Clip> {
    let mut clipboard = arboard::Clipboard::new().ok()?;
    let files = clipboard.get().file_list().unwrap_or_default();
    if !files.is_empty() {
        return Some(Clip::Files(files));
    }
    let image = clipboard.get_image().ok();
    if let Some(png) = image.and_then(|image| encode_png(image.width, image.height, &image.bytes)) {
        return Some(Clip::Image(png));
    }
    let text = text.then(|| clipboard.get_text().ok()).flatten();
    Some(text.map_or(Clip::Empty, Clip::Text))
}

/// The native clipboard is only read on Linux.
#[cfg(all(unix, not(any(target_os = "macos", target_os = "linux"))))]
pub fn native(_text: bool) -> Option<Clip> {
    None
}

/// RGBA8 pixels as a PNG file.
#[cfg(target_os = "linux")]
pub fn encode_png(width: usize, height: usize, rgba: &[u8]) -> Option<Vec<u8>> {
    let mut out = Vec::new();
    let (width, height) = (u32::try_from(width).ok()?, u32::try_from(height).ok()?);
    let mut encoder = png::Encoder::new(&mut out, width, height);
    encoder.set_color(png::ColorType::Rgba);
    encoder.set_depth(png::BitDepth::Eight);
    let mut writer = encoder.write_header().ok()?;
    writer.write_image_data(rgba).ok()?;
    writer.finish().ok()?;
    Some(out)
}
