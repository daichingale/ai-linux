#!/usr/bin/env python3
"""QEMU TCG measurements for v0.8 (daemon RSS, footer, research shots).

Usage: python3 /tmp/v08-measure.py --iso PATH --tag v08-after [--shots]
"""
import argparse, os, re, shutil, socket, subprocess, sys, time, threading

ART = "/workspace/ai-linux/artifacts"
APPEND = (
    "boot=live components quiet splash loglevel=3 vt.global_cursor_default=0 "
    "locales=ja_JP.UTF-8 keyboard-layouts=jp keyboard-model=jp106 "
    "timezone=Asia/Tokyo username=user hostname=ai-linux console=ttyS0 console=tty0 "
    "systemd.debug-shell=ttyS1 plymouth.ignore-serial-consoles"
)
QMP, SPORT, DPORT = 44664, 6675, 6676

GUEST_SH = r'''#!/bin/sh
set -u
export LANG=C
U=user
export DISPLAY=:0
echo MARK_START $(cut -d. -f1 /proc/uptime)

i=0
while [ "$i" -lt 90 ]; do
  if su -s /bin/sh -c 'DISPLAY=:0 xset q >/dev/null 2>&1' "$U"; then
    echo X_OK up=$(cut -d. -f1 /proc/uptime)
    break
  fi
  i=$((i+1)); sleep 2
done

# 自動起動の常駐を待つ
j=0
while [ "$j" -lt 40 ]; do
  if pgrep -u "$U" -f 'ai-assistant' >/dev/null 2>&1 || pgrep -u "$U" -f 'python3 -m ai_assistant' >/dev/null 2>&1; then
    echo ASSISTANT_UP up=$(cut -d. -f1 /proc/uptime)
    break
  fi
  j=$((j+1)); sleep 1
done
sleep 3

echo '--- processes ---'
ps -u "$U" -o rss=,pid=,args= || true
daemon_kb=$(ps -u "$U" -o rss=,args= | awk 'BEGIN{s=0} /ai-assistant-daemon/ {s+=$1} END{print s+0}')
gui_kb=$(ps -u "$U" -o rss=,args= | awk 'BEGIN{s=0} /ai-assistant/ && !/ai-assistant-daemon/ && !/ai-assistant-toggle/ && !/ai-researchd/ && !/measure/ {s+=$1} END{print s+0}')
py_kb=$(ps -u "$U" -o rss=,args= | awk 'BEGIN{s=0} /python3 -m ai_assistant/ {s+=$1} END{print s+0}')
asst_kb=$daemon_kb
if [ "$asst_kb" -eq 0 ]; then asst_kb=$gui_kb; fi
if [ "$asst_kb" -eq 0 ]; then asst_kb=$py_kb; fi
echo "AI_ASSISTANT_IDLE_RSS_KB: $asst_kb"
echo "AI_ASSISTANT_DAEMON_RSS_KB: $daemon_kb"
echo "AI_ASSISTANT_GUI_RSS_KB: $gui_kb"
echo "AI_ASSISTANT_PY_RSS_KB: $py_kb"

if systemd-analyze >/tmp/sa.out 2>/tmp/sa.err; then
  echo ANALYZE_OK
  cat /tmp/sa.out
  echo ANALYZE_END
fi

# 窓が開いていれば一度閉じる
if su -s /bin/sh -c 'DISPLAY=:0 timeout 5 wmctrl -l' "$U" 2>/dev/null | grep -qiE 'AIアシスタント|AI Assistant'; then
  su -s /bin/sh -c 'DISPLAY=:0 timeout 8 /usr/local/bin/ai-assistant-toggle' "$U" >/dev/null 2>&1 || true
  sleep 0.8
fi
start=$(date +%s.%N)
su -s /bin/sh -c 'DISPLAY=:0 timeout 8 /usr/local/bin/ai-assistant-toggle' "$U" >/dev/null 2>&1 || true
j=0; ok=0
while [ "$j" -lt 80 ]; do
  if su -s /bin/sh -c 'DISPLAY=:0 timeout 5 wmctrl -l' "$U" 2>/dev/null | grep -qiE 'AIアシスタント|AI Assistant'; then ok=1; break; fi
  j=$((j+1)); sleep 0.05
done
end=$(date +%s.%N)
python3 -c "print('HOTKEY_TOGGLE: {:.3f}s ok=$ok'.format(float('$end')-float('$start')))"

echo '--- rule-intent ---'
if su -s /bin/sh -c 'command -v ai-assistant >/dev/null && ai-assistant --help 2>&1 | grep -q bench-intent' "$U"; then
  su -s /bin/sh -c 'ai-assistant --bench-intent' "$U" || true
else
  su -s /bin/sh -c 'cd /usr/lib/ai-linux && PYTHONUNBUFFERED=1 python3 - <<"PY"
import time
from ai_assistant import settings_intent as si, media_intent as mi
texts=["音量を30%にして","この動画をmp4にして","Firefoxを開いて","履歴書を探して","画面全体のスクリーンショットを撮って","ダークモードにして"]
for t in texts:
    a=time.perf_counter(); si.parse_rules(t); mi.parse_rules(t); b=time.perf_counter()
    print("rules %r: %.3fms" % (t, (b-a)*1000))
PY
' "$U" || true
fi

echo '--- cold-start ---'
pkill -u "$U" -f '/usr/local/bin/ai-assistant' >/dev/null 2>&1 || true
pkill -u "$U" -f 'python3 -m ai_assistant' >/dev/null 2>&1 || true
sleep 1
start=$(date +%s.%N)
su -s /bin/sh -c 'DISPLAY=:0 /usr/local/bin/ai-assistant' "$U" >/dev/null 2>&1 &
j=0; ok=0
while [ "$j" -lt 80 ]; do
  if su -s /bin/sh -c 'DISPLAY=:0 timeout 5 wmctrl -l' "$U" 2>/dev/null | grep -qiE 'AIアシスタント|AI Assistant'; then ok=1; break; fi
  j=$((j+1)); sleep 0.05
done
end=$(date +%s.%N)
python3 -c "print('COLD_START: {:.3f}s ok=$ok'.format(float('$end')-float('$start')))"
echo MARK_END $(cut -d. -f1 /proc/uptime)
'''

RESEARCH_SHOT = r'''#!/bin/sh
export DISPLAY=:0 LANG=ja_JP.UTF-8
# 確認ダイアログだけを閉じ、アシスタント本体は隠さない
su -s /bin/sh - user -c 'export DISPLAY=:0
wid=$(timeout 5 xdotool search --name "^確認$" 2>/dev/null | tail -1)
if [ -n "$wid" ]; then
  xdotool windowactivate --sync "$wid" key Escape
  sleep 0.4
fi
if ! timeout 5 wmctrl -l 2>/dev/null | grep -qE "AIアシスタント|AI Assistant"; then
  /usr/local/bin/ai-assistant-toggle || setsid nohup /usr/local/bin/ai-assistant >/tmp/ai-assistant.out 2>&1 &
  i=0
  while [ "$i" -lt 30 ]; do
    timeout 5 wmctrl -l 2>/dev/null | grep -qE "AIアシスタント|AI Assistant" && break
    i=$((i+1)); sleep 0.25
  done
fi
'
mkdir -p /home/user/調べ物 /home/user/.local/share/ai-assistant/research
cat > /home/user/調べ物/2026-11-16-Rustの所有権.md << 'MD'
# Rust の所有権

所有権(ownership)は、各値がただ一つの所有者を持ち、所有者がスコープを抜けると破棄される、という Rust のメモリ管理の中心です。借用とライフタイムで、コピーせずに参照を渡せます。

## 出典
- https://doc.rust-lang.org/book/ch04-00-understanding-ownership.html
- https://ja.wikipedia.org/wiki/Rust
MD
python3 - << 'PY'
import json
from pathlib import Path
d = Path("/home/user/.local/share/ai-assistant/research")
d.mkdir(parents=True, exist_ok=True)
job = {
    "id": "20261116-demo",
    "topic": "Rustの所有権",
    "status": "done",
    "cancel_requested": False,
    "created": "2026-11-16T10:00:00",
    "updated": "2026-11-16T10:05:00",
    "report_path": "/home/user/調べ物/2026-11-16-Rustの所有権.md",
    "error": None,
    "sources": ["https://doc.rust-lang.org/book/ch04-00-understanding-ownership.html"],
}
(d / "jobs.json").write_text(json.dumps({"jobs": [job]}, ensure_ascii=False, indent=2), encoding="utf-8")
print("JOB_WRITTEN")
PY
chown -R user:user /home/user/調べ物 /home/user/.local/share/ai-assistant || true
su -s /bin/sh - user << 'EOU'
export DISPLAY=:0 LANG=ja_JP.UTF-8 HOME=/home/user
export XDG_RUNTIME_DIR=/run/user/$(id -u)
export DBUS_SESSION_BUS_ADDRESS="unix:path=${XDG_RUNTIME_DIR}/bus"
wid=$(timeout 5 wmctrl -l 2>/dev/null | awk '/AIアシスタント|AI Assistant/{print $1; exit}')
if [ -n "$wid" ]; then
  wmctrl -ia "$wid" || true
  sleep 0.3
  if command -v xclip >/dev/null 2>&1; then
    printf '%s' '調べ物の状況' | xclip -selection clipboard
    xdotool windowactivate --sync "$wid" key --clearmodifiers ctrl+v
  fi
  sleep 0.2
  xdotool key Return
  sleep 1.5
fi
# メモも開いて、通知を長く出す
if command -v mousepad >/dev/null 2>&1; then
  setsid nohup mousepad /home/user/調べ物/2026-11-16-Rustの所有権.md >/dev/null 2>&1 &
  sleep 0.8
  mwid=$(timeout 5 wmctrl -l 2>/dev/null | awk '/Rustの所有権/{print $1; exit}')
  if [ -n "$mwid" ]; then
    wmctrl -ir "$mwid" -e 0,640,80,520,480 || true
  fi
fi
notify-send -t 30000 -u normal -i ai-assistant -a "AIアシスタント" "調べ物がまとまりました" "「Rustの所有権」のメモを保存しました。
/home/user/調べ物/2026-11-16-Rustの所有権.md" || true
sleep 1
echo RESEARCH_INNER_DONE
EOU
'''

def log(s, path):
    print(s, flush=True)
    with open(path, "a") as f:
        f.write(s if s.endswith("\n") else s + "\n")

def extract(iso, dest):
    os.makedirs(dest, exist_ok=True)
    k, i = os.path.join(dest, "vmlinuz"), os.path.join(dest, "initrd.img")
    subprocess.check_call([
        "bash", "-lc",
        "xorriso -osirrox on -indev %s -extract /live/vmlinuz %s -extract /live/initrd.img %s"
        % (iso, k, i)
    ])
    return k, i

def qmp_connect(port, tries=50):
    for _ in range(tries):
        try:
            s = socket.create_connection(("127.0.0.1", port), timeout=2)
            s.settimeout(3)
            s.recv(4096)
            s.sendall(b'{ "execute": "qmp_capabilities" }\n')
            s.recv(4096)
            return s
        except OSError:
            time.sleep(0.3)
    return None

def qmp_cmd(s, cmd, timeout=8):
    if s is None:
        return None
    try:
        s.settimeout(timeout)
        s.sendall((cmd + "\n").encode())
        data = b""
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                chunk = s.recv(65536)
                if not chunk:
                    break
                data += chunk
                if b'"return"' in data or b'"error"' in data:
                    break
            except socket.timeout:
                break
        return data.decode("utf-8", "replace")
    except Exception:
        return None

def screendump(qmp, path):
    qmp_cmd(qmp, '{ "execute": "screendump", "arguments": { "filename": "%s" } }' % path)
    return os.path.exists(path) and os.path.getsize(path) > 100

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--iso", required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--shots", action="store_true")
    ap.add_argument("--boot-dir", default="")
    args = ap.parse_args()
    os.makedirs(ART, exist_ok=True)
    slog = os.path.join(ART, "%s-serial.log" % args.tag)
    dlog = os.path.join(ART, "%s-debug.log" % args.tag)
    out = os.path.join(ART, "%s-measure.txt" % args.tag)
    qlogp = os.path.join(ART, "qemu-%s.log" % args.tag)
    open(slog, "w").close(); open(dlog, "w").close()
    L = lambda s: log(s, slog)

    boot_dir = args.boot_dir or ("/tmp/v08-boot-%s" % args.tag)
    L("extracting from %s -> %s" % (args.iso, boot_dir))
    k, initrd = extract(args.iso, boot_dir)
    L("kernel %s initrd %s" % (k, initrd))

    cmd = [
        "sudo", "-n", "qemu-system-x86_64",
        "-machine", "q35,accel=tcg", "-cpu", "qemu64", "-smp", "4", "-m", "4096",
        "-kernel", k, "-initrd", initrd, "-append", APPEND,
        "-cdrom", args.iso, "-vga", "std", "-display", "none",
        "-qmp", "tcp:127.0.0.1:%d,server,nowait" % QMP,
        "-serial", "tcp:127.0.0.1:%d,server,nowait" % SPORT,
        "-serial", "tcp:127.0.0.1:%d,server,nowait" % DPORT,
        "-netdev", "user,id=n0", "-device", "virtio-net-pci,netdev=n0",
    ]
    qlog = open(qlogp, "w")
    q = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=qlog, stderr=subprocess.STDOUT)
    L("qemu pid %d" % q.pid)
    time.sleep(1.5)
    if q.poll() is not None:
        L("qemu died: " + open(qlogp).read())
        return 1

    qmp = qmp_connect(QMP)
    L("qmp %s" % ("ok" if qmp else "fail"))

    def connect(port, name, tries=40):
        for _ in range(tries):
            try:
                s = socket.create_connection(("127.0.0.1", port), timeout=3)
                s.settimeout(1)
                L("%s connected" % name)
                return s
            except OSError:
                time.sleep(0.4)
        L("%s failed" % name)
        return None

    cons, dbg = connect(SPORT, "console"), connect(DPORT, "debug-shell")
    if not dbg:
        subprocess.run(["sudo", "-n", "kill", str(q.pid)], check=False)
        return 1

    stop = False
    st = {"buf": [], "raw": [""], "lock": threading.Lock()}

    def reader():
        acc = b""
        while not stop:
            try:
                d = dbg.recv(4096)
                if not d:
                    time.sleep(0.2)
                    continue
                acc += d.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
                while b"\n" in acc:
                    line, acc = acc.split(b"\n", 1)
                    s = line.decode("utf-8", "replace")
                    with st["lock"]:
                        st["buf"].append(s)
                        st["raw"][0] = "\n".join(st["buf"]) + "\n" + acc.decode("utf-8", "replace")
                    with open(dlog, "a") as f:
                        f.write(s + "\n")
                with st["lock"]:
                    st["raw"][0] = "\n".join(st["buf"]) + "\n" + acc.decode("utf-8", "replace")
            except socket.timeout:
                continue
            except Exception as e:
                L("reader %s" % e)
                time.sleep(0.5)

    threading.Thread(target=reader, daemon=True).start()

    def text():
        with st["lock"]:
            return st["raw"][0] if st["raw"][0] else "\n".join(st["buf"])

    def wait_for(pat, timeout=180):
        rx = re.compile(pat)
        t0 = time.time()
        while time.time() - t0 < timeout:
            if rx.search(text()):
                return True
            time.sleep(0.3)
        return False

    def send(s):
        if not s.endswith("\n"):
            s += "\n"
        dbg.sendall(s.encode())

    L("waiting debug shell")
    t0 = time.time()
    got = False
    while time.time() - t0 < 180:
        send("echo ROOT_OK $(whoami)\n")
        if wait_for(r"(?m)^ROOT_OK root", timeout=5):
            got = True
            break
        L("... t=%.0f" % (time.time() - t0))
        if q.poll() is not None:
            L("qemu died")
            break
    if not got:
        L("NO shell")
        open(os.path.join(ART, "%s-extract.txt" % args.tag), "w").write(text())
        subprocess.run(["sudo", "-n", "kill", str(q.pid)], check=False)
        return 2
    L("shell ok wall=%.1fs" % (time.time() - t0))
    send("export LANG=C.UTF-8 PS1='# '\n")

    # heredoc (short lines) — 長い 1 行の echo|base64 は tty の行長制限で壊れる
    send("cat > /tmp/measure.sh << 'ENDOFMEASURE'\n")
    for line in GUEST_SH.splitlines(True):
        send(line if line.endswith("\n") else line + "\n")
    send("ENDOFMEASURE\n")
    send("chmod +x /tmp/measure.sh; wc -c /tmp/measure.sh; echo SCRIPT_READY\n")
    if not wait_for(r"(?m)^SCRIPT_READY", timeout=20):
        L("script not written")
        subprocess.run(["sudo", "-n", "kill", str(q.pid)], check=False)
        return 3
    L("running measure (wait for X + assistant)")
    send("stdbuf -oL /tmp/measure.sh; echo MEASURE_RC:$?\n")
    if not wait_for(r"(?m)^MEASURE_RC:", timeout=600):
        L("measure timed out")
        open(os.path.join(ART, "%s-extract.txt" % args.tag), "w").write(text())
        subprocess.run(["sudo", "-n", "kill", str(q.pid)], check=False)
        return 4
    t = text()
    open(os.path.join(ART, "%s-extract.txt" % args.tag), "w").write(t)
    keys = []
    for line in t.splitlines():
        if any(s in line for s in (
            "MARK_", "ANALYZE", "Startup finished", "MEASURE_RC", "X_OK",
            "ASSISTANT_UP", "AI_ASSISTANT_", "HOTKEY_TOGGLE", "COLD_START",
            "rules ",
        )):
            keys.append(line)
    open(out, "w").write("\n".join(keys) + "\n")
    L("wrote " + out)
    L("\n".join(keys))

    if args.shots and qmp:
        send("cat > /tmp/research-shot.sh << 'ENDOFSHOT'\n")
        for line in RESEARCH_SHOT.splitlines(True):
            send(line if line.endswith("\n") else line + "\n")
        send("ENDOFSHOT\n")
        send("chmod +x /tmp/research-shot.sh; echo SHOTSCRIPT_READY\n")
        if not wait_for(r"(?m)^SHOTSCRIPT_READY", timeout=20):
            L("research-shot.sh not written")
        shotdir = "/tmp/v08-shots-%s" % args.tag
        os.makedirs(shotdir, exist_ok=True)
        send("""su -s /bin/sh - user << 'EOS'
export DISPLAY=:0
if ! timeout 5 wmctrl -l 2>/dev/null | grep -qE 'AIアシスタント|AI Assistant'; then
  setsid nohup /usr/local/bin/ai-assistant >/tmp/ai-assistant.out 2>&1 &
  i=0
  while [ "$i" -lt 40 ]; do
    timeout 5 wmctrl -l 2>/dev/null | grep -qE 'AIアシスタント|AI Assistant' && break
    i=$((i+1)); sleep 0.25
  done
fi
echo '--- windows ---'
timeout 5 wmctrl -l || true
ps -u user -o rss=,pid=,args= | grep -v grep | grep ai-assistant || true
echo WIN_LIST_DONE
EOS
""")
        wait_for(r"(?m)^WIN_LIST_DONE", timeout=40)
        time.sleep(1.5)
        p1 = os.path.join(shotdir, "assistant.ppm")
        if screendump(qmp, p1):
            dst = os.path.join(ART, "rust-assistant.png")
            subprocess.check_call(["convert", p1, dst])
            L("saved %s" % dst)
        send("""su -s /bin/sh - user << 'EOS'
export DISPLAY=:0
wid=$(timeout 5 wmctrl -l 2>/dev/null | awk '/AIアシスタント|AI Assistant/{print $1; exit}')
echo "WID=$wid"
if [ -n "$wid" ]; then
  wmctrl -ia "$wid" || true
  sleep 0.4
  # クリップボード経由で日本語を入れる(xdotool type は環境により失敗する)
  if command -v xclip >/dev/null 2>&1; then
    printf '%s' 'ダークモードにして' | xclip -selection clipboard
    xdotool windowactivate --sync "$wid" key --clearmodifiers ctrl+v
  else
    xdotool windowactivate --sync "$wid" type --clearmodifiers --delay 40 'ダークモードにして'
  fi
  sleep 0.3
  xdotool key Return
fi
sleep 1
echo TYPED
EOS
""")
        wait_for(r"(?m)^TYPED", timeout=40)
        time.sleep(3)
        p2 = os.path.join(shotdir, "confirm.ppm")
        if screendump(qmp, p2):
            dst = os.path.join(ART, "rust-confirm.png")
            subprocess.check_call(["convert", p2, dst])
            L("saved %s" % dst)

        # 調べ物: 確認を閉じ、報告と通知を出して撮影する
        send("bash /tmp/research-shot.sh; echo RESEARCH_READY\n")
        wait_for(r"(?m)^RESEARCH_READY", timeout=50)
        time.sleep(1.2)
        p3 = os.path.join(shotdir, "research-job.ppm")
        if screendump(qmp, p3):
            dst = os.path.join(ART, "research-job.png")
            subprocess.check_call(["convert", p3, dst])
            L("saved %s" % dst)
        p4 = os.path.join(shotdir, "research-notify.ppm")
        if screendump(qmp, p4):
            dst = os.path.join(ART, "research-notify.png")
            subprocess.check_call(["convert", p4, dst])
            L("saved %s" % dst)

    subprocess.run(["sudo", "-n", "kill", str(q.pid)], check=False)
    try:
        q.wait(timeout=8)
    except Exception:
        subprocess.run(["sudo", "-n", "kill", "-9", str(q.pid)], check=False)
    L("done")
    return 0

if __name__ == "__main__":
    sys.exit(main())
