//! ~/調べ物/<日付>-<題目>.md の経路と題目の安全化。
use chrono::Local;
use std::path::PathBuf;

pub fn report_dir() -> PathBuf {
    if let Ok(p) = std::env::var("AI_RESEARCH_OUT") {
        return PathBuf::from(p);
    }
    let home = std::env::var("HOME").unwrap_or_else(|_| ".".into());
    PathBuf::from(home).join("調べ物")
}

pub fn sanitize_title(topic: &str) -> String {
    let mut s = String::new();
    for c in topic.chars() {
        if c.is_whitespace() || matches!(c, '/' | '\\' | ':' | '*' | '?' | '"' | '<' | '>' | '|') {
            if !s.ends_with('-') && !s.is_empty() {
                s.push('-');
            }
        } else if c.is_control() {
            continue;
        } else {
            s.push(c);
        }
        if s.chars().count() >= 40 {
            break;
        }
    }
    let s = s.trim_matches('-').to_string();
    if s.is_empty() { "調べ物".into() } else { s }
}

pub fn report_path(topic: &str) -> PathBuf {
    let date = Local::now().format("%Y-%m-%d");
    let title = sanitize_title(topic);
    let dir = report_dir();
    let mut path = dir.join(format!("{date}-{title}.md"));
    if path.exists() {
        for n in 2..100 {
            path = dir.join(format!("{date}-{title}-{n}.md"));
            if !path.exists() {
                break;
            }
        }
    }
    path
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn title_safe() {
        assert_eq!(sanitize_title("Rust の /所有権"), "Rust-の-所有権");
        let sneaky = sanitize_title("a/../../etc/passwd");
        assert!(!sneaky.contains('/'), "{sneaky}");
        assert!(!sneaky.contains('\\'), "{sneaky}");
        assert!(sneaky.contains("passwd"), "{sneaky}");
        assert_eq!(sanitize_title("   "), "調べ物");
    }
}
