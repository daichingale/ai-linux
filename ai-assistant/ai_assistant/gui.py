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
        self.ime_last = []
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
        ime = Gtk.Button(label="入力支援")
        ime.set_tooltip_text("文章の変換・校正・敬語・続き (Super+J)")
        ime.connect("clicked", lambda *_: self.get_application().on_ime(text=self.entry.get_text()))
        row.pack_start(ime, False, False, 0)
        box.pack_start(row, False, False, 0)

        hint = Gtk.Label(label="危険な操作は実行前に必ず確認が出ます  ·  Esc で閉じる  ·  操作の記録: ~/.local/share/ai-assistant/audit.log", xalign=0)
        hint.get_style_context().add_class("dim-label")
        hint.set_line_wrap(True)
        box.pack_start(hint, False, False, 0)

        self.agent = Agent(self.confirm_from_thread, on_token=self.token_from_thread, on_tool=self.tool_from_thread)
        self.connect("key-press-event", self.on_key)
        self.connect("delete-event", lambda w, e: (w.hide(), True)[1])
        self.append("ai", "AIアシスタント\n")
        self.append(None, "「PDFのファイルを探して」「音量を30%にして」「メモリの空きを教えて」など話しかけてください。\n入力支援: /変換 /校正 /敬語 /続き + 文章(どのアプリでも Super+J)\n\n")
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
        if text.startswith("/"):
            return self.on_slash(text)
        self.busy = True
        self.btn.set_sensitive(False)
        self.append("user", "あなた: ")
        self.append(None, text + "\n")
        self.append("ai", "AI: ")
        threading.Thread(target=self.worker, args=(text,), daemon=True).start()

    # --- 入力支援(/変換 /校正 /敬語 /続き)---
    def on_slash(self, text):
        from . import ime_assist
        head, _, rest = text[1:].partition(" ")
        rest = rest.strip()
        if head.isdigit():  # /1 /2 /3: 直前の候補をクリップボードへ(貼り付けは自分で)
            n = int(head) - 1
            if 0 <= n < len(self.ime_last):
                from gi.repository import Gdk
                Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(self.ime_last[n], -1)
                self.append("tool", f"[コピーしました] {self.ime_last[n]}\n  Ctrl+V で貼り付けられます\n\n")
            else:
                self.append("tool", "その番号の候補はありません\n\n")
            return
        mode = ime_assist.MODE_ALIASES.get(head)
        if not mode or not rest:
            self.append("tool", "入力支援: /変換 かな・ローマ字 | /校正 文 | /敬語 文 | /続き 文   (結果は /1 /2 /3 でコピー)\n"
                                "どのアプリでも Super+J でポップアップから直接貼り付けられます\n\n")
            return
        self.busy = True
        self.btn.set_sensitive(False)
        self.append("user", f"{ime_assist.MODES[mode]}: ")
        self.append(None, rest + "\n")

        def work():
            try:
                res = ime_assist.suggest(mode, rest)
                self.ime_last = [ime_assist.to_replacement(mode, rest, c) for c in res]
                body = "".join(f"  {i + 1}. {c}\n" for i, c in enumerate(res)) or "  (候補がありません)\n"
                GLib.idle_add(self.append, "ai", "候補:\n")
                GLib.idle_add(self.append, None, body + ("  コピーするには /1 /2 …\n" if res else ""))
            except Exception as e:  # noqa: BLE001
                GLib.idle_add(self.append, None, f"[エラー] {e}\n")
            GLib.idle_add(self.done)
        threading.Thread(target=work, daemon=True).start()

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
        self.popup = None
        self.show_on_start = show

    def do_startup(self):
        Gtk.Application.do_startup(self)
        act = Gio.SimpleAction.new("ime", None)
        act.connect("activate", self.on_ime)
        self.add_action(act)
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

    def on_ime(self, *_args, text=None):
        """Super+J: 入力支援ポップアップ。ウィンドウを出す前に選択文字と元のウィンドウを控える。"""
        from . import ime_paste, ime_popup
        prev = ime_paste.active_window()
        if self.popup is None:
            self.popup = ime_popup.Popup()
        elif self.popup.is_visible() and self.popup.is_active():
            self.popup.hide()
            return
        if text is None:
            text = ime_popup.read_selection()
        self.popup.present_for(text, prev)

    def show_win(self):
        self.win.show_all()
        self.win.present_with_time(max(Gtk.get_current_event_time(), 1))
        self.win.entry.grab_focus()
        self.win.refresh_status()


def run(show=True, ime=False):
    app = App(show)
    if ime:
        # 常駐が無いとき: 起動直後にポップアップを開く
        GLib.idle_add(lambda: app.on_ime() or False)
    return app.run([])
