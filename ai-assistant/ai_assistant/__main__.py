import argparse
import sys


def cli_confirm(req):
    print("\n⚠ 確認が必要な操作です")
    print("  理由:", " / ".join(req.reasons))
    if req.why:
        print("  目的:", req.why)
    for name, before, after in getattr(req, "changes", []) or []:
        print(f"  ・{name}: {before} → {after}")
    if getattr(req, "diff", ""):
        print(req.diff)
    if getattr(req, "explanation", ""):
        print(req.explanation)
    print("  コマンド:", req.command)
    return input("実行しますか? [y/N] ").strip().lower() in ("y", "yes")


def main():
    ap = argparse.ArgumentParser(prog="ai-assistant")
    ap.add_argument("--cli", metavar="PROMPT", help="GUIなしで1回質問する(端末で確認)")
    ap.add_argument("--no-show", action="store_true", help="起動時にウィンドウを出さない(常駐用)")
    ap.add_argument("--panel", action="store_true", help="提案・診断パネルを開く")
    ap.add_argument("--setup", action="store_true", help="おまかせセットアップを開始する")
    ap.add_argument("--ime", action="store_true", help="入力支援ポップアップを開く(常駐していなければ起動して開く)")
    a = ap.parse_args()
    if a.cli:
        from .agent import Agent
        ag = Agent(cli_confirm, on_token=lambda t: print(t, end="", flush=True),
                   on_tool=lambda n, args, r: print(f"\n[tool] {n} {args}\n{r}\n"))
        ag.ask(a.cli)
        print()
        return 0
    from .gui import run
    return run(show=not a.no_show and not a.ime and not a.panel, ime=a.ime, panel=a.panel, setup=a.setup)


sys.exit(main())
