"""自己診断(軽量)。systemd のユーザータイマーから30分ごとに実行し、結果を診断ファイルと「提案」に反映する。

読み取りだけを行い、何も変更しない。直し方(fix)は提案として出し、実行は確認ダイアログ経由。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from dataclasses import asdict, dataclass, field
from typing import Callable, List, Optional

from . import audit, changelog, proc
from .request import Request

ROOT_HELPER = "/usr/lib/ai-linux/root-helper"
UNIT_RE = re.compile(r"^[A-Za-z0-9@_.:-]+\.(service|timer|socket|mount)$")


@dataclass
class Finding:
    id: str
    severity: str            # info / warn / crit
    title: str
    detail: str = ""
    fix: Optional[dict] = None   # {"desc": 説明, "cmds": [[argv...]], "root": bool}


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def is_live() -> bool:
    return os.path.exists("/run/live") or "boot=live" in _read("/proc/cmdline")


# ---- 個々のチェック(純粋な解析部分を分けてテストできるようにする) ---------------------
def check_disk(path="/", usage=None, live=None) -> List[Finding]:
    live = is_live() if live is None else live
    du = usage or shutil.disk_usage(path)
    free_pct = du.free * 100 / du.total if du.total else 100
    gb = du.free / 2**30
    if live:
        return [Finding("disk_live", "info", "ライブ環境(メモリ上)で動いています",
                        f"空き {gb:.1f}GB。変更は再起動で消えます。PCにインストールすると保存されます。")] if gb < 1 else []
    if free_pct < 5 or gb < 1:
        sev = "crit"
    elif free_pct < 15 or gb < 3:
        sev = "warn"
    else:
        return []
    return [Finding("disk_low", sev, f"ディスクの空きが少なくなっています(空き {gb:.1f}GB / {free_pct:.0f}%)",
                    "キャッシュと古いログを掃除すると空きが増えます(個人のファイルには触れません)。",
                    {"desc": "パッケージのキャッシュ・古いログ(200MBまで)・未使用のFlatpakランタイムを削除",
                     "cmds": [["sudo", "-A", ROOT_HELPER, "clean-caches"]], "root": True})]


def parse_failed_units(text: str) -> List[str]:
    units = []
    for l in text.splitlines():
        m = re.search(r"(\S+\.(?:service|timer|socket|mount))", l)
        if m and ("failed" in l or "●" in l or "×" in l or l.strip().startswith(m.group(1))):
            units.append(m.group(1))
    return sorted(set(units))


def check_failed_services(sys_out: Optional[str], user_out: Optional[str]) -> List[Finding]:
    res = []
    for scope, out in (("system", sys_out), ("user", user_out)):
        for u in parse_failed_units(out or ""):
            if not UNIT_RE.match(u):
                continue
            if scope == "system":
                fix = {"desc": f"{u} を再起動する", "cmds": [["sudo", "-A", "systemctl", "restart", u]], "root": True}
            else:
                fix = {"desc": f"{u} を再起動する(ユーザー)", "cmds": [["systemctl", "--user", "restart", u]], "root": False}
            res.append(Finding(f"svc_{scope}_{u}", "warn", f"サービス {u} が失敗しています", "起動に失敗した状態です。再起動で直ることがあります。", fix))
    return res


def check_journal(text: Optional[str], threshold=40) -> List[Finding]:
    lines = [l for l in (text or "").splitlines() if l.strip()]
    if len(lines) < threshold:
        return []
    from collections import Counter
    norm = Counter(re.sub(r"\d+", "N", l)[:90] for l in lines)
    top = "\n".join(f"・{n}回: {m}" for m, n in norm.most_common(3))
    return [Finding("journal_errors", "warn", f"この1時間にエラーログが{len(lines)}件あります", top)]


def parse_meminfo(text: str) -> dict:
    return {l.split(":")[0]: int(l.split()[1]) for l in text.splitlines() if ":" in l and len(l.split()) > 1 and l.split()[1].isdigit()}


def check_memory(meminfo: str, psi: str = "", model: Optional[str] = None) -> List[Finding]:
    mi = parse_meminfo(meminfo)
    tot, avail = mi.get("MemTotal", 0), mi.get("MemAvailable", 0)
    res = []
    if not tot:
        return res
    pct = avail * 100 / tot
    st, sf = mi.get("SwapTotal", 0), mi.get("SwapFree", 0)
    swap_pct = (st - sf) * 100 / st if st else 0
    m = re.search(r"some avg60=([\d.]+)", psi or "")
    pressure = float(m.group(1)) if m else 0.0
    if pct < 12 or swap_pct > 60 or pressure > 20:
        sev = "crit" if (pct < 6 or pressure > 40) else "warn"
        fix = None
        if model:
            fix = {"desc": f"AIモデル {model} をメモリから降ろす(次にAIを使うとき自動で再読み込み)", "cmds": [["ollama", "stop", model]], "root": False}
        res.append(Finding("mem_pressure", sev, f"メモリが逼迫しています(利用可能 {avail/2**20:.1f}GB / {pct:.0f}%)",
                           f"スワップ使用 {swap_pct:.0f}%、メモリ待ち {pressure:.0f}%。使っていないアプリを閉じるか、AIの文脈サイズを小さくすると軽くなります。", fix))
    return res


def parse_boot_seconds(text: str) -> Optional[float]:
    m = re.search(r"=\s*(?:(\d+)min\s*)?([\d.]+)s", text or "")
    return (int(m.group(1) or 0) * 60 + float(m.group(2))) if m else None


def check_boot(analyze: Optional[str], blame: Optional[str], live: bool = False, limit=75) -> List[Finding]:
    sec = parse_boot_seconds(analyze or "")
    if sec is None or sec <= limit:
        return []
    top = "\n".join(f"・{l.strip()}" for l in (blame or "").splitlines()[:3])
    return [Finding("slow_boot", "info" if live else "warn", f"起動に {sec:.0f} 秒かかっています", "時間のかかっているサービス:\n" + top)]


def check_ollama(active: Optional[str], models: Optional[List[str]], want: str) -> List[Finding]:
    if (active or "").strip() != "active":
        return [Finding("ollama_down", "crit", "AIエンジン(Ollama)が動いていません", "AIアシスタントが応答できません。再起動します。",
                        {"desc": "ollama サービスを再起動する", "cmds": [["sudo", "-A", "systemctl", "restart", "ollama"]], "root": True})]
    if models is None:
        return [Finding("ollama_noresp", "warn", "AIエンジンが応答しません", "起動直後なら数十秒待ってください。続く場合は再起動します。",
                        {"desc": "ollama サービスを再起動する", "cmds": [["sudo", "-A", "systemctl", "restart", "ollama"]], "root": True})]
    if want not in models:
        return [Finding("model_missing", "warn", f"AIモデル {want} が見つかりません", f"端末で ai-linux-model-pull {want} を実行してください(ネット接続が必要)。")]
    return []


def check_battery(full: Optional[int], design: Optional[int]) -> List[Finding]:
    if full and design and full * 100 / design < 60:
        return [Finding("battery_health", "info", f"バッテリーの劣化が進んでいます(新品時の {full*100//design}%)", "交換を検討してください。")]
    return []


# ---- まとめて実行 -------------------------------------------------------------
def run_checks(runner: Callable = proc.out) -> List[Finding]:
    from . import ollama_client
    res: List[Finding] = []

    def safe(fn):
        try:
            res.extend(fn())
        except Exception as e:  # noqa: BLE001 - 1つのチェックの失敗で全体を止めない
            audit.log("error", tool="diagnose", error=str(e))
    live = is_live()
    safe(lambda: check_disk(live=live))
    safe(lambda: check_failed_services(runner(["systemctl", "--failed", "--no-legend", "--plain"]),
                                       runner(["systemctl", "--user", "--failed", "--no-legend", "--plain"])))
    safe(lambda: check_journal(runner(["journalctl", "-p", "err", "-b", "--no-pager", "-o", "cat", "--since", "-1h"])))
    model = None

    def loaded():
        nonlocal model
        try:
            import urllib.request
            with urllib.request.urlopen(ollama_client.HOST + "/api/ps", timeout=2) as r:
                ms = json.load(r).get("models", [])
                model = ms[0]["name"] if ms else None
        except Exception:  # noqa: BLE001
            model = None
    loaded()
    safe(lambda: check_memory(_read("/proc/meminfo"), _read("/proc/pressure/memory"), model))
    safe(lambda: check_boot(runner(["systemd-analyze", "time"]), runner(["systemd-analyze", "blame", "--no-pager"]), live))

    def oll():
        try:
            models = ollama_client.list_models()
        except Exception:  # noqa: BLE001
            models = None
        return check_ollama(runner(["systemctl", "is-active", "ollama"]), models, ollama_client.MODEL)
    safe(oll)

    def bat():
        d = "/sys/class/power_supply/BAT0"
        f = _read(d + "/energy_full") or _read(d + "/charge_full")
        g = _read(d + "/energy_full_design") or _read(d + "/charge_full_design")
        return check_battery(int(f) if f.strip().isdigit() else None, int(g) if g.strip().isdigit() else None)
    safe(bat)
    return res


def save_report(findings: List[Finding]) -> str:
    os.makedirs(changelog.DIR, mode=0o700, exist_ok=True)
    path = os.path.join(changelog.DIR, "diagnosis.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "findings": [asdict(x) for x in findings]}, f, ensure_ascii=False, indent=1)
    return path


def load_report() -> dict:
    try:
        with open(os.path.join(changelog.DIR, "diagnosis.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"ts": None, "findings": []}


def run_and_record(runner: Callable = proc.out) -> List[Finding]:
    from . import proposals
    fs = run_checks(runner)
    save_report(fs)
    keys = set()
    for f in fs:
        if f.fix:
            k = f"diag:{f.id}"
            keys.add(k)
            proposals.add("diag", k, f.title, f.detail, {"fix": f.fix, "severity": f.severity})
    proposals.sync_findings(keys)
    return fs


def format_report(findings: List[dict]) -> str:
    if not findings:
        return "診断の結果: 問題は見つかりませんでした。"
    mark = {"crit": "✖", "warn": "▲", "info": "ℹ"}
    return "診断の結果:\n" + "\n".join(f"{mark.get(f['severity'], '・')} {f['title']}" + (f"\n    {f['detail']}" if f.get("detail") else "") for f in findings)


def apply_fix(p: dict, confirm, runner=None) -> str:
    """診断の直し方を、確認ダイアログを経て実行する。"""
    from . import settings_actions as sa
    fix = (p.get("payload") or {}).get("fix") or {}
    cmds = fix.get("cmds") or []
    for c in cmds:  # 許可リスト: 想定しているコマンドだけ
        if not _fix_allowed(c):
            audit.log("deny", tool="diag_fix", command=" ".join(c))
            return "拒否: 想定外のコマンドです"
    req = Request("diag_fix", "\n".join(" ".join(c) for c in cmds), ["診断の修復"] + (["管理者権限"] if fix.get("root") else []),
                  p.get("detail", ""), title=p["title"], explanation=fix.get("desc", ""),
                  changes=[("修復", "問題あり", fix.get("desc", ""))])
    ok = confirm(req)
    audit.log("confirm", tool="diag_fix", command=req.command, decision="approved" if ok else "denied")
    if not ok:
        return "【拒否】実行しませんでした。"
    err = sa.run_cmds(cmds, runner)
    audit.log("applied", tool="diag_fix", id=p["id"], error=err)
    if err:
        return "失敗しました: " + err
    changelog.record("diag", p["key"], p["title"], "問題あり", fix.get("desc", ""), [], special={"diag": p["key"]})
    return "実行しました: " + fix.get("desc", "")


def _fix_allowed(c: List[str]) -> bool:
    if c[:3] == ["sudo", "-A", ROOT_HELPER] and c[3:4] == ["clean-caches"]:
        return True
    if c[:4] == ["sudo", "-A", "systemctl", "restart"] and len(c) == 5 and UNIT_RE.match(c[4]):
        return c[4] not in ("systemd-logind.service", "dbus.service", "lightdm.service")
    if c[:3] == ["systemctl", "--user", "restart"] and len(c) == 4 and UNIT_RE.match(c[3]):
        return True
    if c[:2] == ["ollama", "stop"] and len(c) == 3 and re.fullmatch(r"[\w.:/-]{1,60}", c[2]):
        return True
    return False


if __name__ == "__main__":
    import sys
    fs = run_and_record()
    if "--quiet" not in sys.argv:
        print(format_report([asdict(f) for f in fs]))
