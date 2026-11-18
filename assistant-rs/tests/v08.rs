//! v0.8 の規則経路: Windows 代替、本文検索、バックアップ復元は確認必須。
use ai_assistant::assistant_cmds;
use ai_assistant::paths;
use ai_assistant::request::Request;
use std::fs;
use std::path::PathBuf;
use std::time::{SystemTime, UNIX_EPOCH};

struct Ctx { asked: Vec<Request>, tmp: PathBuf }
impl Ctx {
    fn new() -> Self {
        let tmp = std::env::temp_dir().join(format!("ai-v08-{}-{}", std::process::id(), SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos()));
        fs::create_dir_all(&tmp).unwrap();
        paths::set_audit_path(Some(tmp.join("audit.log")));
        paths::set_data_dir(Some(tmp.join("data")));
        paths::set_pref_path(Some(tmp.join("prefs.json")));
        ai_linux_tools::backup::set_config_path_for_test(Some(tmp.join("backup.json")));
        ai_linux_tools::filesearch::set_db_path_for_test(Some(tmp.join("idx.sqlite")));
        ai_linux_tools::filesearch::set_root_for_test(Some(tmp.join("docs")));
        Self { asked: vec![], tmp }
    }
    fn no(&mut self, req: &Request) -> bool { self.asked.push(req.clone()); false }
    fn yes(&mut self, req: &Request) -> bool { self.asked.push(req.clone()); true }
}
impl Drop for Ctx {
    fn drop(&mut self) {
        paths::reset_test_hooks();
        ai_linux_tools::backup::set_config_path_for_test(None);
        ai_linux_tools::filesearch::set_db_path_for_test(None);
        ai_linux_tools::filesearch::set_root_for_test(None);
        let _ = fs::remove_dir_all(&self.tmp);
    }
}

#[test]
fn windows_word_alternative() {
    let mut c = Ctx::new();
    let out = assistant_cmds::handle("WindowsのWordの代わりは？", |r| c.no(r), false).expect("handled");
    assert!(out.contains("LibreOffice Writer"), "{out}");
    assert!(c.asked.is_empty(), "案内だけなら確認しない");
}

#[test]
fn windows_photoshop_install_is_confirmed_and_denied() {
    let mut c = Ctx::new();
    let out = assistant_cmds::handle("WindowsのPhotoshopの代わりを入れて", |r| c.no(r), false).expect("handled");
    assert!(out.contains("GIMP") || out.contains("Krita"), "{out}");
    assert!(out.contains("拒否"), "{out}");
    assert_eq!(c.asked.len(), 1);
    assert!(c.asked[0].command.contains("apt-get") || c.asked[0].command.contains("flatpak"), "{}", c.asked[0].command);
    assert!(c.asked[0].reasons.iter().any(|r| r.contains("パッケージ")));
}

#[test]
fn content_search_finds_home_doc() {
    let mut c = Ctx::new();
    fs::create_dir_all(c.tmp.join("docs")).unwrap();
    fs::write(c.tmp.join("docs/京都旅行.md"), "来年の春に京都の寺を巡る予定。").unwrap();
    let out = assistant_cmds::handle("京都について書いたファイルを探して", |r| c.no(r), false).expect("handled");
    assert!(out.contains("京都旅行") || out.contains("1 件") || out.contains("寺"), "{out}");
    assert!(c.asked.is_empty());
}

#[test]
fn restore_denied_does_not_change_files() {
    let mut c = Ctx::new();
    let docs = c.tmp.join("Documents");
    let usb = c.tmp.join("usb");
    fs::create_dir_all(&docs).unwrap();
    fs::write(docs.join("note.txt"), "v1").unwrap();
    ai_linux_tools::backup::set_target(usb.to_str().unwrap()).unwrap();
    let mut cfg = ai_linux_tools::backup::load_config();
    cfg.sources = vec![docs.display().to_string()];
    ai_linux_tools::backup::save_config(&cfg).unwrap();
    ai_linux_tools::backup::run_backup().unwrap();
    fs::write(docs.join("note.txt"), "v2").unwrap();
    let out = assistant_cmds::handle("昨日の状態に戻して", |r| c.no(r), false).expect("handled");
    assert!(out.contains("拒否"), "{out}");
    assert_eq!(fs::read_to_string(docs.join("note.txt")).unwrap(), "v2");
    assert_eq!(c.asked.len(), 1);
    assert!(c.asked[0].why.contains("バックアップ") || c.asked[0].command.contains("restore"), "{:?}", c.asked[0]);
}
