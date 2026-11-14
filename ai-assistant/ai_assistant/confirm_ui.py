"""確認ダイアログ(GTK3)。設定変更は「項目: 今 → 変更後」の表、提案は差分(diff)と説明・テスト結果を見せる。"""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Pango  # noqa: E402


def _mono(w, size=10):
    w.override_font(Pango.FontDescription(f"monospace {size}"))


def confirm_dialog(parent, req) -> bool:
    from . import style
    style.apply()
    has_diff = bool(getattr(req, "diff", ""))
    has_changes = bool(getattr(req, "changes", None))
    title = getattr(req, "title", "") or ("設定を変更しますか?" if has_changes and req.tool in ("change_settings",)
                                          else "元に戻しますか?" if req.tool == "undo" else "この操作を実行しますか?")
    d = Gtk.MessageDialog(transient_for=parent, modal=True, message_type=Gtk.MessageType.WARNING, text=title)
    d.set_title("確認")
    why = ("目的: " + req.why + "\n") if req.why else ""
    d.format_secondary_text(why + "種類: " + " / ".join(req.reasons))
    area = d.get_message_area()
    if has_changes:
        grid = Gtk.Grid(column_spacing=14, row_spacing=6, margin_top=8, margin_bottom=4)
        for c, h in enumerate(("項目", "今", "", "変更後")):
            lab = Gtk.Label(label=h, xalign=0)
            lab.get_style_context().add_class("dim-label")
            grid.attach(lab, c, 0, 1, 1)
        for r, (name, before, after) in enumerate(req.changes, 1):
            grid.attach(Gtk.Label(label=name, xalign=0, wrap=True, max_width_chars=22), 0, r, 1, 1)
            grid.attach(Gtk.Label(label=str(before), xalign=0, wrap=True, max_width_chars=26), 1, r, 1, 1)
            arrow = Gtk.Label(label="→")
            grid.attach(arrow, 2, r, 1, 1)
            a = Gtk.Label(xalign=0, wrap=True, max_width_chars=30)
            a.set_markup(f"<b>{Gtk.Label(label=str(after)).get_text().replace('&', '&amp;').replace('<', '&lt;')}</b>")
            grid.attach(a, 3, r, 1, 1)
        area.pack_start(grid, False, False, 0)
    if has_diff:
        sw = Gtk.ScrolledWindow(min_content_height=170, min_content_width=560, hexpand=True, vexpand=True)
        tv = Gtk.TextView(editable=False, monospace=True, left_margin=6, right_margin=6)
        buf = tv.get_buffer()
        buf.create_tag("add", foreground="#26a269")
        buf.create_tag("del", foreground="#c01c28")
        buf.create_tag("hdr", foreground="#77767b")
        for line in req.diff.splitlines(keepends=True):
            tag = "add" if line.startswith("+") and not line.startswith("+++") else "del" if line.startswith("-") and not line.startswith("---") \
                else "hdr" if line.startswith(("@@", "---", "+++")) else None
            (buf.insert_with_tags_by_name(buf.get_end_iter(), line, tag) if tag else buf.insert(buf.get_end_iter(), line))
        _mono(tv, 9)
        sw.add(tv)
        lab = Gtk.Label(label="追加される内容(差分):", xalign=0, margin_top=6)
        area.pack_start(lab, False, False, 0)
        area.pack_start(sw, True, True, 0)
    if getattr(req, "explanation", ""):
        ex = Gtk.Label(label=req.explanation, xalign=0, wrap=True, selectable=True, max_width_chars=70, margin_top=6)
        ex.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        area.pack_start(ex, False, False, 0)
    if req.command:
        if has_changes or has_diff:
            exp = Gtk.Expander(label="実行されるコマンドを見る")
            body = Gtk.Label(label=req.command, selectable=True, xalign=0, wrap=True)
            _mono(body)
            exp.add(body)
            area.pack_start(exp, False, False, 0)
        else:
            d.format_secondary_text(why + "種類: " + " / ".join(req.reasons) + "\n\n実行されるコマンド:")
            body = Gtk.Label(label=req.command, selectable=True, xalign=0, wrap=True, margin_start=24, margin_end=24, margin_bottom=8)
            _mono(body)
            area.pack_start(body, False, False, 0)
    ok_label = "適用する" if req.tool == "evolution" else ("元に戻す" if req.tool == "undo" else "実行する")
    d.add_button("やめる" if req.tool in ("evolution", "undo") else "実行しない", Gtk.ResponseType.CANCEL)
    d.add_button(ok_label, Gtk.ResponseType.OK)
    d.set_default_response(Gtk.ResponseType.CANCEL)  # Enter連打で実行されないよう既定は「しない」
    if has_diff:
        d.set_default_size(640, 520)
    d.show_all()
    r = d.run()
    d.destroy()
    return r == Gtk.ResponseType.OK
