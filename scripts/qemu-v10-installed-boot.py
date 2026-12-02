#!/usr/bin/env python3
"""インストール済みディスク(/tmp/v10-inst)の起動時間とアイドルメモリを測る(qemu-v10-installed.sh の後半を socket で行う版)。"""
import os, re, socket, subprocess, sys, time, glob
B = "/tmp/v10-inst"; ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPORT = os.path.join(ROOT, "artifacts", "v10-installed-boot.txt")
kv = sorted(glob.glob(f"{B}/vmlinuz-*"))[-1]; ver = kv.split("vmlinuz-")[1]
uuid = sys.argv[1]; runs = int(sys.argv[2]) if len(sys.argv) > 2 else 2
def L(s):
    print(s, flush=True); open(REPORT, "a").write(s + "\n")
ansi = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\r")
for run in range(1, runs + 1):
    port = 6589
    slog = f"{ROOT}/artifacts/v10-installed-boot{run}-serial.log"
    q = subprocess.Popen(["sudo", "-n", "qemu-system-x86_64", "-machine", "q35,accel=tcg", "-cpu", "qemu64", "-smp", "4", "-m", "4096",
        "-drive", "if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd", "-drive", f"if=pflash,format=raw,file={B}/vars.fd",
        "-kernel", kv, "-initrd", f"{B}/initrd.img-{ver}", "-append", f"root=UUID={uuid} ro console=ttyS0 console=tty0 systemd.debug-shell=ttyS1 quiet splash",
        "-drive", f"file={B}/disk.img,if=virtio,format=raw,cache=unsafe", "-vga", "std", "-display", "none", "-serial", f"file:{slog}",
        "-serial", f"tcp:127.0.0.1:{port},server,nowait", "-netdev", "user,id=n0", "-device", "virtio-net-pci,netdev=n0"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(3)
    s = None
    for _ in range(60):
        try: s = socket.create_connection(("127.0.0.1", port), timeout=3); break
        except OSError: time.sleep(1)
    s.settimeout(1); buf = ""
    def rd():
        global buf
        try:
            d = s.recv(65536)
            if d: buf += d.decode("utf-8", "replace")
        except socket.timeout: pass
    t0 = time.time(); ok = False
    while time.time() - t0 < 400:
        s.sendall(b"\necho DSH_$((40+2))\n")
        for _ in range(5): rd()
        if "DSH_42" in buf: ok = True; break
    L(f"---- installed boot run {run} (debug shell ok={ok}) ----")
    buf = ""
    cmd = ("while systemctl is-system-running 2>/dev/null | grep -q starting; do sleep 2; done; systemd-analyze; "
           "systemd-analyze blame | head -10; sleep 60; echo IDLE; free -m; ps -eo rss=,comm= --sort=-rss | head -12; echo DONE_$((1+1))_MARK\n")
    s.sendall(cmd.encode())
    t0 = time.time()
    while time.time() - t0 < 400 and "\nDONE_2_MARK" not in ansi.sub("", buf): rd()
    out = ansi.sub("", buf)
    i = out.find("Startup finished"); L(out[i:] if i >= 0 else out[-3000:])
    s.close(); subprocess.run(["sudo", "-n", "kill", str(q.pid)]); 
    try: q.wait(30)
    except Exception: subprocess.run(["sudo", "-n", "pkill", "-9", "-f", "v10-inst/disk.img"])
    time.sleep(3)
