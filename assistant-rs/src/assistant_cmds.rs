//! 規則ベースの高速経路。LLM に回す前にここで処理する。
use crate::audit;
use crate::fast_cmds;
use crate::media_flow;
use crate::media_intent;
use crate::request::Request;
use crate::settings_flow;
use crate::settings_intent;
use serde_json::json;

const LLM_ONLY: &str = "実行したとは言わず、実行されなかったと伝えてください。";

pub fn handle(text: &str, confirm: impl FnMut(&Request) -> bool, use_llm: bool) -> Option<String> {
    handle_inner(text, confirm, use_llm).map(|r| r.replace(LLM_ONLY, "").trim().to_string())
}

fn history() -> String {
    let rec = crate::changelog::recent(12);
    if rec.is_empty() { return "変更の履歴はまだありません。".into(); }
    format!("最近の変更(新しい順):\n{}", rec.iter().map(|e| {
        format!("・{} {}: {} → {}{}", e.ts, e.label, e.before_text, e.after_text, if e.status == "undone" { "  (取り消し済み)" } else { "" })
    }).collect::<Vec<_>>().join("\n"))
}

fn handle_inner(text: &str, mut confirm: impl FnMut(&Request) -> bool, use_llm: bool) -> Option<String> {
    let t = settings_intent::norm(text);
    if t.is_empty() || regex::Regex::new(r"^/[A-Za-z][\w-]*$").unwrap().is_match(&t) {
        return None;
    }
    if let Some(msg) = crate::research_jobs::handle(&t) {
        return Some(msg);
    }
    let (intents, how) = settings_intent::parse(&t, use_llm);
    let (media, mhow) = if intents.first().map(|i| i.0.starts_with('@')).unwrap_or(false) {
        (vec![], "none")
    } else {
        // Python: media parsed unless the settings intent is a special @ command.
        // use_llm for media only when settings rules found nothing.
        media_intent::parse(&t, use_llm && intents.is_empty())
    };
    if intents.is_empty() && media.is_empty() {
        return fast_cmds::handle(&t, confirm);
    }
    if !intents.is_empty() {
        let safe: Vec<Vec<String>> = intents.iter().map(|(k,v)| vec![k.clone(), if k == "wifi_connect" { "●●●●".into() } else { v.clone() }]).collect();
        audit::log_map("intent", vec![("method", json!(how)), ("intents", json!(safe))]);
    }
    let k0 = intents.first().map(|i| i.0.as_str()).unwrap_or("");
    if k0 == "@undo" { return Some(settings_flow::undo_last(confirm)); }
    if k0 == "@history" { return Some(history()); }
    if k0.starts_with('@') {
        return Some(format!("{k0} はこのビルドではまだ未実装です。"));
    }
    let mut msgs = vec![];
    if !intents.is_empty() && !k0.starts_with('@') {
        msgs.push(settings_flow::change(&intents, &mut confirm, &t.chars().take(80).collect::<String>()));
    }
    if !media.is_empty() {
        audit::log_map("intent", vec![("method", json!(mhow)), ("tool", json!("convert_media"))]);
        msgs.push(media_flow::convert(&media, &mut confirm, &t.chars().take(80).collect::<String>()));
    }
    if !msgs.is_empty() { Some(msgs.join("\n")) } else { None }
}
