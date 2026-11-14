"""管理者権限で動く処理(root-helper から呼ばれる)。引数は厳密に検証し、許可した動詞だけを受け付ける。

  zram <MB>                      圧縮メモリのサイズ
  clean-caches                   パッケージのキャッシュ・古いログ・未使用Flatpakの掃除
  snapshot create <label>        システムのスナップショット(設定・パッケージ一覧・Flatpak一覧 + btrfsなら丸ごと)
  snapshot list|plan <id>|rollback <id>|delete <id>|prune
  apt-update | apt-upgrade | apt-simulate [pkg] | apt-install <pkg> | flatpak-update | flatpak-install <id>
  pending-set <snapshot-id>      更新後の健全性チェックを予約(再起動後に失敗したら自動で戻す)
  pending-clear | health-run | boot-rollback

呼び出し元のGUIが必ず確認ダイアログを出してから sudo で起動する。ここでも引数の形式は再検証する。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from typing import Callable, List, Optional, Tuple

STATE = os.environ.get("AI_LINUX_STATE", "/var/lib/ai-linux")
ROOT = os.environ.get("AI_LINUX_ROOT", "/")
SNAP_ROOTS = ["etc", "var/lib/ai-linux/modules"]
# 巻き戻しで上書きしない(ユーザー・マシン固有の)ファイル
KEEP = ["etc/passwd", "etc/shadow", "etc/group", "etc/gshadow", "etc/subuid", "etc/subgid", "etc/passwd-", "etc/shadow-",
        "etc/group-", "etc/gshadow-", "etc/fstab", "etc/crypttab", "etc/machine-id", "etc/hostname", "etc/hosts", "etc/resolv.conf",
        "etc/mtab", "etc/adjtime", "etc/ssh/ssh_host_", "etc/NetworkManager/system-connections", "etc/alternatives", "etc/ld.so.cache",
        "etc/sudoers", "etc/sudoers.d", "etc/lightdm"]
MAX_SNAPSHOTS = 6
PKG_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]{1,60}$")
FLATPAK_RE = re.compile(r"^[A-Za-z0-9_]+(\.[A-Za-z0-9_-]+){2,}$")
ID_RE = re.compile(r"^[0-9]{8}-[0-9]{6}(-[a-z0-9]{2,6})?$")

Runner = Callable[[List[str]], Tuple[int, str]]


def _run(argv: List[str], timeout=900) -> Tuple[int, str]:
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive", LC_ALL="C")
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env, stdin=subprocess.DEVNULL)
        return p.returncode, (p.stdout + ("\n" + p.stderr if p.returncode else "")).strip()
    except FileNotFoundError:
        return 127, f"{argv[0]}: not found"
    except subprocess.TimeoutExpired:
        return 124, "timeout"


def _p(*a):
    return os.path.join(STATE, *a)


def _host(path: str) -> str:
    return os.path.join(ROOT, path.lstrip("/"))


def _kept(rel: str) -> bool:
    return any(rel == k or rel.startswith(k.rstrip("/") + "/") or (k.endswith("_") and rel.startswith(k)) for k in KEEP)


# ---- スナップショット --------------------------------------------------------
def pkg_state(run: Runner = _run) -> dict:
    rc, o = run(["dpkg-query", "-W", "-f", "${Package}=${Version}\n"])
    pk = dict(l.split("=", 1) for l in o.splitlines() if "=" in l) if rc == 0 else {}
    rc, o = run(["apt-mark", "showmanual"])
    manual = o.split() if rc == 0 else []
    rc, o = run(["flatpak", "list", "--app", "--columns=application"])
    fp = [l.strip() for l in o.splitlines() if rc == 0 and FLATPAK_RE.match(l.strip())]
    return {"packages": pk, "manual": manual, "flatpak": fp}


def _fstype(run: Runner = _run) -> str:
    rc, o = run(["findmnt", "-no", "FSTYPE", "/"])
    return o.strip() if rc == 0 else ""


def snapshot_create(label: str, run: Runner = _run, prune: bool = True) -> dict:
    label = re.sub(r"[^\w .:+/-]", "", label)[:80] or "手動"
    sid = time.strftime("%Y%m%d-%H%M%S")
    d = _p("snapshots", sid)
    while os.path.exists(d):
        sid = time.strftime("%Y%m%d-%H%M%S") + "-" + os.urandom(2).hex()
        d = _p("snapshots", sid)
    os.makedirs(d, mode=0o700)
    tar_path = os.path.join(d, "config.tar.gz")
    with tarfile.open(tar_path, "w:gz") as tf:
        for r in SNAP_ROOTS:
            src = _host(r)
            if os.path.exists(src):
                tf.add(src, arcname=r, filter=lambda ti: None if ti.name.startswith("etc/ssl/private") else ti)
    st = pkg_state(run)
    backend = "config"
    fs = _fstype(run)
    if fs == "btrfs" and shutil.which("btrfs"):
        os.makedirs("/.snapshots", exist_ok=True)
        rc, o = run(["btrfs", "subvolume", "snapshot", "-r", "/", f"/.snapshots/ai-linux-{sid}"])
        if rc == 0:
            backend = "config+btrfs"
    meta = {"id": sid, "label": label, "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "backend": backend,
            "boot_id": _boot_id(), "pending": False, "good": None, **st}
    with open(os.path.join(d, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)
    os.chmod(os.path.join(d, "meta.json"), 0o600)
    if prune:
        snapshot_prune(run=run)
    return {k: meta[k] for k in ("id", "label", "ts", "backend")}


def _boot_id() -> str:
    try:
        return open("/proc/sys/kernel/random/boot_id").read().strip()
    except OSError:
        return ""


def snapshot_list() -> List[dict]:
    base = _p("snapshots")
    out = []
    for sid in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        try:
            m = json.load(open(os.path.join(base, sid, "meta.json"), encoding="utf-8"))
            out.append({k: m.get(k) for k in ("id", "label", "ts", "backend", "good")})
        except (OSError, ValueError):
            pass
    return out


def _meta(sid: str) -> dict:
    if not ID_RE.match(sid):
        raise ValueError("不正なスナップショットID")
    return json.load(open(_p("snapshots", sid, "meta.json"), encoding="utf-8"))


def snapshot_delete(sid: str, run: Runner = _run) -> None:
    m = _meta(sid)
    if "btrfs" in m.get("backend", ""):
        run(["btrfs", "subvolume", "delete", f"/.snapshots/ai-linux-{sid}"])
    shutil.rmtree(_p("snapshots", sid), ignore_errors=True)


def snapshot_prune(keep: int = MAX_SNAPSHOTS, run: Runner = _run) -> None:
    pend = _pending_id()
    snaps = snapshot_list()
    for s in snaps[:-keep] if len(snaps) > keep else []:
        if s["id"] != pend:
            snapshot_delete(s["id"], run)


def _safe_members(tf: tarfile.TarFile):
    for m in tf.getmembers():
        n = os.path.normpath(m.name)
        if n.startswith("..") or os.path.isabs(n) or m.islnk() and os.path.isabs(m.linkname):
            raise ValueError(f"危険なパス: {m.name}")
        yield m


def rollback_plan(sid: str, run: Runner = _run) -> dict:
    """戻したときに何が変わるか(ドライラン)。GUIの確認ダイアログに表示する。"""
    m = _meta(sid)
    cur = pkg_state(run)
    added = sorted(set(cur["manual"]) - set(m["manual"]) - {"ai-linux-base"})
    removed = sorted(set(m["manual"]) - set(cur["manual"]))
    changed = sorted(p for p, v in cur["packages"].items() if p in m["packages"] and m["packages"][p] != v)
    fp_added = sorted(set(cur["flatpak"]) - set(m["flatpak"]))
    files = {"restore": 0, "remove": 0}
    with tarfile.open(_p("snapshots", sid, "config.tar.gz")) as tf:
        names = {os.path.normpath(x.name) for x in tf.getmembers() if x.isfile() or x.issym()}
    for r in SNAP_ROOTS:
        base = _host(r)
        live = set()
        for dp, _, fns in os.walk(base):
            for fn in fns:
                live.add(os.path.relpath(os.path.join(dp, fn), ROOT))
        files["remove"] += sum(1 for f in live if f not in names and not _kept(f))
    files["restore"] = sum(1 for n in names if not _kept(n))
    return {"id": sid, "label": m["label"], "ts": m["ts"], "packages_to_remove": added, "packages_to_install": removed,
            "packages_version_changed": changed[:30], "flatpak_to_remove": fp_added, "files": files, "backend": m["backend"]}


def rollback(sid: str, run: Runner = _run, safety: bool = True) -> dict:
    m = _meta(sid)
    plan = rollback_plan(sid, run)
    if safety:
        snapshot_create(f"巻き戻し前の自動保存(→{sid})", run, prune=False)
    # 1. 追加されたパッケージを外し、消えたものを戻す(失敗しても続行して報告)
    notes = []
    if plan["packages_to_remove"]:
        rc, o = run(["apt-get", "purge", "-y", "--auto-remove"] + [p for p in plan["packages_to_remove"] if PKG_RE.match(p)])
        notes.append(f"パッケージ削除 rc={rc}")
    if plan["packages_to_install"]:
        rc, o = run(["apt-get", "install", "-y", "--no-install-recommends"] + [p for p in plan["packages_to_install"] if PKG_RE.match(p)])
        notes.append(f"パッケージ再導入 rc={rc}")
    # バージョンが変わったもの: 戻せるものだけ戻す(オフラインのキャッシュに無ければ失敗する)
    down = [f"{p}={m['packages'][p]}" for p in plan["packages_version_changed"] if PKG_RE.match(p)]
    if down:
        rc, o = run(["apt-get", "install", "-y", "--allow-downgrades", "--no-install-recommends"] + down)
        notes.append(f"バージョン巻き戻し rc={rc}" + ("" if rc == 0 else "(キャッシュに無いので一部戻せませんでした)"))
    for fid in plan["flatpak_to_remove"]:
        run(["flatpak", "uninstall", "-y", "--noninteractive", fid])
    # 2. 設定ファイルを復元(いったん展開してから、保護対象を除いて入れ替える)
    stage = _p("staging-" + sid)
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage, mode=0o700)
    with tarfile.open(_p("snapshots", sid, "config.tar.gz")) as tf:
        tf.extractall(stage, members=list(_safe_members(tf)), filter="tar") if sys.version_info >= (3, 12) else tf.extractall(stage, members=list(_safe_members(tf)))
    restored = removed = 0
    for r in SNAP_ROOTS:
        sroot = os.path.join(stage, r)
        if not os.path.isdir(sroot):
            continue
        keep_new = set()
        for dp, dns, fns in os.walk(sroot):
            for fn in fns + [d for d in dns if os.path.islink(os.path.join(dp, d))]:
                src = os.path.join(dp, fn)
                rel = os.path.relpath(src, stage)
                keep_new.add(rel)
                if _kept(rel):
                    continue
                dst = _host(rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                if os.path.lexists(dst):
                    os.remove(dst)
                if os.path.islink(src):
                    os.symlink(os.readlink(src), dst)
                else:
                    shutil.copy2(src, dst)
                restored += 1
        for dp, _, fns in os.walk(_host(r)):
            for fn in fns:
                rel = os.path.relpath(os.path.join(dp, fn), ROOT)
                if rel not in keep_new and not _kept(rel):
                    os.remove(os.path.join(dp, fn))
                    removed += 1
    shutil.rmtree(stage, ignore_errors=True)
    notes.append(f"設定ファイル 復元{restored}件 / 削除{removed}件")
    return {"id": sid, "notes": notes, "plan": plan, "reboot_recommended": True}


# ---- 更新後の健全性チェック予約と自動ロールバック ----------------------------------
def _pending_id() -> Optional[str]:
    try:
        return json.load(open(_p("pending-update.json"), encoding="utf-8")).get("snapshot")
    except (OSError, ValueError):
        return None


def pending_set(sid: str) -> None:
    _meta(sid)
    os.makedirs(STATE, exist_ok=True)
    with open(_p("pending-update.json"), "w", encoding="utf-8") as f:
        json.dump({"snapshot": sid, "boot_id": _boot_id(), "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "tries": 0}, f)


def pending_clear() -> None:
    try:
        os.remove(_p("pending-update.json"))
    except OSError:
        pass


def health_run(run: Runner = _run, probes: Optional[dict] = None, reboot: bool = True) -> dict:
    """起動後に呼ばれる。更新後の最初の起動で異常なら、更新前のスナップショットへ自動で戻す。"""
    from . import healthcheck
    try:
        pend = json.load(open(_p("pending-update.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "no-pending"}
    if pend.get("boot_id") == _boot_id():
        return {"status": "same-boot"}   # まだ再起動していない(更新直後)
    res = healthcheck.run_all(probes)
    log = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "snapshot": pend["snapshot"], "result": res}
    _log_health(log)
    if res["ok"]:
        _mark_good(pend["snapshot"])
        pending_clear()
        return {"status": "ok", **log}
    pend["tries"] = pend.get("tries", 0) + 1
    if pend["tries"] > 1:   # 巻き戻し後もまだおかしい: 無限ループを避けて止める
        pending_clear()
        return {"status": "gave-up", **log}
    json.dump(pend, open(_p("pending-update.json"), "w", encoding="utf-8"))
    rb = rollback(pend["snapshot"], run, safety=False)
    pending_clear()
    _log_health({**log, "action": "auto-rollback", "notes": rb["notes"]})
    if reboot:
        run(["systemctl", "reboot"])
    return {"status": "rolled-back", **log, "notes": rb["notes"]}


def _mark_good(sid: str) -> None:
    p = _p("snapshots", sid, "meta.json")
    try:
        m = json.load(open(p, encoding="utf-8"))
        m["good"] = True
        json.dump(m, open(p, "w", encoding="utf-8"))
    except (OSError, ValueError):
        pass


def _log_health(rec: dict) -> None:
    os.makedirs(STATE, exist_ok=True)
    with open(_p("health.log"), "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def boot_rollback(run: Runner = _run) -> dict:
    """ブートメニューの「前のスナップショットで起動」: カーネル引数 ai-linux.rollback=last|<id> を処理する。"""
    try:
        cmd = open("/proc/cmdline").read()
    except OSError:
        return {"status": "none"}
    m = re.search(r"ai-linux\.rollback=(\S+)", cmd)
    if not m:
        return {"status": "none"}
    sid = m.group(1)
    snaps = snapshot_list()
    if sid == "last":
        good = [s for s in snaps if s.get("good")]
        sid = (good or snaps[-2:-1] or snaps[-1:] or [{}])[-1].get("id", "")
    if not sid or not ID_RE.match(sid):
        return {"status": "no-snapshot"}
    rb = rollback(sid, run)
    _log_health({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "action": "boot-menu-rollback", "snapshot": sid, "notes": rb["notes"]})
    run(["systemctl", "reboot"])
    return {"status": "rolled-back", "snapshot": sid}


# ---- そのほか ------------------------------------------------------------------
def zram(mb: int, run: Runner = _run) -> None:
    if not 256 <= mb <= 16384:
        raise ValueError("zram は 256〜16384MB")
    conf = _host("/etc/systemd/zram-generator.conf")
    os.makedirs(os.path.dirname(conf), exist_ok=True)
    with open(conf, "w") as f:
        f.write(f"[zram0]\nzram-size = {mb}\ncompression-algorithm = zstd\n")
    run(["systemctl", "daemon-reload"])
    run(["systemctl", "restart", "systemd-zram-setup@zram0.service"])


def clean_caches(run: Runner = _run) -> List[str]:
    out = []
    for argv in (["apt-get", "clean"], ["journalctl", "--vacuum-size=200M"], ["flatpak", "uninstall", "--unused", "-y", "--system", "--noninteractive"]):
        rc, o = run(argv)
        out.append(f"{argv[0]} rc={rc}")
    return out


def main(argv: List[str], run: Runner = _run) -> int:
    if os.geteuid() != 0 and not os.environ.get("AI_LINUX_TEST"):
        print("root で実行してください", file=sys.stderr)
        return 2
    try:
        v = argv[0]
        a = argv[1:]
        if v == "zram" and len(a) == 1 and a[0].isdigit():
            zram(int(a[0]), run)
        elif v == "clean-caches":
            print("\n".join(clean_caches(run)))
        elif v == "snapshot" and a:
            s = a[0]
            if s == "create":
                print(json.dumps(snapshot_create(" ".join(a[1:]) or "手動", run), ensure_ascii=False))
            elif s == "list":
                print(json.dumps(snapshot_list(), ensure_ascii=False))
            elif s == "plan" and len(a) == 2:
                print(json.dumps(rollback_plan(a[1], run), ensure_ascii=False))
            elif s == "rollback" and len(a) == 2:
                print(json.dumps(rollback(a[1], run), ensure_ascii=False))
            elif s == "delete" and len(a) == 2:
                snapshot_delete(a[1], run)
            elif s == "prune":
                snapshot_prune(run=run)
            else:
                raise ValueError("snapshot の引数が不正")
        elif v == "apt-update":
            return run(["apt-get", "update"])[0]
        elif v == "apt-upgrade":
            rc, o = run(["apt-get", "-y", "dist-upgrade", "--no-install-recommends", "-o", "Dpkg::Options::=--force-confold"])
            print(o[-2000:])
            return rc
        elif v == "apt-simulate":
            rc, o = run(["apt-get", "-s", "dist-upgrade"] if not a else ["apt-get", "-s", "install", "--no-install-recommends", a[0]] if PKG_RE.match(a[0]) else ["false"])
            print(o[-3000:])
            return rc
        elif v == "apt-install" and len(a) == 1 and PKG_RE.match(a[0]):
            rc, o = run(["apt-get", "install", "-y", "--no-install-recommends", a[0]])
            print(o[-2000:])
            return rc
        elif v == "flatpak-update":
            rc, o = run(["flatpak", "update", "-y", "--noninteractive", "--system"])
            print(o[-2000:])
            return rc
        elif v == "flatpak-install" and len(a) == 1 and FLATPAK_RE.match(a[0]):
            rc, o = run(["flatpak", "install", "-y", "--noninteractive", "--system", "flathub", a[0]])
            print(o[-2000:])
            return rc
        elif v == "pending-set" and len(a) == 1:
            pending_set(a[0])
        elif v == "pending-clear":
            pending_clear()
        elif v == "health-run":
            print(json.dumps(health_run(run), ensure_ascii=False))
        elif v == "boot-rollback":
            print(json.dumps(boot_rollback(run), ensure_ascii=False))
        else:
            print("不明な操作です", file=sys.stderr)
            return 2
    except (ValueError, OSError, KeyError) as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
