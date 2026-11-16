//! 規則ベースの高速経路。LLM に回す前にここで処理する。
use crate::request::Request;
use crate::settings_flow;
use crate::settings_intent;

pub fn handle(text: &str, mut confirm: impl FnMut(&Request) -> bool, use_llm: bool) -> Option<String> {
    let (intents, _how) = settings_intent::parse(text, use_llm);
    if intents.is_empty() { return None; }
    if intents[0].0.starts_with('@') {
        return match intents[0].0.as_str() {
            "@undo" => Some(settings_flow::undo_last(confirm)),
            "@history" => Some(settings_flow::history_text(15)),
            _ => Some(format!("{} はこのビルドではまだ未実装です。", intents[0].0)),
        };
    }
    Some(settings_flow::change(&intents, &mut confirm, ""))
}
