"""OSの「進化」: ローカルAIが新しいスキル/設定モジュール/パッケージ導入を「パッチ」として提案する。

流れ:  提案(AIまたは署名つきバンドル) → 静的検査(AST/スキーマ) → サンドボックスでテスト(bubblewrap) →
       テストに通ったものだけを、差分・説明・テスト結果つきで利用者に提示 → 「適用する」で初めて反映 →
       適用前の状態を保存 + 変更履歴 + 監査ログ → いつでも元に戻せる。
AIは自分のコード(/usr/lib/ai-linux)にもシステムにも書き込まない。書き込むのは利用者のスキル置き場
(~/.local/share/ai-assistant/skills)だけで、そこに置かれたモジュールはメインプロセスでは実行されない
(サンドボックスのホスト経由で「実行するコマンド(argv)」を返すだけ)。

スキルの種類:
  skill   宣言的(JSON)。action は setting(許可リストの設定) / xfconf(許可チャンネルの設定) / package(apt/flatpak)
  module  小さなPythonの設定モジュール(AST検査 + サンドボックス)。新しい設定項目を足す
"""
from __future__ import annotations

import ast
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
from typing import Callable, List, Optional, Tuple

from . import audit, changelog, proc, settings_actions as sa
from .request import Request

SKILL_DIR = os.path.join(changelog.DIR, "skills")
HOST_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugin_host.py")
KEYRING = os.environ.get("AI_LINUX_MODULE_KEYRING", "/usr/share/keyrings/ai-linux-modules.gpg")
ROOT_HELPER = "/usr/lib/ai-linux/root-helper"

XF_CHANNELS = {"xsettings", "xfce4-power-manager", "xfwm4", "xfce4-desktop", "thunar", "xfce4-terminal"}
PLUGIN_PROGRAMS = {"xset", "xfconf-query", "gsettings", "pactl", "xrandr", "brightnessctl", "nmcli", "rfkill", "xdg-settings",
                   "xdg-mime", "setxkbmap", "fcitx5-remote", "ai-linux-keyboard"}
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,30}$")
PKG_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]{1,60}$")
FLATPAK_RE = re.compile(r"^[A-Za-z0-9_]+(\.[A-Za-z0-9_-]+){2,}$")
SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


# ---- 検査 -------------------------------------------------------------------
def validate_skill(m: dict) -> List[str]:
    err = []
    if not isinstance(m, dict):
        return ["JSONオブジェクトではありません"]
    if not NAME_RE.match(str(m.get("name", ""))):
        err.append("name は英小文字・数字・_ の2〜31文字")
    if not SEMVER.match(str(m.get("version", ""))):
        err.append("version は 1.0.0 の形式")
    if not str(m.get("title", "")).strip():
        err.append("title(日本語の名前)が必要です")
    trig = m.get("triggers")
    if not isinstance(trig, list) or not trig or not all(isinstance(t, str) and 2 <= len(t) <= 30 for t in trig):
        err.append("triggers(呼び出しの言葉)が必要です")
    acts = m.get("actions")
    if not isinstance(acts, list) or not acts or len(acts) > 12:
        return err + ["actions は1〜12個"]
    for i, a in enumerate(acts):
        t = a.get("type") if isinstance(a, dict) else None
        if t == "setting":
            if a.get("key") not in sa.REGISTRY or a.get("key") in ("wifi_connect", "zram", "timezone"):
                err.append(f"actions[{i}]: 使えない設定キー {a.get('key')!r}")
            elif not isinstance(a.get("value"), (str, int)):
                err.append(f"actions[{i}]: value が不正")
        elif t == "xfconf":
            if a.get("channel") not in XF_CHANNELS:
                err.append(f"actions[{i}]: 許可されていない channel {a.get('channel')!r}")
            if not re.fullmatch(r"/[A-Za-z0-9_/-]{1,80}", str(a.get("property", ""))):
                err.append(f"actions[{i}]: property が不正")
            if a.get("vtype") not in ("string", "int", "bool", "uint", "double"):
                err.append(f"actions[{i}]: vtype が不正")
            if not re.fullmatch(r"[\w .:+-]{1,60}", str(a.get("value", ""))):
                err.append(f"actions[{i}]: value が不正")
        elif t == "package":
            mg, pid = a.get("manager"), str(a.get("id", ""))
            if not ((mg == "flatpak" and FLATPAK_RE.match(pid)) or (mg == "apt" and PKG_RE.match(pid))):
                err.append(f"actions[{i}]: package の manager/id が不正")
        else:
            err.append(f"actions[{i}]: 不明な type {t!r}")
    extra = set(m) - {"schema", "name", "version", "title", "description", "triggers", "actions", "explanation", "author"}
    if extra:
        err.append("不明なキー: " + ", ".join(sorted(extra)))
    return err


FORBIDDEN_NAMES = {"eval", "exec", "compile", "open", "__import__", "getattr", "setattr", "delattr", "globals", "locals", "vars", "input",
                   "breakpoint", "exit", "quit", "memoryview", "bytearray", "type", "object", "super", "classmethod", "staticmethod"}
ALLOWED_IMPORTS = {"re", "json", "math", "string"}


def validate_module(src: str) -> List[str]:
    """モジュールをAST検査: 許可したimportと単純な関数/定数だけ。実行はしない。"""
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        return [f"構文エラー: {e}"]
    err: List[str] = []
    if len(src) > 8000:
        err.append("モジュールが大きすぎます(8000文字まで)")
    for node in tree.body:
        if not isinstance(node, (ast.Import, ast.ImportFrom, ast.Assign, ast.AnnAssign, ast.FunctionDef, ast.Expr)):
            err.append(f"{type(node).__name__} は最上位に書けません")
        if isinstance(node, ast.Expr) and not (isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)):
            err.append("最上位の式は文字列(docstring)だけ")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for n in node.names:
                if n.name.split(".")[0] not in ALLOWED_IMPORTS:
                    err.append(f"import {n.name} は許可されていません")
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] not in ALLOWED_IMPORTS:
                err.append(f"from {node.module} import は許可されていません")
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            err.append(f"{node.id} は使えません")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            err.append(f"属性 {node.attr} は使えません")
        elif isinstance(node, (ast.Global, ast.Nonlocal, ast.AsyncFunctionDef, ast.Await, ast.ClassDef, ast.With, ast.Try)):
            err.append(f"{type(node).__name__} は使えません")
    names = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    for need in ("normalize", "cmds"):
        if need not in names:
            err.append(f"関数 {need}() が必要です")
    consts = {t.id for n in tree.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
    for need in ("KEY", "LABEL", "HINT", "VERSION", "TESTS"):
        if need not in consts:
            err.append(f"定数 {need} が必要です")
    return err


def check_argv(cmds) -> List[str]:
    err = []
    if not isinstance(cmds, list) or len(cmds) > 6:
        return ["cmds はコマンドのリスト(6個まで)"]
    for c in cmds:
        if not isinstance(c, list) or not c or not all(isinstance(x, str) and len(x) < 200 for x in c):
            err.append("argv が不正")
        elif c[0] not in PLUGIN_PROGRAMS:
            err.append(f"{c[0]} は許可されたコマンドではありません")
    return err


# ---- サンドボックス ----------------------------------------------------------
def host_call(path: str, op: str, args: Optional[list] = None, timeout: float = 8) -> Tuple[object, str]:
    """プラグインをサンドボックスで実行。(結果, 方式) を返す。方式: bwrap / limited"""
    pkg = os.path.dirname(os.path.abspath(__file__))
    cmd_tail = ["python3", "-I", "/host/plugin_host.py", "/mod/plugin.py", op] + ([json.dumps(args, ensure_ascii=False)] if args is not None else [])
    mode = "limited"
    if shutil.which("bwrap") and not os.environ.get("AI_LINUX_NO_BWRAP"):
        argv = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--ro-bind", "/usr", "/usr",
                "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64", "--symlink", "usr/bin", "/bin",
                "--ro-bind", pkg, "/host", "--ro-bind", path, "/mod/plugin.py", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"] + cmd_tail
        mode = "bwrap"
    else:
        argv = [sys.executable, "-I", HOST_PY, path, op] + ([json.dumps(args, ensure_ascii=False)] if args is not None else [])
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                           preexec_fn=_limits if mode == "limited" else None, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return {"__error__": "タイムアウト"}, mode
    except OSError as e:
        return {"__error__": str(e)}, mode
    if mode == "bwrap" and p.returncode not in (0, 3) and ("bwrap:" in p.stderr):
        # ユーザー名前空間が使えない環境など: 制限付きの通常実行にフォールバック
        os.environ["AI_LINUX_NO_BWRAP"] = "1"
        try:
            return host_call(path, op, args, timeout)
        finally:
            os.environ.pop("AI_LINUX_NO_BWRAP", None)
    try:
        return json.loads(p.stdout.strip().splitlines()[-1]), mode
    except (ValueError, IndexError):
        return {"__error__": (p.stderr or "出力なし")[-200:]}, mode


def _limits():
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (3, 3))
    resource.setrlimit(resource.RLIMIT_AS, (512 * 2**20, 512 * 2**20))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 20, 1 << 20))


def sandbox_test(kind: str, files: dict) -> dict:
    """テスト結果 {ok, mode, log:[...]}。skill はスキーマ+各設定値の正規化、module は AST + 自己テスト(TESTS)。"""
    log: List[str] = []
    ok = True
    mode = "static"
    if kind == "skill":
        m = json.loads(next(iter(files.values())))
        errs = validate_skill(m)
        ok = not errs
        log += [("✔ スキーマ" if ok else "✖ " + e) for e in (errs or [""])]
        if ok:
            for i, a in enumerate(m["actions"]):
                if a["type"] == "setting":
                    try:
                        sa.REGISTRY[a["key"]].normalize(str(a["value"]), None)
                        log.append(f"✔ actions[{i}] {a['key']}={a['value']} は有効な値")
                    except sa.SettingError as e:
                        if "対応していません" in str(e) or "見つかりません" in str(e) or "現在の" in str(e):
                            log.append(f"△ actions[{i}] {a['key']}: この環境では確認できません({e})")
                        else:
                            ok = False
                            log.append(f"✖ actions[{i}] {a['key']}: {e}")
                    except Exception as e:  # noqa: BLE001
                        log.append(f"△ actions[{i}] {a['key']}: {e}")
        return {"ok": ok, "mode": mode, "log": [l for l in log if l]}
    # module
    src = next(iter(files.values()))
    errs = validate_module(src)
    if errs:
        return {"ok": False, "mode": "ast", "log": ["✖ " + e for e in errs]}
    log.append("✔ AI検査(許可したimport・関数のみ)")
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "plugin.py")
        open(path, "w", encoding="utf-8").write(src)
        meta, mode = host_call(path, "meta")
        if isinstance(meta, dict) and meta.get("__error__"):
            return {"ok": False, "mode": mode, "log": log + [f"✖ 読み込み失敗: {meta['__error__']}"]}
        if not NAME_RE.match(str(meta.get("KEY", ""))) or meta.get("KEY") in sa.REGISTRY:
            return {"ok": False, "mode": mode, "log": log + [f"✖ KEY が不正、または既存の設定と重複: {meta.get('KEY')}"]}
        log.append(f"✔ サンドボックス({mode})で読み込み: {meta.get('KEY')}")
        res, mode = host_call(path, "selftest")
        if isinstance(res, dict) or not res:
            return {"ok": False, "mode": mode, "log": log + ["✖ 自己テスト(TESTS)がありません/失敗"]}
        for r in res:
            good = r.get("ok") and not check_argv(r.get("got", []))
            ok = ok and bool(good)
            log.append(f"{'✔' if good else '✖'} テスト {r['value']!r} → {json.dumps(r.get('got', r.get('error')), ensure_ascii=False)}")
            if r.get("got") and check_argv(r["got"]):
                log.append("   " + " / ".join(check_argv(r["got"])))
    return {"ok": ok, "mode": mode, "log": log}


# ---- 提案の保存 --------------------------------------------------------------
def _store() -> list:
    return changelog.load("evolution.json")


def _save(items: list) -> None:
    changelog.save(items, "evolution.json")


def get(evo_id: str) -> Optional[dict]:
    return next((e for e in _store() if e["id"] == evo_id), None)


def make_diff(old: Optional[str], new: str, name: str) -> str:
    a = (old or "").splitlines(keepends=True)
    b = new.splitlines(keepends=True)
    return "".join(difflib.unified_diff(a, b, fromfile=f"a/{name}" if old is not None else "/dev/null", tofile=f"b/{name}", n=2))


def _file_for(kind: str, name: str) -> str:
    return f"{name}.json" if kind == "skill" else f"{name}.py"


def create_proposal(kind: str, name: str, content: str, title: str, explanation: str, source: str = "ai") -> dict:
    """検査・テストして保存する。テストに通らなくても記録は残す(status=rejected_by_test)が、提示はしない。"""
    fname = _file_for(kind, name)
    cur = os.path.join(SKILL_DIR, fname)
    old = open(cur, encoding="utf-8").read() if os.path.exists(cur) else None
    res = sandbox_test(kind, {fname: content})
    e = {"id": uuid.uuid4().hex[:8], "kind": kind, "name": name, "file": fname, "title": title, "explanation": explanation,
         "content": content, "diff": make_diff(old, content, fname), "test": res, "source": source,
         "status": "proposed" if res["ok"] else "failed_test", "ts": time.strftime("%Y-%m-%d %H:%M")}
    items = _store()
    items.append(e)
    _save(items)
    audit.log("evolution_proposed", id=e["id"], kind=kind, name=name, tests_ok=res["ok"], source=source)
    if res["ok"]:
        from . import proposals
        proposals.add("evolution", f"evo:{kind}:{name}:{hashlib.sha1(content.encode()).hexdigest()[:8]}",
                      f"新しい{'スキル' if kind == 'skill' else '設定モジュール'}「{title}」を追加しますか?", explanation,
                      {"evo_id": e["id"]})
    return e


def request_for(e: dict) -> Request:
    pk = []
    if e["kind"] == "skill":
        m = json.loads(e["content"])
        pk = [a for a in m["actions"] if a["type"] == "package"]
    reasons = ["新しい機能の追加(あとで元に戻せます)"] + (["パッケージのインストール(事前にスナップショット)"] if pk else [])
    tests = "サンドボックステスト: " + ("合格" if e["test"]["ok"] else "不合格") + f"({e['test']['mode']})\n" + "\n".join(e["test"]["log"])
    return Request("evolution", "", reasons, e["explanation"], title=e["title"], diff=e["diff"],
                   explanation=e["explanation"] + "\n\n" + tests,
                   changes=[("追加するファイル", "なし", f"~/.local/share/ai-assistant/skills/{e['file']}")])


def apply(evo_id: str, confirm: Callable[[Request], bool], runner=None) -> str:
    items = _store()
    e = next((x for x in items if x["id"] == evo_id), None)
    if not e:
        return "その提案はありません"
    if not e["test"]["ok"]:
        return "テストに通っていないので適用できません"
    req = request_for(e)
    ok = confirm(req)
    audit.log("confirm", tool="evolution_apply", id=evo_id, name=e["name"], decision="approved" if ok else "denied")
    if not ok:
        return "【拒否】適用しませんでした。何も変更されていません。"
    # 事前保存: ファイルの旧内容 / パッケージを含むならOSスナップショット
    os.makedirs(SKILL_DIR, mode=0o700, exist_ok=True)
    dest = os.path.join(SKILL_DIR, e["file"])
    prev = open(dest, encoding="utf-8").read() if os.path.exists(dest) else None
    snap = None
    if e["kind"] == "skill" and any(a["type"] == "package" and a["manager"] == "apt" for a in json.loads(e["content"])["actions"]):
        from . import updater
        snap = updater.snapshot("スキル追加前: " + e["title"], runner)
    with open(dest + ".tmp", "w", encoding="utf-8") as f:
        f.write(e["content"])
    os.replace(dest + ".tmp", dest)
    approve(e["file"], e["content"])
    e.update(status="applied", prev=prev, snapshot=snap, applied=time.strftime("%Y-%m-%d %H:%M"))
    _save(items)
    changelog.record("evolution", e["name"], f"スキル「{e['title']}」", "なし" if prev is None else "旧版", f"v{_version(e)}", [],
                     special={"evo": e["id"]})
    audit.log("applied", tool="evolution_apply", id=evo_id, name=e["name"], file=dest, snapshot=snap)
    load_into_registry()
    return f"適用しました: {e['title']}(「元に戻して」で取り消せます)"


def _version(e: dict) -> str:
    try:
        return json.loads(e["content"]).get("version", "1") if e["kind"] == "skill" else re.search(r'VERSION\s*=\s*"([^"]+)"', e["content"]).group(1)
    except Exception:  # noqa: BLE001
        return "1"


def revert(evo_id: str, confirm: Callable[[Request], bool]) -> str:
    items = _store()
    e = next((x for x in items if x["id"] == evo_id and x["status"] == "applied"), None)
    if not e:
        return "元に戻せる適用済みの提案はありません"
    req = Request("evolution_revert", "", ["追加したスキルを取り消す"], "", title=e["title"],
                  changes=[("スキル", e["title"], "取り消し(" + ("旧版に戻す" if e.get("prev") is not None else "削除") + ")")])
    ok = confirm(req)
    audit.log("confirm", tool="evolution_revert", id=evo_id, decision="approved" if ok else "denied")
    if not ok:
        return "【拒否】元に戻しませんでした。"
    dest = os.path.join(SKILL_DIR, e["file"])
    if e.get("prev") is None:
        try:
            os.remove(dest)
        except OSError:
            pass
        unapprove(e["file"])
    else:
        open(dest, "w", encoding="utf-8").write(e["prev"])
        approve(e["file"], e["prev"])
    e["status"] = "reverted"
    _save(items)
    audit.log("applied", tool="evolution_revert", id=evo_id)
    load_into_registry()
    note = "(パッケージも戻すには「システムの復元」から更新前のスナップショットを選んでください)" if e.get("snapshot") else ""
    return f"元に戻しました: {e['title']}{note}"


# ---- 承認済みスキルの読み込み ----------------------------------------------------
def _approved_path():
    return os.path.join(SKILL_DIR, "approved.json")


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def approve(fname: str, content: str) -> None:
    try:
        d = json.load(open(_approved_path()))
    except (OSError, ValueError):
        d = {}
    d[fname] = _sha(content)
    json.dump(d, open(_approved_path(), "w"), indent=1)


def unapprove(fname: str) -> None:
    try:
        d = json.load(open(_approved_path()))
        d.pop(fname, None)
        json.dump(d, open(_approved_path(), "w"), indent=1)
    except (OSError, ValueError):
        pass


def installed(kind: Optional[str] = None) -> List[dict]:
    """承認(適用時のハッシュ一致)済みで、検査にも通るスキルだけ。手でファイルを置いても承認されていなければ無視。"""
    out = []
    try:
        appr = json.load(open(_approved_path()))
    except (OSError, ValueError):
        return out
    for fn, h in appr.items():
        p = os.path.join(SKILL_DIR, fn)
        try:
            src = open(p, encoding="utf-8").read()
        except OSError:
            continue
        if _sha(src) != h:
            audit.log("deny", tool="skill_load", file=fn, reason="承認後に書き換えられています")
            continue
        if fn.endswith(".json"):
            try:
                m = json.loads(src)
            except ValueError:
                continue
            if not validate_skill(m) and kind in (None, "skill"):
                out.append({"kind": "skill", "file": fn, "manifest": m, "path": p})
        elif fn.endswith(".py") and kind in (None, "module") and not validate_module(src):
            out.append({"kind": "module", "file": fn, "path": p})
    return out


def match_skill(text: str) -> Optional[dict]:
    t = re.sub(r"\s+", "", text).lower()
    for s in installed("skill"):
        for trg in s["manifest"]["triggers"]:
            if re.sub(r"\s+", "", trg).lower() in t:
                return s["manifest"]
    return None


def skill_items(m: dict) -> Tuple[List[Tuple[str, str]], list]:
    """(設定変更の項目, パッケージ操作) に分ける。xfconf は 'xfconf:channel:prop:vtype' というキーにして make_plan に渡す。"""
    items, pk = [], []
    for a in m["actions"]:
        if a["type"] == "setting":
            items.append((a["key"], str(a["value"])))
        elif a["type"] == "xfconf":
            items.append((f"xfconf:{a['channel']}:{a['property']}:{a['vtype']}", str(a["value"])))
        else:
            pk.append(a)
    return items, pk


def run_skill(m: dict, confirm: Callable[[Request], bool], runner=None) -> str:
    from . import settings_flow, updater
    items, pk = skill_items(m)
    msgs = []
    if items:
        msgs.append(settings_flow.change(items, confirm, why=f"スキル「{m['title']}」を実行します", runner=runner))
    for a in pk:
        msgs.append(updater.install_package(a["manager"], a["id"], confirm, runner))
    return "\n".join(msgs)


class _ModuleAction:
    """サンドボックスのホスト経由で動くモジュール設定を、通常の Action として登録するための部品。"""
    def __init__(self, path: str):
        self.path = path
        self.meta, _ = host_call(path, "meta")

    def normalize(self, value, cur):
        r, _ = host_call(self.path, "normalize", [value, cur])
        if isinstance(r, dict) and r.get("__error__"):
            raise sa.SettingError(r["__error__"])
        return r

    def cmds(self, value):
        r, _ = host_call(self.path, "cmds", [value])
        if isinstance(r, dict) and r.get("__error__"):
            raise sa.SettingError(r["__error__"])
        errs = check_argv(r)
        if errs:
            raise sa.SettingError("; ".join(errs))
        return r

    def get(self):
        g = self.meta.get("GET_CMD")
        if not g or check_argv([g]):
            return None
        o = proc.out(g)
        if o is None:
            return None
        r, _ = host_call(self.path, "parse_current", [o])
        return r if isinstance(r, str) else None


def load_into_registry() -> List[str]:
    """承認済みモジュールを設定の許可リストに追加(既存キーは上書きしない)。"""
    for k in [k for k, a in sa.REGISTRY.items() if getattr(a, "plugin", False)]:
        del sa.REGISTRY[k]
    added = []
    for s in installed("module"):
        try:
            ma = _ModuleAction(s["path"])
            key = ma.meta.get("KEY")
            if not isinstance(key, str) or not NAME_RE.match(key) or key in sa.REGISTRY:
                continue
            a = sa.Action(key, str(ma.meta.get("LABEL") or key), str(ma.meta.get("HINT") or ""), ma.get, ma.normalize, ma.cmds,
                          unit=str(ma.meta.get("UNIT") or ""))
            a.plugin = True  # type: ignore[attr-defined]
            sa.REGISTRY[key] = a
            added.append(key)
        except Exception as e:  # noqa: BLE001
            audit.log("error", tool="load_module", file=s["file"], error=str(e))
    sa.KEYS[:] = list(sa.REGISTRY)
    return added


# ---- AI による提案 ---------------------------------------------------------------
SKILL_PROMPT = """あなたはLinuxデスクトップの「スキル」(設定や操作のまとまり)を作る担当です。ユーザーの依頼に合うスキルを、次のJSONだけで出力します(説明文は書かない)。
actions の type:
- {"type":"setting","key":"<設定キー>","value":"<値>"}  設定キー: %s
- {"type":"xfconf","channel":"xsettings|xfce4-power-manager|xfwm4|xfce4-desktop","property":"/...","vtype":"string|int|bool|uint","value":"..."}
- {"type":"package","manager":"flatpak|apt","id":"<アプリID/パッケージ名>"}
JSONの形: {"title":"日本語の名前","name":"英小文字_のID","description":"一行","triggers":["呼び出しの言葉"],"explanation":"何をするかの説明(日本語、2文)","actions":[...]}
危険なこと(削除・パスワード・外部送信)は含めません。"""
SKILL_SHOTS = [
    ("集中モードを作って", {"title": "集中モード", "name": "focus_mode", "description": "気が散らない画面", "triggers": ["集中モード"],
                      "explanation": "画面をダークにして音量を下げ、ナイトライトをつけます。", "actions": [
                          {"type": "setting", "key": "dark_mode", "value": "on"}, {"type": "setting", "key": "volume", "value": "10"},
                          {"type": "setting", "key": "night_light", "value": "medium"}]}),
    ("プレゼンのとき画面が消えないようにしたい", {"title": "プレゼンモード", "name": "presentation", "description": "画面を消さない", "triggers": ["プレゼンモード", "プレゼン"],
                                  "explanation": "画面オフとスリープをしないようにします。", "actions": [
                                      {"type": "setting", "key": "screen_off", "value": "0"}, {"type": "setting", "key": "sleep_after", "value": "0"}]}),
    ("動画プレイヤーのVLCを入れて", {"title": "VLCを入れる", "name": "install_vlc", "description": "VLCをインストール", "triggers": ["VLCを入れて"],
                            "explanation": "FlathubからVLCをインストールします(ネット接続が必要)。", "actions": [
                                {"type": "package", "manager": "flatpak", "id": "org.videolan.VLC"}]}),
]


def _slug(name: str, title: str) -> str:
    n = re.sub(r"[^a-z0-9_]", "", (name or "").lower())
    if not NAME_RE.match(n):
        n = "skill_" + hashlib.sha1(title.encode()).hexdigest()[:6]
    return n


def propose_skill_from_text(request_text: str, llm: Optional[Callable] = None) -> dict:
    """依頼文からスキルのパッチ案を作り、サンドボックステストする。戻り値は create_proposal の dict か {error}."""
    from . import ollama_client
    sys_p = SKILL_PROMPT % ", ".join(k for k in sa.REGISTRY if k not in ("wifi_connect", "zram", "timezone", "startup_app"))
    msgs = [{"role": "system", "content": sys_p}]
    for q, a in SKILL_SHOTS:
        msgs += [{"role": "user", "content": q}, {"role": "assistant", "content": json.dumps(a, ensure_ascii=False)}]
    msgs.append({"role": "user", "content": request_text})
    try:
        if llm:
            raw = llm(msgs)
        else:
            raw, _ = ollama_client.chat_stream(msgs, options={"num_predict": 400, "temperature": 0.2, "num_ctx": 2048}, fmt="json")
        m = re.search(r"\{.*\}", raw, re.S)
        d = json.loads(m.group()) if m else {}
    except Exception as e:  # noqa: BLE001
        return {"error": f"AIの出力を読み取れませんでした: {e}"}
    title = str(d.get("title") or "").strip()[:30]
    manifest = {"schema": 1, "name": _slug(str(d.get("name")), title), "version": "1.0.0", "title": title,
                "description": str(d.get("description") or "")[:100], "triggers": d.get("triggers") or [title], "actions": d.get("actions") or [],
                "explanation": str(d.get("explanation") or "")[:300], "author": "ローカルAI"}
    errs = validate_skill(manifest)
    if errs:
        return {"error": "AIが作ったスキルは検査に通りませんでした: " + " / ".join(errs[:3])}
    content = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    return create_proposal("skill", manifest["name"], content, title, manifest["explanation"] or manifest["description"])


# ---- 署名つきバンドル(アシスタント自身のモジュール更新) ----------------------------------
def verify_bundle(path: str, keyring: Optional[str] = None) -> Tuple[bool, str]:
    """バンドル(tar.gz)は同じ名前の .sig(gpg detached) で検証する。鍵が未登録なら受け付けない。"""
    kr = keyring or KEYRING
    sig = path + ".sig"
    if not os.path.exists(kr) or os.path.getsize(kr) == 0:
        return False, "署名鍵が登録されていないので、バンドルは受け付けません(" + kr + ")"
    if not os.path.exists(sig):
        return False, "署名ファイル(.sig)がありません"
    if shutil.which("gpgv"):
        rc, out = proc.run(["gpgv", "--keyring", kr, sig, path])
    else:  # gpgv が無い環境では gpg で同じ検証をする(一時ホームを使い、利用者の鍵束には触れない)
        with tempfile.TemporaryDirectory() as gh:
            os.chmod(gh, 0o700)
            rc, out = proc.run(["gpg", "--homedir", gh, "--batch", "--no-default-keyring", "--keyring", kr, "--verify", sig, path])
    return (rc == 0), ("署名OK" if rc == 0 else "署名が正しくありません: " + out[-120:])


def import_bundle(path: str, keyring: Optional[str] = None) -> dict:
    ok, msg = verify_bundle(path, keyring)
    if not ok:
        audit.log("deny", tool="bundle_import", reason=msg)
        return {"error": msg}
    ids = []
    with tempfile.TemporaryDirectory() as td:
        with tarfile.open(path) as tf:
            for m in tf.getmembers():
                n = os.path.normpath(m.name)
                if n.startswith("..") or os.path.isabs(n) or not (m.isfile() and re.fullmatch(r"[a-z0-9_]+\.(json|py)", n)):
                    return {"error": f"不正なファイル: {m.name}"}
            tf.extractall(td)
        for fn in sorted(os.listdir(td)):
            src = open(os.path.join(td, fn), encoding="utf-8").read()
            if fn.endswith(".json"):
                try:
                    m = json.loads(src)
                except ValueError:
                    continue
                e = create_proposal("skill", m.get("name", fn[:-5]), src, m.get("title", fn), m.get("explanation", ""), source="bundle")
            else:
                name = fn[:-3]
                e = create_proposal("module", name, src, name, "署名つきバンドルの設定モジュール", source="bundle")
            ids.append((e["id"], e["status"]))
    audit.log("bundle_imported", path=path, items=ids)
    return {"items": ids}
