//! test_settings.py 相当。規則解析と before→after 確認・取り消し。
use ai_assistant::assistant_cmds;
use ai_assistant::changelog;
use ai_assistant::paths;
use ai_assistant::request::Request;
use ai_assistant::settings_actions as sa;
use ai_assistant::settings_flow;
use ai_assistant::settings_intent as si;
use std::cell::RefCell;
use std::collections::{HashMap, HashSet};
use std::fs;
use std::path::PathBuf;
use std::sync::Mutex;

struct FakeSystem {
    xf: HashMap<(String, String), String>,
    bright: i32,
    vol: i32,
    mute: String,
    wifi: String,
    bt_blocked: String,
    kbd: String,
    calls: Vec<Vec<String>>,
    fail: HashSet<String>,
}

impl FakeSystem {
    fn new() -> Self {
        let mut xf = HashMap::new();
        xf.insert(("xsettings".into(), "/Net/ThemeName".into()), "WhiteSur-Light-solid".into());
        xf.insert(("xsettings".into(), "/Gtk/FontName".into()), "Noto Sans CJK JP 10".into());
        xf.insert(("xsettings".into(), "/Gtk/MonospaceFontName".into()), "DejaVu Sans Mono 10".into());
        Self {
            xf, bright: 50, vol: 30, mute: "no".into(), wifi: "enabled".into(),
            bt_blocked: "no".into(), kbd: "jp".into(), calls: vec![], fail: HashSet::new(),
        }
    }

    fn run(&mut self, argv: &[String], _timeout: f64, _input: Option<&str>) -> (i32, String) {
        self.calls.push(argv.to_vec());
        let a = argv;
        if a.is_empty() { return (127, "empty".into()); }
        if self.fail.contains(&a[0]) { return (1, "failed".into()); }
        if a[0] == "xfconf-query" {
            let ch = idx_after(a, "-c").cloned().unwrap_or_default();
            let prop = idx_after(a, "-p").cloned().unwrap_or_default();
            if a.iter().any(|x| x == "-r") {
                self.xf.remove(&(ch, prop));
                return (0, "".into());
            }
            if let Some(v) = idx_after(a, "-s") {
                self.xf.insert((ch, prop), v.clone());
                return (0, "".into());
            }
            return if let Some(v) = self.xf.get(&(ch, prop)) { (0, v.clone()) } else { (1, "Property not found".into()) };
        }
        if a[0] == "brightnessctl" {
            if a.get(1).map(|s| s.as_str()) == Some("-m") {
                return (0, format!("intel_backlight,backlight,{},{}%,1000", self.bright * 10, self.bright));
            }
            if let Some(v) = a.get(2) { self.bright = v.trim_end_matches('%').parse().unwrap_or(self.bright); }
            return (0, "".into());
        }
        if a[0] == "pactl" {
            match a.get(1).map(|s| s.as_str()) {
                Some("get-sink-volume") => return (0, format!("Volume: front-left: 1 / {}% / -1 dB", self.vol)),
                Some("set-sink-volume") => {
                    if let Some(v) = a.get(3) { self.vol = v.trim_end_matches('%').parse().unwrap_or(self.vol); }
                    return (0, "".into());
                }
                Some("get-sink-mute") => return (0, format!("Mute: {}", self.mute)),
                Some("set-sink-mute") => {
                    self.mute = if a.get(3).map(|s| s.as_str()) == Some("1") { "yes".into() } else { "no".into() };
                    return (0, "".into());
                }
                Some("list") => return (0, "0\talsa_output.pci.analog-stereo\tPipeWire\n1\talsa_output.hdmi-stereo\tPipeWire".into()),
                Some("get-default-sink") => return (0, "alsa_output.pci.analog-stereo".into()),
                _ => return (0, "".into()),
            }
        }
        if a[0] == "nmcli" && a.get(1).map(|s| s.as_str()) == Some("radio") {
            if a.len() == 3 { return (0, self.wifi.clone()); }
            self.wifi = if a.get(3).map(|s| s.as_str()) == Some("on") { "enabled".into() } else { "disabled".into() };
            return (0, "".into());
        }
        if a[0] == "nmcli" && a.get(1).map(|s| s.as_str()) == Some("-t") {
            return (0, "Home:802-11-wireless".into());
        }
        if a[0] == "nmcli" { return (0, "".into()); }
        if a[0] == "rfkill" {
            if a.get(1).map(|s| s.as_str()) == Some("list") {
                return (0, format!("0: hci0: Bluetooth\n\tSoft blocked: {}\n\tHard blocked: no", self.bt_blocked));
            }
            self.bt_blocked = if a.get(1).map(|s| s.as_str()) == Some("block") { "yes".into() } else { "no".into() };
            return (0, "".into());
        }
        if a[0] == "setxkbmap" {
            return (0, format!("rules: evdev\nmodel: jp106\nlayout: {}", self.kbd));
        }
        if a[0] == "ai-linux-keyboard" {
            if let Some(v) = a.get(1) { self.kbd = v.clone(); }
            return (0, "".into());
        }
        if a[0] == "xrandr" {
            return (0, "eDP-1 connected primary 1920x1080+0+0 (normal) 344mm x 193mm\n   1920x1080     60.00*+\n   1280x720      60.00 +".into());
        }
        (0, "".into())
    }
}

fn idx_after<'a>(a: &'a [String], flag: &str) -> Option<&'a String> {
    a.iter().position(|x| x == flag).and_then(|i| a.get(i + 1))
}

thread_local! {
    static SYS: RefCell<FakeSystem> = RefCell::new(FakeSystem::new());
    static ASKED: RefCell<Vec<Request>> = const { RefCell::new(vec![]) };
    static TMP: RefCell<Option<PathBuf>> = const { RefCell::new(None) };
}

fn fake_run(argv: &[String], timeout: f64, input: Option<&str>) -> (i32, String) {
    SYS.with(|s| s.borrow_mut().run(argv, timeout, input))
}

struct Env;
impl Env {
    fn setup() -> Self {
        let tmp = tempfile_dir();
        paths::set_data_dir(Some(tmp.join("data")));
        paths::set_pref_path(Some(tmp.join("prefs.json")));
        paths::set_audit_path(Some(tmp.join("audit.log")));
        paths::set_fontconf_path(Some(tmp.join("fontconf/58.conf")));
        paths::set_runner(Some(fake_run));
        SYS.with(|s| *s.borrow_mut() = FakeSystem::new());
        ASKED.with(|a| a.borrow_mut().clear());
        TMP.with(|t| *t.borrow_mut() = Some(tmp));
        Self
    }
    fn tmp(&self) -> PathBuf { TMP.with(|t| t.borrow().clone().unwrap()) }
    fn yes(&self, req: &Request) -> bool { ASKED.with(|a| a.borrow_mut().push(req.clone())); true }
    fn no(&self, req: &Request) -> bool { ASKED.with(|a| a.borrow_mut().push(req.clone())); false }
    fn asked(&self) -> Vec<Request> { ASKED.with(|a| a.borrow().clone()) }
    fn with_sys<R>(&self, f: impl FnOnce(&FakeSystem) -> R) -> R { SYS.with(|s| f(&s.borrow())) }
    fn with_sys_mut<R>(&self, f: impl FnOnce(&mut FakeSystem) -> R) -> R { SYS.with(|s| f(&mut s.borrow_mut())) }
}

impl Drop for Env {
    fn drop(&mut self) { paths::reset_test_hooks(); }
}

fn tempfile_dir() -> PathBuf {
    static N: Mutex<u64> = Mutex::new(0);
    let mut n = N.lock().unwrap();
    *n += 1;
    let p = std::env::temp_dir().join(format!("ai-asst-set-{}-{}", std::process::id(), *n));
    let _ = fs::create_dir_all(&p);
    p
}

fn check(text: &str, expect: &[(&str, &str)]) {
    let got = si::parse_rules(text);
    let exp: Vec<(String, String)> = expect.iter().map(|(k,v)| ((*k).into(), (*v).into())).collect();
    assert_eq!(got, exp, "{text}");
}

#[test]
fn test_basic_settings() {
    for (t, e) in [
        ("音量を30%にして", vec![("volume", "30")]),
        ("音量を少し上げて", vec![("volume", "+5")]),
        ("音が大きすぎる", vec![("volume", "-10")]),
        ("明るさを50にして", vec![("brightness", "50")]),
        ("画面が暗すぎる", vec![("brightness", "+10")]),
        ("ダークモードにして", vec![("dark_mode", "on")]),
        ("ダークモードをやめて", vec![("dark_mode", "off")]),
        ("ライトモードにして", vec![("dark_mode", "off")]),
        ("Wi-Fiを切って", vec![("wifi", "off")]),
        ("Bluetoothをオンにして", vec![("bluetooth", "on")]),
        ("文字が小さくて読みにくい", vec![("font_size", "+2")]),
        ("拡大率を150%にして", vec![("scaling", "150")]),
        ("解像度を1920x1080にして", vec![("resolution", "1920x1080")]),
        ("キーボードを英語配列にして", vec![("keyboard", "us")]),
        ("日本語入力をオフにして", vec![("ime", "off")]),
        ("スリープを15分にして", vec![("sleep_after", "15")]),
        ("画面を10分で消して", vec![("screen_off", "10")]),
        ("デフォルトのブラウザをFirefoxにして", vec![("default_browser", "firefox")]),
        ("タイムゾーンをニューヨークにして", vec![("timezone", "America/New_York")]),
        ("ナイトライトをつけて", vec![("night_light", "medium")]),
        ("ミュートにして", vec![("mute", "on")]),
        ("dark mode", vec![("dark_mode", "on")]),
        ("volume 40", vec![("volume", "40")]),
    ] {
        check(t, &e);
    }
}

#[test]
fn test_multi_and_special() {
    check("音量を20にして、明るさを70にして", &[("volume", "20"), ("brightness", "70")]);
    check("元に戻して", &[("@undo", "")]);
    check("undo", &[("@undo", "")]);
    check("おまかせセットアップして", &[("@setup", "")]);
    check("パソコンの調子が悪い", &[("@diagnose", "")]);
    check("提案を見せて", &[("@proposals", "")]);
    check("アップデートを確認して", &[("@update", "")]);
    check("プリンターを探して", &[("@printers", "")]);
}

#[test]
fn test_wifi_connect() {
    check("Wi-Fi「HomeNet」に接続 パスワード abcd1234efg", &[("wifi_connect", "HomeNet\tabcd1234efg")]);
}

#[test]
fn test_not_settings() {
    check("今日の天気は?", &[]);
    check("ファイルを探して", &[]);
}

#[test]
fn test_llm_output_validation() {
    let ok = si::parse_llm_output(r#"{"actions":[{"key":"night_light","value":"medium"},{"key":"rm_rf","value":"/"},{"key":"volume","value":"-10"}]}"#);
    assert_eq!(ok, vec![("night_light".into(), "medium".into()), ("volume".into(), "-10".into())]);
    assert!(si::parse_llm_output("not json").is_empty());
    assert!(si::parse_llm_output(r#"{"actions":[{"key":"wifi_connect","value":"x"}]}"#).is_empty());
}

#[test]
fn test_hint_gate() {
    assert!(si::looks_like_settings_request("目が疲れるから画面を暖かくして"));
    assert!(!si::looks_like_settings_request("東京タワーの高さは?"));
}

fn items(xs: &[(&str, &str)]) -> Vec<(String, String)> {
    xs.iter().map(|(k,v)| ((*k).into(), (*v).into())).collect()
}

#[test]
fn test_plan_before_after_and_confirm_shows_changes() {
    let env = Env::setup();
    let r = settings_flow::change(&items(&[("dark_mode", "on"), ("brightness", "+20")]), |req| env.yes(req), "");
    let asked = env.asked();
    assert_eq!(asked[0].changes, vec![
        ("ダークモード".into(), "オフ".into(), "オン".into()),
        ("画面の明るさ".into(), "50%".into(), "70%".into()),
    ]);
    assert!(r.contains("変更しました"), "{r}");
    env.with_sys(|s| {
        assert_eq!(s.xf.get(&("xsettings".into(), "/Net/ThemeName".into())).map(|s| s.as_str()), Some("WhiteSur-Dark-solid"));
        assert_eq!(s.bright, 70);
    });
}

#[test]
fn test_denied_changes_nothing() {
    let env = Env::setup();
    let r = settings_flow::change(&items(&[("volume", "80")]), |req| env.no(req), "");
    assert!(r.contains("拒否"), "{r}");
    env.with_sys(|s| {
        assert_eq!(s.vol, 30);
        assert!(!s.calls.iter().any(|c| c.get(0).map(|s| s.as_str()) == Some("pactl") && c.get(1).map(|s| s.as_str()) == Some("set-sink-volume")));
    });
    assert!(changelog::load("changes.json").is_empty());
}

#[test]
fn test_undo_restores_previous_values_batch() {
    let env = Env::setup();
    settings_flow::change(&items(&[("dark_mode", "on"), ("volume", "10"), ("font_size", "14")]), |req| env.yes(req), "");
    env.with_sys(|s| {
        assert_eq!(s.vol, 10);
        assert_eq!(s.xf.get(&("xsettings".into(), "/Gtk/FontName".into())).map(|s| s.as_str()), Some("Noto Sans CJK JP 14"));
    });
    ASKED.with(|a| a.borrow_mut().clear());
    let r = settings_flow::undo_last(|req| env.yes(req));
    assert!(r.contains("元に戻しました"), "{r}");
    env.with_sys(|s| {
        assert_eq!(s.vol, 30);
        assert_eq!(s.xf.get(&("xsettings".into(), "/Net/ThemeName".into())).map(|s| s.as_str()), Some("WhiteSur-Light-solid"));
        assert_eq!(s.xf.get(&("xsettings".into(), "/Gtk/FontName".into())).map(|s| s.as_str()), Some("Noto Sans CJK JP 10"));
    });
    assert_eq!(env.asked()[0].tool, "undo");
    assert_eq!(settings_flow::undo_last(|req| env.yes(req)), "元に戻せる変更はありません。");
}

#[test]
fn test_undo_scaling_returns_to_100() {
    let env = Env::setup();
    settings_flow::change(&items(&[("scaling", "150")]), |req| env.yes(req), "");
    env.with_sys(|s| {
        assert_eq!(s.xf.get(&("xsettings".into(), "/Xft/DPI".into())).map(|s| s.as_str()), Some("144"));
    });
    settings_flow::undo_last(|req| env.yes(req));
    env.with_sys(|s| {
        assert_eq!(s.xf.get(&("xsettings".into(), "/Xft/DPI".into())).map(|s| s.as_str()), Some("96"));
    });
}

#[test]
fn test_undo_denied_keeps_change() {
    let env = Env::setup();
    settings_flow::change(&items(&[("volume", "10")]), |req| env.yes(req), "");
    let r = settings_flow::undo_last(|req| env.no(req));
    assert!(r.contains("拒否"), "{r}");
    env.with_sys(|s| assert_eq!(s.vol, 10));
}

#[test]
fn test_already_set_is_noop() {
    let env = Env::setup();
    let r = settings_flow::change(&items(&[("volume", "30")]), |req| env.yes(req), "");
    assert!(r.contains("すでに"), "{r}");
    assert!(env.asked().is_empty());
}

#[test]
fn test_invalid_values_rejected_without_prompt() {
    let env = Env::setup();
    let r = settings_flow::change(&items(&[("volume", "300")]), |req| env.yes(req), "");
    assert!(r.contains("範囲"), "{r}");
    assert!(env.asked().is_empty());
    let r = settings_flow::change(&items(&[("timezone", "Asia/Tokyo; rm -rf ~")]), |req| env.yes(req), "");
    assert!(r.contains("不正"), "{r}");
    assert!(env.asked().is_empty());
    let r = settings_flow::change(&items(&[("nonexistent", "1")]), |req| env.yes(req), "");
    assert!(r.contains("対応"), "{r}");
}

#[test]
fn test_failure_rolls_back_partial_and_not_recorded() {
    let env = Env::setup();
    env.with_sys_mut(|s| { s.fail.insert("pactl".into()); });
    let r = settings_flow::change(&items(&[("volume", "10")]), |req| env.yes(req), "");
    assert!(r.contains("失敗"), "{r}");
    assert!(changelog::load("changes.json").is_empty());
}

#[test]
#[allow(non_snake_case)]
fn test_root_setting_marks_admin_and_uses_sudo_A() {
    let _env = Env::setup();
    let plan = sa::make_plan("timezone", "東京").expect("plan");
    assert!(plan.root);
    assert_eq!(&plan.cmds[0][..3], &["sudo".to_string(), "-A".into(), "timedatectl".into()]);
    let req = settings_flow::build_request(&[plan], "");
    assert!(req.reasons.iter().any(|r| r.contains("管理者権限")));
}

#[test]
fn test_wifi_password_never_shown_or_logged() {
    let env = Env::setup();
    let plan = sa::make_plan("wifi_connect", "HomeNet\tsecret-pass-123").expect("plan");
    assert!(!plan.display_cmds().contains("secret-pass-123"), "{}", plan.display_cmds());
    settings_flow::change(&items(&[("wifi_connect", "HomeNet\tsecret-pass-123")]), |req| env.yes(req), "");
    let dumped = serde_json::to_string(&env.asked()[0]).unwrap();
    assert!(!dumped.contains("secret-pass-123"), "{dumped}");
    let audit_s = fs::read_to_string(paths::audit_path()).unwrap_or_default();
    assert!(!audit_s.contains("secret-pass-123"), "{audit_s}");
    let ch = fs::read_to_string(paths::data_dir().join("changes.json")).unwrap_or_default();
    assert!(!ch.contains("secret-pass-123"), "{ch}");
}

#[test]
fn test_startup_app_roundtrip() {
    let env = Env::setup();
    let home = env.tmp().join("home");
    fs::create_dir_all(&home).unwrap();
    let old = std::env::var("HOME").ok();
    std::env::set_var("HOME", &home);
    let plan = sa::make_plan("startup_app", "firefox=off").expect("plan");
    assert_eq!(plan.cmds[0][0], "rm");
    assert_eq!(plan.before_text, "しない");
    if let Some(o) = old { std::env::set_var("HOME", o); } else { std::env::remove_var("HOME"); }
}

#[test]
fn test_pref_actions_use_user_file_not_system() {
    let env = Env::setup();
    settings_flow::change(&items(&[("ai_context", "2048")]), |req| env.yes(req), "");
    let prefs: serde_json::Value = serde_json::from_str(&fs::read_to_string(paths::pref_path()).unwrap()).unwrap();
    assert_eq!(prefs["ai_context"], 2048);
    settings_flow::undo_last(|req| env.yes(req));
    let prefs: serde_json::Value = serde_json::from_str(&fs::read_to_string(paths::pref_path()).unwrap()).unwrap();
    assert!(prefs.get("ai_context").is_none());
}

#[test]
fn test_handle_dark_mode_end_to_end() {
    let env = Env::setup();
    let r = assistant_cmds::handle("ダークモードにして", |req| env.yes(req), false).unwrap();
    assert!(r.contains("変更しました"), "{r}");
    let r = assistant_cmds::handle("元に戻して", |req| env.yes(req), false).unwrap();
    assert!(r.contains("元に戻しました"), "{r}");
    assert!(assistant_cmds::handle("今日の天気は?", |req| env.yes(req), false).is_none());
}

#[test]
fn test_history() {
    let env = Env::setup();
    assistant_cmds::handle("音量を10にして", |req| env.yes(req), false);
    let h = assistant_cmds::handle("設定の履歴を見せて", |req| env.yes(req), false).unwrap();
    assert!(h.contains("音量"), "{h}");
}
