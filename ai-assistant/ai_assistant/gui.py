"""GTK3 の小さなチャットウィンドウ。Super+Space / パネルのランチャーで開閉する。"""
import threading

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from . import __version__, audit, ollama_client  # noqa: E402
from .agent import Agent  # noqa: E402

APP_ID = "jp.ailinux.Assistant"


CSS = b"""
window, window * { font-family: "Noto Sans CJK JP", "Noto Sans JP", sans-serif; }
textview, entry { font-size: 11pt; }
"""


class Window(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="AIアシスタント")
        from gi.repository import Gdk
        prov = Gtk.CssProvider()
        prov.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.set_default_size(560, 640)
        self.set_icon_name("ai-assistant")
        self.busy = False
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=8)
        self.add(box)

        self.status = Gtk.Label(xalign=0)
        box.pack_start(self.status, False, False, 0)

        sw = Gtk.ScrolledWindow()
        sw.set_vexpand(True)
        self.view = Gtk.TextView(editable=False, wrap_mode=Gtk.WrapMode.WORD_CHAR, left_margin=6, right_margin=6)
        self.buf = self.view.get_buffer()
        self.buf.create_tag("user", weight=700, foreground="#1a5fb4")
        self.buf.create_tag("ai", weight=700, foreground="#26a269")
        self.buf.create_tag("tool", foreground="#77767b", scale=0.9)
        sw.add(self.view)
        box.pack_start(sw, True, True, 0)

        row = Gtk.Box(spacing=6)
        self.entry = Gtk.Entry(placeholder_text="AIに頼みたいことを入力して Enter")
        self.entry.connect("activate", self.on_send)
        self.btn = Gtk.Button(label="送信")
        self.btn.connect("clicked", self.on_send)
        row.pack_start(self.entry, True, True, 0)
        row.pack_start(self.btn, False, False, 0)
        box.pack_start(row, False, False, 0)

        hint = Gtk.Label(label="危険な操作は実行前に必ず確認が出ます  ·  Esc で閉じる  ·  操作の記録: ~/.local/share/ai-assistant/audit.log", xalign=0)
        hint.get_style_context().add_class("dim-label")
        hint.set_line_wrap(True)
        box.pack_start(hint, False, False, 0)

        self.agent = Agent(self.confirm_from_thread, on_token=self.token_from_thread, on_tool=self.tool_from_thread)
        self.connect("key-press-event", self.on_key)
        self.connect("delete-event", lambda w, e: (w.hide(), True)[1])
        self.append("ai", "AIアシスタント\n")
        self.append(None, "「PDFのファイルを探して」「音量を30%にして」「メモリの空きを教えて」など話しかけてください。\n\n")
        self.refresh_status()
        self.entry.grab_focus()

    # --- 表示 ---
    def append(self, tag, text):
        end = self.buf.get_end_iter()
        if tag:
            self.buf.insert_with_tags_by_name(end, text, tag)
        else:
            self.buf.insert(end, text)
        GLib.idle_add(lambda: self.view.scroll_to_mark(self.buf.get_insert(), 0, False, 0, 0) or False)
        mark = self.buf.create_mark(None, self.buf.get_end_iter(), False)
        GLib.idle_add(lambda: self.view.scroll_to_mark(mark, 0, False, 0, 0) or False)

    def refresh_status(self):
        def work():
            try:
                models = ollama_client.list_models()
                msg = f"モデル: {ollama_client.MODEL}" + ("" if ollama_client.MODEL in models else "  (未取得: ai-linux-model-pull を実行)")
            except ollama_client.OllamaError:
                msg = "Ollama に接続できません (起動中の可能性があります)"
            GLib.idle_add(self.status.set_text, msg)
        threading.Thread(target=work, daemon=True).start()

    def on_key(self, _w, ev):
        from gi.repository import Gdk
        if ev.keyval == Gdk.KEY_Escape:
            self.hide()
            return True
        return False

    # --- 送信 ---
    def on_send(self, *_):
        text = self.entry.get_text().strip()
        if not text or self.busy:
            return
        self.entry.set_text("")
        self.busy = True
        self.btn.set_sensitive(False)
        self.append("user", "あなた: ")
        self.append(None, text + "\n")
        self.append("ai", "AI: ")
        threading.Thread(target=self.worker, args=(text,), daemon=True).start()

    def worker(self, text):
        try:
            self.agent.ask(text)
        except ollama_client.OllamaError as e:
            GLib.idle_add(self.append, None, f"\n[エラー] {e}\n")
        except Exception as e:  # noqa: BLE001
            audit.log("error", error=str(e))
            GLib.idle_add(self.append, None, f"\n[エラー] {e}\n")
        GLib.idle_add(self.done)

    def done(self):
        self.append(None, "\n\n")
        self.busy = False
        self.btn.set_sensitive(True)
        self.entry.grab_focus()

    # --- スレッドからの通知 ---
    def token_from_thread(self, t):
        GLib.idle_add(self.append, None, t)

    def tool_from_thread(self, name, args, result):
        short = result if len(result) < 400 else result[:400] + " …"
        GLib.idle_add(self.append, "tool", f"\n[{name}] {args}\n{short}\n")
        GLib.idle_add(self.append, "ai", "AI: ")

    def confirm_from_thread(self, req):
        ev, out = threading.Event(), {"ok": False}

        def ask():
            out["ok"] = self.confirm_dialog(req)
            ev.set()
            return False
        GLib.idle_add(ask)
        ev.wait()
        return out["ok"]

    def confirm_dialog(self, req):
        d = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.WARNING,
                              text="この操作を実行しますか?")
        body = "理由: " + " / ".join(req.reasons)
        if req.why:
            body += "\n目的: " + req.why
        body += "\n\n実行されるコマンド:"
        d.format_secondary_text(body)
        lbl = Gtk.Label(label=req.command, selectable=True, xalign=0, wrap=True)
        lbl.set_margin_start(24)
        lbl.set_margin_end(24)
        lbl.set_margin_bottom(8)
        lbl.override_font(__import__("gi.repository.Pango", fromlist=["FontDescription"]).FontDescription("monospace 10"))
        d.get_message_area().pack_start(lbl, False, False, 0)
        d.add_button("実行しない", Gtk.ResponseType.CANCEL)
        d.add_button("実行する", Gtk.ResponseType.OK)
        d.set_default_response(Gtk.ResponseType.CANCEL)
        d.show_all()
        r = d.run()
        d.destroy()
        return r == Gtk.ResponseType.OK


class App(Gtk.Application):
    def __init__(self, show=True):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.win = None
        self.show_on_start = show

    def do_startup(self):
        Gtk.Application.do_startup(self)
        self.hold()  # ウィンドウを閉じても常駐し、Super+Space で即座に開けるようにする
        threading.Thread(target=ollama_client.preload, daemon=True).start()

    def do_activate(self):
        # 初回: 作成(常駐起動なら表示しない)。以降の起動(Super+Space)は表示/非表示の切り替え
        if self.win is None:
            self.win = Window(self)
            if self.show_on_start:
                self.show_win()
            self.show_on_start = True
            return
        if self.win.is_visible() and self.win.is_active():
            self.win.hide()
        else:
            self.show_win()

    def show_win(self):
        self.win.show_all()
        self.win.present_with_time(max(Gtk.get_current_event_time(), 1))
        self.win.entry.grab_focus()
        self.win.refresh_status()


def run(show=True):
    return App(show).run([])
