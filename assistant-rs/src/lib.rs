//! AI Linux アシスタントの中核。確認必須の許可リスト方式。

pub mod request;
pub mod safety;

pub use request::Request;
pub use safety::{classify, is_sensitive_path, normalize_sudo, CONFIRM, DENY, SAFE};
