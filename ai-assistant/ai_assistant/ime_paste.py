"""選んだ候補を元のアプリに貼り付ける(クリップボード + xdotool)。すべて端末内で完結する。"""
from __future__ import annotations

import subprocess
from typing import Optional

TERMINAL_CLASSES = ("xfce4-terminal", "gnome-terminal", "xterm", "konsole", "terminator", "alacritty", "kitty",
                    "lxterminal", "urxvt", "tilix", "mate-terminal", "foot", "wezterm")


def is_terminal(wm_class: str) -> bool:
    c = (wm_class or "").lower()
    return any(t in c for t in TERMINAL_CLASSES)


def paste_keys(wm_class: str) -> str:
    return "ctrl+shift+v" if is_terminal(wm_class) else "ctrl+v"


def _run(args, timeout=3) -> str:
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def active_window() -> Optional[str]:
    """ホットキーを押した時点で入力していたウィンドウ。"""
    return _run(["xdotool", "getactivewindow"]) or None


def window_class(wid: str) -> str:
    return _run(["xdotool", "getwindowclassname", wid])


def window_name(wid: str) -> str:
    return _run(["xdotool", "getwindowname", wid])


def paste_into(wid: Optional[str]) -> bool:
    """wid を前面に戻して貼り付けキーを送る。クリップボードの設定は呼び出し側で済ませておく。"""
    if not wid:
        return False
    _run(["xdotool", "windowactivate", "--sync", wid], timeout=3)
    keys = paste_keys(window_class(wid))
    _run(["xdotool", "key", "--clearmodifiers", keys])
    return True
