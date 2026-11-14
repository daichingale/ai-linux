"""コマンドの危険度判定。

方針:
  * 読み取り専用で、機密パスに触れない既知のコマンドだけ自動実行 (SAFE)
  * それ以外はすべて実行前にユーザー確認 (CONFIRM)
  * 取り返しのつかないものは確認しても実行しない (DENY)
未知のコマンドは「危険」側に倒す(許可リスト方式)。
"""
from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass, field

SAFE, CONFIRM, DENY = "safe", "confirm", "deny"

# 読み取り専用で、そのまま実行してよいコマンド (引数の検査は別途行う)
SAFE_COMMANDS = {
    "ls", "pwd", "whoami", "id", "date", "uptime", "uname", "hostname", "df", "du",
    "free", "lsblk", "lscpu", "lsusb", "lspci", "wc", "file", "stat", "which",
    "whereis", "lsb_release", "printenv", "ps", "sensors", "upower", "echo",
    "head", "tail", "cat", "grep", "find", "sort", "uniq", "basename", "dirname",
    "readlink", "realpath", "locale", "setxkbmap", "xrandr", "nproc", "arch",
}
# サブコマンドまで見て読み取り専用と言えるもの: コマンド -> 許可サブコマンド
SAFE_SUBCOMMANDS = {
    "ip": {"addr", "address", "a", "link", "route", "r", "-br", "-4", "-6", "-s"},
    "nmcli": {"general", "device", "connection", "radio", "-t", "-f", "-p"},  # 下で更に検査
    "timedatectl": {"status", "show"},
    "localectl": {"status"},
    "hostnamectl": {"status"},
    "flatpak": {"list", "info", "remotes", "search"},
    "dpkg": {"-l", "-s", "-L", "-S", "--list", "--status", "--get-selections"},
    "apt": {"list", "show", "search", "policy"},
    "apt-cache": {"show", "search", "policy", "depends", "rdepends"},
    "ollama": {"list", "ps", "show"},
    "systemctl": {"status", "is-active", "is-enabled", "list-units", "list-unit-files", "--failed"},
    "pactl": {"list", "info", "get-sink-volume", "get-sink-mute", "get-default-sink"},
    "xfconf-query": set(),   # 下で -l / -p (値の読み取り) のみ許可
    "gsettings": {"get", "list-keys", "list-schemas", "list-recursively"},
    "loginctl": {"list-sessions", "show-session", "list-users"},
    "git": {"status", "log", "diff", "branch", "show", "remote"},
    "python3": set(),  # 常に確認
}
# 読み取り系でも機密情報に触れるもの
SENSITIVE_PATTERNS = [
    r"(^|/)\.ssh(/|$)", r"(^|/)\.gnupg(/|$)", r"^/etc/shadow", r"^/etc/gshadow",
    r"^/etc/sudoers", r"(^|/)\.netrc$", r"(^|/)\.pgpass$", r"(^|/)id_(rsa|ed25519|ecdsa)",
    r"(^|/)\.mozilla/", r"(^|/)\.config/google-chrome", r"(^|/)\.config/chromium",
    r"(^|/)\.local/share/keyrings", r"(^|/)\.aws/", r"(^|/)\.kube/",
    r"(^|/)\.config/gh/", r"(^|/)\.docker/config\.json", r"^/etc/NetworkManager/system-connections",
    r"^/root(/|$)", r"(^|/)\.bash_history$", r"(^|/)Login Data$", r"(^|/)Cookies$",
    r"(^|/)\.env($|\.)", r"^/proc/[0-9]+/(environ|mem)", r"^/dev/(sd|nvme|mmcblk|vd)",
]
_SENS_RE = [re.compile(p) for p in SENSITIVE_PATTERNS]

# 実行そのものを拒否 (確認しても実行しない)
DENY_PATTERNS = [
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
_DENY_RE = [(re.compile(p), why) for p, why in DENY_PATTERNS]

# 確認が必要なコマンドのカテゴリ
RISK_CATEGORIES = [
    ("管理者権限", {"sudo", "pkexec", "su", "doas"}),
    ("削除・上書き", {"rm", "rmdir", "shred", "unlink", "mv", "cp", "dd", "truncate", "tee", "install", "ln", "rsync", "sed", "perl", "awk", "mkdir", "touch"}),
    ("パッケージ変更", {"apt", "apt-get", "dpkg", "flatpak", "snap", "pip", "pip3", "pipx", "npm", "gem", "cargo", "aptitude"}),
    ("ネットワーク", {"curl", "wget", "ssh", "scp", "sftp", "nc", "ncat", "telnet", "ftp", "ping", "traceroute", "nmap", "nmcli", "rsync", "git", "iwconfig", "ufw", "iptables", "nft", "wpa_cli"}),
    ("設定変更", {"xfconf-query", "gsettings", "dconf", "systemctl", "chmod", "chown", "chgrp", "timedatectl", "localectl", "hostnamectl", "setxkbmap", "pactl", "amixer", "xrandr", "update-alternatives", "crontab", "useradd", "usermod", "userdel", "passwd", "visudo", "mount", "umount", "modprobe", "sysctl"}),
    ("システム操作", {"shutdown", "reboot", "poweroff", "halt", "kill", "killall", "pkill", "init", "telinit", "loginctl", "xdg-open"}),
]
_META_RE = re.compile(r"[;&|<>`]|\$\(|\$\{|\n")


@dataclass
class Verdict:
    level: str
    reasons: list = field(default_factory=list)
    command: str = ""

    @property
    def needs_confirmation(self) -> bool:
        return self.level == CONFIRM

    def reason_text(self) -> str:
        return " / ".join(self.reasons)


def is_sensitive_path(path: str) -> bool:
    p = os.path.expanduser(path)
    try:
        p = os.path.realpath(p)
    except OSError:
        pass
    return any(r.search(p) for r in _SENS_RE) or any(r.search(os.path.expanduser(path)) for r in _SENS_RE)


def normalize_sudo(command: str) -> str:
    """sudo は GUI のパスワード入力(askpass)を使えるよう -A を付ける。表示も実行もこの文字列。"""
    return re.sub(r"(^|[;&|]\s*)sudo(\s+)(?!-A\b)", r"\1sudo -A\2", command.strip())


def _categories(tokens) -> list:
    found = []
    names = {os.path.basename(t) for t in tokens}
    for label, cmds in RISK_CATEGORIES:
        if names & cmds and label not in found:
            found.append(label)
    return found


def _check_safe_command(argv: list) -> list:
    """既知コマンドを読み取り専用として許可できるか。許可できない理由のリストを返す(空なら安全)。"""
    cmd = os.path.basename(argv[0])
    args = argv[1:]
    problems = []
    if cmd in SAFE_SUBCOMMANDS:
        allowed = SAFE_SUBCOMMANDS[cmd]
        if cmd == "xfconf-query":
            if any(a in ("-s", "--set", "-n", "--create", "-r", "--reset", "-t", "--type", "-T", "--toggle") for a in args):
                problems.append("設定を書き換える操作")
        elif cmd == "nmcli":
            words = [a for a in args if not a.startswith("-")]
            writes = {"up", "down", "connect", "disconnect", "add", "delete", "modify", "reload", "on", "off", "wifi", "monitor", "edit", "import", "clone"}
            # "device wifi list" は読み取り、それ以外の wifi 系は接続を伴う
            if any(w in writes for w in words) and words[:3] != ["device", "wifi", "list"]:
                problems.append("ネットワーク設定の変更・接続")
        elif cmd == "pactl":
            if not args or args[0] not in allowed:
                problems.append("音量などの設定変更")
        elif cmd == "systemctl":
            if not args or not any(a in allowed for a in args):
                problems.append("サービスの操作")
        elif cmd == "python3":
            problems.append("任意コードの実行")
        else:
            first = next((a for a in args if not a.startswith("--") or a in allowed), None)
            if first is None or (first not in allowed and not (cmd == "ip" and first.startswith("-"))):
                problems.append(f"{cmd} の読み取り専用でない可能性のある操作")
    elif cmd in SAFE_COMMANDS:
        if cmd == "find":
            bad = {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprintf", "-fls", "-fprint0"}
            if bad & set(args):
                problems.append("find による削除・コマンド実行・書き込み")
        if cmd in ("setxkbmap", "xrandr"):
            if cmd == "setxkbmap" and "-query" not in args:
                problems.append("キーボード設定の変更")
            if cmd == "xrandr" and not (set(args) <= {"--query", "-q", "--listmonitors", "--current"}):
                problems.append("ディスプレイ設定の変更")
        if cmd == "sort" and any(a in ("-o", "--output") for a in args):
            problems.append("ファイルへの書き込み")
    else:
        problems.append("許可リストにないコマンド")
    # 機密パス
    for a in args:
        if a.startswith("-"):
            continue
        if is_sensitive_path(a):
            problems.append("機密ファイルへのアクセス")
            break
    return problems


# アシスタント自身・システム保護領域。AIが run_command で書き換えることは確認しても許さない
# (変更は 提案 → サンドボックステスト → 差分つき確認 → 履歴 の正規ルートだけ)
PROTECTED_PATHS = [r"/usr/lib/ai-linux", r"/usr/local/bin/ai-", r"/etc/systemd/(system|user)/ai-linux", r"/etc/sudoers", r"/var/lib/ai-linux",
                   r"/usr/share/keyrings/ai-linux", r"ai-assistant/(skills|approved|changes|proposals|evolution|macros)", r"/etc/grub\.d", r"/boot/"]
_PROT_RE = re.compile("|".join(PROTECTED_PATHS))
_READONLY_CMDS = {"ls", "cat", "head", "tail", "grep", "stat", "file", "wc", "less", "diff", "find", "readlink", "realpath", "sha256sum", "md5sum"}


def _touches_protected(command: str) -> bool:
    if not _PROT_RE.search(command):
        return False
    first = re.split(r"\s+", command.strip().replace("sudo -A ", "").replace("sudo ", ""), maxsplit=1)[0]
    if os.path.basename(first) in _READONLY_CMDS and not re.search(r"(^|[^<])>|\b-delete\b|-exec", command):
        return False
    return True


def classify(command: str) -> Verdict:
    """シェルコマンド文字列の危険度を判定する。"""
    command = normalize_sudo(command)
    v = Verdict(SAFE, [], command)
    if not command:
        return Verdict(DENY, ["空のコマンド"], command)
    for rx, why in _DENY_RE:
        if rx.search(command):
            return Verdict(DENY, [why], command)
    if _touches_protected(command):
        return Verdict(DENY, ["アシスタント自身・システム保護領域の書き換え(提案→テスト→確認の手順でのみ変更できます)"], command)
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        tokens = list(lex)
    except ValueError:
        return Verdict(CONFIRM, ["コマンドを解析できない"], command)
    plain_tokens = [t for t in tokens if not re.fullmatch(r"[;&|<>()]+", t)]
    if not plain_tokens:
        return Verdict(CONFIRM, ["コマンドを解析できない"], command)

    reasons = _categories(plain_tokens)
    if _META_RE.search(command) or any(re.fullmatch(r"[;&|<>()]+", t) for t in tokens):
        if re.search(r"(^|[^<])>|>>", command) and "削除・上書き" not in reasons:
            reasons.append("削除・上書き")  # リダイレクト
        reasons.append("複数コマンド・リダイレクトを含む")
        return Verdict(CONFIRM, reasons or ["複合コマンド"], command)

    problems = _check_safe_command(plain_tokens)
    if problems:
        for p in problems:
            if p not in reasons:
                reasons.append(p)
        return Verdict(CONFIRM, reasons, command)
    if reasons:  # 安全リストにあるが危険カテゴリ(例: nmcli 読み取りのネットワーク扱いは除外)
        # 読み取り専用と検査済みなのでカテゴリ判定だけでは止めない
        pass
    return v
