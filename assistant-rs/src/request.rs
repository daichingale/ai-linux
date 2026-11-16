//! ユーザーに見せる確認内容(確認ダイアログ/CLI共通)。
use serde::Serialize;

#[derive(Debug, Clone, Default, Serialize)]
pub struct Request {
    pub tool: String,
    pub command: String,
    pub reasons: Vec<String>,
    pub why: String,
    /// 設定変更の「項目, 今の値, 変更後」。ダイアログに before→after の表で出す
    pub changes: Vec<(String, String, String)>,
    pub title: String,
    pub diff: String,
    pub explanation: String,
}

impl Request {
    pub fn new(tool: impl Into<String>, command: impl Into<String>, reasons: Vec<String>) -> Self {
        Self { tool: tool.into(), command: command.into(), reasons, ..Default::default() }
    }

    pub fn with_why_changes(
        tool: impl Into<String>,
        command: impl Into<String>,
        reasons: Vec<String>,
        why: impl Into<String>,
        changes: Vec<(String, String, String)>,
    ) -> Self {
        Self { tool: tool.into(), command: command.into(), reasons, why: why.into(), changes, ..Default::default() }
    }
}
