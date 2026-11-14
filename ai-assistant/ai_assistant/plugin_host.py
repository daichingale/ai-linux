"""プラグイン(アクションモジュール)をサンドボックス内で実行するホスト。メインプロセスでは決して読み込まない。

使い方: python3 -I plugin_host.py <module.py> <op> [引数JSON]
  op: meta | normalize [value, current] | cmds [value] | parse_current [output] | selftest
結果は1行のJSONを標準出力へ。モジュールは evolution.validate_module(AST検査)を通ったものだけが渡される。
"""
import json
import sys

SAFE_BUILTINS = {n: __builtins__[n] if isinstance(__builtins__, dict) else getattr(__builtins__, n)
                 for n in ("abs", "all", "any", "bool", "dict", "enumerate", "float", "int", "len", "list", "max", "min", "range",
                           "reversed", "round", "set", "sorted", "str", "sum", "tuple", "zip", "isinstance", "ValueError", "KeyError",
                           "TypeError", "Exception", "True", "False", "None", "__build_class__")}
ALLOWED_IMPORTS = {"re", "json", "math", "string"}


def _import(name, globals=None, locals=None, fromlist=(), level=0):
    if name.split(".")[0] not in ALLOWED_IMPORTS:
        raise ImportError(f"import {name} は許可されていません")
    return __import__(name, globals, locals, fromlist, level)


def load(path):
    src = open(path, encoding="utf-8").read()
    g = {"__builtins__": dict(SAFE_BUILTINS, __import__=_import), "__name__": "plugin"}
    exec(compile(src, path, "exec"), g)  # noqa: S102 - AST検査済み + サンドボックス内
    return g


def main(argv):
    mod = load(argv[1])
    op = argv[2]
    args = json.loads(argv[3]) if len(argv) > 3 else []
    if op == "meta":
        out = {k: mod.get(k) for k in ("KEY", "LABEL", "HINT", "UNIT", "GET_CMD", "VERSION")}
    elif op == "normalize":
        out = str(mod["normalize"](*args))
    elif op == "cmds":
        out = mod["cmds"](*args)
    elif op == "parse_current":
        f = mod.get("parse_current")
        out = f(args[0]) if f else None
    elif op == "selftest":
        res = []
        for t in mod.get("TESTS", []):
            v, expect = t[0], t[1]
            try:
                n = mod["normalize"](v, None)
                got = mod["cmds"](n)
                res.append({"value": v, "ok": got == expect, "got": got})
            except Exception as e:  # noqa: BLE001
                res.append({"value": v, "ok": expect == "error", "error": str(e)})
        out = res
    else:
        raise SystemExit("bad op")
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main(sys.argv)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"__error__": f"{type(e).__name__}: {e}"}, ensure_ascii=False))
        sys.exit(3)
