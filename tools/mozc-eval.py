#!/usr/bin/env python3
"""mozc_emacs_helper で変換結果を確認する簡易ハーネス。
使い方: HOME を設定ファイル入りの場所にして  mozc-eval.py 'romaji1' 'romaji2' ...
各ローマ字を打ってスペースを押したときの第1候補と上位候補を表示する。"""
import re
import subprocess
import sys
import time


class Mozc:
    def __init__(self):
        self.p = subprocess.Popen(["mozc_emacs_helper"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self.p.stdout.readline()
        self.n = 0
        r = self.req("CreateSession")
        m = re.search(r"emacs-session-id \. (\d+)", r)
        self.sid = m.group(1)

    def req(self, body):
        self.p.stdin.write(f"({self.n} {body})\n")
        self.p.stdin.flush()
        self.n += 1
        return self.p.stdout.readline()

    def key(self, k):
        return self.req(f"SendKey {self.sid} {k}")

    def convert(self, romaji, nspace=1):
        for ch in romaji:
            self.key({"-": "minus", ",": "comma", ".": "period", " ": "space"}.get(ch, ch))
        r = ""
        for _ in range(nspace):
            r = self.key("space")
        cands = re.findall(r'\(value \. "([^"]*)"\)', r)
        sel = re.search(r"\(preedit \. \(\(\(.*?\(value \. \"([^\"]*)\"\)", r)
        self.key("escape"); self.key("escape")
        return cands[:6], r

    def full(self, romaji):
        """文全体の変換結果(第1候補を連結)を返す。"""
        c, raw = self.convert(romaji)
        pre = raw.split("(highlighted-position")[0]
        return "".join(re.findall(r'\(value \. "([^"]*)"\)\(value-length', pre)), c

    def close(self):
        self.p.stdin.close()


if __name__ == "__main__":
    m = Mozc()
    for w in sys.argv[1:]:
        full, c = m.full(w)
        print(w, "->", full, c[:4])
