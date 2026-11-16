//! 自然文 → メディア変換の意図。まず規則、だめなときだけローカルLLM。
use crate::media_actions as ma;
use crate::settings_intent::norm;
use once_cell::sync::Lazy;
use regex::Regex;
use serde_json::Value;
use std::path::Path;

static FMT_RE: Lazy<Vec<(&'static str, Regex)>> = Lazy::new(|| {
    [
        ("mp4", r"mp4|エムピーフォー"),
        ("webm", r"webm|ウェブエム"),
        ("mkv", r"mkv"),
        ("mov", r"mov|クイックタイム"),
        ("mp3", r"mp3|エムピースリー"),
        ("wav", r"wav|ウェーブ|ウェイブ"),
        ("ogg", r"ogg|オッグ"),
        ("flac", r"flac|フラック"),
        ("m4a", r"m4a|エムフォーエー|aac"),
    ].into_iter().map(|(k, p)| (k, Regex::new(&format!("(?i){p}")).unwrap())).collect()
});

fn quoted() -> Regex { Regex::new(r##"[「"']([^「」"']+)[」"']"##).unwrap() }
fn path_re() -> Regex {
    let exts: Vec<String> = ma::all_exts().into_iter().map(|e| regex::escape(&e)).collect();
    Regex::new(&format!(r#"(?i)(?:~|/|\./)[^\s「」"'']+|(?:[^\s「」"'']+(?:{}))"#, exts.join("|"))).unwrap()
}

static HINT: Lazy<Regex> = Lazy::new(|| Regex::new(
    r#"(?i)変換|エンコード|書き出|mp4|webm|mkv|\.mov|mp3|wav|ogg|flac|m4a|切り出|切り取|カットして|トリム|トリミング|音声を(?:抽出|抜|取)|音だけ|音声だけ|音を(?:抜|取)|(?:動画|映像|ビデオ|音声|音源|ラジオ|ミュージック).*(?:して|変換|にして)|(?:mp4|webm|mkv|mov|mp3|wav|ogg|flac|m4a)に(?:して|変換)"#
).unwrap());
static NOT_MEDIA: Lazy<Regex> = Lazy::new(|| Regex::new(r#"(?i)天気|ニュース|翻訳|要約|インストール|アップデート|ダークモード|タイムゾーン"#).unwrap());

pub fn looks_like_media(text: &str) -> bool {
    let t = norm(text);
    HINT.is_match(&t) && !NOT_MEDIA.is_match(&t)
}

fn fmt_in(text: &str, allowed: Option<&[&str]>) -> Option<String> {
    for (k, rx) in FMT_RE.iter() {
        if rx.is_match(text) && allowed.map(|a| a.contains(k)).unwrap_or(true) {
            return Some((*k).into());
        }
    }
    None
}

fn jp_seconds(text: &str) -> Option<f64> {
    let t = norm(text);
    let re1 = Regex::new(r"(?:(\d+)\s*時間)?(?:(\d+)\s*分)?(\d+(?:\.\d+)?)\s*秒").unwrap();
    if let Some(m) = re1.captures(&t) {
        let h: f64 = m.get(1).map(|x| x.as_str().parse().unwrap_or(0.0)).unwrap_or(0.0);
        let min: f64 = m.get(2).map(|x| x.as_str().parse().unwrap_or(0.0)).unwrap_or(0.0);
        let s: f64 = m.get(3).map(|x| x.as_str().parse().unwrap_or(0.0)).unwrap_or(0.0);
        return Some(h * 3600.0 + min * 60.0 + s);
    }
    let re2 = Regex::new(r"(?:(\d+)\s*時間)?(\d+)\s*分").unwrap();
    if let Some(m) = re2.captures(&t) {
        let h: f64 = m.get(1).map(|x| x.as_str().parse().unwrap_or(0.0)).unwrap_or(0.0);
        let min: f64 = m.get(2).map(|x| x.as_str().parse().unwrap_or(0.0)).unwrap_or(0.0);
        return Some(h * 3600.0 + min * 60.0);
    }
    if let Some(m) = Regex::new(r"(\d+)\s*時間").unwrap().captures(&t) {
        return Some(m[1].parse::<f64>().unwrap_or(0.0) * 3600.0);
    }
    let re4 = Regex::new(r"\b(\d{1,2}):(\d{2})(?::(\d{2}(?:\.\d+)?))?\b").unwrap();
    if let Some(m) = re4.captures(&t) {
        if m.get(3).is_some() {
            return Some(m[1].parse::<f64>().unwrap_or(0.0) * 3600.0 + m[2].parse::<f64>().unwrap_or(0.0) * 60.0 + m[3].parse::<f64>().unwrap_or(0.0));
        }
        return Some(m[1].parse::<f64>().unwrap_or(0.0) * 60.0 + m[2].parse::<f64>().unwrap_or(0.0));
    }
    None
}

fn trim_range(text: &str) -> (Option<String>, Option<String>) {
    let t = norm(text);
    if Regex::new(r"(?:最初|先頭|はじめ)(?:の|から)?").unwrap().is_match(&t) {
        if let Some(n) = jp_seconds(&t) {
            return (Some("0".into()), ma::seconds_to_ts(n).ok());
        }
    }
    if let Some(m) = Regex::new(r"(.+?)から(.+?)(?:まで|迄)").unwrap().captures(&t) {
        if let (Some(a), Some(b)) = (jp_seconds(&m[1]), jp_seconds(&m[2])) {
            if b > a {
                return (ma::seconds_to_ts(a).ok(), ma::seconds_to_ts(b - a).ok());
            }
        }
    }
    if let Some(m) = Regex::new(r"(.+?)から(?:最後|末尾|終わり)?まで").unwrap().captures(&t) {
        if let Some(a) = jp_seconds(&m[1]) {
            return (ma::seconds_to_ts(a).ok(), None);
        }
    }
    (None, None)
}

fn search_named(name: &str) -> Option<String> {
    let name = Path::new(name.trim()).file_name()?.to_string_lossy().into_owned();
    if name.is_empty() || name == "." || name == ".." || name.contains('/') || name.contains('\\') {
        return None;
    }
    let home = std::env::var("HOME").unwrap_or_else(|_| ".".into());
    let mut dirs = vec![std::env::current_dir().ok().map(|p| p.to_string_lossy().into_owned()).unwrap_or_else(|| ".".into()), home.clone()];
    for sub in ["Desktop", "デスクトップ", "Downloads", "ダウンロード", "Videos", "ビデオ", "Music", "ミュージック", "Pictures", "画像", "Documents", "ドキュメント"] {
        dirs.push(format!("{home}/{sub}"));
    }
    if let Ok(extra) = std::env::var("AI_ASSISTANT_MEDIA_ROOTS") {
        dirs.extend(extra.split(':').filter(|s| !s.is_empty()).map(|s| s.to_string()));
    }
    let mut hits_exact = vec![];
    let mut hits_part = vec![];
    let name_l = name.to_lowercase();
    for d in &dirs {
        let Ok(rd) = std::fs::read_dir(d) else { continue };
        for ent in rd.flatten() {
            let p = ent.path();
            if !p.is_file() { continue; }
            let fnm = ent.file_name().to_string_lossy().into_owned();
            if fnm == name { hits_exact.push(p.to_string_lossy().into_owned()); }
            else if fnm.to_lowercase().contains(&name_l) {
                let ext = p.extension().and_then(|s| s.to_str()).map(|s| format!(".{s}")).unwrap_or_default().to_lowercase();
                if ma::all_exts().iter().any(|e| e.eq_ignore_ascii_case(&ext)) {
                    hits_part.push(p.to_string_lossy().into_owned());
                }
            }
        }
    }
    for p in hits_exact.into_iter().chain(hits_part) {
        if let Ok(r) = ma::resolve_input(&p) { return Some(r); }
    }
    None
}

pub fn extract_path(text: &str) -> Option<String> {
    let t = norm(text);
    let mut cands = vec![];
    for m in quoted().captures_iter(&t) { cands.push(m[1].to_string()); }
    for m in path_re().find_iter(&t) {
        cands.push(m.as_str().trim_end_matches(|c| "。、,.".contains(c)).to_string());
    }
    for c in cands {
        if let Ok(r) = ma::resolve_input(&c) { return Some(r); }
        if !c.contains('/') && !c.starts_with('~') {
            if let Some(f) = search_named(&c) { return Some(f); }
        }
    }
    None
}

fn without_paths(text: &str, path: Option<&str>) -> String {
    let mut s = text.to_string();
    if let Some(path) = path {
        s = s.replace(path, " ");
        if let Some(b) = Path::new(path).file_name() { s = s.replace(&b.to_string_lossy().into_owned(), " "); }
    }
    s = quoted().replace_all(&s, " ").into_owned();
    s = path_re().replace_all(&s, " ").into_owned();
    s
}

fn item(action: &str, path: &str, format: &str, start: &str, duration: &str) -> serde_json::Value {
    serde_json::json!({"action": action, "path": path, "format": format, "start": start, "duration": duration})
}

pub fn parse_rules(text: &str) -> Vec<Value> {
    let t = norm(text);
    if t.is_empty() { return vec![]; }
    let path = extract_path(&t);
    let body = without_paths(&t, path.as_deref());
    let is_trim = Regex::new(r"切り出|切り取|カットして|トリム|トリミング|秒だけ|分だけ").unwrap().is_match(&body);
    let is_extract = Regex::new(r"音声を.{0,20}(?:抽出|抜|取|取り出|抜き)|音だけ|音声だけ|音を.{0,20}(?:抜|取|抜き)|音声抽出|抜き出").unwrap().is_match(&body);
    let vfmt = fmt_in(&body, Some(&["mp4","webm","mkv","mov"]));
    let afmt = fmt_in(&body, Some(&["mp3","wav","ogg","flac","m4a"]));
    let (start, dur) = if is_trim { trim_range(&body) } else { (None, None) };
    let path_s = path.clone().unwrap_or_default();
    if is_trim {
        let fmt = vfmt.or(afmt).unwrap_or_default();
        return vec![item("trim", &path_s, &fmt, start.as_deref().unwrap_or(""), dur.as_deref().unwrap_or(""))];
    }
    if is_extract || (afmt.is_some() && Regex::new(r"(?i)動画|映像|ビデオ|video").unwrap().is_match(&body)) {
        return vec![item("extract_audio", &path_s, afmt.as_deref().unwrap_or("mp3"), "", "")];
    }
    if vfmt.is_some() || Regex::new(r"(?i)動画|映像|ビデオ|video").unwrap().is_match(&body) {
        return vec![item("convert_video", &path_s, vfmt.as_deref().unwrap_or("mp4"), "", "")];
    }
    if afmt.is_some() || Regex::new(r"(?i)音声|音源|オーディオ|audio|ラジオ").unwrap().is_match(&body) {
        return vec![item("convert_audio", &path_s, afmt.as_deref().unwrap_or("mp3"), "", "")];
    }
    if Regex::new(r"変換|エンコード|書き出").unwrap().is_match(&body) && looks_like_media(&t) {
        if let Some(ref p) = path {
            let ext = Path::new(p).extension().and_then(|s| s.to_str()).map(|s| format!(".{s}")).unwrap_or_default().to_lowercase();
            if ma::AUDIO_EXTS.iter().any(|e| e.eq_ignore_ascii_case(&ext)) {
                return vec![item("convert_audio", p, "mp3", "", "")];
            }
        }
        return vec![item("convert_video", &path_s, "mp4", "", "")];
    }
    vec![]
}

pub fn parse_llm_output(raw: &str) -> Vec<Value> {
    let m = Regex::new(r"(?s)\{.*\}").unwrap().find(raw);
    let data: Value = match m.and_then(|m| serde_json::from_str(m.as_str()).ok()) {
        Some(v) => v,
        None => return vec![],
    };
    let mut out = vec![];
    if let Some(arr) = data.get("actions").and_then(|a| a.as_array()) {
        for a in arr.iter().take(2) {
            let act = a.get("action").and_then(|v| v.as_str()).unwrap_or("");
            if !ma::ACTIONS.contains(&act) { continue; }
            out.push(item(
                act,
                a.get("path").and_then(|v| v.as_str()).unwrap_or(""),
                a.get("format").and_then(|v| v.as_str()).unwrap_or(""),
                a.get("start").and_then(|v| v.as_str()).unwrap_or(""),
                a.get("duration").and_then(|v| v.as_str()).unwrap_or(""),
            ));
        }
    }
    out
}

pub fn parse(text: &str, use_llm: bool) -> (Vec<Value>, &'static str) {
    let r = parse_rules(text);
    if !r.is_empty() { return (r, "rules"); }
    let _ = use_llm;
    (vec![], "none")
}
