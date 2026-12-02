#!/usr/bin/env python3
"""whisper.cpp の日本語精度と速度を測る(文字誤り率 CER、句読点・空白は除いて比較)。
使い方: voice-accuracy.py <whisper-cli> <model.bin> <wav> <ref.txt> [prompt]"""
import re, subprocess, sys, time, unicodedata, os

def norm(s):
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("十", "10") if False else s
    return re.sub(r"[\s、。,.「」『』!！?？・\-]", "", s)

def cer(ref, hyp):
    r, h = norm(ref), norm(hyp)
    d = list(range(len(h) + 1))
    for i, rc in enumerate(r, 1):
        prev, d[0] = d[0], i
        for j, hc in enumerate(h, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (rc != hc))
    return d[len(h)] / max(1, len(r))

cli, model, wav, ref = sys.argv[1:5]
prompt = sys.argv[5] if len(sys.argv) > 5 else "以下は日本語の文章です。"
env = dict(os.environ)
t = time.time()
out = subprocess.run([cli, "-m", model, "-l", "ja", "-t", os.environ.get("THREADS", "4"), "-nt", "-np", "--prompt", prompt, "-f", wav],
                     capture_output=True, text=True, env=env).stdout
el = time.time() - t
hyp = "".join(out.split("\n")).strip()
dur = int(subprocess.run(["soxi", "-D", wav], capture_output=True, text=True).stdout.strip() or 0) if False else os.path.getsize(wav) / 32000
print(f"{os.path.basename(model)}\t{os.path.basename(wav)}\taudio={dur:.1f}s\ttime={el:.1f}s\tCER={cer(open(ref).read(), hyp)*100:.1f}%\t{hyp}")
