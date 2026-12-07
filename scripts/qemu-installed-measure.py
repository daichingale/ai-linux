#!/usr/bin/env python3
"""インストール済みディスクの測定(起動時間・アイドルメモリ・AI の初回トークン・lynis・待ち受け・セキュリティ確認)。
使い方: qemu-installed-measure.py --b /tmp/v10-inst --tag v10 [--runs 2] [--perf] [--lynis] [--sec]
v0.9/v1.0 と同じ条件: TCG qemu64 4GB/4CPU、OVMF、インストール済みの kernel/initrd を -kernel で渡す(GRUB の 3 秒は含まない)。"""
import argparse, glob, os, re, socket, subprocess, sys, time, tempfile
ap = argparse.ArgumentParser()
ap.add_argument("--b", required=True); ap.add_argument("--tag", required=True)
ap.add_argument("--runs", type=int, default=2); ap.add_argument("--perf", action="store_true")
ap.add_argument("--lynis", action="store_true"); ap.add_argument("--sec", action="store_true")
ap.add_argument("--shot", action="store_true")
A = ap.parse_args()
B = A.b; ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ART = os.path.join(ROOT, "artifacts"); REPORT = os.path.join(ART, f"{A.tag}-installed-measure.txt")
ansi = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\r")
def L(s):
    print(s, flush=True); open(REPORT, "a").write(s + "\n")
def sh(*a, **k): return subprocess.run(list(a), capture_output=True, text=True, **k)

disk = f"{B}/disk.img"
off = None
for line in sh("/usr/sbin/parted", "-sm", disk, "unit", "B", "print").stdout.splitlines():
    f = line.split(":")
    if len(f) > 4 and f[4] == "ext4":
        off = (int(f[1].rstrip("B")), int(f[2].rstrip("B"))); break
mp = tempfile.mkdtemp()
st, en = off
subprocess.run(["sudo", "-n", "mount", "-o", f"loop,offset={st},sizelimit={en-st+1}", disk, mp], check=True)
kv = sorted(sh("sudo", "-n", "sh", "-c", f"ls {mp}/boot/vmlinuz-*").stdout.split())[-1]; ver = kv.split("vmlinuz-")[1]
subprocess.run(["sudo", "-n", "cp", kv, f"{mp}/boot/initrd.img-{ver}", B + "/"]); subprocess.run(["sudo", "-n", "sh", "-c", f"chmod a+r {B}/*-{ver}"])
uuid = re.search(r"UUID=([0-9a-f-]+)\s+/\s", sh("sudo", "-n", "cat", f"{mp}/etc/fstab").stdout).group(1)
if A.lynis and sh("sudo", "-n", "test", "-d", f"{mp}/opt/lynis/plugins").returncode != 0:
    # 測定用に lynis をディスクへ一時的に置く(ISO には入れない)
    subprocess.run(["sudo", "-n", "mkdir", "-p", f"{mp}/opt/lynis"])
    subprocess.run(["sudo", "-n", "sh", "-c", f"cp -a /usr/share/lynis/. {mp}/opt/lynis/ && cp /usr/sbin/lynis {mp}/opt/lynis/lynis && cp /etc/lynis/*.prf {mp}/opt/lynis/ && cp -a /etc/lynis/plugins {mp}/opt/lynis/ && chown -R root:root {mp}/opt/lynis"])
subprocess.run(["sudo", "-n", "umount", mp]); os.rmdir(mp)

def boot(run, extra, full=False):
    port = 6589
    slog = f"{ART}/{A.tag}-installed-m{run}-serial.log"
    q = subprocess.Popen(["sudo", "-n", "qemu-system-x86_64", "-machine", "q35,accel=tcg", "-cpu", "qemu64", "-smp", "4", "-m", "4096",
        "-drive", "if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd", "-drive", f"if=pflash,format=raw,file={B}/vars.fd",
        "-kernel", f"{B}/vmlinuz-{ver}", "-initrd", f"{B}/initrd.img-{ver}",
        "-append", f"root=UUID={uuid} ro console=ttyS0 console=tty0 systemd.debug-shell=ttyS1 quiet splash {extra}".strip(),
        "-drive", f"file={disk},if=virtio,format=raw,cache=unsafe", "-vga", "std", "-display", "none", "-serial", f"file:{slog}",
        "-serial", f"tcp:127.0.0.1:{port},server,nowait", "-qmp", f"unix:{B}/qmp.sock,server,nowait",
        "-netdev", "user,id=n0", "-device", "virtio-net-pci,netdev=n0"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(3)
    s = None
    for _ in range(60):
        try: s = socket.create_connection(("127.0.0.1", port), timeout=3); break
        except OSError: time.sleep(1)
    s.settimeout(1)
    st = {"buf": ""}
    def rd():
        try:
            d = s.recv(65536)
            if d: st["buf"] += d.decode("utf-8", "replace")
        except socket.timeout: pass
    def cmd(c, marker, timeout=600):
        st["buf"] = ""
        s.sendall((c + f"; echo {marker}_$((1+1))_END\n").encode())
        t0 = time.time()
        while time.time() - t0 < timeout and f"\n{marker}_2_END" not in ansi.sub("", st["buf"]): rd()
        o = ansi.sub("", st["buf"])
        # 送ったコマンドの行を除く
        lines = [l for l in o.split("\n") if f"{marker}_$((1+1))" not in l and f"{marker}_2_END" not in l]
        return "\n".join(lines).strip()
    t0 = time.time(); ok = False
    while time.time() - t0 < 400:
        s.sendall(b"\necho DSH_$((40+2))\n")
        for _ in range(5): rd()
        if "DSH_42" in st["buf"]: ok = True; break
    L(f"---- {A.tag} installed run {run} (debug shell ok={ok}) extra='{extra}' ----")
    L(cmd("i=0; until systemd-analyze >/dev/null 2>&1 || [ $i -gt 150 ]; do sleep 2; i=$((i+1)); done; systemd-analyze; systemd-analyze blame | head -12; systemd-analyze critical-chain graphical.target | head -25", "AN", 300))
    L(cmd("sleep 60; echo IDLE; free -m; ps -eo rss=,comm= --sort=-rss | head -14; fcitx5-remote 2>/dev/null; echo FCITX_STATE_ABOVE", "IDLE", 200))
    if full and A.perf:
        L(cmd("i=0; while [ $i -lt 120 ] && ! grep -q 'TTFT_2' /run/ai-linux-perf.txt 2>/dev/null; do sleep 5; i=$((i+1)); done; sleep 30; cat /run/ai-linux-perf.txt", "PERF", 900))
    if full and A.sec:
        L(cmd("echo '== ss'; ss -tulpn; echo '== sysctl'; sysctl kernel.kptr_restrict kernel.dmesg_restrict kernel.unprivileged_bpf_disabled kernel.yama.ptrace_scope fs.protected_fifos fs.protected_regular net.ipv4.tcp_syncookies net.ipv4.conf.all.rp_filter net.ipv4.conf.all.accept_redirects kernel.kexec_load_disabled kernel.sysrq; echo '== aa'; aa-status 2>&1 | head -20; echo '== ufw'; ufw status verbose 2>&1 | head; echo '== tmp'; findmnt /tmp; echo '== timers'; systemctl list-timers --all --no-pager | head -20; echo '== sec'; for u in ollama ai-linux-update-download ai-linux-healthcheck ai-linux-hwprobe ai-linux-ollama-warmup ai-linux-ollama-memguard; do printf '%s ' $u; systemd-analyze security $u.service 2>/dev/null | tail -1; done; echo '== home'; stat -c '%a %n' /home/*; echo '== sudo'; cat /etc/sudoers.d/* 2>/dev/null | grep -v '^#'; echo '== uu'; systemctl is-enabled apt-daily-upgrade.timer unattended-upgrades.service fstrim.timer earlyoom.service udisks2.service 2>&1; ls /home/*/Desktop /etc/skel/Desktop 2>&1", "SEC", 300))
    if full and A.lynis:
        L(cmd("cd /opt/lynis && ./lynis audit system --quick --no-colors --no-log > /tmp/lynis.out 2>&1; grep -E 'Hardening index|Tests performed|Warnings \\(|Suggestions \\(' /tmp/lynis.out; grep -A40 'Warnings (' /tmp/lynis.out | grep -E '^\\s+[!*-]' | head -60; grep -q 'Hardening index' /tmp/lynis.out || { ls -la /opt/lynis | head; tail -15 /tmp/lynis.out; }", "LYN", 1800))
    if A.shot and run == 1:
        subprocess.run(["sudo", "-n", "chmod", "666", f"{B}/qmp.sock"])
        subprocess.run(["socat", "-", f"UNIX-CONNECT:{B}/qmp.sock"], input=f'{{"execute":"qmp_capabilities"}}\n{{"execute":"screendump","arguments":{{"filename":"{B}/desk.ppm"}}}}\n', text=True, capture_output=True, timeout=10)
        time.sleep(1); subprocess.run(["sudo", "-n", "chmod", "a+r", f"{B}/desk.ppm"])
        subprocess.run(["convert", f"{B}/desk.ppm", f"{ART}/{A.tag}-installed-desktop.png"]); L(f"shot {A.tag}-installed-desktop.png")
    s.close(); subprocess.run(["sudo", "-n", "kill", str(q.pid)])
    for _ in range(30):
        if q.poll() is not None: break
        time.sleep(1)
    subprocess.run(["sudo", "-n", "pkill", "-9", "-f", f"file={disk}"]); time.sleep(3)

L(f"==== {A.tag} {time.strftime('%F %T %Z')} uuid={uuid} kernel={ver}")
ap2 = os.environ.get("START_RUN")
for r in range(int(ap2 or 1), A.runs + 1):
    boot(r, "")
if A.perf or A.lynis or A.sec:
    boot(A.runs + 1, "ai-linux.perf" if A.perf else "", full=True)
