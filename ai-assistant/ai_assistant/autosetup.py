"""おまかせセットアップ: ハードウェアを調べて、おすすめ設定を1回の確認でまとめて適用する。

調べるもの: メモリ・CPU・GPU・ノートPCかデスクトップか・バッテリー・HiDPI・インストール済みAIモデル。
提案は settings_flow.change に渡すので、確認ダイアログに「今 → 変更後」が並び、あとで元に戻せる。
"""
from __future__ import annotations

import os
import re
from typing import Callable, List, Optional, Tuple

from . import audit, changelog, proc, settings_actions as sa

MARKER = "setup-asked"
LAPTOP_CHASSIS = {8, 9, 10, 11, 14, 30, 31, 32}


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def detect(out: Callable = proc.out, read: Callable = _read) -> dict:
    mi = {l.split(":")[0]: int(l.split()[1]) for l in read("/proc/meminfo").splitlines() if ":" in l and len(l.split()) > 1 and l.split()[1].isdigit()}
    ram_gb = round(mi.get("MemTotal", 0) / 2**20, 1)
    gpus = [re.sub(r"^\S+\s+[^:]+:\s*", "", l) for l in (out(["lspci"]) or "").splitlines() if re.search(r"VGA|3D|Display", l)]
    chassis = read("/sys/class/dmi/id/chassis_type").strip()
    bat = bool(out(["sh", "-c", "ls /sys/class/power_supply 2>/dev/null | grep -q '^BAT' && echo y"]))
    laptop = bat or (chassis.isdigit() and int(chassis) in LAPTOP_CHASSIS)
    screens = []
    for l in (out(["xrandr", "--query"]) or "").splitlines():
        m = re.match(r"(\S+) connected (?:primary )?(\d+)x(\d+)\+\d+\+\d+.*?(\d+)mm x (\d+)mm", l)
        if m:
            w, h, mmw, mmh = int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5))
            screens.append({"name": m.group(1), "w": w, "h": h, "dpi": round(w / (mmw / 25.4)) if mmw else None})
    dpi = max((s["dpi"] or 0 for s in screens), default=0)
    live = os.path.exists("/run/live") or "boot=live" in read("/proc/cmdline")
    models = []
    try:
        from . import ollama_client
        models = ollama_client.list_models()
    except Exception:  # noqa: BLE001
        pass
    return {"ram_gb": ram_gb, "cpus": os.cpu_count() or 1, "gpus": gpus, "laptop": laptop, "battery": bat, "screens": screens,
            "dpi": dpi, "hidpi": dpi >= 130 or any(s["w"] >= 2560 and (s["dpi"] or 0) >= 120 for s in screens), "live": live, "models": models}


def summary(hw: dict) -> str:
    scr = "、".join(f"{s['w']}x{s['h']}" + (f"({s['dpi']}dpi)" if s["dpi"] else "") for s in hw["screens"]) or "不明"
    return (f"メモリ {hw['ram_gb']}GB / CPU {hw['cpus']}コア / GPU {'、'.join(hw['gpus']) or '不明'} / "
            f"{'ノートPC(バッテリーあり)' if hw['laptop'] else 'デスクトップPC'} / 画面 {scr}")


def recommend(hw: dict, current: Optional[dict] = None) -> List[Tuple[str, str, str]]:
    """[(設定キー, 値, 理由)]。すでに同じ値のものは settings_flow 側で除かれる。"""
    cur = current or {}
    ram = hw["ram_gb"]
    r: List[Tuple[str, str, str]] = []
    # zram: 少ないメモリほど大きめ、多ければ控えめ
    if ram:
        frac = 0.75 if ram <= 4 else (0.5 if ram <= 8 else 0.25)
        mb = max(512, min(int(ram * 1024 * frac), 8192))
        mb = int(round(mb / 256) * 256)
        r.append(("zram", str(mb), f"メモリ {ram}GB に合わせて圧縮メモリを {int(frac*100)}% に"))
    # AIの文脈サイズ
    if ram and ram < 6:
        r.append(("ai_context", "2048", "メモリが少ないのでAIの文脈を小さくして省メモリ・高速に"))
    elif ram >= 16:
        r.append(("ai_context", "8192", "メモリに余裕があるのでAIの文脈を大きく"))
    # モデル(インストール済みの中から)
    if ram and ram < 4 and "qwen2.5:1.5b" in hw.get("models", []):
        r.append(("ai_model", "qwen2.5:1.5b", "メモリが少ないので軽いAIモデルに"))
    # HiDPI
    if hw["hidpi"]:
        pct = 200 if hw["dpi"] >= 200 else 150
        r.append(("scaling", str(pct), f"高解像度の画面({hw['dpi']}dpi)なので表示を {pct}% に"))
    # 電源
    if hw["laptop"]:
        r += [("screen_off", "5", "ノートPCはバッテリー節約のため5分で画面を消す"), ("sleep_after", "15", "15分でスリープ"),
              ("lock_on_sleep", "on", "スリープ時は画面をロック")]
    else:
        r += [("screen_off", "15", "デスクトップは15分で画面を消す"), ("sleep_after", "0", "スリープはしない")]
    return r


def proposal_payload(hw: dict) -> Tuple[List[Tuple[str, str]], str]:
    recs = recommend(hw)
    why = summary(hw) + "\n" + "\n".join(f"・{x[2]}" for x in recs)
    return [(k, v) for k, v, _ in recs], why


def asked() -> bool:
    return os.path.exists(os.path.join(changelog.DIR, MARKER))


def mark_asked() -> None:
    os.makedirs(changelog.DIR, mode=0o700, exist_ok=True)
    open(os.path.join(changelog.DIR, MARKER), "w").write("1\n")


def ensure_proposal(hw: Optional[dict] = None) -> Optional[str]:
    """初回ログイン時: おまかせセットアップを「提案」に載せる(自動では何も変えない)。"""
    from . import proposals
    if asked():
        return None
    hw = hw or detect()
    items, why = proposal_payload(hw)
    return proposals.add("autosetup", "autosetup:first", "おまかせセットアップ(このPCに合う設定をまとめて適用)", why, {"actions": items})


def run_setup(confirm, runner=None) -> str:
    from . import settings_flow
    hw = detect()
    items, why = proposal_payload(hw)
    res = settings_flow.change(items, confirm, why=why, runner=runner)
    audit.log("autosetup", hardware=summary(hw), result=res[:120])
    mark_asked()
    return "ハードウェア: " + summary(hw) + "\n" + res
