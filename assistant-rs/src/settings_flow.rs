//! 設定変更の実行フロー: 計画 → 確認ダイアログ(before→after) → 実行 → 履歴に記録 / 元に戻す。
use crate::audit;
use crate::changelog;
use crate::learning_hook;
use crate::request::Request;
use crate::settings_actions as sa;
use serde_json::json;

pub fn plan_all(items: &[(String, String)]) -> (Vec<sa::Plan>, Vec<String>) {
    let mut plans = vec![];
    let mut errs = vec![];
    for (key, value) in items {
        match sa::make_plan(key, value) {
            Ok(p) => plans.push(p),
            Err(e) => {
                let label = sa::meta(key).map(|m| m.label.to_string()).unwrap_or_else(|| key.clone());
                errs.push(format!("{label}: {e}"));
            }
        }
    }
    (plans, errs)
}

pub fn build_request(plans: &[sa::Plan], why: &str) -> Request {
    let cmd = plans.iter().map(|p| p.display_cmds()).collect::<Vec<_>>().join("\n");
    let mut reasons = vec!["設定変更(あとで元に戻せます)".to_string()];
    if plans.iter().any(|p| p.root) { reasons.push("管理者権限".into()); }
    Request::with_why_changes(
        "change_settings",
        cmd,
        reasons,
        why,
        plans.iter().map(|p| (p.label.clone(), p.before_text.clone(), p.after_text.clone())).collect(),
    )
}

pub fn change(items: &[(String, String)], mut confirm: impl FnMut(&Request) -> bool, why: &str) -> String {
    let (plans, errs) = plan_all(items);
    if plans.is_empty() {
        return format!("変更できませんでした: {}", errs.join(" / "));
    }
    let todo: Vec<&sa::Plan> = plans.iter().filter(|p| p.before.as_deref() != Some(p.after.as_str()) || p.key == "wifi_connect").collect();
    let same: Vec<&sa::Plan> = plans.iter().filter(|p| !todo.iter().any(|t| t.key == p.key && t.after == p.after)).collect();
    // Python: same = [p for p in plans if p not in todo] — identity. Our filter by key+after is fine for this set.
    if todo.is_empty() {
        return format!("すでにその設定になっています: {}", same.iter().map(|p| format!("{}={}", p.label, p.after_text)).collect::<Vec<_>>().join("、"));
    }
    let req = build_request(&todo.iter().cloned().cloned().collect::<Vec<_>>(), why);
    let ok = confirm(&req);
    audit::log_map("confirm", vec![
        ("tool", json!("change_settings")),
        ("command", json!(req.command)),
        ("reasons", json!(req.reasons)),
        ("changes", json!(req.changes.iter().map(|c| vec![&c.0, &c.1, &c.2]).collect::<Vec<_>>())),
        ("decision", json!(if ok { "approved" } else { "denied" })),
    ]);
    if !ok {
        return "【拒否】ユーザーが実行を拒否したので、設定は何も変更されていません。実行したとは言わず、実行されなかったと伝えてください。".into();
    }
    let batch = changelog::new_batch();
    let mut done = vec![];
    let mut failed = vec![];
    let mut okitems = vec![];
    for p in &todo {
        if let Some(err) = sa::run_cmds(&p.cmds) {
            failed.push(format!("{}: {err}", p.label));
            let _ = sa::run_cmds(&p.undo);
            audit::log_map("error", vec![("tool", json!("change_settings")), ("key", json!(p.key)), ("error", json!(err))]);
            continue;
        }
        changelog::record("setting", &p.key, &p.label, &p.before_text, &p.after_text, p.undo.clone(), Some(&batch), None);
        learning_hook::note_setting(&p.key, &p.after);
        done.push(format!("{}: {} → {}", p.label, p.before_text, p.after_text));
        okitems.push((p.key.clone(), p.after.clone()));
    }
    if okitems.len() > 1 { learning_hook::note_batch(&okitems); }
    audit::log_map("applied", vec![
        ("tool", json!("change_settings")),
        ("batch", json!(batch)),
        ("applied", json!(done)),
        ("failed", json!(failed)),
    ]);
    let mut msg = if !done.is_empty() {
        format!("変更しました(「元に戻して」で取り消せます)\n{}", done.iter().map(|d| format!("・{d}")).collect::<Vec<_>>().join("\n"))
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

pub fn undo_last(mut confirm: impl FnMut(&Request) -> bool) -> String {
    let batch = changelog::last_batch();
    if batch.is_empty() { return "元に戻せる変更はありません。".into(); }
    let ents: Vec<_> = batch.iter().filter(|e| !e.undo.is_empty()).cloned().collect();
    let special: Vec<_> = batch.iter().filter(|e| {
        e.special.as_object().map(|m| !m.is_empty()).unwrap_or(false) && e.undo.is_empty()
    }).cloned().collect();
    let mut msgs = vec![];
    if !ents.is_empty() {
        let cmd = ents.iter().flat_map(|e| e.undo.iter().map(|c| c.join(" "))).collect::<Vec<_>>().join("\n");
        let req = Request::with_why_changes(
            "undo",
            cmd,
            vec!["設定を元に戻す".into()],
            "直前の変更を取り消します",
            ents.iter().map(|e| (e.label.clone(), e.after_text.clone(), e.before_text.clone())).collect(),
        );
        let ok = confirm(&req);
        audit::log_map("confirm", vec![
            ("tool", json!("undo")),
            ("changes", json!(req.changes.iter().map(|c| vec![&c.0, &c.1, &c.2]).collect::<Vec<_>>())),
            ("decision", json!(if ok { "approved" } else { "denied" })),
        ]);
        if !ok { return "【拒否】元に戻しませんでした。設定はそのままです。".into(); }
        let mut ids = vec![];
        let mut failed = vec![];
        for e in &ents {
            if let Some(err) = sa::run_cmds(&e.undo) {
                failed.push(format!("{}: {err}", e.label));
            } else {
                ids.push(e.id.clone());
            }
        }
        changelog::mark_undone(&ids);
        audit::log_map("applied", vec![("tool", json!("undo")), ("undone", json!(ids)), ("failed", json!(failed))]);
        msgs.push(format!("元に戻しました:\n{}", ents.iter().filter(|e| ids.contains(&e.id)).map(|e| format!("・{}: {} → {}", e.label, e.after_text, e.before_text)).collect::<Vec<_>>().join("\n")));
        if !failed.is_empty() {
            msgs.push(format!("失敗:\n{}", failed.iter().map(|f| format!("・{f}")).collect::<Vec<_>>().join("\n")));
        }
    }
    for e in &special {
        let r = format!("この変更は自動では戻せません: {}", e.label);
        if !r.starts_with("【拒否】") && !r.starts_with("復元に失敗") && !r.starts_with("この変更は") {
            changelog::mark_undone(&[e.id.clone()]);
        }
        msgs.push(r);
    }
    msgs.join("\n")
}

pub fn history_text(n: usize) -> String {
    let items = changelog::recent(n);
    if items.is_empty() { return "設定の履歴はまだありません。".into(); }
    items.iter().map(|e| format!("{}  {}: {} → {} ({})", e.ts, e.label, e.before_text, e.after_text, e.status)).collect::<Vec<_>>().join("\n")
}
