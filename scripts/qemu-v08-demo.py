#!/usr/bin/env python3
"""Live desktop screenshots of v0.8 features (hwprobe, filesearch, backup, win alts)."""
import os, re, socket, subprocess, sys, time, threading

ISO = sys.argv[1] if len(sys.argv) > 1 else "/workspace/ai-linux/out/ai-linux-amd64.hybrid.iso"
ART = "/workspace/ai-linux/artifacts"
K, I = "/tmp/v08-boot/vmlinuz", "/tmp/v08-boot/initrd.img"
APPEND = (
    "boot=live components quiet loglevel=3 locales=ja_JP.UTF-8 timezone=Asia/Tokyo "
    "keyboard-layouts=jp username=user hostname=ai-linux console=ttyS0 "
    "systemd.debug-shell=ttyS1 plymouth.ignore-serial-consoles"
)
QMP, DPORT, MON = 44764, 6776, "/tmp/v08-demo.mon"
qlog = open("/tmp/v08-demo-qemu.log", "w")

cmd = [
    "sudo", "-n", "qemu-system-x86_64",
    "-machine", "q35,accel=tcg", "-cpu", "qemu64", "-smp", "4", "-m", "4096",
    "-kernel", K, "-initrd", I, "-append", APPEND,
    "-cdrom", ISO, "-vga", "std", "-display", "none",
    "-monitor", "unix:%s,server,nowait" % MON,
    "-serial", "null", "-serial", "tcp:127.0.0.1:%d,server,nowait" % DPORT,
]
q = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=qlog, stderr=subprocess.STDOUT)
print("qemu", q.pid, flush=True)
time.sleep(2)
subprocess.run(["sudo", "-n", "chmod", "666", MON], check=False)

dbg = None
t0 = time.time()
while time.time() - t0 < 90:
    try:
        dbg = socket.create_connection(("127.0.0.1", DPORT), timeout=2)
        dbg.settimeout(1)
        break
    except OSError:
        time.sleep(0.4)
if not dbg:
    print("NO_DEBUG"); sys.exit(1)
print("connected", round(time.time()-t0,1), flush=True)

buf = []
def reader():
    acc = b""
    while True:
        try:
            d = dbg.recv(4096)
            if not d:
                time.sleep(0.2); continue
            acc += d.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            while b"\n" in acc:
                line, acc = acc.split(b"\n", 1)
                buf.append(line.decode("utf-8", "replace"))
        except socket.timeout:
            continue
        except Exception:
            break
threading.Thread(target=reader, daemon=True).start()

def text():
    return "\n".join(buf)
def wait_for(pat, t=120):
    rx = re.compile(pat)
    t1 = time.time()
    while time.time() - t1 < t:
        if rx.search(text()):
            return True
        if q.poll() is not None:
            return False
        time.sleep(0.3)
    return False
def send(s):
    if not s.endswith("\n"):
        s += "\n"
    dbg.sendall(s.encode())

ok = False
t0 = time.time()
while time.time() - t0 < 150:
    send("echo ROOT_OK $(whoami)\n")
    if wait_for(r"(?m)^ROOT_OK root", 5):
        ok = True
        break
    print("wait shell", round(time.time()-t0), flush=True)
if not ok:
    print("NO root"); sys.exit(2)
print("root", flush=True)

# wait for graphical / X
send(r"""
for i in $(seq 1 90); do
  if sudo -u user -H DISPLAY=:0 xset q >/dev/null 2>&1; then echo X_OK; break; fi
  sleep 2
done
""")
if not wait_for(r"(?m)^X_OK", 180):
    print("NO X"); 
    # still try
else:
    print("X up", flush=True)

demo = r'''#!/bin/bash
set -u
export LANG=ja_JP.UTF-8 LC_ALL=ja_JP.UTF-8
mkdir -p "$HOME/Documents" "$HOME/USBバックアップ"
printf '来年の春に京都の寺と和菓子を楽しむ旅行の計画。\n' > "$HOME/Documents/京都旅行.md"
printf '牛乳と卵を買う。\n' > "$HOME/Documents/買い物.txt"
echo "===== 機種判定 (ai-hwprobe) ====="
ai-hwprobe --write "$HOME/.config/ai-linux/hwprofile.json" 2>/dev/null | python3 -c 'import sys,json
t=sys.stdin.read()
try:
 p=json.loads(t)
 h=p["hardware"]; c=p["choice"]
 print("メモリ: {}GB  物理コア: {}  AVX2: {}  GPU数: {}".format(h.get("mem_gb"), h.get("physical_cores"), h.get("avx2"), len(h.get("gpus") or [])))
 print("モデル: {}  文脈: {}  スレッド: {}  GPUオフロード: {}".format(c.get("model"), c.get("num_ctx"), c.get("num_thread"), c.get("gpu_offload")))
 print("理由:", c.get("reason"))
except Exception as e:
 print(t[:2000])
'
echo
echo "===== Windows の Word の代わり ====="
printf "n\n" | ai-assistant --cli "WindowsのWordの代わりは？" 2>/dev/null | sed -n "1,20p"
echo
echo "===== 本文検索 ====="
ai-filesearch index >/tmp/idx-out.txt
ai-filesearch query 京都
echo
echo "===== 文書バックアップ ====="
ai-backup set-target "$HOME/USBバックアップ"
ai-backup run
printf "変更後の京都メモ\n" > "$HOME/Documents/京都旅行.md"
echo "---- 復元の予告 ----"
ai-backup preview 最新
echo
echo "(この画面は v0.8 のデモです。復元は確認のうえで行います)"
sleep 300
'''

# write demo script as user
send("cat > /tmp/v08-demo.sh << 'DEMEOF'\n")
for line in demo.splitlines(True):
    send(line if line.endswith("\n") else line+"\n")
send("DEMEOF\n")
send("chmod 755 /tmp/v08-demo.sh && cp /tmp/v08-demo.sh /home/user/v08-demo.sh && chown user:user /home/user/v08-demo.sh && echo DEMO_SCRIPT\n")
if not wait_for(r"(?m)^DEMO_SCRIPT", 30):
    print("script upload failed"); 
else:
    print("script ready", flush=True)

# hide existing windows a bit, open a large terminal
send("""sudo -u user -H env DISPLAY=:0 LANG=ja_JP.UTF-8 xfce4-terminal --fullscreen --hide-menubar --hide-scrollbar -T 'AI Linux v0.8' -e 'bash -lc /tmp/v08-demo.sh' >/dev/null 2>&1 &
sleep 2
echo TERM_STARTED
""")
if not wait_for(r"(?m)^TERM_STARTED", 20):
    print("term start timeout")
# give the demo time to finish commands (index+probe)
time.sleep(25)

def shot(name):
    ppm = "/tmp/%s.ppm" % name
    png = os.path.join(ART, name + ".png")
    subprocess.run("printf 'screendump %s\\n' | sudo -n timeout 8 socat -t 5 - UNIX-CONNECT:%s >/dev/null 2>&1" % (ppm, MON), shell=True)
    time.sleep(1)
    subprocess.run(["sudo", "-n", "chmod", "a+r", ppm], check=False)
    if os.path.isfile(ppm) and os.path.getsize(ppm) > 0:
        subprocess.run(["convert", ppm, png], check=False)
        print("saved", png, os.path.getsize(png) if os.path.isfile(png) else 0, flush=True)
    else:
        print("no ppm", name, flush=True)

shot("v08-features")
# also a desktop overview: kill terminal? keep it, also take as-is
print("done shots", flush=True)
subprocess.run(["sudo", "-n", "kill", str(q.pid)], check=False)
try:
    q.wait(timeout=8)
except Exception:
    subprocess.run(["sudo", "-n", "kill", "-9", str(q.pid)], check=False)
print("DEMO_RC:0", flush=True)
