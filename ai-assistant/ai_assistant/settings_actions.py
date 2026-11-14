"""設定変更の許可リスト(構造化アクション)。自由なシェルは使わない。

各アクションは  get()  = 今の値 / normalize(value, cur) = 検証と正規化 / cmds(value) = 実行する argv のリスト
を持つ。変更は「before → after」を確認ダイアログに出し、実行前の値から元に戻すコマンド(undo)を作って記録する。
cmds(None) は「未設定に戻す」(xfconf のプロパティ削除など)。
コマンドの先頭が "@pref" のものは、このアシスタント自身のユーザー設定ファイルへの書き込み(子プロセスなし)。
"""
from __future__ import annotations

import json
import os
import re
import shlex
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from . import appearance, fontconf, proc

ROOT_HELPER = "/usr/lib/ai-linux/root-helper"
PREF_PATH = os.environ.get("AI_ASSISTANT_PREFS", os.path.expanduser("~/.config/ai-assistant/prefs.json"))


# ---- ユーザー設定ファイル(プレーンJSON。見て・消せる) ---------------------------
def load_prefs(path: Optional[str] = None) -> dict:
    try:
        with open(path or PREF_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_pref(key: str, value, path: Optional[str] = None) -> None:
    path = path or PREF_PATH
    d = load_prefs(path)
    if value is None:
        d.pop(key, None)
    else:
        d[key] = value
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(path + ".tmp", path)


class SettingError(ValueError):
    pass


@dataclass
class Action:
    key: str
    label: str
    hint: str                                   # 値の形式(LLMとヘルプ用)
    get: Callable[[], Optional[str]]
    normalize: Callable[[str, Optional[str]], str]
    cmds: Callable[[Optional[str]], List[List[str]]]
    unit: str = ""
    root: bool = False
    relative: bool = False                      # +10 / -10 のような相対指定を受け付ける
    secret: bool = False                        # 値を画面・ログに出さない(パスワード等)
    show: Optional[Callable[[Optional[str]], str]] = None

    def fmt(self, v: Optional[str]) -> str:
        if v is None:
            return "(未設定)"
        if self.secret:
            return "●●●●"
        if self.show:
            return self.show(v)
        return {"on": "オン", "off": "オフ"}.get(v, f"{v}{self.unit}")


# ---- ヘルパー ---------------------------------------------------------------
def _int(v: str, lo: int, hi: int, name: str) -> int:
    m = re.fullmatch(r"\s*([+-]?\d+)\s*%?\s*", str(v))
    if not m:
        raise SettingError(f"{name}は数字で指定してください(例: 30)")
    n = int(m.group(1))
    if not lo <= n <= hi:
        raise SettingError(f"{name}は {lo}〜{hi} の範囲です")
    return n


def _rel_int(v: str, cur: Optional[str], lo: int, hi: int, name: str) -> str:
    s = str(v).strip()
    if re.fullmatch(r"[+-]\d+%?", s):  # 相対指定
        if cur is None or not re.search(r"\d+", cur):
            raise SettingError(f"現在の{name}が分からないので相対指定はできません")
        n = max(lo, min(hi, int(re.search(r"\d+", cur).group()) + int(s.rstrip("%"))))
        return str(n)
    return str(_int(s, lo, hi, name))


def _onoff(v: str) -> str:
    s = str(v).strip().lower()
    if s in ("on", "1", "true", "yes", "オン", "入", "有効"):
        return "on"
    if s in ("off", "0", "false", "no", "オフ", "切", "無効"):
        return "off"
    raise SettingError("on か off で指定してください")


def xf_get(channel: str, prop: str) -> Optional[str]:
    return proc.out(["xfconf-query", "-c", channel, "-p", prop])


def xf_cmds(channel: str, prop: str, typ: str, value: Optional[str]) -> List[List[str]]:
    if value is None:
        return [["xfconf-query", "-c", channel, "-p", prop, "-r"]]
    return [["xfconf-query", "-c", channel, "-p", prop, "-n", "-t", typ, "-s", str(value)]]


# ---- 明るさ・音量 ------------------------------------------------------------
def _get_brightness():
    o = proc.out(["brightnessctl", "-m", "info"])
    m = re.search(r",(\d+)%", o or "")
    return m.group(1) if m else None


def _get_volume():
    o = proc.out(["pactl", "get-sink-volume", "@DEFAULT_SINK@"])
    m = re.search(r"(\d+)%", o or "")
    return m.group(1) if m else None


def _get_mute():
    o = proc.out(["pactl", "get-sink-mute", "@DEFAULT_SINK@"])
    return None if o is None else ("on" if "yes" in o.lower() or "はい" in o else "off")


def _sinks() -> List[tuple]:
    o = proc.out(["pactl", "list", "short", "sinks"]) or ""
    return [(l.split("\t")[1], l) for l in o.splitlines() if "\t" in l]


def _norm_output(v: str, cur) -> str:
    v = v.strip()
    sinks = [n for n, _ in _sinks()]
    if v in sinks:
        return v
    low = v.lower()
    alias = {"スピーカー": "speaker", "ヘッドホン": "headphone", "ヘッドフォン": "headphone", "イヤホン": "headphone",
             "ヘッドセット": "headset", "hdmi": "hdmi", "bluetooth": "bluez", "ブルートゥース": "bluez"}
    low = alias.get(low, low)
    hits = [n for n in sinks if low in n.lower()]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise SettingError("その出力デバイスが見つかりません。候補: " + (", ".join(sinks) or "なし"))
    raise SettingError("候補が複数あります: " + ", ".join(hits))


# ---- ディスプレイ -------------------------------------------------------------
def _xrandr_out():
    o = proc.out(["xrandr", "--query"]) or ""
    prim = [l.split()[0] for l in o.splitlines() if " connected primary" in l]
    names = [l.split()[0] for l in o.splitlines() if " connected" in l]
    return o, (prim or names or [None])[0]


def _get_resolution():
    o, name = _xrandr_out()
    m = re.search(r"^\s+(\d+x\d+)\s+.*\*", o, re.M)
    return m.group(1) if m else None


def _norm_res(v, cur):
    v = v.strip().lower().replace("×", "x")
    if not re.fullmatch(r"\d{3,5}x\d{3,5}", v):
        raise SettingError("解像度は 1920x1080 の形式です")
    o, name = _xrandr_out()
    if o and not re.search(rf"^\s+{v}\s", o, re.M):
        raise SettingError(f"この画面は {v} に対応していません")
    return v


def _cmds_res(v):
    _, name = _xrandr_out()
    if not name:
        raise SettingError("ディスプレイが見つかりません")
    return [["xrandr", "--output", name, "--mode", v]]


NIGHT = {"off": "1.0:1.0:1.0", "weak": "1.0:0.92:0.82", "medium": "1.0:0.85:0.7", "strong": "1.0:0.78:0.58"}


def _get_night():
    o = proc.out(["xrandr", "--verbose"]) or ""
    m = re.search(r"Gamma:\s*([\d.]+):([\d.]+):([\d.]+)", o)
    if not m:
        return None
    g = ":".join(f"{float(x):.2f}" for x in m.groups())
    for k, val in NIGHT.items():
        if g == ":".join(f"{float(x):.2f}" for x in val.split(":")):
            return k
    return "custom:" + g


def _norm_night(v, cur):
    s = v.strip().lower()
    s = {"on": "medium", "オン": "medium", "強": "strong", "強く": "strong", "弱": "weak", "弱く": "weak", "オフ": "off"}.get(s, s)
    if s in NIGHT or re.fullmatch(r"custom:[\d.]+:[\d.]+:[\d.]+", s):
        return s
    raise SettingError("ナイトライトは off / weak / medium / strong のどれかです")


def _cmds_night(v):
    _, name = _xrandr_out()
    if not name:
        raise SettingError("ディスプレイが見つかりません")
    g = v.split("custom:")[1] if v and v.startswith("custom:") else NIGHT.get(v or "off", NIGHT["off"])
    return [["xrandr", "--output", name, "--gamma", g]]


# ---- 見た目 -------------------------------------------------------------------
def _get_dark():
    t = xf_get("xsettings", "/Net/ThemeName")
    return None if t is None else ("on" if "dark" in t.lower() else "off")


def _norm_scale(v, cur):
    n = _int(v.replace("倍", ""), 75, 300, "拡大率") if "." not in v else int(float(v) * 100)
    return str(n)


def _get_scale():
    d = xf_get("xsettings", "/Xft/DPI")
    return str(round(int(d) * 100 / 96)) if d and d.isdigit() else "100"


def _cmds_scale(v):
    pct = int(v or 100)
    dpi = round(96 * pct / 100)
    cursor = 24 if pct < 125 else (32 if pct < 175 else 48)
    return (xf_cmds("xsettings", "/Xft/DPI", "int", str(dpi)) + xf_cmds("xsettings", "/Gtk/CursorThemeSize", "int", str(cursor)))


def _get_font():
    f = xf_get("xsettings", "/Gtk/FontName")
    m = re.search(r"(\d+)\s*$", f or "")
    return m.group(1) if m else None


def _get_family():
    fam, _ = fontconf.split_font(xf_get("xsettings", "/Gtk/FontName"))
    return fam


def _get_mono():
    fam, _ = fontconf.split_font(xf_get("xsettings", "/Gtk/MonospaceFontName"))
    return fam


def _cur_ui_font():
    """(書体, サイズ): 設定が無ければ既定。"""
    fam, size = fontconf.split_font(xf_get("xsettings", "/Gtk/FontName"))
    return fam or fontconf.DEFAULT_SANS, size or fontconf.DEFAULT_SIZE


def _cur_mono_font():
    fam, size = fontconf.split_font(xf_get("xsettings", "/Gtk/MonospaceFontName"))
    return fam or fontconf.DEFAULT_MONO, size or _cur_ui_font()[1]


def _fontconf_cmd():
    return [["@fontconf"]]


def _cmds_font(v):
    """文字サイズ: 書体は今のまま、UIと等幅の両方のサイズを変える。"""
    fam, _ = _cur_ui_font()
    mono, _ = _cur_mono_font()
    return (xf_cmds("xsettings", "/Gtk/FontName", "string", f"{fam} {v}")
            + xf_cmds("xsettings", "/Gtk/MonospaceFontName", "string", f"{mono} {v}"))


def _norm_family(v, cur):
    c = fontconf.canon_sans(v)
    if not c:
        raise SettingError("フォントは " + " / ".join(fontconf.SANS) + " のどちらかです(例: BIZ UD, Noto)")
    return c


def _cmds_family(v):
    """画面の書体(UI)を変える。等幅は対になる書体に、fontconfig の利用者設定も更新する。"""
    if not v:
        return [["@pref", "set", "font_family", ""], ["@pref", "set", "mono_font", ""]] + _fontconf_cmd() + \
            xf_cmds("xsettings", "/Gtk/FontName", "string", None) + xf_cmds("xsettings", "/Gtk/MonospaceFontName", "string", None)
    _, size = _cur_ui_font()
    mono = fontconf.SANS[v]
    # fontconfig を先に書く: xfconf の変更で動作中のアプリが書体を引き直す時点で、設定が新しくなっているように
    return ([["@pref", "set", "font_family", v], ["@pref", "set", "mono_font", mono]] + _fontconf_cmd()
            + xf_cmds("xsettings", "/Gtk/FontName", "string", f"{v} {size}")
            + xf_cmds("xsettings", "/Gtk/MonospaceFontName", "string", f"{mono} {size}"))


def _norm_mono(v, cur):
    c = fontconf.canon_mono(v)
    if not c:
        raise SettingError("等幅フォントは " + " / ".join(fontconf.MONO) + " のどれかです")
    return c


def _cmds_mono(v):
    if not v:
        return [["@pref", "set", "mono_font", ""]] + _fontconf_cmd() + xf_cmds("xsettings", "/Gtk/MonospaceFontName", "string", None)
    _, size = _cur_mono_font()
    return [["@pref", "set", "mono_font", v]] + _fontconf_cmd() + xf_cmds("xsettings", "/Gtk/MonospaceFontName", "string", f"{v} {size}")


# ---- ネットワーク・Bluetooth -----------------------------------------------------
def _get_wifi():
    o = proc.out(["nmcli", "radio", "wifi"])
    return None if o is None else ("on" if o.strip() == "enabled" else "off")


def _active_wifi():
    o = proc.out(["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show", "--active"]) or ""
    for l in o.splitlines():
        n, _, t = l.rpartition(":")
        if t in ("802-11-wireless", "wifi"):
            return n
    return None


def _norm_wifi_connect(v, cur):
    ssid, _, pw = v.partition("\t")
    if not ssid.strip() or len(ssid) > 32 or "\n" in ssid:
        raise SettingError("SSID が不正です")
    if pw and not 8 <= len(pw) <= 63:
        raise SettingError("Wi-Fi のパスワードは 8〜63 文字です")
    return ssid.strip() + ("\t" + pw if pw else "")


def _cmds_wifi_connect(v):
    if v is None:
        return []
    ssid, _, pw = v.partition("\t")
    return [["nmcli", "device", "wifi", "connect", ssid] + (["password", pw] if pw else [])]


def _cmds_wifi_back(v):  # undo 用: 元の接続に戻す
    return [["nmcli", "connection", "up", "id", v]] if v else []


def _get_bt():
    o = proc.out(["rfkill", "list", "bluetooth"])
    if not o:
        return None
    return "off" if re.search(r"Soft blocked:\s*yes", o) else "on"


# ---- キーボード・日本語入力 -------------------------------------------------------
def _get_kbd():
    o = proc.out(["setxkbmap", "-query"]) or ""
    m = re.search(r"layout:\s*(\w+)", o)
    return m.group(1) if m else None


def _norm_kbd(v, cur):
    s = v.strip().lower()
    s = {"日本語": "jp", "日本語106": "jp", "106": "jp", "jp106": "jp", "英語": "us", "英語配列": "us", "101": "us", "104": "us"}.get(s, s)
    if s not in ("jp", "us"):
        raise SettingError("キーボードは jp(日本語106) か us(英語) です")
    return s


def _get_ime():
    o = proc.out(["fcitx5-remote"])
    return {"1": "off", "2": "on"}.get((o or "").strip())


# ---- 電源 ------------------------------------------------------------------------
PM = "xfce4-power-manager"


def _get_screen_off():
    v = xf_get(PM, "/xfce4-power-manager/dpms-on-ac-off")
    return v


def _cmds_screen_off(v):
    if v is None:
        return xf_cmds(PM, "/xfce4-power-manager/dpms-on-ac-off", "uint", None) + xf_cmds(PM, "/xfce4-power-manager/dpms-on-battery-off", "uint", None)
    return (xf_cmds(PM, "/xfce4-power-manager/dpms-enabled", "bool", "true")
            + xf_cmds(PM, "/xfce4-power-manager/dpms-on-ac-sleep", "uint", str(max(0, int(v) - 1)))
            + xf_cmds(PM, "/xfce4-power-manager/dpms-on-ac-off", "uint", v)
            + xf_cmds(PM, "/xfce4-power-manager/dpms-on-battery-sleep", "uint", str(max(0, int(v) - 1)))
            + xf_cmds(PM, "/xfce4-power-manager/dpms-on-battery-off", "uint", v))


def _get_sleep():
    return xf_get(PM, "/xfce4-power-manager/inactivity-on-ac")


def _cmds_sleep(v):
    if v is None:
        return xf_cmds(PM, "/xfce4-power-manager/inactivity-on-ac", "uint", None) + xf_cmds(PM, "/xfce4-power-manager/inactivity-on-battery", "uint", None)
    n = "14" if v == "0" else v  # Xfce では 14 が「しない」
    return (xf_cmds(PM, "/xfce4-power-manager/inactivity-on-ac", "uint", n)
            + xf_cmds(PM, "/xfce4-power-manager/inactivity-on-battery", "uint", n))


def _get_lock():
    v = xf_get(PM, "/xfce4-power-manager/lock-screen-suspend-hibernate")
    return None if v is None else ("on" if v == "true" else "off")


# ---- 標準アプリ・自動起動・時刻・システム ------------------------------------------------
APP_ALIASES = {
    "firefox": "firefox-esr.desktop", "ファイアフォックス": "firefox-esr.desktop", "ブラウザ": "firefox-esr.desktop",
    "thunar": "thunar.desktop", "ファイルマネージャー": "thunar.desktop", "mousepad": "org.xfce.mousepad.desktop",
    "ristretto": "org.xfce.ristretto.desktop", "ターミナル": "xfce4-terminal.desktop",
}


def _desktop_id(name: str) -> str:
    n = name.strip()
    d = APP_ALIASES.get(n.lower(), APP_ALIASES.get(n, n))
    if not re.fullmatch(r"[A-Za-z0-9_.+-]+", d):
        raise SettingError("アプリ名が不正です")
    return d if d.endswith(".desktop") else d + ".desktop"


def _mime_action(key: str, label: str, mime: str, is_browser: bool = False) -> Action:
    def get():
        if is_browser:
            return proc.out(["xdg-settings", "get", "default-web-browser"])
        return proc.out(["xdg-mime", "query", "default", mime]) or None

    def cmds(v):
        if v is None:
            return []
        return [["xdg-settings", "set", "default-web-browser", v]] if is_browser else [["xdg-mime", "default", v, mime]]
    return Action(key, label, "アプリ名(例: firefox, thunar)", get, lambda v, c: _desktop_id(v), cmds)


def _autostart_dir():
    return os.path.expanduser("~/.config/autostart")


def _startup_split(v: str):
    name, _, st = v.rpartition("=")
    if not name:
        raise SettingError("形式は「アプリ名=on」または「アプリ名=off」です")
    return _desktop_id(name), _onoff(st)


def _norm_startup(v, cur):
    d, st = _startup_split(v)
    return f"{d}={st}"


def _get_startup_for(v: str):
    d, _ = _startup_split(v)
    return f"{d}={'on' if os.path.exists(os.path.join(_autostart_dir(), d)) else 'off'}"


def _cmds_startup(v):
    if v is None:
        return []
    d, st = _startup_split(v)
    dest = os.path.join(_autostart_dir(), d)
    if st == "off":
        return [["rm", "-f", dest]]
    for base in ("/usr/share/applications", os.path.expanduser("~/.local/share/applications"), "/var/lib/flatpak/exports/share/applications"):
        src = os.path.join(base, d)
        if os.path.exists(src):
            return [["install", "-D", "-m", "644", src, dest]]
    raise SettingError(f"{d} が見つかりません")


def _norm_tz(v, cur):
    s = v.strip()
    alias = {"東京": "Asia/Tokyo", "日本": "Asia/Tokyo", "ニューヨーク": "America/New_York", "ロンドン": "Europe/London",
             "パリ": "Europe/Paris", "ロサンゼルス": "America/Los_Angeles", "ソウル": "Asia/Seoul", "上海": "Asia/Shanghai",
             "シドニー": "Australia/Sydney", "utc": "UTC", "UTC": "UTC"}
    s = alias.get(s, s)
    if not re.fullmatch(r"[A-Za-z_]+(/[A-Za-z_+-]+){0,2}", s):
        raise SettingError("タイムゾーン名が不正です(例: Asia/Tokyo)")
    if os.path.isdir("/usr/share/zoneinfo") and not os.path.exists("/usr/share/zoneinfo/" + s):
        raise SettingError(f"タイムゾーン {s} は存在しません")
    return s


def _norm_zram(v, cur):
    return str(_int(v, 256, 16384, "zramサイズ(MB)"))


def _get_zram():
    try:
        return str(int(open("/sys/block/zram0/disksize").read()) // 2**20)
    except (OSError, ValueError):
        return None


def _pref_action(key, label, hint, lo=None, hi=None, choices=None) -> Action:
    def get():
        v = load_prefs().get(key)
        return None if v is None else str(v)

    def norm(v, cur):
        if choices is not None:
            if v not in choices:
                raise SettingError(f"{label}は {', '.join(choices)} のどれかです")
            return v
        return str(_int(v, lo, hi, label))

    def cmds(v):
        return [["@pref", "set", key, "" if v is None else v]]
    return Action(key, label, hint, get, norm, cmds)


REGISTRY: Dict[str, Action] = {}


def _reg(a: Action):
    REGISTRY[a.key] = a


_reg(Action("brightness", "画面の明るさ", "1-100(%)。+10/-10 で相対指定", _get_brightness,
            lambda v, c: _rel_int(v, c, 1, 100, "明るさ"), lambda v: [["brightnessctl", "set", f"{v}%"]] if v else [],
            unit="%", relative=True))
_reg(Action("volume", "音量", "0-100(%)。+10/-10 で相対指定", _get_volume,
            lambda v, c: _rel_int(v, c, 0, 100, "音量"), lambda v: [["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{v}%"]] if v else [],
            unit="%", relative=True))
_reg(Action("mute", "ミュート", "on/off", _get_mute, lambda v, c: _onoff(v),
            lambda v: [["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1" if v == "on" else "0"]] if v else []))
_reg(Action("output", "音の出力先", "デバイス名(speaker / headphone / hdmi など)",
            lambda: proc.out(["pactl", "get-default-sink"]), _norm_output,
            lambda v: [["pactl", "set-default-sink", v]] if v else []))
_reg(Action("resolution", "解像度", "例 1920x1080", _get_resolution, _norm_res, lambda v: _cmds_res(v) if v else []))
_reg(Action("scaling", "画面の拡大率", "75-300(%)。HiDPI向け(例 150)", _get_scale, _norm_scale, _cmds_scale, unit="%"))
def _cmds_dark(v):
    """ダーク/ライト: GTKテーマ・アイコン・ウィンドウ枠を xfconf で、壁紙とドックを ai-linux-appearance で一緒に切り替える。"""
    if not v:
        return []
    t = appearance.variant(v == "on")
    return (xf_cmds("xsettings", "/Net/ThemeName", "string", t["gtk"]) + xf_cmds("xsettings", "/Net/IconThemeName", "string", t["icons"])
            + xf_cmds("xfwm4", "/general/theme", "string", t["wm"]) + [["ai-linux-appearance", t["mode"]]])


def _get_compositor():
    t = xf_get("xfwm4", "/general/use_compositing")
    return None if t is None else ("on" if t.strip().lower() == "true" else "off")


_reg(Action("dark_mode", "ダークモード", "on/off", _get_dark, lambda v, c: _onoff(v), _cmds_dark))
_reg(Action("compositor", "ウィンドウの影・透明効果", "on/off(古いPCで重いときは off)", _get_compositor, lambda v, c: _onoff(v),
            lambda v: xf_cmds("xfwm4", "/general/use_compositing", "bool", "true" if v == "on" else "false") if v else [],
            show=lambda v: {"on": "オン", "off": "オフ(軽くなります)"}.get(v, v)))
_reg(Action("theme", "テーマ", "テーマ名(例 Adwaita-dark)", lambda: xf_get("xsettings", "/Net/ThemeName"),
            lambda v, c: v if re.fullmatch(r"[\w .+-]{1,40}", v) else (_ for _ in ()).throw(SettingError("テーマ名が不正です")),
            lambda v: xf_cmds("xsettings", "/Net/ThemeName", "string", v)))
_reg(Action("font_size", "文字の大きさ", "8-24(pt)。+2/-2 で相対指定", _get_font,
            lambda v, c: _rel_int(v, c, 8, 24, "文字サイズ"), lambda v: _cmds_font(v) if v else [], unit="pt", relative=True))
_reg(Action("font_family", "画面のフォント", "BIZ UDPGothic(読みやすさ重視・標準) / Noto Sans CJK JP", _get_family, _norm_family, _cmds_family,
            show=lambda v: fontconf.LABELS.get(v, v)))
_reg(Action("mono_font", "等幅フォント(ターミナル・コード)", "BIZ UDGothic / Noto Sans Mono CJK JP / DejaVu Sans Mono", _get_mono, _norm_mono, _cmds_mono,
            show=lambda v: fontconf.LABELS.get(v, v)))
_reg(Action("night_light", "ナイトライト(画面を暖色に)", "off / weak / medium / strong", _get_night, _norm_night, _cmds_night,
            show=lambda v: {"off": "オフ", "weak": "弱", "medium": "中", "strong": "強"}.get(v, v)))
_reg(Action("wifi", "Wi-Fi", "on/off", _get_wifi, lambda v, c: _onoff(v),
            lambda v: [["nmcli", "radio", "wifi", v]] if v else []))
_reg(Action("wifi_connect", "Wi-Fi接続先", "SSID(パスワードは別に指定)", _active_wifi, _norm_wifi_connect, _cmds_wifi_connect, secret=False))
_reg(Action("bluetooth", "Bluetooth", "on/off", _get_bt, lambda v, c: _onoff(v),
            lambda v: [["rfkill", "unblock" if v == "on" else "block", "bluetooth"]] if v else []))
_reg(Action("keyboard", "キーボード配列", "jp(日本語106) / us(英語)", _get_kbd, _norm_kbd,
            lambda v: [["ai-linux-keyboard", v]] if v else [], show=lambda v: {"jp": "日本語(106)", "us": "英語(US)"}.get(v, v)))
_reg(Action("ime", "日本語入力", "on/off", _get_ime, lambda v, c: _onoff(v),
            lambda v: [["fcitx5-remote", "-o" if v == "on" else "-c"]] if v else []))
_reg(Action("screen_off", "画面を消すまでの時間", "分(0=消さない)", _get_screen_off,
            lambda v, c: str(_int(v, 0, 240, "時間(分)")), _cmds_screen_off, unit="分"))
_reg(Action("sleep_after", "スリープまでの時間", "分(0=しない)", _get_sleep,
            lambda v, c: str(_int(v, 0, 240, "時間(分)")), _cmds_sleep, unit="分"))
_reg(Action("lock_on_sleep", "スリープ時の画面ロック", "on/off", _get_lock, lambda v, c: _onoff(v),
            lambda v: xf_cmds(PM, "/xfce4-power-manager/lock-screen-suspend-hibernate", "bool", "true" if v == "on" else "false") if v else []))
_reg(_mime_action("default_browser", "標準のブラウザ", "x-scheme-handler/http", is_browser=True))
_reg(_mime_action("default_pdf", "PDFを開くアプリ", "application/pdf"))
_reg(_mime_action("default_mail", "メールアプリ", "x-scheme-handler/mailto"))
_reg(_mime_action("default_files", "フォルダを開くアプリ", "inode/directory"))
_reg(Action("startup_app", "ログイン時の自動起動", "アプリ名=on|off(例 firefox=on)", lambda: None, _norm_startup, _cmds_startup))
REGISTRY["startup_app"].get = None  # 値ごとに現在の状態を引く(下の current() 参照)
_reg(Action("timezone", "タイムゾーン", "例 Asia/Tokyo / 東京 / ニューヨーク", lambda: proc.out(["timedatectl", "show", "-p", "Timezone", "--value"]),
            _norm_tz, lambda v: [["sudo", "-A", "timedatectl", "set-timezone", v]] if v else [], root=True))
_reg(Action("zram", "圧縮メモリ(zram)のサイズ", "256-16384(MB)", _get_zram, _norm_zram,
            lambda v: [["sudo", "-A", ROOT_HELPER, "zram", v]] if v else [], unit="MB", root=True))
_reg(_pref_action("ai_context", "AIの文脈サイズ", "512-8192(トークン)。小さいほど速く省メモリ", 512, 8192))
_reg(_pref_action("ai_model", "AIのモデル", "インストール済みのモデル名(例 qwen2.5:3b)", choices=None))
# ai_model は名前で検証する(インストール済みか確認)
REGISTRY["ai_model"].normalize = lambda v, c: v if re.fullmatch(r"[\w.:/-]{1,60}", v) else (_ for _ in ()).throw(SettingError("モデル名が不正です"))

KEYS = list(REGISTRY)


def current(key: str, value: Optional[str] = None) -> Optional[str]:
    a = REGISTRY[key]
    if key == "startup_app":
        return _get_startup_for(value) if value else None
    return a.get()


# ---- 計画(Plan) ------------------------------------------------------------------
@dataclass
class Plan:
    key: str
    label: str
    before: Optional[str]
    after: str
    before_text: str
    after_text: str
    cmds: List[List[str]]
    undo: List[List[str]]
    root: bool = False
    secret: bool = False

    def display_cmds(self) -> str:
        out = []
        for c in self.cmds:
            if self.secret and "password" in c:
                c = [("●●●●" if i and c[i - 1] == "password" else x) for i, x in enumerate(c)]
            out.append(" ".join(shlex.quote(x) for x in c))
        return "\n".join(out)


def _xfconf_plan(key: str, value: str) -> Plan:
    """スキルの xfconf アクション(許可チャンネルのみ)。key = xfconf:<channel>:<property>:<vtype>"""
    _, channel, prop, vtype = key.split(":", 3)
    if channel not in {"xsettings", "xfce4-power-manager", "xfwm4", "xfce4-desktop", "thunar", "xfce4-terminal"}:
        raise SettingError(f"許可されていないチャンネル: {channel}")
    if not re.fullmatch(r"/[A-Za-z0-9_/-]{1,80}", prop) or vtype not in ("string", "int", "bool", "uint", "double"):
        raise SettingError("xfconf の指定が不正です")
    if not re.fullmatch(r"[\w .:+-]{1,60}", value):
        raise SettingError("値が不正です")
    cur = xf_get(channel, prop)
    label = f"{channel}{prop}"
    return Plan(key, label, cur, value, cur if cur is not None else "(未設定)", value, xf_cmds(channel, prop, vtype, value),
                xf_cmds(channel, prop, vtype, cur) if cur is not None else xf_cmds(channel, prop, vtype, None))


def make_plan(key: str, value: str) -> Plan:
    if key.startswith("xfconf:"):
        return _xfconf_plan(key, value)
    if key not in REGISTRY:
        raise SettingError(f"未対応の設定です: {key}。対応: " + ", ".join(KEYS))
    a = REGISTRY[key]
    cur = current(key, value if key == "startup_app" else None)
    cur_for_rel = cur
    after = a.normalize(str(value), cur_for_rel)
    cmds = a.cmds(after)
    if key == "wifi_connect":
        undo = _cmds_wifi_back(cur)
        before_text = cur or "(未接続)"
        after_text = after.partition("\t")[0]
    elif key == "startup_app":
        undo = a.cmds(cur) if cur else []
        before_text = {"on": "自動起動する", "off": "しない"}.get((cur or "").rpartition("=")[2], "?")
        after_text = {"on": "自動起動する", "off": "しない"}[after.rpartition("=")[2]] + f"({after.rpartition('=')[0]})"
    else:
        undo = a.cmds(cur) if cur is not None else (a.cmds(None) if key in _UNSET_OK else [])
        before_text, after_text = a.fmt(cur), a.fmt(after)
    if key == "output" and cur is None:
        undo = []
    if key == "wifi_connect" and not cmds:
        raise SettingError("接続先が不正です")
    return Plan(key, a.label, cur, after, before_text, after_text, cmds, undo, a.root, a.secret or key == "wifi_connect")


# 以前の値が無い(未設定だった)ときに「未設定に戻す」コマンドを undo に使ってよいもの
_UNSET_OK = {"scaling", "dark_mode", "compositor", "theme", "font_size", "font_family", "mono_font", "screen_off", "sleep_after", "lock_on_sleep", "ai_context", "ai_model"}


def run_cmds(cmds: List[List[str]], runner=None) -> Optional[str]:
    """argv のリストを順に実行。失敗したらエラー文、成功なら None。"""
    runner = runner or proc.run
    for c in cmds:
        if c and c[0] == "@pref":
            try:
                save_pref(c[2], (int(c[3]) if c[2] == "ai_context" and c[3] else (c[3] or None)))
            except OSError as e:
                return str(e)
            continue
        if c and c[0] == "@fontconf":
            try:
                p = load_prefs()
                fontconf.write_user_conf(p.get("font_family") or fontconf.DEFAULT_SANS, p.get("mono_font") or fontconf.DEFAULT_MONO,
                                         os.environ.get("AI_ASSISTANT_FONTCONF"))
            except OSError as e:
                return str(e)
            continue
        rc, out = runner(c)
        if rc != 0:
            return f"{c[0]} が失敗しました: {out[:200]}"
    return None
