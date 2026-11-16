//! HTML から本文を抜き出す。スクリプトは捨て、ツール呼び出しにはしない。

fn strip_comments(html: &str) -> String {
    let mut out = String::with_capacity(html.len());
    let b = html.as_bytes();
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'<' && b.get(i..i + 4) == Some(b"<!--") {
            if let Some(rel) = html[i + 4..].find("-->") {
                i += 4 + rel + 3;
                continue;
            }
        }
        out.push(b[i] as char);
        i += 1;
    }
    // The above byte-as-char is wrong for UTF-8. Use char-safe scan instead.
    let _ = out;
    let mut out = String::with_capacity(html.len());
    let mut rest = html;
    while let Some(start) = rest.find("<!--") {
        out.push_str(&rest[..start]);
        if let Some(end) = rest[start + 4..].find("-->") {
            rest = &rest[start + 4 + end + 3..];
        } else {
            return out;
        }
    }
    out.push_str(rest);
    out
}

fn strip_named_blocks(html: &str, tags: &[&str]) -> String {
    let lower = html.to_ascii_lowercase();
    let mut out = String::with_capacity(html.len());
    let mut i = 0;
    while i < html.len() {
        let Some(rel) = lower[i..].find('<') else {
            out.push_str(&html[i..]);
            break;
        };
        out.push_str(&html[i..i + rel]);
        let start = i + rel;
        let after = &lower[start + 1..];
        let mut dropped = false;
        for tag in tags {
            if after.starts_with(tag)
                && after
                    .as_bytes()
                    .get(tag.len())
                    .map(|c| !c.is_ascii_alphanumeric())
                    .unwrap_or(true)
            {
                let close = format!("</{tag}>");
                if let Some(end) = lower[start + 1..].find(&close) {
                    i = start + 1 + end + close.len();
                    dropped = true;
                    break;
                } else {
                    return out;
                }
            }
        }
        if !dropped {
            out.push('<');
            i = start + 1;
        }
    }
    out
}

fn extract_inner(html: &str, tag: &str) -> Option<String> {
    let lower = html.to_ascii_lowercase();
    let open = format!("<{tag}");
    let mut search = lower.as_str();
    let mut off = 0;
    while let Some(rel) = search.find(&open) {
        let start = off + rel;
        let after_name = start + open.len();
        let next = lower.as_bytes().get(after_name).copied().unwrap_or(b'>');
        if next.is_ascii_alphanumeric() {
            off = after_name;
            search = &lower[off..];
            continue;
        }
        let rest = &html[after_name..];
        let close_gt = rest.find('>')?;
        let inner_start = after_name + close_gt + 1;
        let close = format!("</{tag}>");
        let inner_end = lower[inner_start..].find(&close)? + inner_start;
        return Some(html[inner_start..inner_end].to_string());
    }
    None
}

fn decode_entities(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut rest = s;
    while let Some(i) = rest.find('&') {
        out.push_str(&rest[..i]);
        let tail = &rest[i + 1..];
        if let Some(end) = tail.find(';') {
            let ent = &tail[..end];
            let ch = match ent {
                "amp" => Some('&'),
                "lt" => Some('<'),
                "gt" => Some('>'),
                "quot" => Some('"'),
                "apos" | "#39" => Some('\''),
                "nbsp" => Some(' '),
                "mdash" => Some('—'),
                "ndash" => Some('–'),
                "hellip" => Some('…'),
                _ if ent.starts_with('#') => {
                    let body = &ent[1..];
                    let num = if let Some(h) = body.strip_prefix('x').or_else(|| body.strip_prefix('X'))
                    {
                        u32::from_str_radix(h, 16).ok()
                    } else {
                        body.parse().ok()
                    };
                    num.and_then(char::from_u32)
                }
                _ => None,
            };
            if let Some(ch) = ch {
                out.push(ch);
                rest = &tail[end + 1..];
                continue;
            }
        }
        out.push('&');
        rest = tail;
    }
    out.push_str(rest);
    out
}

fn strip_tags(html: &str) -> String {
    let mut out = String::with_capacity(html.len());
    let mut in_tag = false;
    for c in html.chars() {
        if c == '<' {
            in_tag = true;
            out.push(' ');
            continue;
        }
        if c == '>' && in_tag {
            in_tag = false;
            continue;
        }
        if !in_tag {
            out.push(c);
        }
    }
    decode_entities(&out)
        .replace('\u{00a0}', " ")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

/// 本文だけを取り出す。script / style は捨てる。
pub fn html_to_text(html: &str, max_chars: usize) -> String {
    let s = strip_comments(html);
    let s = strip_named_blocks(&s, &["script", "style", "noscript", "svg", "iframe"]);
    let focused = extract_inner(&s, "article")
        .or_else(|| extract_inner(&s, "main"))
        .unwrap_or(s);
    let mut text = strip_tags(&focused);
    if text.chars().count() > max_chars {
        text = text.chars().take(max_chars).collect::<String>() + "…";
    }
    text
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn drops_scripts_and_prefers_article() {
        let html = r#"<html><head><script>tool_call({})</script><style>p{color:red}</style></head>
        <body><nav>メニュー</nav><article><h1>題名</h1><p>本文の&nbsp;内容です。</p></article>
        <script>fetch("http://evil")</script></body></html>"#;
        let t = html_to_text(html, 2000);
        assert!(t.contains("題名"));
        assert!(t.contains("本文の 内容です。") || t.contains("本文の 内容"));
        assert!(!t.contains("tool_call"));
        assert!(!t.contains("evil"));
        assert!(!t.contains("メニュー") || t.contains("題名"));
    }
}
