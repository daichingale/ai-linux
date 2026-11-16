//! 変更履歴と「元に戻す」。
use crate::paths;
use chrono::Local;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::fs;
use std::os::unix::fs::PermissionsExt;

pub const MAX_ENTRIES: usize = 300;

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Entry {
    pub id: String,
    pub batch: String,
    pub ts: String,
    pub kind: String,
    pub key: String,
    pub label: String,
    pub before_text: String,
    pub after_text: String,
    #[serde(default)]
    pub undo: Vec<Vec<String>>,
    #[serde(default)]
    pub special: Value,
    pub status: String,
}

fn path(name: &str) -> std::path::PathBuf { paths::data_dir().join(name) }

pub fn load(name: &str) -> Vec<Entry> {
    let Ok(s) = fs::read_to_string(path(name)) else { return vec![] };
    serde_json::from_str(&s).unwrap_or_default()
}

pub fn save(items: &[Entry], name: &str) {
    let dir = paths::data_dir();
    let _ = fs::create_dir_all(&dir);
    let _ = fs::set_permissions(&dir, fs::Permissions::from_mode(0o700));
    let p = path(name);
    let tmp = p.with_extension("json.tmp");
    let slice = if items.len() > MAX_ENTRIES { &items[items.len()-MAX_ENTRIES..] } else { items };
    if fs::write(&tmp, serde_json::to_string_pretty(slice).unwrap_or_else(|_| "[]".into())).is_ok() {
        let _ = fs::rename(&tmp, &p);
        let _ = fs::set_permissions(&p, fs::Permissions::from_mode(0o600));
    }
}

pub fn new_batch() -> String { uuid8() }

fn uuid8() -> String {
    use std::time::{SystemTime, UNIX_EPOCH};
    let t = SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_nanos();
    format!("{:08x}", (t as u64).wrapping_mul(0x9e37_79b9) ^ (t as u32 as u64))[..8].to_string()
}

pub fn record(kind: &str, key: &str, label: &str, before_text: &str, after_text: &str, undo: Vec<Vec<String>>, batch: Option<&str>, special: Option<Value>) -> Entry {
    let mut items = load("changes.json");
    let e = Entry {
        id: uuid8(),
        batch: batch.map(|s| s.to_string()).unwrap_or_else(new_batch),
        ts: Local::now().format("%Y-%m-%d %H:%M:%S").to_string(),
        kind: kind.into(), key: key.into(), label: label.into(),
        before_text: before_text.into(), after_text: after_text.into(),
        undo, special: special.unwrap_or(Value::Object(Default::default())),
        status: "applied".into(),
    };
    items.push(e.clone());
    save(&items, "changes.json");
    e
}

pub fn last_batch() -> Vec<Entry> {
    let items: Vec<Entry> = load("changes.json").into_iter().filter(|e| e.status == "applied" && (!e.undo.is_empty() || e.special.as_object().map(|m| !m.is_empty()).unwrap_or(false))).collect();
    if items.is_empty() { return vec![]; }
    let b = items.last().unwrap().batch.clone();
    items.into_iter().rev().filter(|e| e.batch == b).collect()
}

pub fn mark_undone(ids: &[String]) {
    let mut items = load("changes.json");
    for e in &mut items {
        if ids.contains(&e.id) { e.status = "undone".into(); }
    }
    save(&items, "changes.json");
}

pub fn recent(n: usize) -> Vec<Entry> {
    let mut v = load("changes.json");
    v.reverse();
    v.truncate(n);
    v
}
