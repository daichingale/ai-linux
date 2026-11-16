//! 調べ物の共有部分。ネットワークや LLM には触れない。
pub mod extract;
pub mod intent;
pub mod prompt;
pub mod queue;
pub mod report;
pub mod search_parse;
pub mod throttle;

pub use intent::{parse, Cmd};
pub use queue::{cancel, enqueue, get, list, update, Job};
pub use report::{report_dir, report_path, sanitize_title};
