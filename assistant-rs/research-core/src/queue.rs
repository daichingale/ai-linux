//! 調べ物ジョブの直列キュー。ファイルに保存し flock で排他する。
use chrono::Local;
use serde::{Deserialize, Serialize};
use std::fs::{self, OpenOptions};
use std::io::{Read, Seek, SeekFrom, Write};
use std::os::unix::io::AsRawFd;
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct Job {
    pub id: String,
    pub topic: String,
    pub status: String,
    #[serde(default)]
    pub cancel_requested: bool,
    pub created: String,
    pub updated: String,
    #[serde(default)]
    pub report_path: Option<String>,
    #[serde(default)]
    pub error: Option<String>,
    #[serde(default)]
    pub sources: Vec<String>,
}

#[derive(Serialize, Deserialize, Default)]
struct File {
    jobs: Vec<Job>,
}

pub fn queue_dir() -> PathBuf {
    if let Ok(p) = std::env::var("AI_RESEARCH_DIR") {
        return PathBuf::from(p);
    }
    let base = std::env::var("XDG_DATA_HOME").unwrap_or_else(|_| {
        format!(
            "{}/.local/share",
            std::env::var("HOME").unwrap_or_else(|_| ".".into())
        )
    });
    PathBuf::from(base).join("ai-assistant/research")
}

fn jobs_path() -> PathBuf {
    queue_dir().join("jobs.json")
}

fn lock_path() -> PathBuf {
    queue_dir().join(".lock")
}

fn now_str() -> String {
    Local::now().format("%Y-%m-%dT%H:%M:%S").to_string()
}

fn new_id() -> String {
    let ts = Local::now().format("%Y%m%d%H%M%S").to_string();
    let n = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.subsec_nanos())
        .unwrap_or(0);
    format!("{ts}-{:04x}", (n ^ std::process::id()) & 0xffff)
}

fn with_lock<T>(mut f: impl FnMut(&mut File) -> T) -> Result<T, String> {
    let dir = queue_dir();
    fs::create_dir_all(&dir).map_err(|e| format!("調べ物キューを作れません: {e}"))?;
    let lockf = OpenOptions::new()
        .create(true)
        .write(true)
        .open(lock_path())
        .map_err(|e| format!("調べ物ロックを開けません: {e}"))?;
    let rc = unsafe { libc::flock(lockf.as_raw_fd(), libc::LOCK_EX) };
    if rc != 0 {
        return Err("調べ物キューをロックできません".into());
    }
    let path = jobs_path();
    let mut raw = String::new();
    if path.exists() {
        raw = fs::read_to_string(&path).map_err(|e| e.to_string())?;
    }
    let mut file: File = if raw.trim().is_empty() {
        File::default()
    } else {
        serde_json::from_str(&raw).map_err(|e| format!("調べ物キューが壊れています: {e}"))?
    };
    let out = f(&mut file);
    let json = serde_json::to_string_pretty(&file).map_err(|e| e.to_string())?;
    atomic_write(&path, json.as_bytes())?;
    unsafe { libc::flock(lockf.as_raw_fd(), libc::LOCK_UN) };
    Ok(out)
}

fn atomic_write(path: &Path, bytes: &[u8]) -> Result<(), String> {
    let tmp = path.with_extension("json.tmp");
    {
        let mut f = OpenOptions::new()
            .create(true)
            .write(true)
            .truncate(true)
            .open(&tmp)
            .map_err(|e| e.to_string())?;
        f.write_all(bytes).map_err(|e| e.to_string())?;
        f.sync_all().ok();
        let _ = f.seek(SeekFrom::Start(0));
        let _ = f.read(&mut []);
    }
    fs::rename(&tmp, path).map_err(|e| e.to_string())
}

pub fn enqueue(topic: &str) -> Result<Job, String> {
    let topic = topic.trim();
    if topic.is_empty() {
        return Err("調べる題目が空です".into());
    }
    with_lock(|f| {
        let ts = now_str();
        let job = Job {
            id: new_id(),
            topic: topic.to_string(),
            status: "queued".into(),
            cancel_requested: false,
            created: ts.clone(),
            updated: ts,
            report_path: None,
            error: None,
            sources: vec![],
        };
        f.jobs.push(job.clone());
        job
    })
}

pub fn list() -> Result<Vec<Job>, String> {
    with_lock(|f| f.jobs.clone())
}

pub fn get(id: &str) -> Result<Option<Job>, String> {
    with_lock(|f| f.jobs.iter().find(|j| j.id == id || j.id.ends_with(id)).cloned())
}

pub fn next_queued() -> Result<Option<Job>, String> {
    with_lock(|f| {
        f.jobs
            .iter()
            .find(|j| j.status == "queued" && !j.cancel_requested)
            .cloned()
    })
}

pub fn cancel(id: Option<&str>) -> Result<Option<Job>, String> {
    with_lock(|f| {
        let pos = if let Some(id) = id {
            f.jobs.iter().rposition(|j| {
                (j.id == id || j.id.ends_with(id))
                    && (j.status == "queued" || j.status == "running" || j.status == "paused")
            })
        } else {
            f.jobs.iter().rposition(|j| {
                j.status == "queued" || j.status == "running" || j.status == "paused"
            })
        };
        if let Some(i) = pos {
            f.jobs[i].cancel_requested = true;
            if f.jobs[i].status != "running" {
                f.jobs[i].status = "canceled".into();
            }
            f.jobs[i].updated = now_str();
            Some(f.jobs[i].clone())
        } else {
            None
        }
    })
}

pub fn update(id: &str, mut edit: impl FnMut(&mut Job)) -> Result<Option<Job>, String> {
    with_lock(|f| {
        if let Some(j) = f.jobs.iter_mut().find(|j| j.id == id) {
            edit(j);
            j.updated = now_str();
            Some(j.clone())
        } else {
            None
        }
    })
}

pub fn format_list(jobs: &[Job]) -> String {
    if jobs.is_empty() {
        return "進行中の調べ物はありません。".into();
    }
    let mut lines = vec!["調べ物の状況:".to_string()];
    for j in jobs.iter().rev().take(20) {
        let extra = match j.status.as_str() {
            "done" => j
                .report_path
                .as_deref()
                .map(|p| format!("  → {p}"))
                .unwrap_or_default(),
            "failed" => j
                .error
                .as_deref()
                .map(|e| format!("  ({e})"))
                .unwrap_or_default(),
            _ => String::new(),
        };
        lines.push(format!("・[{}] {}  {}{extra}", j.status, j.id, j.topic));
    }
    lines.join("\n")
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Mutex;
    static LOCK: Mutex<()> = Mutex::new(());

    fn tmp_env() {
        let p = std::env::temp_dir().join(format!("ai-research-q-{}", std::process::id()));
        let _ = fs::remove_dir_all(&p);
        fs::create_dir_all(&p).unwrap();
        std::env::set_var("AI_RESEARCH_DIR", p);
    }

    #[test]
    fn enqueue_list_cancel() {
        let _g = LOCK.lock().unwrap();
        tmp_env();
        let a = enqueue("主題A").unwrap();
        let b = enqueue("主題B").unwrap();
        assert_eq!(list().unwrap().len(), 2);
        let c = cancel(Some(&a.id)).unwrap().unwrap();
        assert_eq!(c.status, "canceled");
        let n = next_queued().unwrap().unwrap();
        assert_eq!(n.id, b.id);
        cancel(None).unwrap();
        assert!(next_queued().unwrap().is_none());
    }
}
