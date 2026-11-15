"""許可リストのメディア変換(ffmpeg)。自由なシェルは使わない。

元のファイルは上書きしない。同じフォルダに新しいファイルを作る。
変更は「変換元 → 変換先」と正確なコマンドを確認ダイアログに出し、
undo は作った出力ファイルの削除だけ(入力は触らない)。
"""
from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass
from typing import List, Optional

from . import safety, settings_actions as sa

FFMPEG = "ffmpeg"

# 出力形式ごとの ffmpeg 引数(入力パスは別途 -i で付ける)
VIDEO_FMTS = {
    "mp4": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"],
    "webm": ["-c:v", "libvpx-vp9", "-crf", "32", "-b:v", "0", "-c:a", "libopus", "-b:a", "128k"],
    "mkv": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "aac", "-b:a", "192k"],
    "mov": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "aac", "-b:a", "192k"],
}
AUDIO_FMTS = {
    "mp3": ["-vn", "-c:a", "libmp3lame", "-q:a", "2"],
    "wav": ["-vn", "-c:a", "pcm_s16le"],
    "ogg": ["-vn", "-c:a", "libvorbis", "-q:a", "5"],
    "flac": ["-vn", "-c:a", "flac"],
    "m4a": ["-vn", "-c:a", "aac", "-b:a", "192k"],
}
VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".wmv", ".m4v", ".mpg", ".mpeg", ".ogv", ".3gp", ".ts", ".flv"}
AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac", ".wma", ".opus", ".aiff", ".aif", ".oga"}
ALL_EXTS = VIDEO_EXTS | AUDIO_EXTS
ACTIONS = ("convert_video", "convert_audio", "extract_audio", "trim")
LABELS = {"convert_video": "動画の変換", "convert_audio": "音声の変換", "extract_audio": "音声の抽出", "trim": "切り取り"}
# タイムスタンプは秒(整数/小数)か HH:MM:SS / MM:SS だけ(コマンドインジェクション防止)
_TS = re.compile(r"^(?:\d{1,3}:)?\d{1,2}:\d{2}(?:\.\d{1,3})?$|^\d{1,7}(?:\.\d{1,3})?$")


class MediaError(sa.SettingError):
    pass


def _home() -> str:
    return os.path.realpath(os.path.expanduser("~"))


def allowed_roots() -> List[str]:
    roots = [_home(), "/media", "/mnt", "/run/media"]
    extra = os.environ.get("AI_ASSISTANT_MEDIA_ROOTS", "")
    roots.extend(p for p in extra.split(":") if p)
    return [os.path.realpath(os.path.expanduser(r)) for r in roots]


def _under(path: str, root: str) -> bool:
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root + os.sep)


def resolve_input(path: str) -> str:
    """存在する通常ファイルで、許可した場所にあり、機密パスでないこと。"""
    if not path or not isinstance(path, str):
        raise MediaError("ファイルの場所が指定されていません")
    raw = path.strip()
    if "\n" in raw or "\r" in raw or "\x00" in raw:
        raise MediaError("ファイルの場所が不正です")
    p = os.path.realpath(os.path.expanduser(raw))
    if p.startswith("-"):
        raise MediaError("ファイルの場所が不正です")
    if not os.path.isfile(p):
        raise MediaError(f"ファイルが見つかりません: {raw}")
    if not any(_under(p, r) for r in allowed_roots()):
        raise MediaError("この場所のファイルは扱えません(ホームか、差し込んだメディアだけです)")
    if safety.is_sensitive_path(p):
        raise MediaError("機密ファイルは扱えません")
    return p


def unique_output(src: str, ext: str, suffix: str = "") -> str:
    """src と同じフォルダに、まだ無い出力パスを決める。src 自身にはしない。"""
    ext = ext if ext.startswith(".") else "." + ext
    d, base = os.path.dirname(src), os.path.splitext(os.path.basename(src))[0]
    if suffix:
        base = f"{base}-{suffix}"
    cand = os.path.join(d, base + ext)
    if cand != src and not os.path.exists(cand):
        return cand
    for i in range(2, 100):
        cand = os.path.join(d, f"{base}-{i}{ext}")
        if cand != src and not os.path.exists(cand):
            return cand
    raise MediaError("出力ファイル名を付けられませんでした")


def parse_timestamp(s: str) -> str:
    s = (s or "").strip()
    if not _TS.fullmatch(s):
        raise MediaError(f"時間の指定が不正です: {s}")
    return s


def seconds_to_ts(n: float) -> str:
    """ffmpeg が受け付ける秒数表記(整数または小数)。"""
    if n < 0:
        raise MediaError("時間は0以上です")
    n = float(n)
    if n == int(n):
        return str(int(n))
    return f"{n:.3f}".rstrip("0").rstrip(".")


def ffmpeg_cmd(src: str, dest: str, args: List[str], start: Optional[str] = None, duration: Optional[str] = None) -> List[str]:
    cmd = [FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-protocol_whitelist", "file"]
    if start:
        cmd += ["-ss", parse_timestamp(start)]
    cmd += ["-i", src]
    if duration:
        cmd += ["-t", parse_timestamp(duration)]
    cmd += list(args) + ["-y", dest]
    return cmd


@dataclass
class MediaPlan:
    key: str
    label: str
    src: str
    dest: str
    before_text: str
    after_text: str
    cmds: List[List[str]]
    undo: List[List[str]]
    start: Optional[str] = None
    duration: Optional[str] = None

    def display_cmds(self) -> str:
        return "\n".join(" ".join(shlex.quote(x) for x in c) for c in self.cmds)


def _fmt_of(action: str, fmt: Optional[str], src: str) -> str:
    fmt = (fmt or "").lower().lstrip(".")
    if action == "convert_video":
        if fmt not in VIDEO_FMTS:
            raise MediaError("動画の形式は mp4 / webm / mkv / mov のどれかです")
        return fmt
    if action in ("convert_audio", "extract_audio"):
        if fmt not in AUDIO_FMTS:
            raise MediaError("音声の形式は mp3 / wav / ogg / flac / m4a のどれかです")
        return fmt
    # trim: 形式を省略したら入力と同じ拡張子
    if fmt:
        if fmt in VIDEO_FMTS or fmt in AUDIO_FMTS:
            return fmt
        raise MediaError("対応していない形式です")
    ext = os.path.splitext(src)[1].lower().lstrip(".")
    if ext in VIDEO_FMTS or ext in AUDIO_FMTS:
        return ext
    return "mp4" if os.path.splitext(src)[1].lower() in VIDEO_EXTS else "mp3"


def _codec_args(action: str, fmt: str) -> List[str]:
    if action == "convert_video" or (action == "trim" and fmt in VIDEO_FMTS):
        return VIDEO_FMTS[fmt]
    return AUDIO_FMTS[fmt]


def make_plan(action: str, path: str, fmt: Optional[str] = None,
              start: Optional[str] = None, duration: Optional[str] = None) -> MediaPlan:
    if action not in ACTIONS:
        raise MediaError(f"未対応の操作です: {action}")
    src = resolve_input(path)
    ext = os.path.splitext(src)[1].lower()
    if action == "convert_video" and ext in AUDIO_EXTS:
        raise MediaError("これは音声ファイルです。音声の変換として指定してください")
    if action == "extract_audio" and ext in AUDIO_EXTS:
        action = "convert_audio"  # 音声から音声へは変換と同じ
    fmt = _fmt_of(action, fmt, src)
    suffix = "切り取り" if action == "trim" else ("音声" if action == "extract_audio" else "")
    dest = unique_output(src, fmt, suffix)
    if os.path.realpath(dest) == os.path.realpath(src):
        raise MediaError("元のファイルを上書きすることはありません")
    if start:
        start = parse_timestamp(start)
    if duration:
        duration = parse_timestamp(duration)
    if action == "trim" and not (start or duration):
        raise MediaError("切り取りの開始または長さを指定してください")
    args = _codec_args(action, fmt)
    cmd = ffmpeg_cmd(src, dest, args, start=start, duration=duration)
    before = os.path.basename(src)
    after = os.path.basename(dest)
    extra = ""
    if start or duration:
        extra = f" ({start or '先頭'}から{duration + '秒分' if duration and ':' not in str(duration) else (duration or '末尾まで')})"
    return MediaPlan(action, LABELS[action], src, dest, before, after + extra, [cmd],
                     [["rm", "-f", dest]], start=start, duration=duration)
