"""外部コマンドの実行を一箇所に集める(テストでは差し替える)。シェルは使わず argv で実行する。"""
from __future__ import annotations

import os
import subprocess
from typing import List, Optional, Tuple

DEFAULT_TIMEOUT = 30


def run(argv: List[str], timeout: float = DEFAULT_TIMEOUT, input: Optional[str] = None) -> Tuple[int, str]:
    env = dict(os.environ)
    env.setdefault("SUDO_ASKPASS", "/usr/lib/ai-linux/askpass")
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, input=input,
                           stdin=None if input is not None else subprocess.DEVNULL, env=env)
    except FileNotFoundError:
        return 127, f"コマンドが見つかりません: {argv[0]}"
    except subprocess.TimeoutExpired:
        return 124, f"タイムアウト({timeout:.0f}秒)"
    out = (p.stdout or "") + (("\n" + p.stderr) if p.stderr.strip() and p.returncode else "")
    return p.returncode, out.strip()


def out(argv: List[str], timeout: float = DEFAULT_TIMEOUT) -> Optional[str]:
    """成功したときだけ標準出力を返す(失敗は None)。"""
    rc, o = run(argv, timeout)
    return o if rc == 0 else None
