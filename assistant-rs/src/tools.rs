//! AIが使えるツール。安全度は safety.classify と各ツールの定義で決まる。
use crate::audit;
use crate::media_flow;
use crate::request::Request;
use crate::safety::{self, classify, is_sensitive_path, Verdict, CONFIRM, DENY, SAFE};
use crate::settings_actions;
use crate::settings_flow;
use regex::Regex;
use once_cell::sync::Lazy;
use serde_json::{json, Value};
use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::Path;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

pub const MAX_OUT: usize = 4000;
pub const CMD_TIMEOUT: f64 = 60.0;
const EXEC_EXT: &[&str] = &[".sh", ".desktop", ".run", ".appimage", ".bin", ".py", ".jar", ".bat", ".exe"];
const FLATHUB_REMOTE: &str = "flatpak remote-add --user --if-not-exists flathub /usr/share/ai-linux/flathub.flatpakrepo";

fn trunc(s: &str, n: usize) -> String {
    if s.len() <= n { s.into() } else { format!("{}\n...(以降 {} 文字を省略)", &s.chars().take(n).collect::<String>(), s.len().saturating_sub(n)) }
}

fn run_shell(command: &str) -> String {
    let mut cmd = Command::new("bash");
    cmd.args(["-c", command]);
    cmd.env("SUDO_ASKPASS", std::env::var("SUDO_ASKPASS").unwrap_or_else(|_| "/usr/lib/ai-linux/askpass".into()));
    cmd.stdin(Stdio::null());
    cmd.stdout(Stdio::piped());
    cmd.stderr(Stdio::piped());
    match cmd.output() {
        Err(_) => format!("コマンドの実行に失敗しました"),
        Ok(o) => {
            let mut out = String::from_utf8_lossy(&o.stdout).into_owned();
            let err = String::from_utf8_lossy(&o.stderr);
            if !err.trim().is_empty() {
                out.push_str("\n[stderr]\n");
                out.push_str(&err);
            }
            trunc(&format!("[終了コード {}]\n{}", o.status.code().unwrap_or(1), out).trim(), MAX_OUT)
        }
    }
}

fn gate(tool: &str, verdict: &Verdict, mut confirm: impl FnMut(&Request) -> bool, why: &str) -> Option<String> {
    if verdict.level == DENY {
        audit::log_map("deny", vec![("tool", json!(tool)), ("command", json!(verdict.command)), ("reasons", json!(verdict.reasons))]);
        return Some(format!("拒否: 安全のため実行できません ({})", verdict.reason_text()));
    }
    if verdict.level == CONFIRM {
        let req = Request::with_why_changes(tool, verdict.command.clone(), verdict.reasons.clone(), why, vec![]);
        let ok = confirm(&req);
        audit::log_map("confirm", vec![
            ("tool", json!(tool)), ("command", json!(verdict.command)), ("reasons", json!(verdict.reasons)),
            ("decision", json!(if ok { "approved" } else { "denied" })),
        ]);
        if !ok {
            return Some("【拒否】ユーザーが実行を拒否したので、操作は一切行われていません。「実行しました」「削除しました」などと答えず、実行されなかったと正直に伝えてください。".into());
        }
        return None;
    }
    audit::log_map("auto", vec![("tool", json!(tool)), ("command", json!(verdict.command))]);
    None
}

pub fn find_files(query: &str, directory: &str, max_results: usize) -> String {
    let root = safety::expanduser(if directory.is_empty() { "~" } else { directory });
    if !Path::new(&root).is_dir() { return format!("フォルダがありません: {root}"); }
    let pat = if query.chars().any(|c| "*?[".contains(c)) { query.to_string() } else { format!("*{query}*") };
    let pat_l = pat.to_lowercase();
    let mut hits = vec![];
    let deadline = Instant::now() + Duration::from_secs(8);
    fn walk(dir: &Path, pat_l: &str, hits: &mut Vec<String>, max_results: usize, deadline: Instant) {
        if hits.len() >= max_results || Instant::now() > deadline { return; }
        let Ok(rd) = fs::read_dir(dir) else { return };
        let mut subdirs = vec![];
        for ent in rd.flatten() {
            let p = ent.path();
            let name = ent.file_name().to_string_lossy().into_owned();
            if p.is_dir() {
                if name.starts_with('.') || is_sensitive_path(&p.to_string_lossy()) { continue; }
                subdirs.push(p);
            } else if glob_match(&name.to_lowercase(), pat_l) {
                hits.push(p.to_string_lossy().into_owned());
                if hits.len() >= max_results { return; }
            }
        }
        for d in subdirs { walk(&d, pat_l, hits, max_results, deadline); if hits.len() >= max_results { return; } }
    }
    walk(Path::new(&root), &pat_l, &mut hits, max_results, deadline);
    if hits.is_empty() { "見つかりませんでした".into() } else { hits.into_iter().take(max_results).collect::<Vec<_>>().join("\n") }
}

fn glob_match(name: &str, pat: &str) -> bool {
    let mut re = String::from("^");
    for c in pat.chars() {
        match c {
            '*' => re.push_str(".*"),
            '?' => re.push('.'),
            _ => re.push_str(&regex::escape(&c.to_string())),
        }
    }
    re.push('$');
    Regex::new(&re).map(|r| r.is_match(name)).unwrap_or(false)
}

pub fn list_dir(path: &str) -> String {
    let p = safety::expanduser(path);
    if !Path::new(&p).is_dir() { return format!("フォルダがありません: {p}"); }
    let mut items: Vec<String> = fs::read_dir(&p).map(|rd| rd.flatten().map(|e| {
        let n = e.file_name().to_string_lossy().into_owned();
        if e.path().is_dir() { format!("{n}/") } else { n }
    }).collect()).unwrap_or_default();
    items.sort();
    items.truncate(200);
    if items.is_empty() { "(空)".into() } else { items.join("\n") }
}

pub fn read_file(path: &str, max_bytes: usize) -> String {
    let p = safety::expanduser(path);
    if !Path::new(&p).is_file() { return format!("ファイルがありません: {p}"); }
    let data = fs::read(&p).unwrap_or_default();
    let data = if data.len() > max_bytes { &data[..max_bytes] } else { &data };
    if data.contains(&0) { return "バイナリファイルのため表示できません".into(); }
    String::from_utf8_lossy(data).into_owned()
}

pub fn system_info() -> String {
    let mut lines = vec![];
    if let Ok(s) = fs::read_to_string("/etc/os-release") {
        for l in s.lines() {
            if let Some(v) = l.strip_prefix("PRETTY_NAME=") {
                lines.push(format!("OS: {}", v.trim_matches('"')));
            }
        }
    }
    if let Ok(u) = std::process::Command::new("uname").arg("-r").output() {
        lines.push(format!("カーネル: {}", String::from_utf8_lossy(&u.stdout).trim()));
    }
    if let Ok(s) = fs::read_to_string("/proc/meminfo") {
        let mut tot = 0f64; let mut avail = 0f64;
        for l in s.lines() {
            if let Some(v) = l.strip_prefix("MemTotal:") { tot = v.split_whitespace().next().and_then(|x| x.parse().ok()).unwrap_or(0.0); }
            if let Some(v) = l.strip_prefix("MemAvailable:") { avail = v.split_whitespace().next().and_then(|x| x.parse().ok()).unwrap_or(0.0); }
        }
        lines.push(format!("メモリ: 合計 {:.1} GB / 空き(利用可能) {:.1} GB", tot / 2f64.powi(20), avail / 2f64.powi(20)));
    }
    if let Ok(du) = fs::metadata("/") { let _ = du; }
    if let Ok(st) = nix_disk_usage("/") {
        lines.push(format!("ディスク(/): 合計 {} GB / 空き {} GB", st.0, st.1));
    }
    lines.push(format!("CPUコア数: {}", std::thread::available_parallelism().map(|n| n.get()).unwrap_or(1)));
    if let Ok(s) = fs::read_to_string("/proc/uptime") {
        if let Ok(up) = s.split_whitespace().next().unwrap_or("0").parse::<f64>() {
            lines.push(format!("稼働時間: {}時間{}分", (up as i64)/3600, ((up as i64)%3600)/60));
        }
    }
    lines.join("\n")
}

fn nix_disk_usage(path: &str) -> std::io::Result<(u64, u64)> {
    // fallback via statvfs-like: use `df` or libc. Keep it simple with df.
    let o = Command::new("df").args(["-B1", path]).output()?;
    let s = String::from_utf8_lossy(&o.stdout);
    for (i, l) in s.lines().enumerate() {
        if i == 0 { continue; }
        let cols: Vec<&str> = l.split_whitespace().collect();
        if cols.len() >= 4 {
            let total: u64 = cols[1].parse().unwrap_or(0);
            let avail: u64 = cols[3].parse().unwrap_or(0);
            return Ok((total / 2u64.pow(30), avail / 2u64.pow(30)));
        }
    }
    Err(std::io::Error::other("df"))
}

pub fn open_app(name: &str) -> String {
    // 後の GUI マイルストーンで gtk-launch。ここでは起動コマンドを試みる。
    let aliases = [
        ("ブラウザ", "firefox"), ("ウェブブラウザ", "firefox"), ("ターミナル", "terminal"), ("端末", "terminal"),
        ("ファイルマネージャー", "thunar"), ("ファイル", "thunar"), ("設定", "settings"),
        ("テキストエディタ", "mousepad"), ("エディタ", "mousepad"),
    ];
    let n = aliases.iter().find(|(k,_)| *k == name.trim()).map(|(_,v)| *v).unwrap_or(name.trim());
    let _ = Command::new("gtk-launch").arg(n).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn();
    format!("{n} を起動しました")
}

fn open_file(path: &str) -> String {
    let p = safety::expanduser(path);
    if !Path::new(&p).exists() { return format!("見つかりません: {p}"); }
    let _ = Command::new("xdg-open").arg(&p).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn();
    format!("開きました: {p}")
}

fn is_execish(p: &str) -> bool {
    let path = Path::new(p);
    let exe = path.is_file() && path.metadata().map(|m| m.permissions().mode() & 0o111 != 0).unwrap_or(false);
    let ext = path.extension().and_then(|s| s.to_str()).map(|s| format!(".{s}")).unwrap_or_default().to_lowercase();
    exe || EXEC_EXT.iter().any(|e| e.eq_ignore_ascii_case(&ext)) || is_sensitive_path(p)
}

pub fn execute(name: &str, args: &Value, mut confirm: impl FnMut(&Request) -> bool) -> String {
    let get = |k: &str| args.get(k).and_then(|v| v.as_str()).unwrap_or("");
    match name {
        "find_files" => {
            let d = { let x = get("directory"); if x.is_empty() { "~" } else { x } };
            let v = Verdict { level: (if is_sensitive_path(d) { CONFIRM } else { SAFE }).into(), reasons: vec!["機密フォルダの検索".into()], command: format!("find_files {args}") };
            if let Some(err) = gate(name, &v, &mut confirm, "") { return err; }
            find_files(get("query"), d, 30)
        }
        "list_dir" => {
            let p = get("path");
            let v = Verdict { level: (if is_sensitive_path(p) { CONFIRM } else { SAFE }).into(), reasons: vec!["機密フォルダの閲覧".into()], command: format!("ls {p}") };
            if let Some(err) = gate(name, &v, &mut confirm, "") { return err; }
            list_dir(p)
        }
        "read_file" => {
            let p = get("path");
            let v = Verdict { level: (if is_sensitive_path(p) { CONFIRM } else { SAFE }).into(), reasons: vec!["機密ファイルの読み取り".into()], command: format!("cat {p}") };
            if let Some(err) = gate(name, &v, &mut confirm, "") { return err; }
            read_file(p, 8000)
        }
        "system_info" => { audit::log_map("auto", vec![("tool", json!(name))]); system_info() }
        "set_setting" => {
            let key = get("name");
            let val = args.get("value").map(|v| if let Some(s) = v.as_str() { s.to_string() } else { v.to_string() }).unwrap_or_default();
            if settings_actions::is_registered(key) {
                return settings_flow::change(&[(key.into(), val)], confirm, "");
            }
            format!("未対応の設定です。対応: {}", settings_actions::keys().join(", "))
        }
        "open_app" => { audit::log_map("auto", vec![("tool", json!(name)), ("command", json!(get("name")))]); open_app(get("name")) }
        "convert_media" => {
            let item = json!({"action": get("action"), "path": get("path"), "format": get("format"), "start": get("start"), "duration": get("duration")});
            media_flow::convert(&[item], confirm, "")
        }
        "open_file" => {
            let p = safety::expanduser(get("path"));
            let risky = is_execish(&p);
            let v = Verdict { level: (if risky { CONFIRM } else { SAFE }).into(), reasons: vec!["実行ファイル/スクリプト/機密ファイルを開く".into()], command: format!("xdg-open {p}") };
            if let Some(err) = gate(name, &v, &mut confirm, "") { return err; }
            open_file(&p)
        }
        "open_url" => {
            let u = get("url");
            if !Regex::new("^https?://[^\\s'\"`;|&<>]+$").unwrap().is_match(u) {
                return "URLは http(s):// で始まる形式にしてください".into();
            }
            let cmd = format!("xdg-open '{u}'");
            let v = Verdict { level: CONFIRM.into(), reasons: vec!["ネットワーク".into()], command: cmd.clone() };
            if let Some(err) = gate(name, &v, &mut confirm, "") { return err; }
            run_shell(&cmd)
        }
        "wifi_list" => { audit::log_map("auto", vec![("tool", json!(name))]); run_shell("nmcli -t -f SSID,SIGNAL,SECURITY device wifi list") }
        "install_app" => {
            let aid = get("app_id");
            if !Regex::new(r"^[A-Za-z0-9_]+(\.[A-Za-z0-9_-]+){2,}$").unwrap().is_match(aid) {
                return "app_id は org.videolan.VLC のような形式です。先に search_apps で調べてください。".into();
            }
            let cmd = format!("{FLATHUB_REMOTE} && flatpak install --user -y --noninteractive flathub {aid}");
            let v = Verdict { level: CONFIRM.into(), reasons: vec!["パッケージ変更".into(), "ネットワーク".into()], command: cmd.clone() };
            if let Some(err) = gate(name, &v, &mut confirm, "") { return err; }
            run_shell(&cmd)
        }
        "run_command" => {
            let v = classify(get("command"));
            if let Some(err) = gate(name, &v, &mut confirm, get("reason")) { return err; }
            run_shell(&v.command)
        }
        _ => format!("不明なツール: {name}"),
    }
}


pub static TOOLS_SPEC: Lazy<serde_json::Value> = Lazy::new(|| serde_json::json!([
    {"type":"function","function":{"name":"find_files","description":"ファイル名でファイルを探す(読み取り専用)。部分一致、大文字小文字は区別しない。","parameters":{"type":"object","properties":{"query":{"type":"string","description":"ファイル名の一部。例: 履歴書, report, *.pdf"},"directory":{"type":"string","description":"探す場所。省略するとホームディレクトリ"}},"required":["query"]}}},
    {"type":"function","function":{"name":"list_dir","description":"フォルダの中身を一覧する(読み取り専用)。","parameters":{"type":"object","properties":{"path":{"type":"string"}},"required":["path"]}}},
    {"type":"function","function":{"name":"read_file","description":"テキストファイルの先頭を読む(読み取り専用)。","parameters":{"type":"object","properties":{"path":{"type":"string"}},"required":["path"]}}},
    {"type":"function","function":{"name":"system_info","description":"OS・メモリ・ディスク・稼働時間などPCの状態を調べる(読み取り専用)。","parameters":{"type":"object","properties":{}}}},
    {"type":"function","function":{"name":"get_setting","description":"設定の現在値を読む。name は volume, brightness, wifi, theme, timezone, keyboard, display, network, locale のどれか。","parameters":{"type":"object","properties":{"name":{"type":"string"}},"required":["name"]}}},
    {"type":"function","function":{"name":"set_setting","description":"設定を変更する(必ずユーザー確認が出る。あとで元に戻せる)。","parameters":{"type":"object","properties":{"name":{"type":"string"},"value":{"type":"string"}},"required":["name","value"]}}},
    {"type":"function","function":{"name":"open_app","description":"アプリを起動する。例: firefox, ファイルマネージャー, ターミナル。","parameters":{"type":"object","properties":{"name":{"type":"string"}},"required":["name"]}}},
    {"type":"function","function":{"name":"convert_media","description":"動画・音声の変換、音声の抽出、切り取り。元ファイルは上書きせず、同じフォルダに新しいファイルを作る。必ずユーザー確認が出る。","parameters":{"type":"object","properties":{"path":{"type":"string"},"action":{"type":"string"},"format":{"type":"string"},"start":{"type":"string"},"duration":{"type":"string"}},"required":["path","action"]}}},
    {"type":"function","function":{"name":"open_file","description":"ファイルやフォルダを標準のアプリで開く。実行ファイルやスクリプトは確認が出る。","parameters":{"type":"object","properties":{"path":{"type":"string"}},"required":["path"]}}},
    {"type":"function","function":{"name":"open_url","description":"ブラウザでURLを開く(通信を伴うので確認が出る)。","parameters":{"type":"object","properties":{"url":{"type":"string"}},"required":["url"]}}},
    {"type":"function","function":{"name":"wifi_list","description":"近くのWi-Fiネットワークを一覧する(読み取り専用)。","parameters":{"type":"object","properties":{}}}},
    {"type":"function","function":{"name":"search_apps","description":"Flathub でアプリを検索する。","parameters":{"type":"object","properties":{"query":{"type":"string"}},"required":["query"]}}},
    {"type":"function","function":{"name":"install_app","description":"Flatpak でアプリをインストールする(必ず確認が出る)。","parameters":{"type":"object","properties":{"app_id":{"type":"string"}},"required":["app_id"]}}},
    {"type":"function","function":{"name":"run_command","description":"シェルコマンドを実行する。読み取り専用のものは自動実行、それ以外は必ずユーザー確認が出る。","parameters":{"type":"object","properties":{"command":{"type":"string"},"reason":{"type":"string"}},"required":["command"]}}}
]));
