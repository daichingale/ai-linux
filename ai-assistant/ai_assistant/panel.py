"""「提案・診断」パネル(GTK3): 提案 / 診断 / 履歴 / 学習とスキル / システムの復元。
どの操作も確認ダイアログを経由し、結果は変更履歴に残る。"""
import threading

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

from .request import Request
from . import changelog, diagnose, evolution, learning, proposals, updater  # noqa: E402

TABS = ["proposals", "diagnose", "history", "learning", "system"]
TITLES = {"proposals": "提案", "diagnose": "診断", "history": "履歴・元に戻す", "learning": "学習とスキル", "system": "システムの復元・更新"}
KIND = {"macro": "ショートカット", "autosetup": "おまかせ設定", "tune": "AI速度調整", "diag": "診断の修復", "evolution": "新スキル", "update": "更新"}


def _clear(box):
    for c in box.get_children():
        box.remove(c)


def _label(text, bold=False, small=False, dim=False, wrap=True):
    l = Gtk.Label(xalign=0, wrap=wrap, max_width_chars=70, selectable=False)
    esc = GLib.markup_escape_text(text)
    esc = f"<b>{esc}</b>" if bold else esc
    esc = f"<small>{esc}</small>" if small else esc
    l.set_markup(esc)
    if dim:
        l.get_style_context().add_class("dim-label")
    return l


class Panel(Gtk.Window):
    def __init__(self, app):
        super().__init__(title="AIの提案と診断", application=app)
        self.app = app
        from . import style
        style.apply()
        style.translucent(self, 0.97)
        self.set_default_size(680, 560)
        self.set_icon_name("ai-assistant")
        self.connect("delete-event", lambda w, e: (w.hide(), True)[1])
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=8)
        self.add(outer)
        self.nb = Gtk.Notebook()
        outer.pack_start(self.nb, True, True, 0)
        self.boxes = {}
        for t in TABS:
            sw = Gtk.ScrolledWindow()
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=10)
            sw.add(box)
            self.nb.append_page(sw, Gtk.Label(label=TITLES[t]))
            self.boxes[t] = box
        self.status = _label("", dim=True)
        outer.pack_start(self.status, False, False, 0)
        self.nb.connect("switch-page", lambda nb, pg, i: GLib.idle_add(self.refresh, TABS[i]))

    def confirm(self, req):
        """ワーカースレッドから呼ばれる確認(メインスレッドでダイアログを出して待つ)。"""
        ev, out = threading.Event(), {"ok": False}

        def ask():
            from . import confirm_ui
            out["ok"] = confirm_ui.confirm_dialog(self, req)
            ev.set()
            return False
        GLib.idle_add(ask)
        ev.wait()
        return out["ok"]

    def bg(self, fn, tab=None):
        self.status.set_text("実行中…")

        def work():
            try:
                msg = fn()
            except Exception as e:  # noqa: BLE001
                msg = f"エラー: {e}"
            GLib.idle_add(self.done, msg, tab)
        threading.Thread(target=work, daemon=True).start()

    def done(self, msg, tab):
        self.status.set_text((msg or "").strip().splitlines()[0] if msg else "")
        self.refresh(tab or TABS[self.nb.get_current_page()])
        return False

    def show_tab(self, tab):
        self.show_all()
        self.nb.set_current_page(TABS.index(tab) if tab in TABS else 0)
        self.refresh(tab)
        self.present_with_time(max(Gtk.get_current_event_time(), 1))

    def refresh(self, tab):
        getattr(self, "fill_" + tab)(self.boxes[tab])
        self.boxes[tab].show_all()
        return False

    # --- 提案 ---
    def fill_proposals(self, box):
        _clear(box)
        ps = proposals.pending()
        box.pack_start(_label(f"OSからの提案: {len(ps)}件" if ps else "いま提案はありません。", bold=True), False, False, 0)
        box.pack_start(_label("採用すると確認ダイアログが出ます。見送った提案は二度と出ません。採用した変更は「履歴」から元に戻せます。", small=True, dim=True), False, False, 0)
        for p in ps:
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            row.pack_start(_label(f"[{KIND.get(p['kind'], p['kind'])}] {p['title']}", bold=True), False, False, 0)
            if p.get("detail"):
                row.pack_start(_label(p["detail"][:400], small=True, dim=True), False, False, 0)
            btns = Gtk.Box(spacing=6, margin_top=2)
            ok = Gtk.Button(label="採用…" if p["kind"] != "evolution" else "差分を確認…")
            ok.connect("clicked", lambda _b, pid=p["id"]: self.bg(lambda: proposals.accept(pid, self.confirm), "proposals"))
            no = Gtk.Button(label="見送る")
            no.connect("clicked", lambda _b, pid=p["id"]: (proposals.reject(pid), self.refresh("proposals")))
            btns.pack_start(ok, False, False, 0)
            btns.pack_start(no, False, False, 0)
            row.pack_start(btns, False, False, 0)
            box.pack_start(row, False, False, 0)
            box.pack_start(Gtk.Separator(), False, False, 0)
        # 新しいスキルをAIに作ってもらう
        box.pack_start(_label("新しい機能(スキル)をAIに頼む", bold=True), False, False, 0)
        r = Gtk.Box(spacing=6)
        e = Gtk.Entry(placeholder_text="例: 会議モードを作って(画面を消さず、通知を静かに)")
        b = Gtk.Button(label="AIに作ってもらう")

        def go(*_):
            t = e.get_text().strip()
            if not t:
                return
            self.bg(lambda: self._evolve(t), "proposals")
        e.connect("activate", go)
        b.connect("clicked", go)
        r.pack_start(e, True, True, 0)
        r.pack_start(b, False, False, 0)
        box.pack_start(r, False, False, 0)
        box.pack_start(_label("AIが作った案は、サンドボックスでテストに合格したものだけ差分つきで表示します。確認するまで何も変わりません。", small=True, dim=True), False, False, 0)

    def _evolve(self, text):
        r = evolution.propose_skill_from_text(text)
        if "error" in r:
            return r["error"]
        if r["status"] != "proposed":
            return "テストに通らなかったので提示しません"
        return evolution.apply(r["id"], self.confirm)

    # --- 診断 ---
    def fill_diagnose(self, box):
        _clear(box)
        rep = diagnose.load_report()
        head = Gtk.Box(spacing=8)
        head.pack_start(_label(f"自己診断(最終: {rep['ts'] or '未実行'})", bold=True), True, True, 0)
        b = Gtk.Button(label="今すぐ診断")
        b.connect("clicked", lambda *_: self.bg(lambda: diagnose.format_report([f.__dict__ for f in diagnose.run_and_record()]), "diagnose"))
        head.pack_start(b, False, False, 0)
        box.pack_start(head, False, False, 0)
        box.pack_start(_label("30分ごとに軽く自動チェック(ディスク・サービス・ログ・メモリ・起動時間・AIエンジン)。直す操作は確認のうえ実行します。", small=True, dim=True), False, False, 0)
        fs = rep["findings"]
        if not fs:
            box.pack_start(_label("✔ 問題は見つかっていません。"), False, False, 0)
        mark = {"crit": "✖ ", "warn": "▲ ", "info": "ℹ "}
        for f in fs:
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            row.pack_start(_label(mark.get(f["severity"], "") + f["title"], bold=True), False, False, 0)
            if f.get("detail"):
                row.pack_start(_label(f["detail"], small=True, dim=True), False, False, 0)
            if f.get("fix"):
                pid = next((p["id"] for p in proposals.pending("diag") if p["key"] == f"diag:{f['id']}"), None)
                if pid:
                    fx = Gtk.Button(label="直す…")
                    fx.set_halign(Gtk.Align.START)
                    fx.connect("clicked", lambda _b, pid=pid: self.bg(lambda: proposals.accept(pid, self.confirm), "diagnose"))
                    row.pack_start(fx, False, False, 0)
            box.pack_start(row, False, False, 0)
            box.pack_start(Gtk.Separator(), False, False, 0)

    # --- 履歴 ---
    def fill_history(self, box):
        _clear(box)
        from . import settings_flow
        head = Gtk.Box(spacing=8)
        head.pack_start(_label("変更の履歴", bold=True), True, True, 0)
        b = Gtk.Button(label="直前の変更を元に戻す…")
        b.connect("clicked", lambda *_: self.bg(lambda: settings_flow.undo_last(self.confirm), "history"))
        head.pack_start(b, False, False, 0)
        box.pack_start(head, False, False, 0)
        rec = changelog.recent(30)
        if not rec:
            box.pack_start(_label("まだ変更はありません。"), False, False, 0)
        for e in rec:
            t = f"{e['ts']}  {e['label']}: {e['before_text']} → {e['after_text']}" + ("   (取り消し済み)" if e["status"] == "undone" else "")
            box.pack_start(_label(t, small=True, dim=e["status"] == "undone"), False, False, 0)
        box.pack_start(_label("設定変更・スキルの追加・ショートカット・システム更新が記録されます。保存場所: " + changelog._path(), small=True, dim=True), False, False, 0)

    # --- 学習とスキル ---
    def fill_learning(self, box):
        _clear(box)
        box.pack_start(_label("端末内だけの学習", bold=True), False, False, 0)
        box.pack_start(_label(learning.summary(), small=True), False, False, 0)
        ms = learning.macros()
        for name in ms:
            r = Gtk.Box(spacing=8)
            r.pack_start(_label(f"ショートカット「{name}」"), True, True, 0)
            d = Gtk.Button(label="削除")
            d.connect("clicked", lambda _b, n=name: (learning.remove_macro(n), self.refresh("learning")))
            r.pack_start(d, False, False, 0)
            box.pack_start(r, False, False, 0)
        fg = Gtk.Button(label="学習した内容をすべて忘れる")
        fg.set_halign(Gtk.Align.START)
        fg.connect("clicked", lambda *_: (learning.forget(), self.refresh("learning")))
        box.pack_start(fg, False, False, 0)
        box.pack_start(Gtk.Separator(), False, False, 0)
        box.pack_start(_label("導入済みのスキル(AIが提案し、あなたが承認したもの)", bold=True), False, False, 0)
        sk = evolution.installed()
        if not sk:
            box.pack_start(_label("まだありません。「提案」タブでAIに作ってもらえます。", small=True, dim=True), False, False, 0)
        for s in sk:
            title = s["manifest"]["title"] if s["kind"] == "skill" else s["file"]
            box.pack_start(_label(f"・{title}  ({s['file']})", small=True), False, False, 0)

    # --- システムの復元・更新 ---
    def fill_system(self, box):
        _clear(box)
        head = Gtk.Box(spacing=8)
        head.pack_start(_label("システムのスナップショット", bold=True), True, True, 0)
        mk = Gtk.Button(label="今の状態を保存…")
        mk.connect("clicked", lambda *_: self.bg(lambda: ("保存しました: " + str(updater.snapshot("手動で保存"))) if self.confirm(
            Request("snapshot", "root-helper snapshot create", ["システムの保存", "管理者権限"], "設定・パッケージ一覧・Flatpak一覧を保存します",
                                                                          changes=[("スナップショット", "なし", "新規作成")])) else "【拒否】", "system"))
        up = Gtk.Button(label="更新を確認")
        up.connect("clicked", lambda *_: self.bg(lambda: updater.format_check(updater.check_updates()), "system"))
        ud = Gtk.Button(label="更新する…")
        ud.connect("clicked", lambda *_: self.bg(lambda: updater.run_update(self.confirm), "system"))
        for b in (mk, up, ud):
            head.pack_start(b, False, False, 0)
        box.pack_start(head, False, False, 0)
        box.pack_start(_label("更新・パッケージ導入の前には自動でスナップショットを作り、再起動後に異常があれば自動で元に戻します。"
                              "ブートメニューの「前のスナップショットで起動」からも戻せます。", small=True, dim=True), False, False, 0)
        lst = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.pack_start(lst, False, False, 0)
        lst.pack_start(_label("読み込み中…(管理者パスワードを求められることがあります)", small=True, dim=True), False, False, 0)

        def load():
            snaps = updater.list_snapshots()
            GLib.idle_add(self._fill_snaps, lst, snaps)
        threading.Thread(target=load, daemon=True).start()

    def _fill_snaps(self, lst, snaps):
        _clear(lst)
        if not snaps:
            lst.pack_start(_label("スナップショットはまだありません。", small=True), False, False, 0)
        for s in reversed(snaps):
            r = Gtk.Box(spacing=8)
            r.pack_start(_label(f"{s['ts']}  {s['label']}  [{s['backend']}]" + ("  ✔正常確認済み" if s.get("good") else ""), small=True), True, True, 0)
            b = Gtk.Button(label="この時点に戻す…")
            b.connect("clicked", lambda _x, sid=s["id"]: self.bg(lambda: updater.rollback_snapshot(sid, self.confirm), "system"))
            r.pack_start(b, False, False, 0)
            lst.pack_start(r, False, False, 0)
        lst.show_all()
        return False
