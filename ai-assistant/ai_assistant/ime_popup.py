"""Super+J で開く入力支援ポップアップ(GTK3)。

流れ: 他のアプリで文字を選択(または何も選ばない) → Super+J → 候補が出る →
      1〜5 か Enter で選ぶ → 元のアプリに貼り付け(選択範囲を置き換え)。
利用者が選ぶまでは何も貼り付けない。テキストは端末の外へ出ない。
"""
from __future__ import annotations

import threading

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from . import audit, ime_assist, ime_paste, ollama_client  # noqa: E402

MODE_KEYS = [("convert", "変換", "F1"), ("fix", "校正", "F2"), ("polite", "敬語", "F3"), ("continue", "続き", "F4")]
MAX_ROWS = 5


def esc(s: str) -> str:
    return GLib.markup_escape_text(s)


def markup_for(mode: str, original: str, cand: str) -> str:
    """校正・変換の候補は、元の文から変わった所を強調して見せる。"""
    if mode in ("fix", "convert") and original and cand != original:
        out = []
        for part, changed in ime_assist.diff_spans(original, cand):
            out.append(f'<span foreground="#c01c28" weight="bold">{esc(part)}</span>' if changed else esc(part))
        return "".join(out)
    return esc(cand)


class Popup(Gtk.Window):
    def __init__(self):
        super().__init__(title="AI入力支援", type=Gtk.WindowType.TOPLEVEL)
        from . import style
        style.apply()
        style.translucent(self, 0.95)
        self.set_default_size(520, -1)
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_position(Gtk.WindowPosition.MOUSE)
        self.set_icon_name("ai-assistant")
        self.set_type_hint(Gdk.WindowTypeHint.DIALOG)
        self.prev = None
        self.mode = "convert"
        self.cands = []
        self.gen = 0
        self.done_gen = -1
        self.original = ""
        self.saved_clip = None

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=10)
        self.add(box)

        mrow = Gtk.Box(spacing=4)
        self.mode_btns = {}
        group = None
        for key, label, fk in MODE_KEYS:
            b = Gtk.RadioButton.new_with_label_from_widget(group, f"{label} ({fk})")
            b.set_mode(False)
            group = group or b
            b.connect("toggled", self.on_mode, key)
            mrow.pack_start(b, True, True, 0)
            self.mode_btns[key] = b
        box.pack_start(mrow, False, False, 0)

        self.text = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, left_margin=6, right_margin=6, top_margin=4, bottom_margin=4)
        self.text.set_size_request(-1, 64)
        fr = Gtk.Frame()
        fr.add(self.text)
        box.pack_start(fr, False, False, 0)

        self.ctx = Gtk.Entry(placeholder_text="文脈(任意): 例「川の話」「取引先へのメール」")
        self.ctx.connect("activate", lambda *_: self.run())
        box.pack_start(self.ctx, False, False, 0)

        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.BROWSE)
        self.list.connect("row-activated", lambda _l, row: self.pick(row.get_index()))
        self.list.set_size_request(-1, 36)
        box.pack_start(self.list, False, False, 0)

        self.status = Gtk.Label(xalign=0, wrap=True)
        self.status.get_style_context().add_class("dim-label")
        box.pack_start(self.status, False, False, 0)
        self.hint = Gtk.Label(xalign=0, wrap=True,
                              label="Enter: 候補を作る / 1〜5: 選んで貼り付け / Tab: 入力欄へ / Esc: 閉じる")
        self.hint.get_style_context().add_class("dim-label")
        box.pack_start(self.hint, False, False, 0)

        self.connect("key-press-event", self.on_key)
        self.connect("delete-event", lambda w, e: (w.hide(), True)[1])
        self.text.connect("key-press-event", self.on_text_key)

    # --- 表示 ---
    def present_for(self, selected: str, prev_window):
        self.prev = prev_window
        self.gen += 1
        self.original = ""
        target = ime_paste.window_name(prev_window) if prev_window else ""
        self.text.get_buffer().set_text(selected.strip() if selected else "")
        mode = ime_assist.default_mode(selected or "")
        self.set_mode(mode)
        self.clear_list()
        self.status.set_text(f"貼り付け先: {target or '(なし)'}" + ("" if selected else "  /  文字を入力して Enter"))
        self.show_all()
        self.present_with_time(max(Gtk.get_current_event_time(), 1))
        self.text.grab_focus()
        if selected and selected.strip():
            self.run()

    def set_mode(self, mode, run=False):
        self._quiet = not run
        self.mode_btns[mode].set_active(True)
        self.mode = mode
        self._quiet = False

    def on_mode(self, btn, key):
        if not btn.get_active() or getattr(self, "_quiet", False):
            return
        self.mode = key
        if self.get_text().strip() and self.get_visible():
            self.run()

    def get_text(self):
        b = self.text.get_buffer()
        return b.get_text(b.get_start_iter(), b.get_end_iter(), False)

    def clear_list(self):
        for r in self.list.get_children():
            self.list.remove(r)
        self.cands = []

    def show_cands(self, cands, gen):
        if gen != self.gen:
            return False
        row0 = self.list.get_selected_row()
        keep = row0.get_index() if row0 else 0
        self.clear_list()
        self.cands = list(cands)[:MAX_ROWS]
        for i, c in enumerate(self.cands):
            row = Gtk.ListBoxRow()
            lab = Gtk.Label(xalign=0, wrap=True, margin=4, max_width_chars=60)
            note = "  (変更なし)" if c == self.original and self.mode == "fix" else ""
            base = self.original if self.mode == "fix" else (self.cands[0] if i > 0 and self.mode == "convert" and self.cands[0] != self.original else "")
            lab.set_markup(f"<b>{i + 1}</b>  {markup_for(self.mode, base, c)}<small>{esc(note)}</small>")
            row.add(lab)
            self.list.add(row)
        self.list.show_all()
        if self.cands:
            self.list.select_row(self.list.get_row_at_index(min(keep, len(self.cands) - 1)))
            if not self.done_gen == gen:  # まだ生成中: 最初の候補が出たらすぐ選べるようにする
                self.status.set_text("AIが見直し中…(1〜5 でいつでも選べます)")
                if self.text.has_focus() and self.mode == "convert":
                    self.list.get_selected_row().grab_focus()
        return False

    # --- 生成 ---
    def run(self):
        text = self.get_text().strip()
        if not text:
            return
        self.gen += 1
        gen = self.gen
        self.original = text
        mode = self.mode
        ctx = self.ctx.get_text().strip()
        self.clear_list()
        self.status.set_text("考え中…")

        def work():
            try:
                res = ime_assist.suggest(mode, text, ctx, on_update=lambda c: GLib.idle_add(self.show_cands, c, gen))
                audit.log("ime_assist", mode=mode, chars=len(text), candidates=len(res))
                GLib.idle_add(self.finish, res, gen)
            except ollama_client.OllamaError as e:
                GLib.idle_add(self.fail, str(e), gen)
            except Exception as e:  # noqa: BLE001
                audit.log("error", error=str(e))
                GLib.idle_add(self.fail, str(e), gen)
        threading.Thread(target=work, daemon=True).start()

    def finish(self, res, gen):
        if gen != self.gen:
            return False
        self.done_gen = gen
        self.show_cands(res, gen)
        if res:
            self.status.set_text("1〜5 か Enter で選ぶと貼り付けます(選ぶまで何も変わりません)")
            row = self.list.get_selected_row()
            if row:
                row.grab_focus()
        else:
            self.status.set_text("候補がありません(直す所が見つかりませんでした)")
        return False

    def fail(self, msg, gen):
        if gen == self.gen:
            self.status.set_text(f"エラー: {msg}")
        return False

    # --- キー ---
    def on_text_key(self, _w, ev):
        if ev.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and not (ev.state & Gdk.ModifierType.SHIFT_MASK):
            self.run()
            return True
        return False

    def on_key(self, _w, ev):
        k = ev.keyval
        if k == Gdk.KEY_Escape:
            if self.cands and self.text.has_focus() is False:
                self.text.grab_focus()
                return True
            self.hide()
            return True
        for key, _l, fk in MODE_KEYS:
            if k == getattr(Gdk, f"KEY_{fk}"):
                self.set_mode(key)
                self.run()
                return True
        in_list = self.cands and not self.text.has_focus() and not self.ctx.has_focus()
        if in_list:
            if Gdk.KEY_1 <= k <= Gdk.KEY_9 or Gdk.KEY_KP_1 <= k <= Gdk.KEY_KP_9:
                n = k - (Gdk.KEY_1 if k <= Gdk.KEY_9 else Gdk.KEY_KP_1)
                if n < len(self.cands):
                    self.pick(n)
                return True
            if k in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                row = self.list.get_selected_row()
                if row:
                    self.pick(row.get_index())
                return True
            if k == Gdk.KEY_Tab or k == Gdk.KEY_ISO_Left_Tab:
                self.text.grab_focus()
                return True
        return False

    # --- 貼り付け ---
    def pick(self, idx):
        if idx >= len(self.cands):
            return
        cand = self.cands[idx]
        out = ime_assist.to_replacement(self.mode, self.original, cand)
        self.hide()
        clip = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        self.saved_clip = clip.wait_for_text()
        clip.set_text(out, -1)
        clip.store()
        audit.log("ime_paste", mode=self.mode, chars=len(out))
        prev = self.prev

        def do():
            ime_paste.paste_into(prev)
            GLib.timeout_add(700, self.restore_clip)
        threading.Thread(target=do, daemon=True).start()

    def restore_clip(self):
        clip = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        if self.saved_clip is not None:
            clip.set_text(self.saved_clip, -1)
        self.saved_clip = None
        return False


def read_selection() -> str:
    """他アプリで選択中の文字(PRIMARY)。無ければ空。"""
    cb = Gtk.Clipboard.get(Gdk.SELECTION_PRIMARY)
    return cb.wait_for_text() or ""
