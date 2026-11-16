//! AI Linux アシスタントの中核。確認必須の許可リスト方式。

pub mod agent;
pub mod appearance;
pub mod assistant_cmds;
pub mod audit;
pub mod changelog;
pub mod confirm_ui;
pub mod fast_cmds;
pub mod fontconf;
pub mod gui;
pub mod learning_hook;
pub mod media_actions;
pub mod media_flow;
pub mod media_intent;
pub mod ollama_client;
pub mod paths;
pub mod proc;
pub mod regex_cache;
pub mod research_jobs;
pub mod request;
pub mod safety;
pub mod settings_actions;
pub mod settings_flow;
pub mod settings_intent;
pub mod tools;

pub use request::Request;
pub use safety::{classify, is_sensitive_path, normalize_sudo, CONFIRM, DENY, SAFE};
