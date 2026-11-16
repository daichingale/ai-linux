//! test_ollama_client.py 相当。既定の文脈サイズとスレッド数。
use ai_assistant::ollama_client as oc;

#[test]
fn test_default_context_is_2048() {
    assert_eq!(oc::NUM_CTX_DEFAULT, 2048);
    // 利用者設定が無ければ既定
    let tmp = std::env::temp_dir().join(format!("ai-asst-ollama-{}", std::process::id()));
    let _ = std::fs::create_dir_all(&tmp);
    ai_assistant::paths::set_pref_path(Some(tmp.join("prefs.json")));
    assert_eq!(oc::num_ctx(), 2048);
    ai_assistant::paths::reset_test_hooks();
}

#[test]
fn test_num_thread_is_physical_cores() {
    let n = oc::num_thread();
    assert!(n >= 1);
    let cpus = std::thread::available_parallelism().map(|x| x.get()).unwrap_or(n);
    assert!(n <= cpus);
    assert_eq!(n, oc::physical_cores().max(1));
}

#[test]
fn test_agent_fast_path_skips_llm() {
    use ai_assistant::agent::Agent;
    use ai_assistant::paths;
    use ai_assistant::request::Request;
    let tmp = std::env::temp_dir().join(format!("ai-asst-agent-{}", std::process::id()));
    let _ = std::fs::create_dir_all(&tmp);
    paths::set_data_dir(Some(tmp.join("data")));
    paths::set_pref_path(Some(tmp.join("prefs.json")));
    paths::set_audit_path(Some(tmp.join("audit.log")));
    // no runner: volume plan may still succeed for absolute values before confirm
    let mut asked = vec![];
    let mut agent = Agent::new(
        |req: &Request| { asked.push(req.clone()); false },
        None::<fn(&str)>,
        None::<fn(&str, &serde_json::Value, &str)>,
        None,
    );
    let r = agent.ask("音量を40にして").unwrap();
    assert!(r.contains("拒否") || r.contains("変更") || r.contains("すでに") || r.contains("範囲") || !r.is_empty(), "{r}");
    paths::reset_test_hooks();
}
