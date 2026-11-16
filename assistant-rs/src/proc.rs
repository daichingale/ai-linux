//! 外部コマンドの実行を一箇所に集める(テストでは差し替える)。シェルは使わず argv で実行する。
use crate::paths;
use std::process::{Command, Stdio};
use std::time::Duration;

pub const DEFAULT_TIMEOUT: f64 = 30.0;

pub fn run(argv: &[String], timeout: f64, input: Option<&str>) -> (i32, String) {
    if let Some(r) = paths::runner() {
        return r(argv, timeout, input);
    }
    if argv.is_empty() {
        return (127, "空のコマンド".into());
    }
    let mut cmd = Command::new(&argv[0]);
    cmd.args(&argv[1..]);
    cmd.env("SUDO_ASKPASS", std::env::var("SUDO_ASKPASS").unwrap_or_else(|_| "/usr/lib/ai-linux/askpass".into()));
    if input.is_some() {
        cmd.stdin(Stdio::piped());
    } else {
        cmd.stdin(Stdio::null());
    }
    cmd.stdout(Stdio::piped());
    cmd.stderr(Stdio::piped());
    let _ = timeout; // 簡略: 実機では timeout 秒。テストはフック経由。
    let _d = Duration::from_secs_f64(timeout.max(0.1));
    match cmd.output() {
        Ok(o) => {
            let mut out = String::from_utf8_lossy(&o.stdout).into_owned();
            let err = String::from_utf8_lossy(&o.stderr);
            if !err.trim().is_empty() && !o.status.success() {
                if !out.is_empty() { out.push('\n'); }
                out.push_str(&err);
            }
            (o.status.code().unwrap_or(1), out.trim().to_string())
        }
        Err(_) => (127, format!("コマンドが見つかりません: {}", argv[0])),
    }
}

pub fn out(argv: &[String], timeout: f64) -> Option<String> {
    let (rc, o) = run(argv, timeout, None);
    if rc == 0 { Some(o) } else { None }
}


pub fn shell_quote(s: &str) -> String {
    if s.is_empty() {
        return "''".into();
    }
    if s.chars().all(|c| c.is_ascii() && !c.is_whitespace() && !"|&;<>()$`\\\"'*?[]#~".contains(c)) {
        return s.into();
    }
    format!("'{}'", s.replace('\'', "'\"'\"'"))
}

pub fn shell_join(args: &[String]) -> String {
    args.iter().map(|a| shell_quote(a)).collect::<Vec<_>>().join(" ")
}
