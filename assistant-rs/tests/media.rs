//! test_media.py 相当。
use ai_assistant::assistant_cmds;
use ai_assistant::changelog;
use ai_assistant::media_actions as ma;
use ai_assistant::media_flow;
use ai_assistant::media_intent as mi;
use ai_assistant::paths;
use ai_assistant::request::Request;
use serde_json::json;
use std::cell::RefCell;
use std::collections::{HashMap, HashSet};
use std::fs;
use std::path::PathBuf;
use std::sync::{Mutex, MutexGuard};

struct FakeSystem {
    xf: HashMap<(String, String), String>,
    bright: i32,
    vol: i32,
    calls: Vec<Vec<String>>,
    fail: HashSet<String>,
}
impl FakeSystem {
    fn new() -> Self {
        let mut xf = HashMap::new();
        xf.insert(("xsettings".into(), "/Net/ThemeName".into()), "WhiteSur-Light-solid".into());
        xf.insert(("xsettings".into(), "/Gtk/FontName".into()), "Noto Sans CJK JP 10".into());
        Self { xf, bright: 50, vol: 30, calls: vec![], fail: HashSet::new() }
    }
    fn run(&mut self, argv: &[String], _t: f64, _i: Option<&str>) -> (i32, String) {
        self.calls.push(argv.to_vec());
        if argv.is_empty() { return (127, "empty".into()); }
        if self.fail.contains(&argv[0]) { return (1, "failed".into()); }
        if argv[0] == "xfconf-query" {
            let ch = idx(argv, "-c").cloned().unwrap_or_default();
            let prop = idx(argv, "-p").cloned().unwrap_or_default();
            if argv.iter().any(|x| x == "-r") { self.xf.remove(&(ch, prop)); return (0, "".into()); }
            if let Some(v) = idx(argv, "-s") { self.xf.insert((ch, prop), v.clone()); return (0, "".into()); }
            return self.xf.get(&(ch, prop)).cloned().map(|v| (0, v)).unwrap_or((1, "Property not found".into()));
        }
        if argv[0] == "pactl" && argv.get(1).map(|s| s.as_str()) == Some("get-sink-volume") {
            return (0, format!("Volume: front-left: 1 / {}% / -1 dB", self.vol));
        }
        if argv[0] == "pactl" && argv.get(1).map(|s| s.as_str()) == Some("set-sink-volume") {
            if let Some(v) = argv.get(3) { self.vol = v.trim_end_matches('%').parse().unwrap_or(self.vol); }
            return (0, "".into());
        }
        if argv[0] == "brightnessctl" && argv.get(1).map(|s| s.as_str()) == Some("-m") {
            return (0, format!("intel_backlight,backlight,{},{}%,1000", self.bright * 10, self.bright));
        }
        if argv[0] == "ffmpeg" {
            if let Some(dest) = argv.last() { let _ = fs::write(dest, b"out"); }
            return (0, "".into());
        }
        if argv[0] == "rm" {
            let p = if argv.get(1).map(|s| s.as_str()) == Some("-f") { argv.get(2) } else { argv.get(1) };
            if let Some(p) = p { let _ = fs::remove_file(p); }
            return (0, "".into());
        }
        (0, "".into())
    }
}
fn idx<'a>(a: &'a [String], f: &str) -> Option<&'a String> { a.iter().position(|x| x == f).and_then(|i| a.get(i+1)) }

thread_local! {
    static SYS: RefCell<FakeSystem> = RefCell::new(FakeSystem::new());
    static ASKED: RefCell<Vec<Request>> = const { RefCell::new(vec![]) };
    static FAIL_FFMPEG: RefCell<bool> = const { RefCell::new(false) };
}
fn fake_run(argv: &[String], t: f64, i: Option<&str>) -> (i32, String) {
    if FAIL_FFMPEG.with(|f| *f.borrow()) && argv.first().map(|s| s.as_str()) == Some("ffmpeg") {
        SYS.with(|s| s.borrow_mut().calls.push(argv.to_vec()));
        if let Some(dest) = argv.last() { let _ = fs::write(dest, b"partial"); }
        return (1, "encode error".into());
    }
    SYS.with(|s| s.borrow_mut().run(argv, t, i))
}

static ENV_LOCK: Mutex<()> = Mutex::new(());
struct Env { home: PathBuf, src: PathBuf, wav: PathBuf, mp4: PathBuf, _lock: MutexGuard<'static, ()> }
impl Env {
    fn setup(with_extra: bool) -> Self {
        let lock = ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        let tmp = tempfile_dir();
        let home = tmp.join("home");
        fs::create_dir_all(home.join("Videos")).unwrap();
        let src = if with_extra {
            let p = home.join("Videos/映画.mov"); fs::write(&p, b"xxxx").unwrap(); p
        } else {
            let p = home.join("Videos/a.mov"); fs::write(&p, b"xxxx").unwrap(); p
        };
        let wav = home.join("music.wav"); fs::write(&wav, b"RIFF").unwrap();
        let mp4 = home.join("Videos/clip.mp4"); fs::write(&mp4, b"xxxx").unwrap();
        let old_home = std::env::var("HOME").ok();
        std::env::set_var("HOME", &home);
        std::env::set_var("AI_ASSISTANT_MEDIA_ROOTS", &home);
        paths::set_data_dir(Some(tmp.join("data")));
        paths::set_pref_path(Some(tmp.join("prefs.json")));
        paths::set_audit_path(Some(tmp.join("audit.log")));
        paths::set_runner(Some(fake_run));
        SYS.with(|s| *s.borrow_mut() = FakeSystem::new());
        ASKED.with(|a| a.borrow_mut().clear());
        FAIL_FFMPEG.with(|f| *f.borrow_mut() = false);
        // leak old home in thread for teardown via Drop? store in env var
        if let Some(h) = old_home { std::env::set_var("AI_TEST_OLD_HOME", h); } else { std::env::remove_var("AI_TEST_OLD_HOME"); }
        Self { home, src, wav, mp4, _lock: lock }
    }
    fn yes(&self, req: &Request) -> bool { ASKED.with(|a| a.borrow_mut().push(req.clone())); true }
    fn no(&self, req: &Request) -> bool { ASKED.with(|a| a.borrow_mut().push(req.clone())); false }
}
impl Drop for Env {
    fn drop(&mut self) {
        if let Ok(h) = std::env::var("AI_TEST_OLD_HOME") { std::env::set_var("HOME", h); } else { /* leave */ }
        std::env::remove_var("AI_ASSISTANT_MEDIA_ROOTS");
        paths::reset_test_hooks();
    }
}
fn tempfile_dir() -> PathBuf {
    let p = std::env::temp_dir().join(format!("ai-asst-media-{}-{}", std::process::id(), uuid()));
    fs::create_dir_all(&p).unwrap(); p
}
fn uuid() -> u64 {
    use std::time::{SystemTime, UNIX_EPOCH};
    SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos() as u64
}

#[test]
fn test_japanese_phrases() {
    let env = Env::setup(true);
    let cases = [
        (format!("{} をmp4にして", env.src.display()), "convert_video", Some("mp4")),
        (format!("「{}」を mp4 に変換して", env.src.display()), "convert_video", Some("mp4")),
        (format!("{} をmp3にして", env.wav.display()), "convert_audio", Some("mp3")),
        (format!("{} から音声を抽出して", env.mp4.display()), "extract_audio", Some("mp3")),
        (format!("{} の音声を wav で抜き出して", env.mp4.display()), "extract_audio", Some("wav")),
        (format!("{} の最初の30秒を切り取って", env.mp4.display()), "trim", None),
        (format!("{} をwebmに変換して", env.src.display()), "convert_video", Some("webm")),
        ("この動画をmp4にして".into(), "convert_video", Some("mp4")),
    ];
    for (text, action, fmt) in cases {
        let got = mi::parse_rules(&text);
        assert!(!got.is_empty(), "{text}");
        assert_eq!(got[0]["action"], action, "{text}");
        if let Some(fmt) = fmt { assert_eq!(got[0]["format"], fmt, "{text}"); }
    }
    let trim = &mi::parse_rules(&format!("{} の最初の30秒を切り取って", env.mp4.display()))[0];
    assert_eq!(trim["start"], "0");
    assert_eq!(trim["duration"], "30");
    let rng = &mi::parse_rules(&format!("{} の3分から5分まで切り出して", env.mp4.display()))[0];
    assert_eq!(rng["action"], "trim");
    assert_eq!(rng["start"], "180");
    assert_eq!(rng["duration"], "120");
}

#[test]
fn test_filename_search() {
    let env = Env::setup(true);
    let r = mi::parse_rules("映画.mov をmp4にして");
    assert_eq!(r[0]["action"], "convert_video");
    let got = std::fs::canonicalize(r[0]["path"].as_str().unwrap()).unwrap();
    let exp = std::fs::canonicalize(&env.src).unwrap();
    assert_eq!(got, exp);
}

#[test]
fn test_not_media() {
    let _env = Env::setup(true);
    assert!(mi::parse_rules("今日の天気は?").is_empty());
    assert!(mi::parse_rules("音量を30%にして").is_empty());
    assert!(!mi::looks_like_media("音量を30%にして"));
    assert!(!mi::looks_like_media("今日の天気は?"));
    assert!(mi::looks_like_media("この動画をmp4にして"));
}

#[test]
fn test_llm_output_validation() {
    let ok = mi::parse_llm_output(
        r#"{"actions":[{"action":"convert_video","path":"/tmp/a.mov","format":"mp4","start":"","duration":""},{"action":"rm_rf","path":"/","format":"mp4"}]}"#,
    );
    assert_eq!(ok.len(), 1);
    assert_eq!(ok[0]["action"], "convert_video");
    assert!(mi::parse_llm_output("not json").is_empty());
}

#[test]
fn test_plan_never_overwrites_and_shows_command() {
    let env = Env::setup(false);
    let plan = ma::make_plan("convert_video", env.src.to_str().unwrap(), Some("mp4"), None, None).unwrap();
    assert_ne!(std::fs::canonicalize(&plan.src).unwrap(), std::path::PathBuf::from(&plan.dest).canonicalize().unwrap_or_else(|_| PathBuf::from(&plan.dest)));
    assert_eq!(std::path::Path::new(&plan.dest).parent(), std::path::Path::new(&plan.src).parent());
    assert!(plan.dest.ends_with(".mp4"));
    let cmd = &plan.cmds[0];
    assert_eq!(cmd[0], "ffmpeg");
    assert!(cmd.contains(&"-i".into()));
    assert_eq!(cmd[cmd.iter().position(|x| x == "-i").unwrap() + 1], plan.src);
    assert_eq!(cmd[cmd.len()-1], plan.dest);
    assert_eq!(cmd[cmd.len()-2], "-y");
    assert!(!cmd[cmd.len()-1].contains(&plan.src) || cmd[cmd.len()-1] != plan.src);
    assert!(cmd.iter().any(|x| x == "file"));
    let req = media_flow::build_request(&[plan.clone()], "");
    assert!(req.command.contains("ffmpeg"));
    assert_eq!(req.changes[0].0, "動画の変換");
    assert!(req.changes[0].1.contains("a.mov"));
    assert!(req.changes[0].2.contains("a.mp4"));
}

#[test]
fn test_unique_name_if_dest_exists() {
    let env = Env::setup(false);
    fs::write(env.home.join("Videos/a.mp4"), b"old").unwrap();
    let plan = ma::make_plan("convert_video", env.src.to_str().unwrap(), Some("mp4"), None, None).unwrap();
    assert!(plan.dest.ends_with("a-2.mp4") || plan.dest.contains("変換"));
    assert!(!PathBuf::from(&plan.dest).exists() || std::fs::canonicalize(&plan.dest).ok() != std::fs::canonicalize(&env.src).ok());
    assert_ne!(plan.dest, env.home.join("Videos/a.mp4").to_string_lossy().to_string());
}

#[test]
fn test_rejects_outside_home_and_missing() {
    let env = Env::setup(false);
    assert!(ma::make_plan("convert_video", "/etc/passwd", Some("mp4"), None, None).is_err());
    assert!(ma::make_plan("convert_video", env.home.join("no-such.mov").to_str().unwrap(), Some("mp4"), None, None).is_err());
    assert!(ma::make_plan("convert_video", env.src.to_str().unwrap(), Some("exe"), None, None).is_err());
}

#[test]
fn test_timestamp_injection_rejected() {
    let env = Env::setup(false);
    assert!(ma::make_plan("trim", env.src.to_str().unwrap(), Some("mp4"), Some("1; rm -rf /"), Some("10")).is_err());
    assert!(ma::make_plan("trim", env.src.to_str().unwrap(), Some("mp4"), Some("-ss"), Some("10")).is_err());
}

#[test]
fn test_confirm_denied_does_not_run() {
    let env = Env::setup(false);
    let item = json!({"action":"convert_video","path": env.src.to_str().unwrap(), "format":"mp4"});
    let r = media_flow::convert(&[item], |req| env.no(req), "");
    assert!(r.contains("拒否"), "{r}");
    SYS.with(|s| assert!(!s.borrow().calls.iter().any(|c| c.first().map(|x| x.as_str())==Some("ffmpeg"))));
    assert!(changelog::load("changes.json").is_empty());
    assert!(env.src.is_file());
}

#[test]
fn test_approved_runs_ffmpeg_and_undo_deletes_only_output() {
    let env = Env::setup(false);
    let item = json!({"action":"convert_video","path": env.src.to_str().unwrap(), "format":"mp4"});
    let r = media_flow::convert(&[item], |req| env.yes(req), "");
    assert!(r.contains("変換しました"), "{r}");
    let dest = env.home.join("Videos/a.mp4");
    assert!(dest.is_file());
    assert!(env.src.is_file());
    SYS.with(|s| assert!(s.borrow().calls.iter().any(|c| c.first().map(|x| x.as_str())==Some("ffmpeg"))));
    ASKED.with(|a| a.borrow_mut().clear());
    let r = ai_assistant::settings_flow::undo_last(|req| env.yes(req));
    assert!(r.contains("元に戻しました"), "{r}");
    assert!(!dest.is_file());
    assert!(env.src.is_file());
}

#[test]
fn test_ffmpeg_failure_removes_partial_and_not_recorded() {
    let env = Env::setup(false);
    FAIL_FFMPEG.with(|f| *f.borrow_mut() = true);
    let item = json!({"action":"convert_video","path": env.src.to_str().unwrap(), "format":"mp4"});
    let r = media_flow::convert(&[item], |req| env.yes(req), "");
    assert!(r.contains("失敗"), "{r}");
    assert!(!env.home.join("Videos/a.mp4").is_file());
    assert!(changelog::load("changes.json").is_empty());
}

#[test]
fn test_handle_end_to_end_rules() {
    let env = Env::setup(false);
    let r = assistant_cmds::handle("この動画をmp4にして", |req| env.yes(req), false).unwrap();
    assert!(r.contains("対象のファイルが分かりません"), "{r}");
    assert!(assistant_cmds::handle("今日の天気は?", |req| env.yes(req), false).is_none());
    let r = assistant_cmds::handle(&format!("{} をmp4にして", env.src.display()), |req| env.no(req), false).unwrap();
    assert!(r.contains("拒否"), "{r}");
}

#[test]
fn test_open_app_and_find_and_sysinfo() {
    let env = Env::setup(false);
    assert!(assistant_cmds::handle("今日の天気は?", |req| env.yes(req), false).is_none());
    let d = env.home.clone();
    fs::write(d.join("履歴書.pdf"), b"").unwrap();
    let r = assistant_cmds::handle("履歴書を探して", |req| env.yes(req), false).unwrap();
    assert!(r.contains("履歴書.pdf"), "{r}");
}

#[test]
fn test_settings_still_win() {
    let env = Env::setup(false);
    let r = assistant_cmds::handle("音量を10にして", |req| env.yes(req), false).unwrap();
    assert!(r.contains("変更しました"), "{r}");
}
