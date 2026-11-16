//! test_tools.py 相当。確認ゲートと拒否時は実行しないこと。
use ai_assistant::paths;
use ai_assistant::request::Request;
use ai_assistant::tools;
use serde_json::json;
use std::fs;
use std::path::PathBuf;

struct Ctx { asked: Vec<Request>, _tmp: PathBuf }
impl Ctx {
    fn new() -> Self {
        let tmp = std::env::temp_dir().join(format!("ai-asst-tools-{}-{}", std::process::id(), std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos()));
        fs::create_dir_all(&tmp).unwrap();
        paths::set_audit_path(Some(tmp.join("audit.log")));
        paths::set_data_dir(Some(tmp.join("data")));
        paths::set_pref_path(Some(tmp.join("prefs.json")));
        Self { asked: vec![], _tmp: tmp }
    }
    fn no(&mut self, req: &Request) -> bool { self.asked.push(req.clone()); false }
    fn yes(&mut self, req: &Request) -> bool { self.asked.push(req.clone()); true }
}
impl Drop for Ctx { fn drop(&mut self) { paths::reset_test_hooks(); } }

#[test]
fn test_safe_runs_without_dialog() {
    let mut c = Ctx::new();
    let out = tools::execute("run_command", &json!({"command":"echo hello"}), |r| c.no(r));
    assert!(out.contains("hello"), "{out}");
    assert!(c.asked.is_empty());
}

#[test]
fn test_risky_needs_dialog_and_denied_does_not_run() {
    let mut c = Ctx::new();
    let d = c._tmp.join("x.txt");
    fs::write(&d, "a").unwrap();
    let out = tools::execute("run_command", &json!({"command": format!("rm {}", d.display()), "reason":"test"}), |r| c.no(r));
    assert!(d.exists());
    assert!(out.contains("拒否"), "{out}");
    assert_eq!(c.asked[0].command, format!("rm {}", d.display()));
}

#[test]
fn test_risky_approved_runs() {
    let mut c = Ctx::new();
    let d = c._tmp.join("x.txt");
    fs::write(&d, "a").unwrap();
    tools::execute("run_command", &json!({"command": format!("rm {}", d.display())}), |r| c.yes(r));
    assert!(!d.exists());
    assert_eq!(c.asked.len(), 1);
}

#[test]
fn test_deny_never_asks() {
    let mut c = Ctx::new();
    let out = tools::execute("run_command", &json!({"command":"rm -rf /"}), |r| c.yes(r));
    assert!(c.asked.is_empty());
    assert!(out.contains("拒否"), "{out}");
}

#[test]
fn test_set_setting_always_confirms() {
    let mut c = Ctx::new();
    tools::execute("set_setting", &json!({"name":"volume","value":"30"}), |r| c.no(r));
    assert_eq!(c.asked[0].command, "pactl set-sink-volume @DEFAULT_SINK@ 30%");
    let out = tools::execute("set_setting", &json!({"name":"volume","value":"300"}), |r| c.yes(r));
    assert!(out.contains("範囲"), "{out}");
    let out = tools::execute("set_setting", &json!({"name":"timezone","value":"Asia/Tokyo; rm -rf ~"}), |r| c.yes(r));
    assert!(out.contains("不正"), "{out}");
}

#[test]
fn test_sensitive_read_confirms() {
    let mut c = Ctx::new();
    tools::execute("read_file", &json!({"path":"~/.ssh/id_rsa"}), |r| c.no(r));
    assert_eq!(c.asked.len(), 1);
}

#[test]
fn test_find_files_and_audit() {
    let mut c = Ctx::new();
    let d = c._tmp.join("docs");
    fs::create_dir_all(&d).unwrap();
    fs::write(d.join("履歴書.pdf"), b"").unwrap();
    let out = tools::execute("find_files", &json!({"query":"履歴書","directory": d.to_string_lossy()}), |r| c.no(r));
    assert!(out.contains("履歴書.pdf"), "{out}");
    tools::execute("run_command", &json!({"command":"mv a b"}), |r| c.no(r));
    tools::execute("run_command", &json!({"command":"rm -rf /"}), |r| c.no(r));
    let recs = fs::read_to_string(paths::audit_path()).unwrap();
    let recs: Vec<serde_json::Value> = recs.lines().filter_map(|l| serde_json::from_str(l).ok()).collect();
    assert!(recs.iter().any(|r| r["event"]=="confirm" && r["decision"]=="denied"));
    assert!(recs.iter().any(|r| r["event"]=="deny"));
}

#[test]
fn test_install_app_confirms_exact_command() {
    let mut c = Ctx::new();
    tools::execute("install_app", &json!({"app_id":"org.videolan.VLC"}), |r| c.no(r));
    assert!(c.asked[0].command.contains("flatpak install --user -y --noninteractive flathub org.videolan.VLC"), "{}", c.asked[0].command);
    let out = tools::execute("install_app", &json!({"app_id":"vlc; rm -rf ~"}), |r| c.yes(r));
    assert!((out.clone() + "不正").contains("不正"));
    assert_eq!(c.asked.len(), 1);
}

#[test]
fn test_open_url_validation() {
    let mut c = Ctx::new();
    let out = tools::execute("open_url", &json!({"url":"javascript:alert(1)"}), |r| c.yes(r));
    assert!(out.contains("http"), "{out}");
    assert!(c.asked.is_empty());
    tools::execute("open_url", &json!({"url":"https://example.com"}), |r| c.no(r));
    assert_eq!(c.asked.len(), 1);
}

#[test]
fn test_open_script_confirms() {
    let mut c = Ctx::new();
    let f = c._tmp.join("a.sh");
    fs::write(&f, "echo hi").unwrap();
    tools::execute("open_file", &json!({"path": f.to_string_lossy()}), |r| c.no(r));
    assert_eq!(c.asked.len(), 1);
}

#[test]
fn test_new_settings_confirm() {
    let mut c = Ctx::new();
    tools::execute("set_setting", &json!({"name":"brightness","value":"50"}), |r| c.no(r));
    tools::execute("set_setting", &json!({"name":"wifi","value":"off"}), |r| c.no(r));
    assert_eq!(c.asked.iter().map(|a| a.command.clone()).collect::<Vec<_>>(), vec!["brightnessctl set 50%".to_string(), "nmcli radio wifi off".into()]);
}
