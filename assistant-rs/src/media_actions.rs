//! 許可リストのメディア変換(ffmpeg)。自由なシェルは使わない。元ファイルは上書きしない。
use crate::proc;
use crate::safety;
use once_cell::sync::Lazy;
use regex::Regex;
use std::path::{Path, PathBuf};

pub const FFMPEG: &str = "ffmpeg";

pub static VIDEO_FMTS: Lazy<Vec<(&'static str, &'static [&'static str])>> = Lazy::new(|| vec![
    ("mp4", &["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"][..]),
    ("webm", &["-c:v", "libvpx-vp9", "-crf", "32", "-b:v", "0", "-c:a", "libopus", "-b:a", "128k"][..]),
    ("mkv", &["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "aac", "-b:a", "192k"][..]),
    ("mov", &["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "aac", "-b:a", "192k"][..]),
]);
pub static AUDIO_FMTS: Lazy<Vec<(&'static str, &'static [&'static str])>> = Lazy::new(|| vec![
    ("mp3", &["-vn", "-c:a", "libmp3lame", "-q:a", "2"][..]),
    ("wav", &["-vn", "-c:a", "pcm_s16le"][..]),
    ("ogg", &["-vn", "-c:a", "libvorbis", "-q:a", "5"][..]),
    ("flac", &["-vn", "-c:a", "flac"][..]),
    ("m4a", &["-vn", "-c:a", "aac", "-b:a", "192k"][..]),
]);

pub const VIDEO_EXTS: &[&str] = &[".mp4", ".mkv", ".mov", ".avi", ".webm", ".wmv", ".m4v", ".mpg", ".mpeg", ".ogv", ".3gp", ".ts", ".flv"];
pub const AUDIO_EXTS: &[&str] = &[".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac", ".wma", ".opus", ".aiff", ".aif", ".oga"];
pub fn all_exts() -> Vec<String> {
    VIDEO_EXTS.iter().chain(AUDIO_EXTS.iter()).map(|s| s.to_string()).collect()
}
pub const ACTIONS: &[&str] = &["convert_video", "convert_audio", "extract_audio", "trim"];
pub fn label_of(action: &str) -> &'static str {
    match action {
        "convert_video" => "動画の変換",
        "convert_audio" => "音声の変換",
        "extract_audio" => "音声の抽出",
        "trim" => "切り取り",
        _ => "操作",
    }
}

static TS: Lazy<Regex> = Lazy::new(|| Regex::new(r"^(?:\d{1,3}:)?\d{1,2}:\d{2}(?:\.\d{1,3})?$|^\d{1,7}(?:\.\d{1,3})?$").unwrap());

#[derive(Debug, Clone)]
pub struct MediaError(pub String);
impl std::fmt::Display for MediaError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result { write!(f, "{}", self.0) }
}
impl std::error::Error for MediaError {}

fn home() -> PathBuf {
    PathBuf::from(std::env::var("HOME").unwrap_or_else(|_| ".".into())).canonicalize().unwrap_or_else(|_| {
        PathBuf::from(std::env::var("HOME").unwrap_or_else(|_| ".".into()))
    })
}

pub fn allowed_roots() -> Vec<PathBuf> {
    let mut roots = vec![home(), PathBuf::from("/media"), PathBuf::from("/mnt"), PathBuf::from("/run/media")];
    if let Ok(extra) = std::env::var("AI_ASSISTANT_MEDIA_ROOTS") {
        for p in extra.split(':').filter(|s| !s.is_empty()) {
            roots.push(PathBuf::from(shellexpand_home(p)));
        }
    }
    roots.into_iter().map(|r| r.canonicalize().unwrap_or(r)).collect()
}

fn shellexpand_home(p: &str) -> String {
    crate::safety::expanduser(p)
}

fn under(path: &Path, root: &Path) -> bool {
    let path = path.canonicalize().unwrap_or_else(|_| path.to_path_buf());
    let root = root.canonicalize().unwrap_or_else(|_| root.to_path_buf());
    path == root || path.starts_with(&root)
}

pub fn resolve_input(path: &str) -> Result<String, MediaError> {
    if path.is_empty() {
        return Err(MediaError("ファイルの場所が指定されていません".into()));
    }
    let raw = path.trim();
    if raw.contains('\n') || raw.contains('\r') || raw.contains('\0') {
        return Err(MediaError("ファイルの場所が不正です".into()));
    }
    let expanded = shellexpand_home(raw);
    let p = PathBuf::from(&expanded).canonicalize().unwrap_or_else(|_| PathBuf::from(&expanded));
    let ps = p.to_string_lossy();
    if ps.starts_with('-') {
        return Err(MediaError("ファイルの場所が不正です".into()));
    }
    if !p.is_file() {
        return Err(MediaError(format!("ファイルが見つかりません: {raw}")));
    }
    if !allowed_roots().iter().any(|r| under(&p, r)) {
        return Err(MediaError("この場所のファイルは扱えません(ホームか、差し込んだメディアだけです)".into()));
    }
    if safety::is_sensitive_path(&ps) {
        return Err(MediaError("機密ファイルは扱えません".into()));
    }
    Ok(ps.into_owned())
}

pub fn unique_output(src: &str, ext: &str, suffix: &str) -> Result<String, MediaError> {
    let ext = if ext.starts_with('.') { ext.to_string() } else { format!(".{ext}") };
    let src_p = Path::new(src);
    let d = src_p.parent().unwrap_or(Path::new("."));
    let mut base = src_p.file_stem().and_then(|s| s.to_str()).unwrap_or("out").to_string();
    if !suffix.is_empty() { base = format!("{base}-{suffix}"); }
    let cand = d.join(format!("{base}{ext}"));
    let src_real = PathBuf::from(src).canonicalize().unwrap_or_else(|_| PathBuf::from(src));
    if cand != Path::new(src) && cand.canonicalize().ok().as_ref() != Some(&src_real) && !cand.exists() {
        return Ok(cand.to_string_lossy().into_owned());
    }
    for i in 2..100 {
        let cand = d.join(format!("{base}-{i}{ext}"));
        if cand != Path::new(src) && !cand.exists() {
            return Ok(cand.to_string_lossy().into_owned());
        }
    }
    Err(MediaError("出力ファイル名を付けられませんでした".into()))
}

pub fn parse_timestamp(s: &str) -> Result<String, MediaError> {
    let s = s.trim();
    if !TS.is_match(s) {
        return Err(MediaError(format!("時間の指定が不正です: {s}")));
    }
    Ok(s.to_string())
}

pub fn seconds_to_ts(n: f64) -> Result<String, MediaError> {
    if n < 0.0 { return Err(MediaError("時間は0以上です".into())); }
    if (n - n.trunc()).abs() < 1e-12 { Ok((n as i64).to_string()) }
    else { Ok(format!("{n:.3}").trim_end_matches('0').trim_end_matches('.').to_string()) }
}

pub fn ffmpeg_cmd(src: &str, dest: &str, args: &[&str], start: Option<&str>, duration: Option<&str>) -> Result<Vec<String>, MediaError> {
    let mut cmd = vec![FFMPEG.into(), "-nostdin".into(), "-hide_banner".into(), "-loglevel".into(), "error".into(), "-protocol_whitelist".into(), "file".into()];
    if let Some(s) = start.filter(|s| !s.is_empty()) {
        cmd.extend(["-ss".into(), parse_timestamp(s)?]);
    }
    cmd.extend(["-i".into(), src.into()]);
    if let Some(d) = duration.filter(|s| !s.is_empty()) {
        cmd.extend(["-t".into(), parse_timestamp(d)?]);
    }
    cmd.extend(args.iter().map(|s| s.to_string()));
    cmd.extend(["-y".into(), dest.into()]);
    Ok(cmd)
}

#[derive(Debug, Clone)]
pub struct MediaPlan {
    pub key: String,
    pub label: String,
    pub src: String,
    pub dest: String,
    pub before_text: String,
    pub after_text: String,
    pub cmds: Vec<Vec<String>>,
    pub undo: Vec<Vec<String>>,
    pub start: Option<String>,
    pub duration: Option<String>,
}
impl MediaPlan {
    pub fn display_cmds(&self) -> String {
        self.cmds.iter().map(|c| proc::shell_join(c)).collect::<Vec<_>>().join("\n")
    }
}

fn video_fmt(fmt: &str) -> Option<&'static [&'static str]> { VIDEO_FMTS.iter().find(|(k,_)| *k == fmt).map(|(_,a)| *a) }
fn audio_fmt(fmt: &str) -> Option<&'static [&'static str]> { AUDIO_FMTS.iter().find(|(k,_)| *k == fmt).map(|(_,a)| *a) }
pub fn is_video_fmt(fmt: &str) -> bool { video_fmt(fmt).is_some() }
pub fn is_audio_fmt(fmt: &str) -> bool { audio_fmt(fmt).is_some() }

fn fmt_of(action: &str, fmt: Option<&str>, src: &str) -> Result<String, MediaError> {
    let fmt = fmt.unwrap_or("").to_lowercase();
    let fmt = fmt.trim_start_matches('.');
    if action == "convert_video" {
        if video_fmt(fmt).is_none() { return Err(MediaError("動画の形式は mp4 / webm / mkv / mov のどれかです".into())); }
        return Ok(fmt.into());
    }
    if action == "convert_audio" || action == "extract_audio" {
        if audio_fmt(fmt).is_none() { return Err(MediaError("音声の形式は mp3 / wav / ogg / flac / m4a のどれかです".into())); }
        return Ok(fmt.into());
    }
    if !fmt.is_empty() {
        if is_video_fmt(fmt) || is_audio_fmt(fmt) { return Ok(fmt.into()); }
        return Err(MediaError("対応していない形式です".into()));
    }
    let ext = Path::new(src).extension().and_then(|s| s.to_str()).unwrap_or("").to_lowercase();
    if is_video_fmt(&ext) || is_audio_fmt(&ext) { return Ok(ext); }
    let src_ext = Path::new(src).extension().and_then(|s| s.to_str()).map(|s| format!(".{s}")).unwrap_or_default().to_lowercase();
    Ok(if VIDEO_EXTS.iter().any(|e| e.eq_ignore_ascii_case(&src_ext)) { "mp4".into() } else { "mp3".into() })
}

fn codec_args(action: &str, fmt: &str) -> Result<&'static [&'static str], MediaError> {
    if action == "convert_video" || (action == "trim" && is_video_fmt(fmt)) {
        return video_fmt(fmt).ok_or_else(|| MediaError("対応していない形式です".into()));
    }
    audio_fmt(fmt).ok_or_else(|| MediaError("対応していない形式です".into()))
}

pub fn make_plan(action: &str, path: &str, fmt: Option<&str>, start: Option<&str>, duration: Option<&str>) -> Result<MediaPlan, MediaError> {
    if !ACTIONS.contains(&action) {
        return Err(MediaError(format!("未対応の操作です: {action}")));
    }
    let src = resolve_input(path)?;
    let ext = Path::new(&src).extension().and_then(|s| s.to_str()).map(|s| format!(".{s}")).unwrap_or_default().to_lowercase();
    let mut action = action.to_string();
    if action == "convert_video" && AUDIO_EXTS.iter().any(|e| e.eq_ignore_ascii_case(&ext)) {
        return Err(MediaError("これは音声ファイルです。音声の変換として指定してください".into()));
    }
    if action == "extract_audio" && AUDIO_EXTS.iter().any(|e| e.eq_ignore_ascii_case(&ext)) {
        action = "convert_audio".into();
    }
    let fmt = fmt_of(&action, fmt, &src)?;
    let suffix = if action == "trim" { "切り取り" } else if action == "extract_audio" { "音声" } else { "" };
    let dest = unique_output(&src, &fmt, suffix)?;
    let dest_real = PathBuf::from(&dest).canonicalize().unwrap_or_else(|_| PathBuf::from(&dest));
    let src_real = PathBuf::from(&src).canonicalize().unwrap_or_else(|_| PathBuf::from(&src));
    if dest_real == src_real {
        return Err(MediaError("元のファイルを上書きすることはありません".into()));
    }
    let start = match start.filter(|s| !s.is_empty()) { Some(s) => Some(parse_timestamp(s)?), None => None };
    let duration = match duration.filter(|s| !s.is_empty()) { Some(s) => Some(parse_timestamp(s)?), None => None };
    if action == "trim" && start.is_none() && duration.is_none() {
        return Err(MediaError("切り取りの開始または長さを指定してください".into()));
    }
    let args = codec_args(&action, &fmt)?;
    let cmd = ffmpeg_cmd(&src, &dest, args, start.as_deref(), duration.as_deref())?;
    let before = Path::new(&src).file_name().unwrap().to_string_lossy().into_owned();
    let after_base = Path::new(&dest).file_name().unwrap().to_string_lossy().into_owned();
    let extra = if start.is_some() || duration.is_some() {
        let from = start.clone().unwrap_or_else(|| "先頭".into());
        let dur = duration.as_deref().unwrap_or("");
        let to = if !dur.is_empty() && !dur.contains(':') { format!("{dur}秒分") } else if dur.is_empty() { "末尾まで".into() } else { dur.into() };
        format!(" ({from}から{to})")
    } else { String::new() };
    Ok(MediaPlan {
        key: action.clone(), label: label_of(&action).into(), src, dest: dest.clone(),
        before_text: before, after_text: after_base + &extra,
        cmds: vec![cmd], undo: vec![vec!["rm".into(), "-f".into(), dest]],
        start, duration,
    })
}
