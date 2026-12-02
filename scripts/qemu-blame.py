#!/usr/bin/env python3
"""ライブ ISO を v0.8 測定と同じ条件(qemu64, 4GB/4CPU)で起動し、systemd-analyze blame / critical-chain を保存する。
使い方: qemu-blame.py ISO TAG"""
import importlib.util, os, re, socket, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("m08", os.path.join(HERE, "qemu-v08-measure.py"))
m08 = importlib.util.module_from_spec(spec); spec.loader.exec_module(m08)
iso, tag = sys.argv[1], sys.argv[2]
k, i = m08.extract(iso, f"/tmp/blame-{tag}")
q = subprocess.Popen(["sudo", "-n", "qemu-system-x86_64", "-machine", "q35,accel=tcg", "-cpu", "qemu64", "-smp", "4", "-m", "4096",
    "-kernel", k, "-initrd", i, "-append", m08.APPEND, "-cdrom", iso, "-vga", "std", "-display", "none",
    "-serial", "null", "-serial", f"tcp:127.0.0.1:{m08.DPORT},server,nowait",
    "-netdev", "user,id=n0", "-device", "virtio-net-pci,netdev=n0"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
time.sleep(2)
for _ in range(60):
    try: s = socket.create_connection(("127.0.0.1", m08.DPORT), timeout=3); break
    except OSError: time.sleep(0.5)
s.settimeout(1); buf = b""
def rd(t):
    global buf
    end = time.time() + t
    while time.time() < end:
        try:
            d = s.recv(65536)
            if d: buf += d
        except socket.timeout: pass
        if b"BLAME_2DONE" in buf: return True
    return False
lines = ["export TERM=dumb PAGER=cat SYSTEMD_PAGER=cat",
         "while ! systemctl is-system-running 2>/dev/null | grep -qE 'running|degraded'; do sleep 2; done; sleep 5",
         "systemd-analyze", "systemd-analyze blame | head -45", "systemd-analyze critical-chain graphical.target",
         "systemctl list-units --type=service --state=running --no-legend | wc -l",
         "systemctl --user -M user@ list-units --state=running --no-legend 2>/dev/null | head -40",
         "echo BLAME_$((1+1))DONE"]
time.sleep(20)
for _ in range(40):
    s.sendall(b"echo SH_OK\n"); rd(3)
    if b"SH_OK\r\n" in buf or b"\nSH_OK" in buf.replace(b"\r", b""): break
for l in lines[:-1]:
    s.sendall((l + "; echo STEP_$((2+3))OK\n").encode())
    end = time.time() + 600; n0 = buf.count(b"STEP_5OK")
    while time.time() < end and buf.count(b"STEP_5OK") <= n0: rd(1)
s.sendall((lines[-1] + "\n").encode()); rd(60)
t = re.sub(r"\x1b\[[0-9;?!]*[A-Za-z]", "", buf.decode("utf-8", "replace").replace("\r", ""))
open(os.path.join(m08.ART, f"{tag}-blame.txt"), "w").write(t)
subprocess.run(["sudo", "-n", "kill", str(q.pid)])
