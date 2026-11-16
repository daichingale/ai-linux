//! 規則解析用の正規表現を一度だけコンパイルして使い回す。
use once_cell::sync::Lazy;
use regex::Regex;
use std::collections::HashMap;
use std::sync::Mutex;

static CACHE: Lazy<Mutex<HashMap<String, &'static Regex>>> =
    Lazy::new(|| Mutex::new(HashMap::new()));

/// パターンをコンパイルしてキャッシュする。同一パターンはプロセス内で1回だけ。
pub fn re(pat: &str) -> &'static Regex {
    let mut g = CACHE.lock().unwrap_or_else(|e| e.into_inner());
    if let Some(&r) = g.get(pat) {
        return r;
    }
    let compiled = Regex::new(pat).unwrap_or_else(|e| panic!("regex `{pat}`: {e}"));
    let leaked: &'static Regex = Box::leak(Box::new(compiled));
    g.insert(pat.to_string(), leaked);
    leaked
}

/// `(?i)` を付けてコンパイルする。
pub fn re_i(pat: &str) -> &'static Regex {
    re(&format!("(?i){pat}"))
}

/// 起動時・測定前にまとめてコンパイルする。
pub fn precompile(pats: &[&str], pats_i: &[&str]) {
    for p in pats {
        let _ = re(p);
    }
    for p in pats_i {
        let _ = re_i(p);
    }
}

pub fn precompile_all() {
    crate::settings_intent::precompile();
    crate::media_intent::precompile();
    crate::fast_cmds::precompile();
}
