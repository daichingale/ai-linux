//! DuckDuckGo HTML と Wikipedia JSON の解析。HTTP は呼び出し側。
use serde::Deserialize;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Hit {
    pub title: String,
    pub url: String,
    pub snippet: String,
}

fn decode_uddg(href: &str) -> Option<String> {
    let href = href.trim_matches('"').trim_matches('\'');
    if let Some(i) = href.find("uddg=") {
        let mut v = &href[i + 5..];
        if let Some(e) = v.find('&') {
            v = &v[..e];
        }
        return Some(url_decode(v));
    }
    if href.starts_with("http://") || href.starts_with("https://") {
        return Some(href.to_string());
    }
    if let Some(rest) = href.strip_prefix("//") {
        return Some(format!("https://{rest}"));
    }
    None
}

fn url_decode(s: &str) -> String {
    let mut out = Vec::new();
    let b = s.as_bytes();
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'%' && i + 2 < b.len() {
            if let Ok(c) = u8::from_str_radix(std::str::from_utf8(&b[i + 1..i + 3]).unwrap_or(""), 16)
            {
                out.push(c);
                i += 3;
                continue;
            }
        }
        if b[i] == b'+' {
            out.push(b' ');
        } else {
            out.push(b[i]);
        }
        i += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

fn attr_value<'a>(tag: &'a str, name: &str) -> Option<&'a str> {
    let lower = tag.to_ascii_lowercase();
    let pat = format!("{name}=");
    let i = lower.find(&pat)?;
    let rest = &tag[i + pat.len()..];
    let rest = rest.trim_start();
    if rest.starts_with('"') {
        let end = rest[1..].find('"')?;
        Some(&rest[1..1 + end])
    } else if rest.starts_with('\'') {
        let end = rest[1..].find('\'')?;
        Some(&rest[1..1 + end])
    } else {
        let end = rest.find(|c: char| c.is_whitespace() || c == '>').unwrap_or(rest.len());
        Some(&rest[..end])
    }
}

fn is_junk_url(url: &str) -> bool {
    let u = url.to_ascii_lowercase();
    u.contains("duckduckgo.com")
        || u.contains("javascript:")
        || u.starts_with("data:")
        || u.contains("google.com/search")
}

/// DuckDuckGo HTML / lite の結果リンクを集める。
pub fn parse_ddg_html(html: &str) -> Vec<Hit> {
    let mut hits = Vec::new();
    let mut rest = html;
    while let Some(i) = rest.find("<a") {
        let tail = &rest[i..];
        let Some(end) = tail.find('>') else { break };
        let tag = &tail[..=end];
        let lower = tag.to_ascii_lowercase();
        let href = attr_value(tag, "href");
        let class = attr_value(tag, "class").unwrap_or("");
        let interesting = lower.contains("result__a")
            || lower.contains("result-link")
            || class.contains("result")
            || href.map(|h| h.contains("uddg=")).unwrap_or(false);
        let after = &tail[end + 1..];
        let (title_html, next) = if let Some(c) = after.find("</a>") {
            (&after[..c], &after[c + 4..])
        } else {
            rest = &tail[end + 1..];
            continue;
        };
        if interesting {
            if let Some(href) = href {
                if let Some(url) = decode_uddg(href) {
                    if !is_junk_url(&url) && !hits.iter().any(|h: &Hit| h.url == url) {
                        let title = crate::extract::html_to_text(title_html, 200);
                        if !title.is_empty() {
                            hits.push(Hit {
                                title,
                                url,
                                snippet: String::new(),
                            });
                        }
                    }
                }
            }
        }
        rest = next;
        if hits.len() >= 8 {
            break;
        }
    }
    hits
}

#[derive(Deserialize)]
struct WikiSearch {
    query: Option<WikiQuery>,
}

#[derive(Deserialize)]
struct WikiQuery {
    #[serde(default)]
    search: Vec<WikiItem>,
}

#[derive(Deserialize)]
struct WikiItem {
    title: Option<String>,
    snippet: Option<String>,
}

pub fn parse_wiki_search(json: &str) -> Vec<Hit> {
    let Ok(v) = serde_json::from_str::<WikiSearch>(json) else {
        return vec![];
    };
    let mut hits = Vec::new();
    if let Some(q) = v.query {
        for it in q.search {
            let title = it.title.unwrap_or_default();
            if title.is_empty() {
                continue;
            }
            let url = format!(
                "https://ja.wikipedia.org/wiki/{}",
                urlencoding_path(&title)
            );
            let snippet = crate::extract::html_to_text(&it.snippet.unwrap_or_default(), 300);
            hits.push(Hit {
                title,
                url,
                snippet,
            });
        }
    }
    hits
}

fn urlencoding_path(title: &str) -> String {
    let mut out = String::new();
    for c in title.chars() {
        if c == ' ' {
            out.push('_');
        } else if c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | '(' | ')' | '!') {
            out.push(c);
        } else {
            for b in c.to_string().as_bytes() {
                out.push_str(&format!("%{b:02X}"));
            }
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ddg_uddg_and_wiki() {
        let html = r#"<div class="links"><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Frust&amp;rut=1">Rust 言語</a>
        <a class="result__a" href="https://ja.wikipedia.org/wiki/Rust">Wikipedia</a>
        <a href="https://duckduckgo.com/foo">junk</a></div>"#;
        let hits = parse_ddg_html(html);
        assert_eq!(hits[0].url, "https://example.com/rust");
        assert!(hits[0].title.contains("Rust"));
        assert!(hits.iter().any(|h| h.url.contains("wikipedia.org")));
        assert!(!hits.iter().any(|h| h.url.contains("duckduckgo.com/foo")));

        let wiki = r#"{"query":{"search":[{"title":"Rust","snippet":"<span>プログラミング</span>言語"}]}}"#;
        let w = parse_wiki_search(wiki);
        assert_eq!(w[0].title, "Rust");
        assert!(w[0].url.contains("Rust"));
        assert!(w[0].snippet.contains("プログラミング"));
        assert!(!w[0].snippet.contains("<span>"));
    }
}
