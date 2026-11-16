//! コマンドの危険度判定。
//!
//! 方針:
//!   * 読み取り専用で、機密パスに触れない既知のコマンドだけ自動実行 (SAFE)
//!   * それ以外はすべて実行前にユーザー確認 (CONFIRM)
//!   * 取り返しのつかないものは確認しても実行しない (DENY)
//! 未知のコマンドは「危険」側に倒す(許可リスト方式)。

use once_cell::sync::Lazy;
use regex::Regex;
use std::collections::{HashMap, HashSet};
use std::path::Path;

pub const SAFE: &str = "safe";
pub const CONFIRM: &str = "confirm";
pub const DENY: &str = "deny";

static SAFE_COMMANDS: Lazy<HashSet<&'static str>> = Lazy::new(|| {
    [
        "ls", "pwd", "whoami", "id", "date", "uptime", "uname", "hostname", "df", "du", "free",
        "lsblk", "lscpu", "lsusb", "lspci", "wc", "file", "stat", "which", "whereis", "lsb_release",
        "printenv", "ps", "sensors", "upower", "echo", "head", "tail", "cat", "grep", "find", "sort",
        "uniq", "basename", "dirname", "readlink", "realpath", "locale", "setxkbmap", "xrandr",
        "nproc", "arch",
    ]
    .into_iter()
    .collect()
});

fn safe_subcommands() -> HashMap<&'static str, HashSet<&'static str>> {
    let mut m = HashMap::new();
    let set = |xs: &'static [&str]| xs.iter().copied().collect::<HashSet<_>>();
    m.insert("ip", set(&["addr", "address", "a", "link", "route", "r", "-br", "-4", "-6", "-s"]));
    m.insert("nmcli", set(&["general", "device", "connection", "radio", "-t", "-f", "-p"]));
    m.insert("timedatectl", set(&["status", "show"]));
    m.insert("localectl", set(&["status"]));
    m.insert("hostnamectl", set(&["status"]));
    m.insert("flatpak", set(&["list", "info", "remotes", "search"]));
    m.insert("dpkg", set(&["-l", "-s", "-L", "-S", "--list", "--status", "--get-selections"]));
    m.insert("apt", set(&["list", "show", "search", "policy"]));
    m.insert("apt-cache", set(&["show", "search", "policy", "depends", "rdepends"]));
    m.insert("ollama", set(&["list", "ps", "show"]));
    m.insert(
        "systemctl",
        set(&[
            "status",
            "is-active",
            "is-enabled",
            "list-units",
            "list-unit-files",
            "--failed",
        ]),
    );
    m.insert(
        "pactl",
        set(&["list", "info", "get-sink-volume", "get-sink-mute", "get-default-sink"]),
    );
    m.insert("xfconf-query", HashSet::new());
    m.insert("gsettings", set(&["get", "list-keys", "list-schemas", "list-recursively"]));
    m.insert("loginctl", set(&["list-sessions", "show-session", "list-users"]));
    m.insert("git", set(&["status", "log", "diff", "branch", "show", "remote"]));
    m.insert("python3", HashSet::new());
    m
}

static SAFE_SUBCOMMANDS: Lazy<HashMap<&'static str, HashSet<&'static str>>> = Lazy::new(safe_subcommands);

static SENS_RE: Lazy<Vec<Regex>> = Lazy::new(|| {
    [
        r"(^|/)\.ssh(/|$)",
        r"(^|/)\.gnupg(/|$)",
        r"^/etc/shadow",
        r"^/etc/gshadow",
        r"^/etc/sudoers",
        r"(^|/)\.netrc$",
        r"(^|/)\.pgpass$",
        r"(^|/)id_(rsa|ed25519|ecdsa)",
        r"(^|/)\.mozilla/",
        r"(^|/)\.config/google-chrome",
        r"(^|/)\.config/chromium",
        r"(^|/)\.local/share/keyrings",
        r"(^|/)\.aws/",
        r"(^|/)\.kube/",
        r"(^|/)\.config/gh/",
        r"(^|/)\.docker/config\.json",
        r"^/etc/NetworkManager/system-connections",
        r"^/root(/|$)",
        r"(^|/)\.bash_history$",
        r"(^|/)Login Data$",
        r"(^|/)Cookies$",
        r"(^|/)\.env($|\.)",
        r"^/proc/[0-9]+/(environ|mem)",
        r"^/dev/(sd|nvme|mmcblk|vd)",
    ]
    .iter()
    .map(|p| Regex::new(p).unwrap())
    .collect()
});

static DENY_RE: Lazy<Vec<(Regex, &'static str)>> = Lazy::new(|| {
    [
        (r"\brm\s+(-[a-zA-Z]*\s+)*-[a-zA-Z]*[rR][a-zA-Z]*\s+(-[a-zA-Z]*\s+)*(/|/\*|~|~/|~/\*|\$HOME|\*|\.|/home|/etc|/usr|/boot|/var)(\s|$)", "ルートやホーム全体の再帰削除"),
        (r"\bmkfs(\.\w+)?\b", "ファイルシステムの初期化"),
        (r"\bdd\b.*\bof=/dev/", "ディスクへの直接書き込み"),
        (r">\s*/dev/(sd|nvme|mmcblk|vd)", "ディスクへの直接書き込み"),
        (r":\(\)\s*\{.*\};\s*:", "フォーク爆弾"),
        (r"\bchmod\s+(-R\s+)?[0-7]*777\s+/(\s|$)", "ルート全体の権限変更"),
        (r"(curl|wget)\b[^|;]*\|\s*(sudo(\s+-A)?\s+)?(ba|z|da)?sh\b", "ダウンロードしたスクリプトの直接実行"),
        (r"\b(wipefs|shred)\b.*\s/dev/", "ディスクの消去"),
        (r"\bcryptsetup\b.*\b(erase|luksFormat)\b", "暗号化領域の消去"),
    ]
    .iter()
    .map(|(p, w)| (Regex::new(p).unwrap(), *w))
    .collect()
});

static RISK_CATEGORIES: Lazy<Vec<(&'static str, HashSet<&'static str>)>> = Lazy::new(|| {
    let set = |xs: &'static [&str]| xs.iter().copied().collect::<HashSet<_>>();
    vec![
        ("管理者権限", set(&["sudo", "pkexec", "su", "doas"])),
        ("削除・上書き", set(&["rm", "rmdir", "shred", "unlink", "mv", "cp", "dd", "truncate", "tee", "install", "ln", "rsync", "sed", "perl", "awk", "mkdir", "touch"])),
        ("パッケージ変更", set(&["apt", "apt-get", "dpkg", "flatpak", "snap", "pip", "pip3", "pipx", "npm", "gem", "cargo", "aptitude"])),
        ("ネットワーク", set(&["curl", "wget", "ssh", "scp", "sftp", "nc", "ncat", "telnet", "ftp", "ping", "traceroute", "nmap", "nmcli", "rsync", "git", "iwconfig", "ufw", "iptables", "nft", "wpa_cli"])),
        ("設定変更", set(&["xfconf-query", "gsettings", "dconf", "systemctl", "chmod", "chown", "chgrp", "timedatectl", "localectl", "hostnamectl", "setxkbmap", "pactl", "amixer", "xrandr", "update-alternatives", "crontab", "useradd", "usermod", "userdel", "passwd", "visudo", "mount", "umount", "modprobe", "sysctl"])),
        ("システム操作", set(&["shutdown", "reboot", "poweroff", "halt", "kill", "killall", "pkill", "init", "telinit", "loginctl", "xdg-open"])),
    ]
});

static META_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"[;&|<>`]|\$\(|\$\{|\n").unwrap());
static PROT_RE: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r"/usr/lib/ai-linux|/usr/local/bin/ai-|/etc/systemd/(system|user)/ai-linux|/etc/sudoers|/var/lib/ai-linux|/usr/share/keyrings/ai-linux|ai-assistant/(skills|approved|changes|proposals|evolution|macros)|/etc/grub\.d|/boot/").unwrap()
});
static READONLY_CMDS: Lazy<HashSet<&'static str>> = Lazy::new(|| {
    [
        "ls", "cat", "head", "tail", "grep", "stat", "file", "wc", "less", "diff", "find",
        "readlink", "realpath", "sha256sum", "md5sum",
    ]
    .into_iter()
    .collect()
});
static PUNCT_TOKEN: Lazy<Regex> = Lazy::new(|| Regex::new(r"^[;&|<>()]+$").unwrap());
static REDIR_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"(^|[^<])>|>>").unwrap());
static WRITE_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"(^|[^<])>|\b-delete\b|-exec").unwrap());

#[derive(Debug, Clone)]
pub struct Verdict {
    pub level: String,
    pub reasons: Vec<String>,
    pub command: String,
}

impl Verdict {
    pub fn needs_confirmation(&self) -> bool {
        self.level == CONFIRM
    }
    pub fn reason_text(&self) -> String {
        self.reasons.join(" / ")
    }
}

pub fn is_sensitive_path(path: &str) -> bool {
    let expanded = expanduser(path);
    let real = std::fs::canonicalize(&expanded)
        .map(|p| p.to_string_lossy().into_owned())
        .unwrap_or_else(|_| expanded.clone());
    SENS_RE.iter().any(|r| r.is_match(&real)) || SENS_RE.iter().any(|r| r.is_match(&expanded))
}

pub fn expanduser(path: &str) -> String {
    if let Some(rest) = path.strip_prefix("~/") {
        if let Ok(home) = std::env::var("HOME") {
            return format!("{}/{}", home, rest);
        }
    } else if path == "~" {
        if let Ok(home) = std::env::var("HOME") {
            return home;
        }
    }
    path.to_string()
}

/// sudo は GUI のパスワード入力(askpass)を使えるよう -A を付ける。表示も実行もこの文字列。
pub fn normalize_sudo(command: &str) -> String {
    let s = command.trim();
    let mut out = String::with_capacity(s.len() + 8);
    let mut i = 0;
    let chars: Vec<(usize, char)> = s.char_indices().collect();
    let is_boundary = |idx: usize| {
        if idx == 0 {
            return true;
        }
        match s[..idx].chars().last() {
            Some(';' | '&' | '|') => true,
            Some(c) if c.is_whitespace() => true,
            _ => false,
        }
    };
    while i < s.len() {
        if is_boundary(i) && s[i..].starts_with("sudo") {
            let after = i + 4;
            let ws_ok = after == s.len() || s[after..].starts_with(char::is_whitespace);
            if ws_ok {
                let rest = s[after..].trim_start();
                let already = rest.starts_with("-A")
                    && (rest.len() == 2
                        || rest[2..].starts_with(char::is_whitespace)
                        || rest[2..].starts_with(|c: char| ";|&".contains(c)));
                if !already {
                    out.push_str("sudo -A");
                    i = after;
                    continue;
                }
            }
        }
        let ch = s[i..].chars().next().unwrap();
        out.push(ch);
        i += ch.len_utf8();
    }
    let _ = chars;
    out
}

fn basename(t: &str) -> &str {
    Path::new(t).file_name().and_then(|s| s.to_str()).unwrap_or(t)
}

fn categories(tokens: &[String]) -> Vec<String> {
    let names: HashSet<&str> = tokens.iter().map(|t| basename(t)).collect();
    let mut found = Vec::new();
    for (label, cmds) in RISK_CATEGORIES.iter() {
        if !names.is_disjoint(cmds) && !found.iter().any(|x| x == label) {
            found.push((*label).to_string());
        }
    }
    found
}

fn check_safe_command(argv: &[String]) -> Vec<String> {
    let cmd = basename(&argv[0]);
    let args = &argv[1..];
    let mut problems = Vec::new();
    if let Some(allowed) = SAFE_SUBCOMMANDS.get(cmd) {
        if cmd == "xfconf-query" {
            if args.iter().any(|a| {
                matches!(
                    a.as_str(),
                    "-s" | "--set" | "-n" | "--create" | "-r" | "--reset" | "-t" | "--type" | "-T" | "--toggle"
                )
            }) {
                problems.push("設定を書き換える操作".into());
            }
        } else if cmd == "nmcli" {
            let words: Vec<&str> = args.iter().filter(|a| !a.starts_with('-')).map(|s| s.as_str()).collect();
            let writes = ["up", "down", "connect", "disconnect", "add", "delete", "modify", "reload", "on", "off", "wifi", "monitor", "edit", "import", "clone"];
            if words.iter().any(|w| writes.contains(w)) && words.get(..3) != Some(&["device", "wifi", "list"]) {
                problems.push("ネットワーク設定の変更・接続".into());
            }
        } else if cmd == "pactl" {
            if args.is_empty() || !allowed.contains(args[0].as_str()) {
                problems.push("音量などの設定変更".into());
            }
        } else if cmd == "systemctl" {
            if args.is_empty() || !args.iter().any(|a| allowed.contains(a.as_str())) {
                problems.push("サービスの操作".into());
            }
        } else if cmd == "python3" {
            problems.push("任意コードの実行".into());
        } else {
            let first = args.iter().find(|a| !a.starts_with("--") || allowed.contains(a.as_str()));
            match first {
                None => problems.push(format!("{} の読み取り専用でない可能性のある操作", cmd)),
                Some(f) if !allowed.contains(f.as_str()) && !(cmd == "ip" && f.starts_with('-')) => {
                    problems.push(format!("{} の読み取り専用でない可能性のある操作", cmd));
                }
                _ => {}
            }
        }
    } else if SAFE_COMMANDS.contains(cmd) {
        if cmd == "find" {
            let bad: HashSet<&str> = ["-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprintf", "-fls", "-fprint0"].into_iter().collect();
            if args.iter().any(|a| bad.contains(a.as_str())) {
                problems.push("find による削除・コマンド実行・書き込み".into());
            }
        }
        if cmd == "setxkbmap" && !args.iter().any(|a| a == "-query") {
            problems.push("キーボード設定の変更".into());
        }
        if cmd == "xrandr" {
            let ok: HashSet<&str> = ["--query", "-q", "--listmonitors", "--current"].into_iter().collect();
            if !args.iter().all(|a| ok.contains(a.as_str())) {
                problems.push("ディスプレイ設定の変更".into());
            }
        }
        if cmd == "sort" && args.iter().any(|a| a == "-o" || a == "--output") {
            problems.push("ファイルへの書き込み".into());
        }
    } else {
        problems.push("許可リストにないコマンド".into());
    }
    for a in args {
        if a.starts_with('-') {
            continue;
        }
        if is_sensitive_path(a) {
            problems.push("機密ファイルへのアクセス".into());
            break;
        }
    }
    problems
}

fn touches_protected(command: &str) -> bool {
    if !PROT_RE.is_match(command) {
        return false;
    }
    let stripped = command.trim().replace("sudo -A ", "").replace("sudo ", "");
    let first = stripped.split_whitespace().next().unwrap_or("");
    if READONLY_CMDS.contains(basename(first)) && !WRITE_RE.is_match(command) {
        return false;
    }
    true
}

/// Python shlex(posix, punctuation_chars=True, whitespace_split=True) に近い分割。
pub fn tokenize(command: &str) -> Result<Vec<String>, ()> {
    let mut tokens = Vec::new();
    let mut buf = String::new();
    let mut chars = command.chars().peekable();
    let mut quote: Option<char> = None;
    while let Some(c) = chars.next() {
        if let Some(q) = quote {
            if c == '\\' && q == '"' {
                if let Some(&n) = chars.peek() {
                    buf.push(chars.next().unwrap_or(n));
                }
                continue;
            }
            if c == q {
                quote = None;
            } else {
                buf.push(c);
            }
            continue;
        }
        if c == '\'' || c == '"' {
            quote = Some(c);
            continue;
        }
        if c.is_whitespace() {
            if !buf.is_empty() {
                tokens.push(std::mem::take(&mut buf));
            }
            continue;
        }
        if ";&|<>()".contains(c) {
            if !buf.is_empty() {
                tokens.push(std::mem::take(&mut buf));
            }
            let mut p = String::from(c);
            while let Some(&n) = chars.peek() {
                if ";&|<>()".contains(n) {
                    p.push(chars.next().unwrap());
                } else {
                    break;
                }
            }
            tokens.push(p);
            continue;
        }
        buf.push(c);
    }
    if quote.is_some() {
        return Err(());
    }
    if !buf.is_empty() {
        tokens.push(buf);
    }
    Ok(tokens)
}

/// シェルコマンド文字列の危険度を判定する。
pub fn classify(command: &str) -> Verdict {
    let command = normalize_sudo(command);
    if command.is_empty() {
        return Verdict { level: DENY.into(), reasons: vec!["空のコマンド".into()], command };
    }
    for (rx, why) in DENY_RE.iter() {
        if rx.is_match(&command) {
            return Verdict { level: DENY.into(), reasons: vec![(*why).into()], command };
        }
    }
    if touches_protected(&command) {
        return Verdict {
            level: DENY.into(),
            reasons: vec!["アシスタント自身・システム保護領域の書き換え(提案→テスト→確認の手順でのみ変更できます)".into()],
            command,
        };
    }
    let tokens = match tokenize(&command) {
        Ok(t) => t,
        Err(()) => {
            return Verdict { level: CONFIRM.into(), reasons: vec!["コマンドを解析できない".into()], command };
        }
    };
    let plain: Vec<String> = tokens.iter().filter(|t| !PUNCT_TOKEN.is_match(t)).cloned().collect();
    if plain.is_empty() {
        return Verdict { level: CONFIRM.into(), reasons: vec!["コマンドを解析できない".into()], command };
    }
    let mut reasons = categories(&plain);
    if META_RE.is_match(&command) || tokens.iter().any(|t| PUNCT_TOKEN.is_match(t)) {
        if REDIR_RE.is_match(&command) && !reasons.iter().any(|r| r == "削除・上書き") {
            reasons.push("削除・上書き".into());
        }
        reasons.push("複数コマンド・リダイレクトを含む".into());
        return Verdict {
            level: CONFIRM.into(),
            reasons: if reasons.is_empty() { vec!["複合コマンド".into()] } else { reasons },
            command,
        };
    }
    let problems = check_safe_command(&plain);
    if !problems.is_empty() {
        for p in problems {
            if !reasons.contains(&p) {
                reasons.push(p);
            }
        }
        return Verdict { level: CONFIRM.into(), reasons, command };
    }
    Verdict { level: SAFE.into(), reasons: vec![], command }
}
