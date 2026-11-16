//! テストで差し替えられるパスとコマンド実行フック。
use std::cell::RefCell;
use std::path::PathBuf;

thread_local! {
    static DATA_DIR: RefCell<Option<PathBuf>> = const { RefCell::new(None) };
    static PREF_PATH: RefCell<Option<PathBuf>> = const { RefCell::new(None) };
    static AUDIT_PATH: RefCell<Option<PathBuf>> = const { RefCell::new(None) };
    static FONTCONF_PATH: RefCell<Option<PathBuf>> = const { RefCell::new(None) };
    static RUNNER: RefCell<Option<fn(&[String], f64, Option<&str>) -> (i32, String)>> = const { RefCell::new(None) };
}

pub fn set_data_dir(p: Option<PathBuf>) { DATA_DIR.with(|s| *s.borrow_mut() = p); }
pub fn set_pref_path(p: Option<PathBuf>) { PREF_PATH.with(|s| *s.borrow_mut() = p); }
pub fn set_audit_path(p: Option<PathBuf>) { AUDIT_PATH.with(|s| *s.borrow_mut() = p); }
pub fn set_fontconf_path(p: Option<PathBuf>) { FONTCONF_PATH.with(|s| *s.borrow_mut() = p); }
pub fn set_runner(r: Option<fn(&[String], f64, Option<&str>) -> (i32, String)>) { RUNNER.with(|s| *s.borrow_mut() = r); }

pub fn data_dir() -> PathBuf {
    DATA_DIR.with(|s| s.borrow().clone()).unwrap_or_else(|| {
        if let Ok(p) = std::env::var("AI_ASSISTANT_DATA") { return PathBuf::from(p); }
        let base = std::env::var("XDG_DATA_HOME").unwrap_or_else(|_| {
            format!("{}/.local/share", std::env::var("HOME").unwrap_or_else(|_| ".".into()))
        });
        PathBuf::from(base).join("ai-assistant")
    })
}

pub fn pref_path() -> PathBuf {
    PREF_PATH.with(|s| s.borrow().clone()).unwrap_or_else(|| {
        if let Ok(p) = std::env::var("AI_ASSISTANT_PREFS") { return PathBuf::from(p); }
        let base = std::env::var("HOME").unwrap_or_else(|_| ".".into());
        PathBuf::from(base).join(".config/ai-assistant/prefs.json")
    })
}

pub fn audit_path() -> PathBuf {
    AUDIT_PATH.with(|s| s.borrow().clone()).unwrap_or_else(|| {
        if let Ok(p) = std::env::var("AI_ASSISTANT_AUDIT_LOG") { return PathBuf::from(p); }
        data_dir().join("audit.log")
    })
}

pub fn fontconf_path() -> Option<PathBuf> {
    FONTCONF_PATH.with(|s| s.borrow().clone()).or_else(|| std::env::var("AI_ASSISTANT_FONTCONF").ok().map(PathBuf::from))
}

pub fn runner() -> Option<fn(&[String], f64, Option<&str>) -> (i32, String)> {
    RUNNER.with(|s| *s.borrow())
}

pub fn reset_test_hooks() {
    set_data_dir(None);
    set_pref_path(None);
    set_audit_path(None);
    set_fontconf_path(None);
    set_runner(None);
}
