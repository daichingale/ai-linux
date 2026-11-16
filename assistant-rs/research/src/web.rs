//! 無料のウェブ検索とページ取得。API キーは使わない。
use ai_research_core::extract::html_to_text;
use ai_research_core::search_parse::{parse_ddg_html, parse_wiki_search, Hit};
use std::time::Duration;

const UA: &str = "AI-Linux-research/0.6 (read-only local assistant)";
const DDG: &str = "https://html.duckduckgo.com/html/";
const DDG_LITE: &str = "https://lite.duckduckgo.com/lite/";
const WIKI: &str = "https://ja.wikipedia.org/w/api.php";

fn agent() -> ureq::Agent {
    ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(12))
        .timeout(Duration::from_secs(20))
        .user_agent(UA)
        .redirects(5)
        .build()
}

fn get(url: &str) -> Result<String, String> {
    agent()
        .get(url)
        .call()
        .map_err(|e| format!("取得失敗: {e}"))?
        .into_string()
        .map_err(|e| format!("本文を読めません: {e}"))
}

fn post_form(url: &str, form: &[(&str, &str)]) -> Result<String, String> {
    agent()
        .post(url)
        .send_form(form)
        .map_err(|e| format!("検索失敗: {e}"))?
        .into_string()
        .map_err(|e| format!("検索結果を読めません: {e}"))
}

pub fn search_web(query: &str) -> Result<Vec<Hit>, String> {
    let mut hits = Vec::new();
    match post_form(DDG, &[("q", query)]) {
        Ok(html) => hits.extend(parse_ddg_html(&html)),
        Err(e) => {
            // lite へ退避
            match get(&format!("{DDG_LITE}?q={}", urlencode(query))) {
                Ok(html) => hits.extend(parse_ddg_html(&html)),
                Err(e2) => return Err(format!("{e}; {e2}")),
            }
        }
    }
    if let Ok(wiki) = get(&format!(
        "{WIKI}?action=query&list=search&format=json&utf8=1&srlimit=3&srsearch={}",
        urlencode(query)
    )) {
        for h in parse_wiki_search(&wiki) {
            if !hits.iter().any(|x| x.url == h.url) {
                hits.push(h);
            }
        }
    }
    hits.truncate(6);
    if hits.is_empty() {
        Err("検索結果がありませんでした".into())
    } else {
        Ok(hits)
    }
}

pub fn fetch_text(url: &str, max_chars: usize) -> Result<String, String> {
    let body = get(url)?;
    let text = html_to_text(&body, max_chars);
    if text.chars().count() < 40 {
        Err("本文を十分に取り出せませんでした".into())
    } else {
        Ok(text)
    }
}

fn urlencode(s: &str) -> String {
    let mut out = String::new();
    for b in s.as_bytes() {
        match *b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => {
                out.push(*b as char)
            }
            b' ' => out.push('+'),
            _ => out.push_str(&format!("%{b:02X}")),
        }
    }
    out
}
