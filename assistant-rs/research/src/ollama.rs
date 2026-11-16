//! ローカル Ollama への問い合わせ。ツールは渡さない。
use serde_json::{json, Value};
use std::time::Duration;

pub fn host() -> String {
    let mut h = std::env::var("OLLAMA_HOST").unwrap_or_else(|_| "127.0.0.1:11434".into());
    if !h.starts_with("http") {
        h = format!("http://{h}");
    }
    h
}

pub fn model() -> String {
    std::env::var("AI_ASSISTANT_MODEL").unwrap_or_else(|_| "qwen2.5:3b".into())
}

pub fn chat(system: &str, user: &str) -> Result<String, String> {
    let url = format!("{}/api/chat", host());
    let body = json!({
        "model": model(),
        "stream": false,
        "keep_alive": "30m",
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "options": {"temperature": 0.2, "num_ctx": 2048, "num_predict": 700}
    });
    // ローカル HTTP。TLS は使わない。
    let resp = ureq::AgentBuilder::new()
        .timeout(Duration::from_secs(180))
        .timeout_connect(Duration::from_secs(5))
        .build()
        .post(&url)
        .set("Content-Type", "application/json")
        .send_string(&body.to_string())
        .map_err(|e| format!("LLM に接続できません: {e}"))?;
    let v: Value = resp.into_json().map_err(|e| format!("LLM の応答を読めません: {e}"))?;
    let content = v
        .pointer("/message/content")
        .and_then(|x| x.as_str())
        .unwrap_or("")
        .to_string();
    if content.trim().is_empty() {
        Err("LLM の応答が空でした".into())
    } else {
        Ok(content)
    }
}
