//! フォントの選択肢と利用者用 fontconfig。
use once_cell::sync::Lazy;
use regex::Regex;
use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};

pub static SANS: Lazy<HashMap<&'static str, &'static str>> = Lazy::new(|| {
    [("BIZ UDPGothic", "BIZ UDGothic"), ("Noto Sans CJK JP", "Noto Sans Mono CJK JP")].into_iter().collect()
});
pub const MONO: &[&str] = &["BIZ UDGothic", "Noto Sans Mono CJK JP", "DejaVu Sans Mono"];
pub const DEFAULT_SANS: &str = "BIZ UDPGothic";
pub const DEFAULT_MONO: &str = "BIZ UDGothic";
pub const DEFAULT_SIZE: i32 = 11;
pub const FALLBACK_SANS: &[&str] = &["BIZ UDPGothic", "Noto Sans CJK JP"];
pub const FALLBACK_MONO: &[&str] = &["BIZ UDGothic", "Noto Sans Mono CJK JP", "DejaVu Sans Mono"];

fn ja_names() -> HashMap<&'static str, &'static str> {
    [
        ("biz", "BIZ UDPGothic"), ("biz udpgothic", "BIZ UDPGothic"), ("bizudpgothic", "BIZ UDPGothic"),
        ("biz udp", "BIZ UDPGothic"), ("biz ud", "BIZ UDPGothic"),
        ("noto", "Noto Sans CJK JP"), ("noto sans", "Noto Sans CJK JP"),
        ("noto sans cjk jp", "Noto Sans CJK JP"), ("notosanscjkjp", "Noto Sans CJK JP"),
    ].into_iter().collect()
}
fn mono_names() -> HashMap<&'static str, &'static str> {
    [
        ("biz", "BIZ UDGothic"), ("biz udgothic", "BIZ UDGothic"), ("bizudgothic", "BIZ UDGothic"), ("biz ud", "BIZ UDGothic"),
        ("noto", "Noto Sans Mono CJK JP"), ("noto sans mono cjk jp", "Noto Sans Mono CJK JP"), ("noto mono", "Noto Sans Mono CJK JP"),
        ("dejavu", "DejaVu Sans Mono"), ("dejavu sans mono", "DejaVu Sans Mono"),
    ].into_iter().collect()
}

pub fn labels(v: &str) -> String {
    match v {
        "BIZ UDPGothic" => "BIZ UDPゴシック(読みやすさ重視)",
        "Noto Sans CJK JP" => "Noto Sans CJK JP(標準的)",
        "BIZ UDGothic" => "BIZ UDゴシック(等幅)",
        "Noto Sans Mono CJK JP" => "Noto Sans Mono CJK JP(等幅)",
        "DejaVu Sans Mono" => "DejaVu Sans Mono",
        _ => v,
    }.into()
}

fn squash_lower(v: &str) -> String { v.split_whitespace().collect::<Vec<_>>().join(" ").to_lowercase() }

pub fn canon_sans(v: &str) -> Option<&'static str> { ja_names().get(squash_lower(v).as_str()).copied() }
pub fn canon_mono(v: &str) -> Option<&'static str> { mono_names().get(squash_lower(v).as_str()).copied() }

pub fn split_font(spec: Option<&str>) -> (Option<String>, Option<i32>) {
    let re = Regex::new(r"^(.*?)\s+(?:(?:Bold|Italic|Regular|Medium|Light)\s+)*(\d+(?:\.\d+)?)\s*$").unwrap();
    match re.captures(spec.unwrap_or("")) {
        Some(c) => (Some(c.get(1).unwrap().as_str().trim().into()), Some(c.get(2).unwrap().as_str().parse::<f64>().unwrap() as i32)),
        None => (spec.filter(|s| !s.is_empty()).map(|s| s.to_string()), None),
    }
}

fn alias(generic: &str, prefer: &[&str]) -> String {
    let fams: String = prefer.iter().map(|f| format!("<family>{f}</family>")).collect();
    format!("  <alias binding=\"same\"><family>{generic}</family><prefer>{fams}</prefer></alias>\n")
}

pub fn render(sans: &str, mono: &str) -> String {
    let mut sans_list: Vec<&str> = vec![sans];
    sans_list.extend(FALLBACK_SANS.iter().copied().filter(|f| *f != sans));
    let mut mono_list: Vec<&str> = vec![mono];
    mono_list.extend(FALLBACK_MONO.iter().copied().filter(|f| *f != mono));
    format!("<?xml version=\"1.0\"?>\n<!DOCTYPE fontconfig SYSTEM \"urn:fontconfig:fonts.dtd\">\n<fontconfig>\n  <!-- AI Linux: 利用者が選んだフォント -->\n{}{}</fontconfig>\n",
        alias("sans-serif", &sans_list), alias("monospace", &mono_list))
}

pub fn write_user_conf(sans: &str, mono: &str, path: Option<&Path>) -> std::io::Result<PathBuf> {
    let p = path.map(|p| p.to_path_buf()).unwrap_or_else(|| {
        let base = std::env::var("XDG_CONFIG_HOME").unwrap_or_else(|_| format!("{}/.config", std::env::var("HOME").unwrap_or_else(|_| ".".into())));
        PathBuf::from(base).join("fontconfig/conf.d/58-ai-linux-user-font.conf")
    });
    if let Some(d) = p.parent() { fs::create_dir_all(d)?; }
    let tmp = p.with_extension("conf.tmp");
    fs::write(&tmp, render(sans, mono))?;
    fs::rename(&tmp, &p)?;
    Ok(p)
}
