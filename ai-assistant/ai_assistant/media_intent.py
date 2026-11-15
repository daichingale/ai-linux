"""自然文 → メディア変換の意図。まず規則、だめなときだけローカルLLM(JSON出力)。

返すのは (action, path, format, start, duration) の辞書のリスト。実行は media_flow が確認つきで行う。
"""
from __future__ import annotations

import json
import os
import re
from typing import List, Optional, Tuple

from . import media_actions as ma
from .settings_intent import norm

# 形式の言い方
_FMT = {
    "mp4": r"mp4|エムピーフォー",
    "webm": r"webm|ウェブエム",
    "mkv": r"mkv",
    "mov": r"mov|クイックタイム",
    "mp3": r"mp3|エムピースリー",
    "wav": r"wav|ウェーブ|ウェイブ",
    "ogg": r"ogg|オッグ",
    "flac": r"flac|フラック",
    "m4a": r"m4a|エムフォーエー|aac",
}
_FMT_RE = {k: re.compile(p, re.I) for k, p in _FMT.items()}
_VIDEO_FMT = set(ma.VIDEO_FMTS)
_AUDIO_FMT = set(ma.AUDIO_FMTS)

# パス: 「...」 "..." '...', または拡張子つき / ~/ で始まるもの
_QUOTED = re.compile(r"[「\"']([^「」\"']+)[」\"']")
_PATH = re.compile(r"(?:~|/|\./)[^\s「」\"']+" + r"|(?:[^\s「」\"']+(?:" + "|".join(re.escape(e) for e in sorted(ma.ALL_EXTS)) + r"))", re.I)

HINT = re.compile(
    r"変換|エンコード|書き出|mp4|webm|mkv|\.mov|mp3|wav|ogg|flac|m4a|"
    r"切り出|切り取|カットして|トリム|トリミング|"
    r"音声を(?:抽出|抜|取)|音だけ|音声だけ|音を(?:抜|取)|"
    r"(?:動画|映像|ビデオ|音声|音源|ラジオ|ミュージック).*(?:して|変換|にして)|"
    r"(?:mp4|webm|mkv|mov|mp3|wav|ogg|flac|m4a)に(?:して|変換)",
    re.I,
)
NOT_MEDIA = re.compile(r"天気|ニュース|翻訳|要約|インストール|アップデート|ダークモード|タイムゾーン", re.I)


def looks_like_media(text: str) -> bool:
    t = norm(text)
    return bool(HINT.search(t)) and not NOT_MEDIA.search(t)


def _fmt_in(text: str, allowed: Optional[set] = None) -> Optional[str]:
    for k, rx in _FMT_RE.items():
        if rx.search(text) and (allowed is None or k in allowed):
            return k
    return None


def _jp_seconds(text: str) -> Optional[float]:
    """「1時間2分3秒」「2分30秒」「90秒」「1:30」などを秒に。"""
    t = norm(text)
    m = re.search(r"(?:(\d+)\s*時間)?(?:(\d+)\s*分)?(\d+(?:\.\d+)?)\s*秒", t)
    if m:
        return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + float(m.group(3) or 0)
    m = re.search(r"(?:(\d+)\s*時間)?(\d+)\s*分", t)
    if m:
        return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60
    m = re.search(r"(\d+)\s*時間", t)
    if m:
        return int(m.group(1)) * 3600
    m = re.search(r"\b(\d{1,2}):(\d{2})(?::(\d{2}(?:\.\d+)?))?\b", t)
    if m:
        if m.group(3) is not None:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
        return int(m.group(1)) * 60 + int(m.group(2))
    return None


def _trim_range(text: str) -> Tuple[Optional[str], Optional[str]]:
    """開始と長さを返す(ffmpeg の -ss と -t)。"""
    t = norm(text)
    # 最初の / 先頭から N
    m = re.search(r"(?:最初|先頭|はじめ)(?:の|から)?", t)
    if m:
        n = _jp_seconds(t)
        if n is not None:
            return "0", ma.seconds_to_ts(n)
    # N から M まで
    m = re.search(r"(.+?)から(.+?)(?:まで|迄)", t)
    if m:
        a, b = _jp_seconds(m.group(1)), _jp_seconds(m.group(2))
        if a is not None and b is not None and b > a:
            return ma.seconds_to_ts(a), ma.seconds_to_ts(b - a)
    # N から(長さなし)
    m = re.search(r"(.+?)から(?:最後|末尾|終わり)?まで", t)
    if m:
        a = _jp_seconds(m.group(1))
        if a is not None:
            return ma.seconds_to_ts(a), None
    return None, None


def _search_named(name: str) -> Optional[str]:
    """ファイル名だけで、よく使うフォルダから探す。"""
    name = os.path.basename(name.strip())
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        return None
    home = os.path.expanduser("~")
    dirs = [os.getcwd(), home]
    for sub in ("Desktop", "デスクトップ", "Downloads", "ダウンロード", "Videos", "ビデオ", "Music", "ミュージック",
                "Pictures", "画像", "Documents", "ドキュメント"):
        dirs.append(os.path.join(home, sub))
    extra = os.environ.get("AI_ASSISTANT_MEDIA_ROOTS", "")
    dirs.extend(p for p in extra.split(":") if p)
    # 完全一致を先に、次に部分一致(拡張子つき)
    hits_exact, hits_part = [], []
    for d in dirs:
        try:
            for fn in os.listdir(d):
                p = os.path.join(d, fn)
                if not os.path.isfile(p):
                    continue
                if fn == name:
                    hits_exact.append(p)
                elif name.lower() in fn.lower() and os.path.splitext(fn)[1].lower() in ma.ALL_EXTS:
                    hits_part.append(p)
        except OSError:
            continue
    for p in hits_exact + hits_part:
        try:
            return ma.resolve_input(p)
        except ma.MediaError:
            continue
    return None


def extract_path(text: str) -> Optional[str]:
    t = norm(text)
    cands = []
    for m in _QUOTED.finditer(t):
        cands.append(m.group(1))
    for m in _PATH.finditer(t):
        cands.append(m.group(0).rstrip("。、,."))
    for c in cands:
        try:
            return ma.resolve_input(c)
        except ma.MediaError:
            found = _search_named(c) if "/" not in c and not c.startswith("~") else None
            if found:
                return found
    # 「この動画」「その音声」だけなら、よく使うフォルダの新しいメディアを1つ(曖昧なので使わない)
    return None


def _without_paths(text: str, path: Optional[str] = None) -> str:
    """フォルダ名(Videos 等)がキーワード判定に混ざるのを防ぐ。"""
    s = text
    if path:
        s = s.replace(path, " ")
        s = s.replace(os.path.basename(path), " ")
    s = _QUOTED.sub(" ", s)
    s = _PATH.sub(" ", s)
    return s


def parse_rules(text: str) -> List[dict]:
    t = norm(text)
    if not t:
        return []
    path = extract_path(t)
    body = _without_paths(t, path)
    is_trim = bool(re.search(r"切り出|切り取|カットして|トリム|トリミング|秒だけ|分だけ", body))
    is_extract = bool(re.search(r"音声を.{0,20}(?:抽出|抜|取|取り出|抜き)|音だけ|音声だけ|音を.{0,20}(?:抜|取|抜き)|音声抽出|抜き出", body))
    vfmt = _fmt_in(body, _VIDEO_FMT)
    afmt = _fmt_in(body, _AUDIO_FMT)
    start, dur = _trim_range(body) if is_trim else (None, None)

    if is_trim:
        fmt = vfmt or afmt
        return [{"action": "trim", "path": path or "", "format": fmt or "", "start": start or "", "duration": dur or ""}]
    if is_extract or (afmt and re.search(r"動画|映像|ビデオ|video", body, re.I)):
        return [{"action": "extract_audio", "path": path or "", "format": afmt or "mp3", "start": "", "duration": ""}]
    if vfmt or re.search(r"動画|映像|ビデオ|video", body, re.I):
        return [{"action": "convert_video", "path": path or "", "format": vfmt or "mp4", "start": "", "duration": ""}]
    if afmt or re.search(r"音声|音源|オーディオ|audio|ラジオ", body, re.I):
        return [{"action": "convert_audio", "path": path or "", "format": afmt or "mp3", "start": "", "duration": ""}]
    if re.search(r"変換|エンコード|書き出", body) and looks_like_media(t):
        # 形式が無い変換は動画→mp4 を既定にする(パスの拡張子で後から直せる)
        if path and os.path.splitext(path)[1].lower() in ma.AUDIO_EXTS:
            return [{"action": "convert_audio", "path": path, "format": "mp3", "start": "", "duration": ""}]
        return [{"action": "convert_video", "path": path or "", "format": "mp4", "start": "", "duration": ""}]
    return []


def llm_prompt(text: str) -> list:
    sys = (
        "あなたは動画・音声変換の意図解析器です。依頼をJSONだけに変換します。"
        "該当しなければ {\"actions\": []}。説明は書かない。\n"
        "action は convert_video / convert_audio / extract_audio / trim のどれか。\n"
        "format は mp4,webm,mkv,mov または mp3,wav,ogg,flac,m4a。\n"
        "path はファイルの場所。start と duration は切り取りの開始と長さ(秒または HH:MM:SS)。無ければ空文字。\n"
        "出力形式: {\"actions\": [{\"action\":\"...\",\"path\":\"...\",\"format\":\"...\",\"start\":\"\",\"duration\":\"\"}]}"
    )
    shots = [
        ("この動画をmp4にして /home/user/Video/a.mov",
         {"actions": [{"action": "convert_video", "path": "/home/user/Video/a.mov", "format": "mp4", "start": "", "duration": ""}]}),
        ("BGM.wav を mp3 に変換して",
         {"actions": [{"action": "convert_audio", "path": "BGM.wav", "format": "mp3", "start": "", "duration": ""}]}),
        ("映画.mp4 から音声を抽出して",
         {"actions": [{"action": "extract_audio", "path": "映画.mp4", "format": "mp3", "start": "", "duration": ""}]}),
        ("clip.mp4 の最初の30秒を切り取って",
         {"actions": [{"action": "trim", "path": "clip.mp4", "format": "", "start": "0", "duration": "30"}]}),
        ("今日の天気は?", {"actions": []}),
    ]
    msgs = [{"role": "system", "content": sys}]
    for q, a in shots:
        msgs += [{"role": "user", "content": q}, {"role": "assistant", "content": json.dumps(a, ensure_ascii=False)}]
    msgs.append({"role": "user", "content": text})
    return msgs


def parse_llm_output(raw: str) -> List[dict]:
    try:
        m = re.search(r"\{.*\}", raw, re.S)
        data = json.loads(m.group()) if m else {}
    except ValueError:
        return []
    out = []
    for a in (data.get("actions") or [])[:2]:
        if not isinstance(a, dict):
            continue
        act = a.get("action")
        if act not in ma.ACTIONS:
            continue
        item = {"action": act, "path": str(a.get("path") or ""), "format": str(a.get("format") or ""),
                "start": str(a.get("start") or ""), "duration": str(a.get("duration") or "")}
        out.append(item)
    return out


def parse_llm(text: str, model: Optional[str] = None) -> List[dict]:
    from . import ollama_client
    opts = {"num_predict": 80, "temperature": 0.0, "num_ctx": 1536}
    content, _ = ollama_client.chat_stream(llm_prompt(text), tools=None, model=model,
                                           options=opts, fmt="json")
    return parse_llm_output(content)


def parse(text: str, use_llm: bool = True) -> Tuple[List[dict], str]:
    r = parse_rules(text)
    # 規則で操作は分かったがファイルが無い場合も rules として返し、実行側で案内する
    if r:
        return r, "rules"
    if use_llm and looks_like_media(text):
        try:
            l = parse_llm(text)
        except Exception:  # noqa: BLE001
            l = []
        if l:
            return l, "llm"
    return [], "none"
