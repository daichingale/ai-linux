//! AI Linux アシスタントの中核。確認必須の許可リスト方式。

pub mod appearance;
pub mod assistant_cmds;
pub mod audit;
pub mod changelog;
pub mod fontconf;
pub mod learning_hook;
pub mod paths;
pub mod proc;
pub mod request;
pub mod safety;
pub mod settings_actions;
pub mod settings_flow;
pub mod settings_intent;

pub use request::Request;
pub use safety::{classify, is_sensitive_path, normalize_sudo, CONFIRM, DENY, SAFE};
