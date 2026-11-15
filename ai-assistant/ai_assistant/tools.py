"""AIが使えるツール。安全度は safety.classify と各ツールの定義で決まる。

  読み取り専用 (find_files / list_dir / read_file / system_info / get_setting / open_app)
      -> 自動実行 (機密パスは確認)
  それ以外 (set_setting / run_command / open_url など)
      -> 実行前に必ず確認ダイアログ。正確なコマンドを表示する。
  DENY に該当するもの -> 確認なしで拒否
"""
from __future__ import annotations

import fnmatch
import glob
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from typing import Callable, Optional

from . import audit
from .safety import CONFIRM, DENY, SAFE, Verdict, classify, is_sensitive_path, normalize_sudo

MAX_OUT = 4000
CMD_TIMEOUT = 60

TOOLS_SPEC = [
    {"type": "function", "function": {
        "name": "find_files", "description": "ファイル名でファイルを探す(読み取り専用)。部分一致、大文字小文字は区別しない。",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "ファイル名の一部。例: 履歴書, report, *.pdf"},
            "directory": {"type": "string", "description": "探す場所。省略するとホームディレクトリ"}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "list_dir", "description": "フォルダの中身を一覧する(読み取り専用)。",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "read_file", "description": "テキストファイルの先頭を読む(読み取り専用)。",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "system_info", "description": "OS・メモリ・ディスク・稼働時間などPCの状態を調べる(読み取り専用)。",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "get_setting", "description": "設定の現在値を読む。name は volume, brightness, wifi, theme, timezone, keyboard, display, network, locale のどれか。",
        "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}}},
    {"type": "function", "function": {
        "name": "set_setting", "description": "設定を変更する(必ずユーザー確認が出る。あとで元に戻せる)。name: volume(0-100,+10/-10) mute(on/off) brightness(1-100) dark_mode(on/off) scaling(100-200) font_size(8-24) night_light(off/weak/medium/strong) wifi(on/off) bluetooth(on/off) resolution(1920x1080) keyboard(jp/us) ime(on/off) screen_off(分) sleep_after(分) timezone(Asia/Tokyo) output(speaker/headphone/hdmi) default_browser(firefox)。",
        "parameters": {"type": "object", "properties": {"name": {"type": "string"}, "value": {"type": "string"}}, "required": ["name", "value"]}}},
    {"type": "function", "function": {
        "name": "open_app", "description": "アプリを起動する。例: firefox, ファイルマネージャー, ターミナル。",
        "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}}},
    {"type": "function", "function": {
        "name": "convert_media", "description": "動画・音声の変換、音声の抽出、切り取り。元ファイルは上書きせず、同じフォルダに新しいファイルを作る。必ずユーザー確認が出る。action: convert_video / convert_audio / extract_audio / trim。format: mp4,webm,mkv,mov または mp3,wav,ogg,flac,m4a。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "入力ファイルの場所"},
            "action": {"type": "string"},
            "format": {"type": "string"},
            "start": {"type": "string", "description": "切り取り開始(秒または HH:MM:SS)"},
            "duration": {"type": "string", "description": "切り取りの長さ"}},
            "required": ["path", "action"]}}},
    {"type": "function", "function": {
        "name": "open_file", "description": "ファイルやフォルダを標準のアプリで開く(例: PDF、画像、フォルダ)。実行ファイルやスクリプトは確認が出る。",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "open_url", "description": "ブラウザでURLを開く(通信を伴うので確認が出る)。",
        "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "wifi_list", "description": "近くのWi-Fiネットワークを一覧する(読み取り専用)。",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "search_apps", "description": "Flathub でアプリを検索する(読み取り専用、ネット接続が必要)。結果のアプリID(例 org.videolan.VLC)を install_app に渡す。",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "install_app", "description": "Flatpak でアプリをインストールする(必ず確認が出る)。app_id は search_apps で調べたID。",
        "parameters": {"type": "object", "properties": {"app_id": {"type": "string"}}, "required": ["app_id"]}}},
    {"type": "function", "function": {
        "name": "run_command", "description": "シェルコマンドを実行する。読み取り専用のものは自動実行、それ以外(削除・sudo・インストール・設定変更・通信)は必ずユーザー確認が出る。",
        "parameters": {"type": "object", "properties": {
            "command": {"type": "string"}, "reason": {"type": "string", "description": "何のために実行するか(ユーザーに表示される)"}},
            "required": ["command"]}}},
]

# set_setting の許可リスト: name -> (値の検証, コマンド生成)
def _vol(v):
    n = int(re.sub(r"[^0-9]", "", v))
    if not 0 <= n <= 100:
        raise ValueError("volume は 0〜100")
    return ["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{n}%"]

def _bright(v):
    n = int(re.sub(r"[^0-9]", "", v))
    if not 1 <= n <= 100:
        raise ValueError("brightness は 1〜100")
    return ["brightnessctl", "set", f"{n}%"]


def _primary_output():
    out = subprocess.run(["xrandr", "--query"], capture_output=True, text=True).stdout
    names = [l.split()[0] for l in out.splitlines() if " connected" in l]
    prim = [l.split()[0] for l in out.splitlines() if " connected primary" in l]
    if not (prim or names):
        raise ValueError("ディスプレイが見つかりません")
    return (prim or names)[0]


def _res(v):
    if not re.fullmatch(r"\d{3,5}x\d{3,5}", v):
        raise ValueError("解像度は 1920x1080 の形式")
    return ["xrandr", "--output", _primary_output(), "--mode", v]


SET_SETTINGS: dict = {
    "brightness": _bright,
    "wifi": lambda v: ["nmcli", "radio", "wifi", {"on": "on", "off": "off"}[v.lower()]],
    "resolution": _res,
    "volume": _vol,
    "mute": lambda v: ["pactl", "set-sink-mute", "@DEFAULT_SINK@", {"on": "1", "off": "0", "1": "1", "0": "0"}[v.lower()]],
    "theme": lambda v: (_ for _ in ()).throw(ValueError("テーマ名が不正")) if not re.fullmatch(r"[\w .+-]{1,40}", v) else
             ["xfconf-query", "-c", "xsettings", "-p", "/Net/ThemeName", "-s", v],
    "timezone": lambda v: (_ for _ in ()).throw(ValueError("タイムゾーン名が不正")) if not re.fullmatch(r"[A-Za-z_]+(/[A-Za-z_+-]+){0,2}", v) else
                ["sudo", "-A", "timedatectl", "set-timezone", v],
    "keyboard": lambda v: (_ for _ in ()).throw(ValueError("レイアウト名が不正")) if not re.fullmatch(r"[a-z]{2,8}", v) else
                ["setxkbmap", v],
}
GET_SETTINGS: dict = {
    "brightness": ["brightnessctl", "-m", "info"],
    "wifi": ["nmcli", "radio", "wifi"],
    "volume": ["pactl", "get-sink-volume", "@DEFAULT_SINK@"],
    "theme": ["xfconf-query", "-c", "xsettings", "-p", "/Net/ThemeName"],
    "timezone": ["timedatectl", "show", "-p", "Timezone", "--value"],
    "keyboard": ["setxkbmap", "-query"],
    "display": ["xrandr", "--query"],
    "network": ["nmcli", "-t", "general", "status"],
    "locale": ["locale"],
}


from .request import Request  # noqa: E402


Confirm = Callable[[Request], bool]


def _trunc(s: str, n: int = MAX_OUT) -> str:
    return s if len(s) <= n else s[:n] + f"\n...(以降 {len(s) - n} 文字を省略)"


def _sh_quote(argv):
    import shlex
    return " ".join(shlex.quote(a) for a in argv)


def run_shell(command: str) -> str:
    env = dict(os.environ)
    env.setdefault("SUDO_ASKPASS", "/usr/lib/ai-linux/askpass")
    try:
        p = subprocess.run(["bash", "-c", command], capture_output=True, text=True, timeout=CMD_TIMEOUT,
                           stdin=subprocess.DEVNULL, env=env)
    except subprocess.TimeoutExpired:
        return f"タイムアウト({CMD_TIMEOUT}秒)"
    out = (p.stdout or "") + (("\n[stderr]\n" + p.stderr) if p.stderr.strip() else "")
    return _trunc(f"[終了コード {p.returncode}]\n{out}".strip())


def _gate(tool: str, verdict: Verdict, confirm: Confirm, why: str = "") -> Optional[str]:
    """実行してよければ None、拒否ならその理由を返す。監査ログも書く。"""
    if verdict.level == DENY:
        audit.log("deny", tool=tool, command=verdict.command, reasons=verdict.reasons)
        return f"拒否: 安全のため実行できません ({verdict.reason_text()})"
    if verdict.level == CONFIRM:
        ok = confirm(Request(tool, verdict.command, verdict.reasons, why))
        audit.log("confirm", tool=tool, command=verdict.command, reasons=verdict.reasons,
                  decision="approved" if ok else "denied")
        if not ok:
            return "【拒否】ユーザーが実行を拒否したので、操作は一切行われていません。「実行しました」「削除しました」などと答えず、実行されなかったと正直に伝えてください。"
        return None
    audit.log("auto", tool=tool, command=verdict.command)
    return None


# ---- 読み取り専用ツール ------------------------------------------------------
def find_files(query: str, directory: str = "~", max_results: int = 30) -> str:
    root = os.path.expanduser(directory or "~")
    if not os.path.isdir(root):
        return f"フォルダがありません: {root}"
    pat = query if any(c in query for c in "*?[") else f"*{query}*"
    hits, deadline = [], time.time() + 8
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if not d.startswith(".") and not is_sensitive_path(os.path.join(dp, d))]
        for fn in fns:
            if fnmatch.fnmatch(fn.lower(), pat.lower()):
                hits.append(os.path.join(dp, fn))
        if len(hits) >= max_results or time.time() > deadline:
            break
    return "\n".join(hits[:max_results]) or "見つかりませんでした"


def list_dir(path: str) -> str:
    p = os.path.expanduser(path)
    if not os.path.isdir(p):
        return f"フォルダがありません: {p}"
    items = sorted(os.listdir(p))[:200]
    return "\n".join(i + ("/" if os.path.isdir(os.path.join(p, i)) else "") for i in items) or "(空)"


def read_file(path: str, max_bytes: int = 8000) -> str:
    p = os.path.expanduser(path)
    if not os.path.isfile(p):
        return f"ファイルがありません: {p}"
    with open(p, "rb") as f:
        data = f.read(max_bytes)
    if b"\0" in data:
        return "バイナリファイルのため表示できません"
    return data.decode("utf-8", "replace")


def system_info() -> str:
    lines = []
    try:
        osr = dict(l.strip().split("=", 1) for l in open("/etc/os-release") if "=" in l)
        lines.append("OS: " + osr.get("PRETTY_NAME", "").strip('"'))
    except OSError:
        pass
    lines.append("カーネル: " + os.uname().release)
    try:
        mi = {l.split(":")[0]: int(l.split()[1]) for l in open("/proc/meminfo")}
        lines.append(f"メモリ: 合計 {mi['MemTotal']/2**20:.1f} GB / 空き(利用可能) {mi['MemAvailable']/2**20:.1f} GB")
    except (OSError, KeyError):
        pass
    du = shutil.disk_usage("/")
    lines.append(f"ディスク(/): 合計 {du.total//2**30} GB / 空き {du.free//2**30} GB")
    lines.append(f"CPUコア数: {os.cpu_count()}")
    try:
        up = float(open("/proc/uptime").read().split()[0])
        lines.append(f"稼働時間: {int(up//3600)}時間{int(up%3600//60)}分")
    except OSError:
        pass
    return "\n".join(lines)


def _find_desktop(name: str) -> Optional[str]:
    aliases = {"ブラウザ": "firefox", "ウェブブラウザ": "firefox", "ターミナル": "terminal", "端末": "terminal",
               "ファイルマネージャー": "thunar", "ファイル": "thunar", "設定": "settings", "テキストエディタ": "mousepad",
               "エディタ": "mousepad", "電卓": "calc", "ソフトウェア": "flatpak"}
    n = aliases.get(name.strip(), name.strip()).lower()
    best = None
    for f in glob.glob("/usr/share/applications/*.desktop") + glob.glob(os.path.expanduser("~/.local/share/applications/*.desktop")) \
            + glob.glob("/var/lib/flatpak/exports/share/applications/*.desktop"):
        base = os.path.basename(f)[:-8]
        try:
            txt = open(f, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        if re.search(r"^NoDisplay=true", txt, re.M):
            continue
        m = re.search(r"^Name(?:\[ja\])?=(.*)$", txt, re.M)
        names = " ".join(x.lower() for x in re.findall(r"^Name(?:\[\w+\])?=(.*)$", txt, re.M))
        if n == base.lower() or n in base.lower() or n in names:
            if best is None or len(base) < len(os.path.basename(best)):
                best = f
    return best


def open_app(name: str) -> str:
    f = _find_desktop(name)
    if not f:
        return f"アプリ「{name}」が見つかりません"
    app_id = os.path.basename(f)
    subprocess.Popen(["gtk-launch", app_id], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    return f"{app_id} を起動しました"


EXEC_EXT = (".sh", ".desktop", ".run", ".appimage", ".bin", ".py", ".jar", ".bat", ".exe")


def open_file(path: str) -> str:
    p = os.path.expanduser(path)
    if not os.path.exists(p):
        return f"見つかりません: {p}"
    subprocess.Popen(["xdg-open", p], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    return f"開きました: {p}"


FLATHUB_REMOTE = "flatpak remote-add --user --if-not-exists flathub /usr/share/ai-linux/flathub.flatpakrepo"


# ---- ディスパッチ -----------------------------------------------------------
def execute(name: str, args: dict, confirm: Confirm) -> str:
    """ツール呼び出しを安全確認つきで実行して結果文字列を返す。"""
    args = args or {}
    try:
        if name == "find_files":
            d = args.get("directory") or "~"
            err = _gate(name, Verdict(CONFIRM if is_sensitive_path(d) else SAFE, ["機密フォルダの検索"], f"find_files {args}"), confirm)
            return err or find_files(args["query"], d)
        if name == "list_dir":
            p = args["path"]
            err = _gate(name, Verdict(CONFIRM if is_sensitive_path(p) else SAFE, ["機密フォルダの閲覧"], f"ls {p}"), confirm)
            return err or list_dir(p)
        if name == "read_file":
            p = args["path"]
            err = _gate(name, Verdict(CONFIRM if is_sensitive_path(p) else SAFE, ["機密ファイルの読み取り"], f"cat {p}"), confirm)
            return err or read_file(p)
        if name == "system_info":
            audit.log("auto", tool=name)
            return system_info()
        if name == "get_setting":
            argv = GET_SETTINGS.get(args.get("name", ""))
            if not argv:
                return "未対応の設定です。対応: " + ", ".join(GET_SETTINGS)
            audit.log("auto", tool=name, command=_sh_quote(argv))
            return run_shell(_sh_quote(argv))
        if name == "set_setting":
            key, val = args.get("name", ""), str(args.get("value", ""))
            from . import settings_actions as _sa, settings_flow
            if key in _sa.REGISTRY:  # 新しい許可リスト(before→after 表示・履歴・元に戻す つき)
                return settings_flow.change([(key, val)], confirm)
            if key not in SET_SETTINGS:
                return "未対応の設定です。対応: " + ", ".join(SET_SETTINGS)
            try:
                argv = SET_SETTINGS[key](val)
            except (ValueError, KeyError) as e:
                return f"値が不正です: {e}"
            cmd = _sh_quote(argv)
            err = _gate(name, Verdict(CONFIRM, ["設定変更"] + (["管理者権限"] if argv[0] == "sudo" else []), cmd), confirm)
            return err or run_shell(cmd)
        if name == "open_app":
            audit.log("auto", tool=name, command=args.get("name"))
            return open_app(args["name"])
        if name == "convert_media":
            from . import media_flow
            item = {"action": args.get("action") or "", "path": args.get("path") or "",
                    "format": args.get("format") or "", "start": args.get("start") or "",
                    "duration": args.get("duration") or ""}
            return media_flow.convert([item], confirm)
        if name == "open_file":
            p = os.path.expanduser(args["path"])
            risky = (os.path.isfile(p) and os.access(p, os.X_OK)) or p.lower().endswith(EXEC_EXT) or is_sensitive_path(p)
            err = _gate(name, Verdict(CONFIRM if risky else SAFE, ["実行ファイル/スクリプト/機密ファイルを開く"], f"xdg-open {p}"), confirm)
            return err or open_file(p)
        if name == "open_url":
            u = args["url"]
            if not re.fullmatch(r"https?://[^\s'\"`;|&<>]+", u):
                return "URLは http(s):// で始まる形式にしてください"
            err = _gate(name, Verdict(CONFIRM, ["ネットワーク"], f"xdg-open '{u}'"), confirm)
            return err or run_shell(f"xdg-open '{u}'")
        if name == "wifi_list":
            audit.log("auto", tool=name)
            return run_shell("nmcli -t -f SSID,SIGNAL,SECURITY device wifi list")
        if name == "search_apps":
            q = args["query"]
            if not re.fullmatch(r"[\w .+-]{1,60}", q):
                return "検索語が不正です"
            audit.log("auto", tool=name, command=f"flatpak search {q}")
            out = run_shell(f"flatpak search --columns=application,name {_sh_quote([q])}")
            if "エラー" in out or "error" in out.lower() or "[終了コード 0]" not in out:
                out += "\n(Flathub に接続できない場合はネット接続を確認してください)"
            return out
        if name == "install_app":
            aid = args.get("app_id", "")
            if not re.fullmatch(r"[A-Za-z0-9_]+(\.[A-Za-z0-9_-]+){2,}", aid):
                return "app_id は org.videolan.VLC のような形式です。先に search_apps で調べてください。"
            cmd = f"{FLATHUB_REMOTE} && flatpak install --user -y --noninteractive flathub {aid}"
            err = _gate(name, Verdict(CONFIRM, ["パッケージ変更", "ネットワーク"], cmd), confirm)
            return err or run_shell(cmd)
        if name == "run_command":
            v = classify(args["command"])
            err = _gate(name, v, confirm, args.get("reason", ""))
            return err or run_shell(v.command)
        return f"不明なツール: {name}"
    except KeyError as e:
        return f"引数が足りません: {e}"
    except Exception as e:  # noqa: BLE001 - モデルにエラーを返して続行させる
        audit.log("error", tool=name, error=str(e))
        return f"エラー: {e}"
