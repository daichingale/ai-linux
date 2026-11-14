"""AIアシスタント系ウィンドウ共通の見た目(丸み・余白・やわらかい半透明)。色はGTKテーマに従うので、
ライト/ダークはテーマを切り替えるだけで揃う。書体はテーマ(Gtk/FontName)任せ。"""
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

CSS = b"""
textview, entry { font-size: 11pt; }
entry { border-radius: 10px; min-height: 30px; padding: 2px 10px; }
button { border-radius: 8px; padding: 4px 14px; min-height: 26px; }
textview { padding: 4px; }
scrolledwindow { border-radius: 10px; }
notebook > header { padding: 0 4px; }
notebook > header > tabs > tab { border-radius: 8px; padding: 4px 14px; }
.dim-label { opacity: 0.65; }
entry > text > placeholder, entry placeholder { color: alpha(currentColor, 0.5); }
"""

_done = False


def apply():
    """画面全体に一度だけ CSS を載せる(アプリ優先度なのでテーマの上に重なる)。"""
    global _done
    if _done:
        return
    scr = Gdk.Screen.get_default()
    if scr is None:
        return
    prov = Gtk.CssProvider()
    prov.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(scr, prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _done = True


def translucent(win, alpha=0.96):
    """コンポジタが動いているときだけ、窓の背景をわずかに透かす(重い処理はしない)。切っていれば何もしない。"""
    scr = win.get_screen()
    vis = scr.get_rgba_visual() if scr is not None else None
    if vis is None or not scr.is_composited():
        return False
    win.set_visual(vis)
    win.set_app_paintable(False)
    prov = Gtk.CssProvider()
    prov.load_from_data(("window.ai-translucent { background-color: alpha(@theme_bg_color, %.2f); }" % alpha).encode())
    ctx = win.get_style_context()
    ctx.add_class("ai-translucent")
    ctx.add_provider(prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    return True
