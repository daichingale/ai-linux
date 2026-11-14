#!/usr/bin/env python3
"""Xvfb + xfwm4 上で、設定変更の確認ダイアログ(今→変更後)・元に戻す・提案パネル・進化の差分ダイアログを通しで確認する(ホスト用)。
使い方: python3 tools/e2e-settings-xvfb.py [出力ディレクトリ]   (artifacts/ に settings-confirm.png などを作る)"""
import json, os, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "artifacts")
disp = ":78"
tmp = tempfile.mkdtemp()
env = dict(os.environ, DISPLAY=disp, HOME=tmp, PYTHONPATH=os.path.join(ROOT, "ai-assistant"), NO_AT_BRIDGE="1",
           XDG_RUNTIME_DIR=tmp, LANG="ja_JP.UTF-8", OLLAMA_HOST=os.environ.get("OLLAMA_HOST", "127.0.0.1:11555"))
os.chmod(tmp, 0o700)

DRIVER = r'''
import json, os, subprocess, sys, time
OUT = sys.argv[1]
def sh(*a, **k): return subprocess.run(a, capture_output=True, text=True, **k)
def shot(name):
    sh("import", "-window", "root", os.path.join(OUT, name + ".png")); print("shot", name, flush=True)
def act(name):
    import gi
    from gi.repository import Gio, GLib
    c = Gio.bus_get_sync(Gio.BusType.SESSION)
    c.call_sync("jp.ailinux.Assistant", "/jp/ailinux/Assistant", "org.freedesktop.Application", "ActivateAction",
                GLib.Variant("(sava{sv})", (name, [], {})), None, 0, -1)
def toggle():
    import gi
    from gi.repository import Gio, GLib
    c = Gio.bus_get_sync(Gio.BusType.SESSION)
    c.call_sync("jp.ailinux.Assistant", "/jp/ailinux/Assistant", "org.freedesktop.Application", "Activate",
                GLib.Variant("(a{sv})", ({},)), None, 0, -1)
def type_enter(text):
    sh("xdotool", "type", "--delay", "40", text); time.sleep(0.3); sh("xdotool", "key", "Return")
def dialog_click_ok(tabs=int(os.environ.get("TABS", "3"))):
    # 既定は「しない」。ダイアログにフォーカスを移し、Tabで「実行する/適用する」まで進んでEnter
    w = sh("xdotool", "search", "--name", "^確認$").stdout.split()[-1]
    sh("xdotool", "windowfocus", w); time.sleep(0.4)
    for _ in range(tabs):
        sh("xdotool", "key", "Tab"); time.sleep(0.2)
    sh("xdotool", "key", "Return")
def xf(prop, ch="xsettings"):
    return sh("xfconf-query", "-c", ch, "-p", prop).stdout.strip()

# 先に提案を仕込む(ローカルAIが作った想定: 進化=スキル / 診断=サービス再起動 / 自己チューニング)
from ai_assistant import evolution, proposals
skill = {"schema": 1, "name": "focus_mode", "version": "1.0.0", "title": "集中モード", "description": "作業に集中するための設定セット",
         "triggers": ["集中モード"], "explanation": "画面をダークにして音量を下げ、ナイトライトをつけます。", "author": "ローカルAI",
         "actions": [{"type": "setting", "key": "dark_mode", "value": "on"}, {"type": "setting", "key": "volume", "value": "10"},
                     {"type": "setting", "key": "night_light", "value": "medium"}]}
evolution.create_proposal("skill", "focus_mode", json.dumps(skill, ensure_ascii=False, indent=2) + "\n", "スキル追加: 集中モード", skill["explanation"])
proposals.add("diag", "diag:svc_system_bluetooth.service", "サービス bluetooth.service が失敗しています", "systemd: failed。再起動で直る場合があります。",
              {"fix": {"label": "サービスを再起動", "cmds": [["sudo", "-A", "systemctl", "restart", "bluetooth.service"]]}})
proposals.add("tune", "tune:ai_context=2048", "AIの応答が遅めです(平均 3.1 文字/秒)", "文脈の長さを 4096 → 2048 にすると速くなります。",
              {"key": "ai_context", "value": "2048"})

subprocess.Popen([sys.executable, "-m", "ai_assistant", "--no-show"], stdout=open(os.environ["HOME"] + "/assistant.log", "w"), stderr=subprocess.STDOUT)
time.sleep(5)
toggle(); time.sleep(1.5)
before = xf("/Net/ThemeName")
type_enter("ダークモードにして、文字を大きくして")
time.sleep(3.5)
shot("settings-confirm")
dialog_click_ok(); time.sleep(2.5)
after = xf("/Net/ThemeName")
print("theme before/after:", before, "->", after, "font:", xf("/Gtk/FontName"))
shot("settings-applied")
type_enter("元に戻して"); time.sleep(3)
shot("settings-undo")
dialog_click_ok(); time.sleep(2.5)
print("theme after undo:", xf("/Net/ThemeName"), "font:", xf("/Gtk/FontName"))
shot("settings-undone")
act("panel"); time.sleep(2.5)
shot("panel-proposals")
# 進化の提案: 「差分を確認…」→ 差分ダイアログ(適用する/やめる)
skill_file = os.environ["HOME"] + "/.local/share/ai-assistant/skills/focus_mode.json"
def click(x, y):
    sh("xdotool", "mousemove", str(x), str(y)); time.sleep(0.4); sh("xdotool", "click", "1")
for n in range(2, 9):
    click(639, 197); time.sleep(2.5)
    if n == 2:
        shot("evolution-diff")
    dialog_click_ok(n); time.sleep(2)
    if os.path.exists(skill_file):
        print("evolution applied with tabs", n, flush=True)
        break
print("skill file exists:", os.path.exists(skill_file), flush=True)
time.sleep(1)
shot("evolution-applied")
sh("xdotool", "windowfocus", sh("xdotool", "search", "--name", "^AIアシスタント$").stdout.split()[0]); time.sleep(0.5)
type_enter("集中モードにして"); time.sleep(3.5)
shot("skill-run-confirm")
'''
open(os.path.join(tmp, "driver.py"), "w").write(DRIVER)
os.makedirs(OUT, exist_ok=True)
sh = f"""
Xvfb {disp} -screen 0 1280x860x24 >/dev/null 2>&1 &
sleep 1; xfwm4 --compositor=off >/dev/null 2>&1 &
sleep 2
xfconf-query -c xsettings -p /Net/ThemeName -n -t string -s Adwaita
xfconf-query -c xsettings -p /Gtk/FontName -n -t string -s 'Noto Sans CJK JP 10'
python3 {tmp}/driver.py {OUT}
"""
r = subprocess.run(["dbus-run-session", "--", "bash", "-c", sh], env=env, capture_output=True, text=True, timeout=240)
print(r.stdout, r.stderr[-1500:])
print(open(tmp + "/assistant.log").read()[-1500:])
print("data dir:", tmp)
subprocess.run("pkill -f 'Xvfb :78'; pkill -f xfwm4; pkill -f 'ai_assistant --no-show'", shell=True)
