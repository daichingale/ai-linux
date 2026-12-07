"""管理者権限で動く処理(root-helper から呼ばれる)。引数は厳密に検証し、許可した動詞だけを受け付ける。

  zram <MB>                      圧縮メモリのサイズ
  clean-caches                   パッケージのキャッシュ・古いログ・未使用Flatpakの掃除
  snapshot create <label>        システムのスナップショット(設定・パッケージ一覧・Flatpak一覧 + btrfsなら丸ごと)
  snapshot list|plan <id>|rollback <id>|delete <id>|prune
  apt-update | apt-upgrade | apt-simulate [pkg] | apt-install <pkg> | flatpak-update | flatpak-install <id>
  pending-set <snapshot-id>      更新後の健全性チェックを予約(再起動後に失敗したら自動で戻す)
  pending-clear | health-run | boot-rollback
  (v1.0) updates-download          更新の確認と事前ダウンロード(適用はしない。タイマーから)
         updates-status            ダウンロード済みの更新一覧(JSON)
         updates-apply             更新前スナップショット → 健全性チェック予約 → 適用 → 履歴
         apt-undo-plan | apt-undo  直前の apt 操作(更新・追加)の取り消し計画/実行(キャッシュの旧版へ戻す)
         whisper-pull <name>       音声モデルの取得(URL と SHA-256 は固定)
         component-apply <file> | component-rollback | component-status   AI入りLinux 部品の署名つき更新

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


# ---- v1.0: 背景ダウンロード・適用・取り消し ------------------------------------------
UPD_DIR = "updates"
# 一覧は利用者のアプリセンターからも読めるよう、/var/lib/ai-linux(700)の外に置く
PUBLIC_STATUS = os.environ.get("AI_LINUX_UPDATE_STATUS", "/var/cache/ai-linux/updates/status.json")
APT_HISTORY = os.environ.get("AI_LINUX_APT_HISTORY", "/var/log/apt/history.log")
APT_ARCHIVES = os.environ.get("AI_LINUX_APT_ARCHIVES", "/var/cache/apt/archives")
INST_RE = re.compile(r"Inst (\S+) (?:\[([^\]]+)\] )?\((\S+) ([^)]*)\)")


def _write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def parse_simulate(out: str) -> List[dict]:
    pk = []
    for line in out.splitlines():
        m = INST_RE.match(line.strip())
        if m:
            name, cur, new, rest = m.groups()
            pk.append({"name": name, "current": cur or "", "new": new, "security": "-security" in rest or "Debian-Security" in rest})
    return pk


def updates_download(run: Runner = _run) -> dict:
    rc, o = run(["apt-get", "update"], 1200)
    st = {"checked": time.strftime("%Y-%m-%d %H:%M:%S"), "ok": rc == 0, "packages": [], "downloaded": False, "flatpak": []}
    if rc == 0:
        rc, o = run(["apt-get", "-s", "dist-upgrade", "--no-install-recommends"])
        st["packages"] = parse_simulate(o) if rc == 0 else []
        if st["packages"]:
            rc, o = run(["apt-get", "-d", "-y", "dist-upgrade", "--no-install-recommends"], 3600)
            st["downloaded"] = rc == 0
        rc, o = run(["flatpak", "remote-ls", "--updates", "--system", "--columns=application"])
        st["flatpak"] = [l.strip() for l in o.splitlines() if rc == 0 and FLATPAK_RE.match(l.strip())]
    else:
        st["error"] = o[-300:]
    _write_json(PUBLIC_STATUS, st)
    return st


def updates_status() -> dict:
    try:
        return json.load(open(PUBLIC_STATUS, encoding="utf-8"))
    except (OSError, ValueError):
        return {"checked": None, "packages": [], "flatpak": []}


def updates_apply(run: Runner = _run) -> dict:
    snap = snapshot_create("更新前の自動保存", run)
    pending_set(snap["id"])
    before = pkg_state(run)["packages"]
    rc, o = run(["apt-get", "-y", "dist-upgrade", "--no-install-recommends", "-o", "Dpkg::Options::=--force-confold"], 3600)
    notes = [f"apt rc={rc}"]
    rc2, o2 = run(["flatpak", "update", "-y", "--noninteractive", "--system"], 3600)
    notes.append(f"flatpak rc={rc2}")
    after = pkg_state(run)["packages"]
    changed = [{"name": p, "old": before.get(p, ""), "new": v} for p, v in sorted(after.items()) if before.get(p) != v]
    rec = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "snapshot": snap["id"], "changed": changed, "rc": rc}
    os.makedirs(_p(UPD_DIR), exist_ok=True)
    with open(_p(UPD_DIR, "history.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    st = updates_status()
    st["packages"], st["downloaded"], st["applied"] = [], False, rec["ts"]
    _write_json(PUBLIC_STATUS, st)
    kernel = any(c["name"].startswith("linux-image") for c in changed)
    return {"snapshot": snap["id"], "changed": len(changed), "notes": notes, "reboot_recommended": kernel or rc != 0, "tail": o[-800:]}


def _parse_history(text: str) -> List[dict]:
    """apt の history.log を取引ごとに分ける。Upgrade/Install/Remove の (旧, 新) を取り出す。"""
    out, cur = [], None
    for line in text.splitlines():
        if line.startswith("Start-Date:"):
            cur = {"date": line.split(":", 1)[1].strip(), "upgrade": [], "install": [], "remove": [], "cmd": ""}
        elif cur is None:
            continue
        elif line.startswith("Commandline:"):
            cur["cmd"] = line.split(":", 1)[1].strip()
        elif line.startswith(("Upgrade:", "Install:", "Remove:", "Purge:", "Downgrade:")):
            key = line.split(":", 1)[0].lower()
            body = line.split(":", 1)[1]
            for m in re.finditer(r"([a-z0-9][a-z0-9+.-]*)(?::[a-z0-9]+)? \(([^)]*)\)", body):
                vers = [v.strip() for v in m.group(2).split(",")]
                ent = {"name": m.group(1), "versions": [v for v in vers if v != "automatic"], "auto": "automatic" in vers}
                k = {"upgrade": "upgrade", "downgrade": "upgrade", "install": "install"}.get(key, "remove")
                cur[k].append(ent)
        elif line.startswith("End-Date:"):
            out.append(cur)
            cur = None
    return out


def _cached_deb(name: str, version: str) -> bool:
    ver = version.replace(":", "%3a")
    try:
        return any(f.startswith(f"{name}_{ver}_") and f.endswith(".deb") for f in os.listdir(APT_ARCHIVES))
    except OSError:
        return False


def apt_undo_plan() -> dict:
    try:
        text = open(APT_HISTORY, encoding="utf-8", errors="replace").read()
    except OSError:
        return {"ok": False, "reason": "apt の履歴がありません"}
    tx = [t for t in _parse_history(text) if t["upgrade"] or t["install"]]
    if not tx:
        return {"ok": False, "reason": "取り消せる apt の操作がありません"}
    t = tx[-1]
    down, missing = [], []
    for e in t["upgrade"]:
        if len(e["versions"]) >= 2 and PKG_RE.match(e["name"]):
            old = e["versions"][0]
            (down if _cached_deb(e["name"], old) else missing).append(f"{e['name']}={old}")
    remove = [e["name"] for e in t["install"] if PKG_RE.match(e["name"]) and not e["name"].startswith("linux-image")]
    return {"ok": bool(down or remove), "date": t["date"], "cmd": t["cmd"][:200], "downgrade": down, "remove": remove,
            "missing": missing, "note": "古いカーネルは自動で残るので、起動メニューの「詳細」からも前のカーネルで起動できます"}


def apt_undo(run: Runner = _run) -> dict:
    plan = apt_undo_plan()
    if not plan.get("ok"):
        return plan
    snap = snapshot_create(f"取り消し前の自動保存({plan['date']})", run, prune=False)
    notes = []
    if plan["downgrade"]:
        rc, o = run(["apt-get", "install", "-y", "--allow-downgrades", "--no-install-recommends", "--no-download"] + plan["downgrade"])
        notes.append(f"旧版へ戻す rc={rc}")
    if plan["remove"]:
        rc, o = run(["apt-get", "remove", "-y"] + plan["remove"])
        notes.append(f"追加分を外す rc={rc}")
    return {"ok": True, "snapshot": snap["id"], "notes": notes, "plan": plan}


# ---- 音声モデル ------------------------------------------------------------------
WHISPER_MODELS = {
    "base-q5_1": (59707625, "422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898"),
    "small-q5_1": (190085487, "ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb"),
    "large-v3-turbo-q5_0": (574041195, "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2"),
}
WHISPER_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-{}.bin"
WHISPER_DIR = os.environ.get("AI_LINUX_WHISPER_DIR", "/var/lib/ai-linux-models/whisper")


def _sha256(path: str) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def whisper_pull(name: str, run: Runner = _run) -> dict:
    if name not in WHISPER_MODELS:
        raise ValueError("不明な音声モデル")
    size, sha = WHISPER_MODELS[name]
    os.makedirs(WHISPER_DIR, mode=0o755, exist_ok=True)
    dst = os.path.join(WHISPER_DIR, f"ggml-{name}.bin")
    part = dst + ".part"
    rc, o = run(["curl", "-fL", "--retry", "3", "-C", "-", "-o", part, WHISPER_URL.format(name)], 7200)
    if rc != 0:
        return {"ok": False, "error": o[-300:]}
    got = _sha256(part)
    if got != sha:
        os.remove(part)
        return {"ok": False, "error": f"SHA-256 が一致しません({got[:12]}…)。破損または改ざんの可能性があるので消しました"}
    os.chmod(part, 0o644)
    os.replace(part, dst)
    return {"ok": True, "path": dst, "bytes": size}


# ---- AI入りLinux 部品(GitHub リリース、署名つき)--------------------------------------
KEYRING = os.environ.get("AI_LINUX_KEYRING", "/usr/share/keyrings/ai-linux-release.gpg")
COMP_DIR = "components"
# 部品の束に入れてよい場所(これ以外のパスは拒否)
COMP_ALLOW = ("usr/local/bin/ai-", "usr/lib/ai-linux/whisper/", "usr/share/ai-linux/catalog.json", "usr/share/ai-linux/components.json")


def _comp_members(tf: tarfile.TarFile):
    for m in tf.getmembers():
        n = os.path.normpath(m.name)
        if n.startswith(("/", "..")) or ".." in n.split("/"):
            raise ValueError(f"不正なパス: {m.name}")
        if m.isdir():
            continue
        if not (m.isfile() and n.startswith(COMP_ALLOW)):
            raise ValueError(f"許可されていない内容: {m.name}")
        yield m


COMPONENTS_JSON = "usr/share/ai-linux/components.json"
# v1.1 以降の束は有効期限(valid_until)が必須。v1.0.0-test 以前の束にはない
EXPIRY_REQUIRED_FROM = "1.1.0"


def version_key(v: str):
    """'1.1.0-test' → ((1, 1, 0), 0, 'test')。正式版(接尾辞なし)は同じ番号の -test より新しい。"""
    if not isinstance(v, str) or not re.match(r"^[0-9]+(\.[0-9]+){0,3}(-[a-z0-9.]{1,20})?$", v):
        raise ValueError(f"不正な版: {v!r}")
    num, _, suf = v.partition("-")
    return (tuple(int(x) for x in num.split(".")) + (0,) * (4 - len(num.split("."))), 0 if suf else 1, suf)


def installed_component_version() -> str:
    try:
        return json.load(open(_host(COMPONENTS_JSON), encoding="utf-8")).get("version", "0")
    except (OSError, ValueError):
        return "0"


def _stage_bundle(bundle: str) -> str:
    """確認と適用の間に差し替えられないよう、束と署名を root だけが読める場所へ複製する。"""
    d = os.path.dirname(os.path.abspath(bundle))
    inc = _p(COMP_DIR, "incoming")
    shutil.rmtree(inc, ignore_errors=True)
    os.makedirs(inc, mode=0o700)
    os.chmod(inc, 0o700)
    for name, src in (("SHA256SUMS", os.path.join(d, "SHA256SUMS")), ("SHA256SUMS.sig", os.path.join(d, "SHA256SUMS.sig")),
                      ("manifest.json", os.path.join(d, "manifest.json")), (os.path.basename(bundle), bundle)):
        if not os.path.isfile(src) or os.path.islink(src):
            raise ValueError(f"{name} がありません")
        with open(src, "rb") as fi, open(os.path.join(inc, name), "wb") as fo:
            shutil.copyfileobj(fi, fo)
    return os.path.join(inc, os.path.basename(bundle))


def component_verify(bundle: str, run: Runner = _run, today: Optional[str] = None) -> dict:
    """署名・SHA-256・manifest(版が今より新しいこと、有効期限)・束の中身を確かめる。bundle は _stage_bundle 済みのもの。"""
    d = os.path.dirname(os.path.abspath(bundle))
    sums, sig, man = os.path.join(d, "SHA256SUMS"), os.path.join(d, "SHA256SUMS.sig"), os.path.join(d, "manifest.json")
    if not (os.path.isfile(sums) and os.path.isfile(sig)):
        raise ValueError("SHA256SUMS と署名がありません")
    rc, o = run(["gpgv", "--keyring", KEYRING, sig, sums])
    if rc != 0:
        raise ValueError("署名を確認できません(公式の鍵で署名されていない)")
    want = {}
    for line in open(sums, encoding="utf-8"):
        parts = line.split()
        if len(parts) == 2:
            want[parts[1].lstrip("*")] = parts[0]
    base = os.path.basename(bundle)
    if base not in want or _sha256(bundle) != want[base]:
        raise ValueError("SHA-256 が一致しません")
    # manifest は署名つきの SHA256SUMS に載っているものだけ信じる
    if "manifest.json" not in want or not os.path.isfile(man) or _sha256(man) != want["manifest.json"]:
        raise ValueError("manifest.json が署名されていません")
    m = json.load(open(man, encoding="utf-8"))
    if m.get("bundle") != base:
        raise ValueError("manifest と束の名前が合いません")
    ver = m.get("version", "")
    cur = installed_component_version()
    if cur != "0" and version_key(ver) <= version_key(cur):
        raise ValueError(f"今の版({cur})より新しくありません({ver})。古い版への巻き戻しは受け付けません")
    vu = m.get("valid_until")
    today = today or time.strftime("%Y-%m-%d")
    if vu is None:
        if version_key(ver)[0] >= version_key(EXPIRY_REQUIRED_FROM)[0]:
            raise ValueError("有効期限(valid_until)がありません")
    elif not re.match(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$", str(vu)) or str(vu) < today:
        raise ValueError(f"有効期限が切れています({vu})")
    with tarfile.open(bundle) as tf:
        names = [m2.name for m2 in _comp_members(tf)]
    return {"ok": True, "files": names, "version": ver}


def component_apply(bundle: str, run: Runner = _run) -> dict:
    bundle = _stage_bundle(bundle)
    v = component_verify(bundle, run)
    prev = _p(COMP_DIR, "prev")
    shutil.rmtree(prev, ignore_errors=True)
    os.makedirs(prev, mode=0o700)
    with tarfile.open(bundle) as tf:
        members = list(_comp_members(tf))
        for m in members:
            dst = _host(m.name)
            if os.path.exists(dst):
                bk = os.path.join(prev, os.path.normpath(m.name))
                os.makedirs(os.path.dirname(bk), exist_ok=True)
                shutil.copy2(dst, bk)
        _write_json(os.path.join(prev, "files.json"), [m.name for m in members])
        for m in members:
            dst = _host(m.name)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            src = tf.extractfile(m)
            tmp = dst + ".ai-new"
            with open(tmp, "wb") as f:
                shutil.copyfileobj(src, f)
            os.chmod(tmp, 0o755 if m.mode & 0o111 else 0o644)
            os.replace(tmp, dst)
    shutil.rmtree(os.path.dirname(bundle), ignore_errors=True)
    return {"ok": True, "files": v["files"], "backup": prev, "version": v["version"]}


def component_rollback() -> dict:
    prev = _p(COMP_DIR, "prev")
    try:
        files = json.load(open(os.path.join(prev, "files.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return {"ok": False, "reason": "戻せる前の版がありません"}
    restored = 0
    for n in files:
        bk = os.path.join(prev, os.path.normpath(n))
        if os.path.isfile(bk) and os.path.normpath(n).startswith(COMP_ALLOW):
            shutil.copy2(bk, _host(n))
            restored += 1
    return {"ok": True, "restored": restored}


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
        elif v == "updates-download":
            print(json.dumps(updates_download(run), ensure_ascii=False))
        elif v == "updates-status":
            print(json.dumps(updates_status(), ensure_ascii=False))
        elif v == "updates-apply":
            print(json.dumps(updates_apply(run), ensure_ascii=False))
        elif v == "apt-undo-plan":
            print(json.dumps(apt_undo_plan(), ensure_ascii=False))
        elif v == "apt-undo":
            print(json.dumps(apt_undo(run), ensure_ascii=False))
        elif v == "whisper-pull" and len(a) == 1:
            r = whisper_pull(a[0], run)
            print(json.dumps(r, ensure_ascii=False))
            return 0 if r.get("ok") else 1
        elif v == "component-apply" and len(a) == 1 and os.path.isfile(a[0]):
            print(json.dumps(component_apply(a[0], run), ensure_ascii=False))
        elif v == "component-rollback":
            print(json.dumps(component_rollback(), ensure_ascii=False))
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
