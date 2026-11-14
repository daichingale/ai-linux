#!/usr/bin/env python3
"""Xvfb + xfwm4 上で Super+J 入力支援を通しで検証する(ホスト用)。
他アプリ役のテキスト欄で文字を選択 → ime アクション → 候補 → 数字キー → 貼り付けを確認。
使い方: OLLAMA_HOST=... python3 tools/e2e-ime-xvfb.py [テキスト] [番号] [出力png]"""
import os, subprocess, sys, time, tempfile, textwrap

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
text = sys.argv[1] if len(sys.argv) > 1 else "日本語入力の制度を上げたい"
pick = sys.argv[2] if len(sys.argv) > 2 else "2"
png = sys.argv[3] if len(sys.argv) > 3 else "/tmp/ime-assist.png"
disp = ":77"
tmp = tempfile.mkdtemp()
env = dict(os.environ, DISPLAY=disp, HOME=tmp, PYTHONPATH=os.path.join(ROOT, "ai-assistant"), NO_AT_BRIDGE="1",
           XDG_RUNTIME_DIR=tmp, LANG="ja_JP.UTF-8")
os.makedirs(tmp + "/.config/mozc", exist_ok=True)
for f in ("config1.db", "user_dictionary.db"):
    src = os.path.join(ROOT, "build/mozc", f)
    if os.path.exists(src):
        subprocess.run(["cp", src, tmp + "/.config/mozc/"])
target = os.path.join(tmp, "target.py")
open(target, "w").write(textwrap.dedent(f'''
    import gi, sys
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk, GLib
    w = Gtk.Window(title="メモ帳(他のアプリ役)"); w.set_default_size(560, 220)
    tv = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR); b = tv.get_buffer()
    b.set_text("会議メモ: " + {text!r} + "\\n(下の行は選択していない文)")
    w.add(tv); w.show_all()
    def sel():
        s = b.get_start_iter(); s.forward_chars(6); e = s.copy(); e.forward_chars(len({text!r}))
        b.select_range(s, e); tv.grab_focus(); return False
    GLib.timeout_add(500, sel)
    def dump():
        open("{tmp}/target.txt", "w").write(b.get_text(b.get_start_iter(), b.get_end_iter(), False)); return True
    GLib.timeout_add(200, dump)
    w.connect("destroy", Gtk.main_quit); Gtk.main()
'''))
sh = f"""
set -e
Xvfb {disp} -screen 0 1024x640x24 >/dev/null 2>&1 &
sleep 1; xfwm4 --compositor=off >/dev/null 2>&1 &
sleep 2
python3 {target} >/dev/null 2>&1 &
sleep 2
python3 -m ai_assistant --no-show >{tmp}/assistant.log 2>&1 &
sleep 4
t0=$(date +%s.%N)
python3 -c "
import gi
from gi.repository import Gio, GLib
c=Gio.bus_get_sync(Gio.BusType.SESSION)
c.call_sync('jp.ailinux.Assistant','/jp/ailinux/Assistant','org.freedesktop.Application','ActivateAction',GLib.Variant('(sava{{sv}})',('ime',[],{{}})),None,0,-1)
" 
sleep 6
import -window root {png}
xdotool key {pick}
sleep 2
cat {tmp}/target.txt
"""
r = subprocess.run(["dbus-run-session", "--", "bash", "-c", sh], env=env, capture_output=True, text=True, timeout=120)
print(r.stdout, r.stderr[-1500:])
print(open(tmp + "/assistant.log").read()[-800:])
subprocess.run("pkill -f 'Xvfb :77'; pkill -f xfwm4; pkill -f ai_assistant; pkill -f target.py", shell=True)
