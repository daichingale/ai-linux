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
            "list-timers",
            "is-failed",
            "show",
        ]),
    );
    m.insert(
        "pactl",
        set(&["list", "info", "get-sink-volume", "get-sink-mute", "get-default-sink"]),
    );
    m.insert("xfconf-query", HashSet::new());
    m.insert("gsettings", set(&["get", "list-keys", "list-schemas", "list-recursively"]));
    m.insert("loginctl", set(&["list-sessions", "show-session", "list-users"]));
    // v1.1: git は他人のリポジトリの .git/config(core.pager / fsmonitor など)で任意のコマンドが動くので確認つきにする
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
        r"^/proc/([0-9]+|self|thread-self)/(environ|mem|maps)",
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
// v1.1: 見た目と中身を入れ替える制御文字(RLO など)・ゼロ幅文字・制御文字
static HIDDEN_RE: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r"[\x00-\x08\x0b-\x1f\x7f\u{200B}-\u{200F}\u{202A}-\u{202E}\u{2060}-\u{2069}\u{FEFF}]").unwrap()
});
// HOME 以外のシェル変数(中身が分からないので判定できない)
static VAR_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"\$([A-Za-z_][A-Za-z0-9_]*|\{[^}]*\}|[0-9@*#?$!-])").unwrap());
static PUNCT_TOKEN: Lazy<Regex> = Lazy::new(|| Regex::new(r"^[;&|<>()]+$").unwrap());
// sudo/pkexec と組み合わせたとき、相対パスでも自己改変とみなす語
static SELF_WORD_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"ai-linux|ai-assistant|ai_assistant|sudoers|polkit|grub\.d|keyrings").unwrap());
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

/// $HOME / ${HOME} を実際のホームに置き換える(機密パスの判定用)
fn subst_home(a: &str) -> String {
    match std::env::var("HOME") {
        Ok(h) => a.replace("${HOME}", &h).replace("$HOME", &h),
        Err(_) => a.to_string(),
    }
}

/// そのフォルダの下に機密ファイル(~/.ssh、/etc/shadow など)があり得るか
fn covers_sensitive(t: &str) -> bool {
    // 実行時の作業フォルダ(多くはホーム)が分からないので、. や .. は広い場所とみなす
    if matches!(t.trim_end_matches('/'), "." | ".." | "") || t.starts_with("../") {
        return true;
    }
    let p = expanduser(&subst_home(t));
    let real = std::fs::canonicalize(&p).map(|x| x.to_string_lossy().into_owned()).unwrap_or(p);
    let home = std::env::var("HOME").unwrap_or_else(|_| "/home".into());
    let real = real.trim_end_matches('/').to_string();
    real.is_empty() || real == "/" || real == "/home" || real == "/etc" || real == "/root" || real == "/proc" || real == "/var" || real == "/var/lib"
        || home.starts_with(&format!("{}/", real)) || home == real || is_sensitive_path(&real)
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
        } else if cmd == "nmcli" && args.iter().any(|a| a == "-s" || a.starts_with("--show-secrets") || a == "--ask" || a == "-a" || (a.starts_with('-') && !a.starts_with("--") && a.contains('s'))) {
            problems.push("Wi-Fi のパスワードなど秘密の表示".into());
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
            // v1.1: 動詞(最初の語)が読み取りのものだけ。フラグも読み取り用だけ(--failed があれば何でも通っていた)
            let flag_ok = |a: &str| {
                matches!(a, "--user" | "--system" | "--failed" | "--no-pager" | "--all" | "-a" | "-l" | "--full" | "--plain" | "--no-legend" | "-q" | "--quiet")
                    || a.starts_with("--type=") || a.starts_with("--state=") || a.starts_with("--property=") || a.starts_with("-p")
            };
            let verbs: Vec<&str> = args.iter().filter(|a| !a.starts_with('-')).map(|s| s.as_str()).collect();
            let verb_ok = match verbs.first() { None => args.iter().any(|a| a == "--failed" || a == "--all" || a == "-a" || a.starts_with("--type=") || a.starts_with("--state=")), Some(v) => allowed.contains(v) };
            if !verb_ok || !args.iter().filter(|a| a.starts_with('-')).all(|a| flag_ok(a)) {
                problems.push("サービスの操作".into());
            }
        } else if cmd == "ip" {
            let flag_ok = |a: &str| matches!(a, "-br" | "-brief" | "-4" | "-6" | "-s" | "-stats" | "-c" | "-color" | "-j" | "-json" | "-p" | "-pretty" | "-d" | "-details" | "-o" | "-oneline");
            let words: Vec<&str> = args.iter().filter(|a| !a.starts_with('-')).map(|s| s.as_str()).collect();
            let writes = ["set", "add", "del", "delete", "change", "replace", "flush", "append", "prepend", "exec", "save", "restore", "monitor"];
            let first_ok = words.first().map(|w| allowed.contains(w)).unwrap_or(false);
            if !first_ok || words.iter().any(|w| writes.contains(w)) || !args.iter().filter(|a| a.starts_with('-')).all(|a| flag_ok(a)) {
                problems.push("ネットワーク設定の変更".into());
            }
        } else if cmd == "dpkg" {
            if args.is_empty() || !args.iter().filter(|a| a.starts_with('-')).all(|a| allowed.contains(a.as_str()) || matches!(a.as_str(), "--listfiles" | "--search")) {
                problems.push("dpkg の読み取り専用でない可能性のある操作".into());
            }
        } else if (cmd == "apt" || cmd == "apt-cache") && args.iter().any(|a| a == "-o" || a.starts_with("--option") || a == "-c" || a.starts_with("--config-file") || a.starts_with("-o")) {
            problems.push("apt の設定を変える指定".into());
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
        // v1.1: sort --compress-program=PROG は任意のプログラムを実行する。GNU の長いオプションは省略形も通るので前方一致で見る
        if cmd == "sort" && args.iter().any(|a| (a.starts_with("--o") || a.starts_with("--c") || a.starts_with("--files0") || a.starts_with("--t")) || (a.starts_with('-') && !a.starts_with("--") && (a.contains('o') || a.contains('T')))) {
            problems.push("ファイルへの書き込み・プログラムの実行".into());
        }
        if cmd == "uniq" && args.iter().filter(|a| !a.starts_with('-')).count() > 1 {
            problems.push("ファイルへの書き込み".into());
        }
        if cmd == "file" && args.iter().any(|a| a.starts_with("--comp") || (a.starts_with('-') && !a.starts_with("--") && a.contains('C'))) {
            problems.push("ファイルへの書き込み".into());
        }
        if cmd == "date" && args.iter().any(|a| a.starts_with("--s") || (a.starts_with('-') && !a.starts_with("--") && a.contains('s'))) {
            problems.push("時刻の変更".into());
        }
        if (cmd == "hostname" || cmd == "sensors") && args.iter().any(|a| !a.starts_with('-') || a == "-s" || a.starts_with("--set") || a == "-F" || a.starts_with("--file")) {
            problems.push("設定の変更".into());
        }
        if (cmd == "tail" || cmd == "upower") && args.iter().any(|a| a == "-f" || a == "-F" || a.starts_with("--follow") || a == "--monitor" || a == "-m" || (a.starts_with('-') && !a.starts_with("--") && a.contains('f') && cmd == "tail")) {
            problems.push("終わらない監視".into());
        }
        // 再帰 grep でホーム全体・/ ・/etc などを読むと ~/.ssh なども読まれる
        if cmd == "grep" && args.iter().any(|a| a == "-r" || a == "-R" || a.starts_with("--recursive") || a.starts_with("--dereference-recursive") || (a.starts_with('-') && !a.starts_with("--") && (a.contains('r') || a.contains('R')))) {
            let targets: Vec<&String> = args.iter().filter(|a| !a.starts_with('-')).skip(1).collect();
            let broad = targets.is_empty() || targets.iter().any(|t| covers_sensitive(t));
            if broad {
                problems.push("ホーム全体など機密フォルダを含む場所の再帰検索".into());
            }
        }
    } else {
        problems.push("許可リストにないコマンド".into());
    }
    for a in args {
        if a.starts_with('-') {
            continue;
        }
        // ワイルドカードつきのパス(~/.ss*/id* など)は展開後の中身が分からないので確認する
        if a.contains(['*', '?', '[']) && (a.contains('/') || a.starts_with('.') || a.starts_with('~')) {
            problems.push("ワイルドカードつきのパス".into());
            break;
        }
        if is_sensitive_path(&subst_home(a)) {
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
    if HIDDEN_RE.is_match(&command) {
        return Verdict { level: DENY.into(), reasons: vec!["見えない文字・表示を入れ替える文字を含む(確認画面の見た目と中身が違う可能性)".into()], command };
    }
    for (rx, why) in DENY_RE.iter() {
        if rx.is_match(&command) {
            return Verdict { level: DENY.into(), reasons: vec![(*why).into()], command };
        }
    }
    // v1.1: sudo/pkexec + 自分の部品の名前(相対パスでも)は自己改変として拒否。読み取りだけは除く
    {
        let has_root = command.split(|c: char| c.is_whitespace() || ";&|".contains(c)).any(|w| matches!(basename(w), "sudo" | "pkexec" | "su" | "doas"));
        if has_root && SELF_WORD_RE.is_match(&command) {
            let stripped = command.trim().replace("sudo -A ", "").replace("sudo ", "");
            let first = stripped.split_whitespace().next().unwrap_or("");
            if !(READONLY_CMDS.contains(basename(first)) && !WRITE_RE.is_match(&command) && !META_RE.is_match(&command)) {
                return Verdict {
                    level: DENY.into(),
                    reasons: vec!["アシスタント自身・システム保護領域の書き換え(提案→テスト→確認の手順でのみ変更できます)".into()],
                    command,
                };
            }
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
    // v1.1: HOME 以外の変数・バックスラッシュ・~user は、実際に何を指すか判定できないので確認する
    let mut opaque = vec![];
    if VAR_RE.find_iter(&command).any(|m| m.as_str() != "$HOME" && m.as_str() != "${HOME}") {
        opaque.push("変数を含む(中身が分からない)");
    }
    if command.contains('\\') {
        opaque.push("エスケープ文字を含む");
    }
    if plain.iter().any(|t| t.starts_with('~') && t.len() > 1 && !t.starts_with("~/")) {
        opaque.push("他のユーザーのホームを指す");
    }
    if !opaque.is_empty() {
        for o in opaque {
            reasons.push(o.into());
        }
        return Verdict { level: CONFIRM.into(), reasons, command };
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
