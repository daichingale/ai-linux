//! アシスタントからの調べ物指示。キュー操作のみ。ワーカーは別プロセス。
use ai_research_core::intent::{self, Cmd};
use ai_research_core::queue;
use std::process::{Command, Stdio};

fn researchd_bin() -> std::path::PathBuf {
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            let p = dir.join("ai-researchd");
            if p.exists() {
                return p;
            }
        }
    }
    "/usr/local/bin/ai-researchd".into()
}

fn autostart_worker() {
    if std::env::var("AI_RESEARCH_AUTOSTART").as_deref() == Ok("0") {
        return;
    }
    let started = Command::new("systemctl")
        .args(["--user", "start", "ai-linux-researchd.service"])
        .status()
        .map(|s| s.success())
        .unwrap_or(false);
    if started {
        return;
    }
    let _ = Command::new(researchd_bin())
        .arg("--worker")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn();
}

fn handle_cmd(cmd: Cmd) -> Result<String, String> {
    match cmd {
        Cmd::Enqueue { topic } => {
            let job = queue::enqueue(&topic)?;
            autostart_worker();
            Ok(format!(
                "「{}」について、バックグラウンドで調べておきます(ID: {})。終わり次第、~/調べ物 にメモを保存して通知します。途中の状況は「調べ物の状況」と聞いてください。",
                job.topic, job.id
            ))
        }
        Cmd::List => Ok(queue::format_list(&queue::list()?)),
        Cmd::Cancel { id } => match queue::cancel(id.as_deref())? {
            Some(j) => Ok(format!("調べ物「{}」({}) をキャンセルしました。", j.topic, j.id)),
            None => Ok("キャンセルできる調べ物がありません。".into()),
        },
        Cmd::Status { id } => {
            if let Some(id) = id {
                match queue::get(&id)? {
                    Some(j) => Ok(queue::format_list(std::slice::from_ref(&j))),
                    None => Ok(format!("調べ物 {id} は見つかりません。")),
                }
            } else {
                Ok(queue::format_list(&queue::list()?))
            }
        }
    }
}

/// 調べ物の言い回しなら処理し、それ以外は None。
pub fn handle(text: &str) -> Option<String> {
    let cmd = intent::parse(text)?;
    Some(handle_cmd(cmd).unwrap_or_else(|e| e))
}
