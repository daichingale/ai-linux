//! 操作の監査ログ (JSON Lines)。
use crate::paths;
use chrono::Local;
use serde_json::{json, Map, Value};
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::os::unix::fs::PermissionsExt;

pub fn log(event: &str, fields: Value) {
    let mut rec = Map::new();
    rec.insert("ts".into(), json!(Local::now().format("%Y-%m-%dT%H:%M:%S%z").to_string()));
    rec.insert("event".into(), json!(event));
    if let Value::Object(extra) = fields {
        for (k, v) in extra {
            rec.insert(k, v);
        }
    }
    let path = paths::audit_path();
    if let Some(dir) = path.parent() {
        let _ = fs::create_dir_all(dir);
        let _ = fs::set_permissions(dir, fs::Permissions::from_mode(0o700));
    }
    if let Ok(mut f) = OpenOptions::new().create(true).append(true).open(&path) {
        if let Ok(s) = serde_json::to_string(&Value::Object(rec)) {
            let _ = writeln!(f, "{s}");
        }
        let _ = fs::set_permissions(&path, fs::Permissions::from_mode(0o600));
    }
}

pub fn log_map(event: &str, pairs: Vec<(&str, Value)>) {
    let mut m = Map::new();
    for (k, v) in pairs {
        m.insert(k.into(), v);
    }
    log(event, Value::Object(m));
}
