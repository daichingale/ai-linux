use ai_assistant::assistant_cmds;
use ai_assistant::request::Request;
use std::fs;
use std::sync::Mutex;

static ENV_LOCK: Mutex<()> = Mutex::new(());

fn confirm_denied(_: &Request) -> bool { false }

fn setup() -> (std::path::PathBuf, std::sync::MutexGuard<'static, ()>) {
    let lock = ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let tmp = std::env::temp_dir().join(format!(
        "ai-research-as-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .subsec_nanos()
    ));
    let _ = fs::remove_dir_all(&tmp);
    fs::create_dir_all(&tmp).unwrap();
    std::env::set_var("HOME", &tmp);
    std::env::set_var("AI_RESEARCH_DIR", tmp.join("queue"));
    std::env::set_var("AI_RESEARCH_OUT", tmp.join("調べ物"));
    std::env::set_var("AI_RESEARCH_AUTOSTART", "0");
    (tmp, lock)
}

#[test]
fn enqueue_list_cancel_from_assistant() {
    let (_tmp, _lock) = setup();
    let msg = assistant_cmds::handle("Rustの所有権について調べておいて", confirm_denied, false)
        .expect("handled");
    assert!(msg.contains("バックグラウンドで調べておきます"), "{msg}");
    let list = assistant_cmds::handle("調べ物の状況", confirm_denied, false).expect("list");
    assert!(list.contains("Rustの所有権"), "{list}");
    assert!(list.contains("queued"), "{list}");
    let cancel = assistant_cmds::handle("調べ物をキャンセル", confirm_denied, false).expect("cancel");
    assert!(cancel.contains("キャンセル"), "{cancel}");
    let list2 = assistant_cmds::handle("調べ物の状況", confirm_denied, false).expect("list2");
    assert!(list2.contains("canceled") || list2.contains("キャンセル"), "{list2}");
}

#[test]
fn plain_lookup_is_not_queued() {
    let (_tmp, _lock) = setup();
    assert!(assistant_cmds::handle("履歴書を探して", confirm_denied, false).is_some());
    let list = assistant_cmds::handle("調べ物の状況", confirm_denied, false).expect("list");
    assert!(list.contains("ありません"), "{list}");
}
