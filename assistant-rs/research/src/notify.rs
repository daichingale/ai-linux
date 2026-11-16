//! デスクトップ通知。調べ物が終わったことだけを伝える。
use std::process::Command;

pub fn done(topic: &str, path: &str) -> bool {
    let body = format!("「{topic}」のメモを保存しました。\n{path}");
    if try_notify("調べ物がまとまりました", &body) {
        return true;
    }
    false
}

pub fn failed(topic: &str, err: &str) -> bool {
    try_notify(
        "調べ物を完了できませんでした",
        &format!("「{topic}」\n{err}"),
    )
}

fn try_notify(title: &str, body: &str) -> bool {
    if Command::new("notify-send")
        .args(["-u", "normal", "-i", "ai-assistant", "-a", "AIアシスタント", title, body])
        .status()
        .map(|s| s.success())
        .unwrap_or(false)
    {
        return true;
    }
    Command::new("gdbus")
        .args([
            "call",
            "--session",
            "--dest",
            "org.freedesktop.Notifications",
            "--object-path",
            "/org/freedesktop/Notifications",
            "--method",
            "org.freedesktop.Notifications.Notify",
            "AIアシスタント",
            "0",
            "ai-assistant",
            title,
            body,
            "[]",
            "{}",
            "8000",
        ])
        .status()
        .map(|s| s.success())
        .unwrap_or(false)
}
