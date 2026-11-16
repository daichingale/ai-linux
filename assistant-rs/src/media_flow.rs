//! メディア変換の実行フロー: 計画 → 確認 → 実行 → 履歴。元ファイルは上書きしない。
use crate::audit;
use crate::changelog;
use crate::media_actions as ma;
use crate::proc;
use crate::request::Request;
use serde_json::{json, Value};
use std::fs;
use std::path::Path;

pub const FFMPEG_TIMEOUT: f64 = 1800.0;

pub fn plan_all(items: &[Value]) -> (Vec<ma::MediaPlan>, Vec<String>) {
    let mut plans = vec![];
    let mut errs = vec![];
    for it in items {
        let path = it.get("path").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
        if path.is_empty() {
            errs.push("対象のファイルが分かりません。ファイルの場所か名前を指定してください。例:「Downloads/映画.mov を mp4 にして」".into());
            continue;
        }
        let action = it.get("action").and_then(|v| v.as_str()).unwrap_or("");
        let fmt = it.get("format").and_then(|v| v.as_str()).filter(|s| !s.is_empty());
        let start = it.get("start").and_then(|v| v.as_str()).filter(|s| !s.is_empty());
        let duration = it.get("duration").and_then(|v| v.as_str()).filter(|s| !s.is_empty());
        match ma::make_plan(action, &path, fmt, start, duration) {
            Ok(p) => plans.push(p),
            Err(e) => errs.push(e.to_string()),
        }
    }
    (plans, errs)
}

pub fn build_request(plans: &[ma::MediaPlan], why: &str) -> Request {
    let cmd = plans.iter().map(|p| p.display_cmds()).collect::<Vec<_>>().join("\n");
    Request::with_why_changes(
        "convert_media",
        cmd,
        vec!["ファイルを新規作成(元のファイルは上書きしません)".into()],
        why,
        plans.iter().map(|p| (p.label.clone(), p.before_text.clone(), p.after_text.clone())).collect(),
    )
}

fn run_plan(p: &ma::MediaPlan) -> Option<String> {
    for c in &p.cmds {
        let (rc, out) = proc::run(c, FFMPEG_TIMEOUT, None);
        if rc != 0 {
            if !p.dest.is_empty() && Path::new(&p.dest).is_file() {
                if Path::new(&p.dest).canonicalize().ok() != Path::new(&p.src).canonicalize().ok() {
                    let _ = fs::remove_file(&p.dest);
                }
            }
            return Some(format!("{} が失敗しました: {}", c[0], out.chars().take(200).collect::<String>()));
        }
    }
    if !Path::new(&p.dest).is_file() {
        return Some("出力ファイルが作られませんでした".into());
    }
    None
}

pub fn convert(items: &[Value], mut confirm: impl FnMut(&Request) -> bool, why: &str) -> String {
    let (plans, errs) = plan_all(items);
    if plans.is_empty() {
        return format!("変換できませんでした: {}", errs.join(" / "));
    }
    let req = build_request(&plans, why);
    let ok = confirm(&req);
    audit::log_map("confirm", vec![
        ("tool", json!("convert_media")),
        ("command", json!(req.command)),
        ("reasons", json!(req.reasons)),
        ("changes", json!(req.changes.iter().map(|c| vec![&c.0, &c.1, &c.2]).collect::<Vec<_>>())),
        ("decision", json!(if ok { "approved" } else { "denied" })),
    ]);
    if !ok {
        return "【拒否】ユーザーが実行を拒否したので、ファイルは何も作られていません。実行したとは言わず、実行されなかったと伝えてください。".into();
    }
    let batch = changelog::new_batch();
    let mut done = vec![];
    let mut failed = vec![];
    for p in &plans {
        if let Some(err) = run_plan(p) {
            failed.push(format!("{}: {err}", p.label));
            audit::log_map("error", vec![("tool", json!("convert_media")), ("key", json!(p.key)), ("error", json!(err))]);
            continue;
        }
        changelog::record("media", &p.key, &p.label, &p.before_text, &p.after_text, p.undo.clone(), Some(&batch), None);
        done.push(format!("{}: {} → {}\n  保存先: {}", p.label, p.before_text, p.after_text, p.dest));
    }
    audit::log_map("applied", vec![
        ("tool", json!("convert_media")),
        ("batch", json!(batch)),
        ("applied", json!(done)),
        ("failed", json!(failed)),
    ]);
    let mut msg = if !done.is_empty() {
        format!("変換しました(「元に戻して」で、作ったファイルだけ削除します。元のファイルはそのままです)\n{}",
            done.iter().map(|d| format!("・{d}")).collect::<Vec<_>>().join("\n"))
    } else { String::new() };
    if !failed.is_empty() {
        if !msg.is_empty() { msg.push('\n'); }
        msg.push_str(&format!("失敗:\n{}", failed.iter().map(|f| format!("・{f}")).collect::<Vec<_>>().join("\n")));
    }
    if !errs.is_empty() {
        msg.push_str(&format!("\n対応できなかった項目:\n{}", errs.iter().map(|e| format!("・{e}")).collect::<Vec<_>>().join("\n")));
    }
    msg.trim().to_string()
}
