//! ローカル LLM クライアント。既定は Ollama (http://127.0.0.1:11434)。
//! `AI_ASSISTANT_LLM=llama-server` かつ `LLAMA_SERVER_HOST`(既定 127.0.0.1:8080) なら llama-server の
//! OpenAI 互換 API を使う。
use crate::settings_actions;
use ai_linux_tools::hwprobe;
use serde_json::{json, Value};
use std::io::{BufRead, BufReader};
use std::time::{Duration, Instant};

pub fn host() -> String {
    let mut h = std::env::var("OLLAMA_HOST").unwrap_or_else(|_| "127.0.0.1:11434".into());
    if !h.starts_with("http") { h = format!("http://{h}"); }
    h
}

pub fn llama_host() -> String {
    let mut h = std::env::var("LLAMA_SERVER_HOST").unwrap_or_else(|_| "127.0.0.1:8080".into());
    if !h.starts_with("http") { h = format!("http://{h}"); }
    h
}

pub fn use_llama_server() -> bool {
    matches!(std::env::var("AI_ASSISTANT_LLM").as_deref(), Ok("llama") | Ok("llama-server") | Ok("llamacpp"))
}

pub const NUM_CTX_DEFAULT: i64 = 2048;

fn env_model() -> String { std::env::var("AI_ASSISTANT_MODEL").unwrap_or_else(|_| "qwen2.5:3b".into()) }
fn env_ctx() -> i64 {
    std::env::var("AI_ASSISTANT_NUM_CTX").ok().and_then(|s| s.parse().ok()).unwrap_or(NUM_CTX_DEFAULT)
}

pub fn keep_alive() -> String { std::env::var("AI_ASSISTANT_KEEP_ALIVE").unwrap_or_else(|_| "30m".into()) }

#[derive(Debug)]
pub struct OllamaError(pub String);
impl std::fmt::Display for OllamaError { fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result { write!(f, "{}", self.0) } }
impl std::error::Error for OllamaError {}

fn profile_choice() -> Option<hwprobe::Choice> {
    hwprobe::load_profile(None).map(|p| hwprobe::apply_overrides(p).choice)
}

pub fn num_ctx() -> i64 {
    let p = settings_actions::load_prefs(None);
    match p.get("ai_context") {
        Some(Value::Number(n)) => n.as_i64().unwrap_or(env_ctx()),
        Some(Value::String(s)) if s.chars().all(|c| c.is_ascii_digit()) => s.parse().unwrap_or(env_ctx()),
        _ => {
            if std::env::var("AI_ASSISTANT_NUM_CTX").is_ok() { env_ctx() }
            else if let Some(c) = profile_choice() { c.num_ctx }
            else { env_ctx() }
        }
    }
}

pub fn default_model() -> String {
    if let Some(s) = settings_actions::load_prefs(None).get("ai_model").and_then(|v| v.as_str()).filter(|s| !s.is_empty()) {
        return s.to_string();
    }
    if std::env::var("AI_ASSISTANT_MODEL").is_ok() { return env_model(); }
    if let Some(c) = profile_choice() { return c.model; }
    env_model()
}

pub fn physical_cores() -> usize {
    let mut cores = std::collections::HashSet::new();
    let mut cur_pkg = "0".to_string();
    if let Ok(s) = std::fs::read_to_string("/proc/cpuinfo") {
        for line in s.lines() {
            if let Some(v) = line.strip_prefix("physical id") {
                cur_pkg = v.split(':').last().unwrap_or("0").trim().to_string();
            } else if let Some(v) = line.strip_prefix("core id") {
                cores.insert((cur_pkg.clone(), v.split(':').last().unwrap_or("0").trim().to_string()));
            }
        }
    }
    if !cores.is_empty() { return cores.len(); }
    if let Ok(rd) = std::fs::read_dir("/sys/devices/system/cpu") {
        let mut ids = std::collections::HashSet::new();
        for ent in rd.flatten() {
            let name = ent.file_name();
            let n = name.to_string_lossy();
            if !n.starts_with("cpu") || !n[3..].chars().all(|c| c.is_ascii_digit()) { continue; }
            let base = ent.path().join("topology");
            let pkg = std::fs::read_to_string(base.join("physical_package_id")).unwrap_or_default();
            let cid = std::fs::read_to_string(base.join("core_id")).unwrap_or_default();
            if !cid.trim().is_empty() { ids.insert((pkg.trim().to_string(), cid.trim().to_string())); }
        }
        if !ids.is_empty() { return ids.len(); }
    }
    std::thread::available_parallelism().map(|n| n.get()).unwrap_or(2)
}

pub fn num_thread() -> usize {
    if let Ok(s) = std::env::var("AI_ASSISTANT_NUM_THREAD") {
        if let Ok(n) = s.parse::<usize>() { return n.max(1); }
    }
    if let Some(c) = profile_choice() { return c.num_thread.max(1); }
    physical_cores().max(1)
}

pub fn num_gpu() -> Option<i64> {
    if let Ok(s) = std::env::var("AI_ASSISTANT_NUM_GPU") {
        return s.parse().ok();
    }
    profile_choice().and_then(|c| if c.gpu_offload { Some(c.num_gpu) } else { None })
}


fn map_http_err(e: ureq::Error, model: &str) -> OllamaError {
    match e {
        ureq::Error::Status(code, resp) => {
            let body = resp.into_string().unwrap_or_default();
            let err = serde_json::from_str::<Value>(&body).ok().and_then(|v| v.get("error").and_then(|x| x.as_str()).map(|s| s.to_string())).unwrap_or(body);
            if code == 404 || err.contains("not found") {
                OllamaError(format!("モデル {model} が見つかりません。ターミナルで ai-linux-model-pull {model} を実行してください(ネット接続が必要)。"))
            } else {
                OllamaError(format!("Ollama がエラーを返しました ({code}): {err}"))
            }
        }
        _ => OllamaError("Ollama(ローカルAI)に接続できません。起動直後なら数十秒待ってください。改善しない場合は端末で systemctl status ollama を確認してください。".into()),
    }
}

pub fn list_models() -> Result<Vec<String>, OllamaError> {
    if use_llama_server() {
        let url = format!("{}/v1/models", llama_host());
        let resp = ureq::get(&url).timeout(Duration::from_secs(5)).call().map_err(|e| map_http_err(e, &default_model()))?;
        let v: Value = resp.into_json().map_err(|e| OllamaError(e.to_string()))?;
        let mut out = vec![];
        if let Some(arr) = v.get("data").and_then(|d| d.as_array()) {
            for m in arr { if let Some(id) = m.get("id").and_then(|x| x.as_str()) { out.push(id.into()); } }
        }
        return Ok(out);
    }
    let url = format!("{}/api/tags", host());
    let resp = ureq::get(&url).timeout(Duration::from_secs(5)).call().map_err(|e| map_http_err(e, &default_model()))?;
    let v: Value = resp.into_json().map_err(|e| OllamaError(e.to_string()))?;
    Ok(v.get("models").and_then(|m| m.as_array()).map(|a| a.iter().filter_map(|m| m.get("name").and_then(|n| n.as_str()).map(|s| s.to_string())).collect()).unwrap_or_default())
}

pub type TokenCb = Box<dyn FnMut(&str) + Send>;

pub fn chat_stream(messages: &[Value], tools: Option<&Value>, model: Option<&str>, mut on_token: Option<&mut dyn FnMut(&str)>, options: Option<Value>, fmt: Option<&str>) -> Result<(String, Vec<Value>), OllamaError> {
    if use_llama_server() {
        return chat_llama(messages, tools, model, on_token, options, fmt);
    }
    let model = model.map(|s| s.to_string()).unwrap_or_else(default_model);
    let mut opts = json!({"num_ctx": num_ctx(), "temperature": 0.2, "num_thread": num_thread()});
    if let Some(g) = num_gpu() { if let Value::Object(o) = &mut opts { o.insert("num_gpu".into(), json!(g)); } }
    if let Some(Value::Object(extra)) = options {
        if let Value::Object(o) = &mut opts { for (k,v) in extra { o.insert(k, v); } }
    }
    let mut payload = json!({
        "model": model, "messages": messages, "stream": true,
        "keep_alive": keep_alive(), "options": opts,
    });
    if let Some(t) = tools { payload["tools"] = t.clone(); }
    if let Some(f) = fmt { payload["format"] = json!(f); }
    let url = format!("{}/api/chat", host());
    let resp = ureq::post(&url).timeout(Duration::from_secs(600)).set("Content-Type", "application/json")
        .send_json(payload).map_err(|e| map_http_err(e, &model))?;
    let r = resp.into_reader();
    let mut reader = BufReader::new(r);
    let mut content = String::new();
    let mut calls = vec![];
    let mut line = String::new();
    loop {
        line.clear();
        let n = reader.read_line(&mut line).map_err(|e| OllamaError(e.to_string()))?;
        if n == 0 { break; }
        let t = line.trim();
        if t.is_empty() { continue; }
        let chunk: Value = serde_json::from_str(t).map_err(|e| OllamaError(e.to_string()))?;
        if let Some(err) = chunk.get("error") {
            return Err(OllamaError(err.as_str().unwrap_or(&err.to_string()).into()));
        }
        if let Some(msg) = chunk.get("message") {
            if let Some(c) = msg.get("content").and_then(|c| c.as_str()) {
                if !c.is_empty() {
                    content.push_str(c);
                    if let Some(cb) = on_token.as_deref_mut() { cb(c); }
                }
            }
            if let Some(tc) = msg.get("tool_calls").and_then(|c| c.as_array()) {
                calls.extend(tc.iter().cloned());
            }
        }
        if chunk.get("done").and_then(|d| d.as_bool()).unwrap_or(false) { break; }
    }
    Ok((content, calls))
}

fn chat_llama(messages: &[Value], tools: Option<&Value>, model: Option<&str>, mut on_token: Option<&mut dyn FnMut(&str)>, options: Option<Value>, _fmt: Option<&str>) -> Result<(String, Vec<Value>), OllamaError> {
    let model = model.map(|s| s.to_string()).unwrap_or_else(default_model);
    let mut payload = json!({"model": model, "messages": messages, "stream": true, "temperature": 0.2});
    if let Some(Value::Object(extra)) = options {
        if let Some(t) = extra.get("temperature") { payload["temperature"] = t.clone(); }
        if let Some(n) = extra.get("num_predict") { payload["max_tokens"] = n.clone(); }
    }
    if let Some(t) = tools { payload["tools"] = t.clone(); }
    let url = format!("{}/v1/chat/completions", llama_host());
    let resp = ureq::post(&url).timeout(Duration::from_secs(600)).set("Content-Type", "application/json")
        .send_json(payload).map_err(|e| map_http_err(e, &model))?;
    let r = resp.into_reader();
    let mut reader = BufReader::new(r);
    let mut content = String::new();
    let mut calls = vec![];
    let mut line = String::new();
    loop {
        line.clear();
        let n = reader.read_line(&mut line).map_err(|e| OllamaError(e.to_string()))?;
        if n == 0 { break; }
        let t = line.trim();
        if t.is_empty() { continue; }
        let t = t.strip_prefix("data: ").unwrap_or(t);
        if t == "[DONE]" { break; }
        let Ok(chunk) = serde_json::from_str::<Value>(t) else { continue };
        if let Some(arr) = chunk.get("choices").and_then(|c| c.as_array()) {
            for ch in arr {
                let delta = ch.get("delta").or_else(|| ch.get("message")).cloned().unwrap_or(json!({}));
                if let Some(c) = delta.get("content").and_then(|c| c.as_str()) {
                    if !c.is_empty() {
                        content.push_str(c);
                        if let Some(cb) = on_token.as_deref_mut() { cb(c); }
                    }
                }
                if let Some(tc) = delta.get("tool_calls").and_then(|c| c.as_array()) {
                    calls.extend(tc.iter().cloned());
                }
            }
        }
    }
    Ok((content, calls))
}

pub fn preload(model: Option<&str>, tries: usize) -> bool {
    use crate::agent::SYSTEM_PROMPT;
    use crate::tools::TOOLS_SPEC;
    for _ in 0..tries {
        let payload_ok = (|| {
            let model = model.map(|s| s.to_string()).unwrap_or_else(default_model);
            let messages = vec![
                json!({"role":"system","content": SYSTEM_PROMPT}),
                json!({"role":"user","content": "こんにちは"}),
            ];
            let tools = Some(&*TOOLS_SPEC);
            // 1 トークンだけ生成して KV を温める
            let opts = json!({"num_ctx": num_ctx(), "temperature": 0.2, "num_predict": 1, "num_thread": num_thread()});
            chat_stream(&messages, tools, Some(&model), None, Some(opts), None).map(|_| ())
        })();
        if payload_ok.is_ok() { return true; }
        std::thread::sleep(Duration::from_secs(3));
    }
    false
}

// keep Instant used
#[allow(dead_code)]
fn _now() -> Instant { Instant::now() }
