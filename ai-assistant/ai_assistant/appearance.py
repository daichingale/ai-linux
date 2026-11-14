"""見た目(macOS風)のライト/ダーク。GTK・アイコン・ウィンドウ枠(xfwm4)・壁紙・ドックを一緒に切り替える。
テーマ名は scripts/fetch-theme.sh が入れるもの(WhiteSur)。"""

LIGHT = {"gtk": "WhiteSur-Light-solid", "icons": "WhiteSur", "wm": "WhiteSur-Light-solid", "mode": "light"}
DARK = {"gtk": "WhiteSur-Dark-solid", "icons": "WhiteSur-dark", "wm": "WhiteSur-Dark-solid", "mode": "dark"}


def variant(dark: bool) -> dict:
    return DARK if dark else LIGHT
