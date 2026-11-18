//! ホームの文書を対象にした本文検索。SQLite FTS5。読み取り専用。
use rusqlite::{params, Connection, OptionalExtension};
use std::cell::RefCell;
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::UNIX_EPOCH;


thread_local! {
    static DB_OVERRIDE: RefCell<Option<PathBuf>> = const { RefCell::new(None) };
    static ROOT_OVERRIDE: RefCell<Option<PathBuf>> = const { RefCell::new(None) };
}

pub fn set_db_path_for_test(p: Option<PathBuf>) { DB_OVERRIDE.with(|s| *s.borrow_mut() = p); }
pub fn set_root_for_test(p: Option<PathBuf>) { ROOT_OVERRIDE.with(|s| *s.borrow_mut() = p); }

const MAX_FILE_BYTES: u64 = 8 * 1024 * 1024;
const MAX_BODY_CHARS: usize = 200_000;

#[derive(Debug, Clone, serde::Serialize)]
pub struct Hit {
    pub path: String,
    pub title: String,
    pub snippet: String,
}

#[derive(Debug, Clone, serde::Serialize, Default)]
pub struct IndexStats {
    pub files: usize,
    pub skipped: usize,
    pub errors: usize,
    pub db: String,
    pub elapsed_ms: u128,
}

fn home() -> PathBuf {
    std::env::var_os("HOME").map(PathBuf::from).unwrap_or_else(|| PathBuf::from("/tmp"))
}

pub fn default_db() -> PathBuf {
    if let Some(p) = DB_OVERRIDE.with(|s| s.borrow().clone()) { return p; }
    if let Some(p) = std::env::var_os("AI_LINUX_FILESEARCH_DB") {
        return PathBuf::from(p);
    }
    let base = std::env::var_os("XDG_CACHE_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| home().join(".cache"));
    base.join("ai-linux/filesearch.sqlite")
}

fn xdg_user_dir(key: &str, fallback: &str) -> PathBuf {
    if let Ok(out) = Command::new("xdg-user-dir").arg(key).output() {
        if out.status.success() {
            let p = String::from_utf8_lossy(&out.stdout).trim().to_string();
            if !p.is_empty() { return PathBuf::from(p); }
        }
    }
    home().join(fallback)
}

fn roots() -> Vec<PathBuf> {
    if let Some(r) = ROOT_OVERRIDE.with(|s| s.borrow().clone()) { return vec![r]; }
    if let Some(r) = std::env::var_os("AI_LINUX_FILESEARCH_ROOT") {
        return vec![PathBuf::from(r)];
    }
    let mut v = vec![
        xdg_user_dir("DOCUMENTS", "Documents"),
        xdg_user_dir("DESKTOP", "Desktop"),
        xdg_user_dir("DOWNLOADS", "Downloads"),
        home().join("ドキュメント"),
        home().join("デスクトップ"),
        home().join("ダウンロード"),
    ];
    v.sort();
    v.dedup();
    v.into_iter().filter(|p| p.is_dir()).collect()
}

fn skip_dir(name: &str) -> bool {
    matches!(
        name,
        ".git" | ".cache" | ".local" | ".ssh" | ".gnupg" | ".config"
            | "node_modules" | "target" | "__pycache__" | ".Trash" | "Trash"
            | ".mozilla" | ".thunderbird" | "proc" | "sys"
    ) || name.starts_with('.')
}

fn ext_of(p: &Path) -> String {
    p.extension().and_then(|s| s.to_str()).unwrap_or("").to_lowercase()
}

fn supported(p: &Path) -> bool {
    matches!(ext_of(p).as_str(), "txt" | "md" | "markdown" | "text" | "csv" | "log" | "pdf" | "odt" | "docx" | "odp" | "ods")
}

fn open_db(path: &Path) -> Result<Connection, String> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let conn = Connection::open(path).map_err(|e| e.to_string())?;
    conn.execute_batch(
        "PRAGMA journal_mode=WAL;
         CREATE TABLE IF NOT EXISTS meta (
           path TEXT PRIMARY KEY,
           mtime INTEGER NOT NULL,
           size INTEGER NOT NULL
         );
         CREATE VIRTUAL TABLE IF NOT EXISTS docs USING fts5(path, title, body, tokenize='unicode61');",
    ).map_err(|e| e.to_string())?;
    Ok(conn)
}

fn file_mtime_size(p: &Path) -> Option<(i64, i64)> {
    let md = fs::metadata(p).ok()?;
    if md.len() > MAX_FILE_BYTES { return None; }
    let mt = md.modified().ok()?.duration_since(UNIX_EPOCH).ok()?.as_secs() as i64;
    Some((mt, md.len() as i64))
}

fn extract_text(p: &Path) -> Result<String, String> {
    let ext = ext_of(p);
    match ext.as_str() {
        "txt" | "md" | "markdown" | "text" | "csv" | "log" => {
            let s = fs::read_to_string(p).map_err(|e| e.to_string())?;
            Ok(clip(&s))
        }
        "pdf" => pdftotext(p),
        "docx" => zip_xml(p, "word/document.xml"),
        "odt" | "odp" | "ods" => zip_xml(p, "content.xml"),
        _ => Err("未対応".into()),
    }
}

fn clip(s: &str) -> String {
    s.chars().take(MAX_BODY_CHARS).collect()
}

fn pdftotext(p: &Path) -> Result<String, String> {
    let out = Command::new("pdftotext")
        .args(["-q", "-enc", "UTF-8", "-nopgbrk"])
        .arg(p)
        .arg("-")
        .stdin(Stdio::null())
        .output()
        .map_err(|e| format!("pdftotext: {e}"))?;
    if !out.status.success() {
        return Err("pdftotext failed".into());
    }
    Ok(clip(&String::from_utf8_lossy(&out.stdout)))
}

fn zip_xml(p: &Path, inner: &str) -> Result<String, String> {
    let f = fs::File::open(p).map_err(|e| e.to_string())?;
    let mut zip = zip::ZipArchive::new(f).map_err(|e| e.to_string())?;
    let mut file = zip.by_name(inner).map_err(|e| e.to_string())?;
    let mut xml = String::new();
    file.read_to_string(&mut xml).map_err(|e| e.to_string())?;
    Ok(clip(&strip_xml(&xml)))
}

fn strip_xml(xml: &str) -> String {
    let mut out = String::with_capacity(xml.len());
    let mut in_tag = false;
    for c in xml.chars() {
        match c {
            '<' => in_tag = true,
            '>' => {
                in_tag = false;
                out.push(' ');
            }
            _ if !in_tag => out.push(c),
            _ => {}
        }
    }
    out.split_whitespace().collect::<Vec<_>>().join(" ")
}

fn walk(dir: &Path, files: &mut Vec<PathBuf>, limit: usize) {
    if files.len() >= limit { return; }
    let Ok(rd) = fs::read_dir(dir) else { return };
    let mut sub = vec![];
    for ent in rd.flatten() {
        let p = ent.path();
        let name = ent.file_name().to_string_lossy().into_owned();
        if p.is_dir() {
            if skip_dir(&name) { continue; }
            sub.push(p);
        } else if supported(&p) {
            files.push(p);
            if files.len() >= limit { return; }
        }
    }
    for d in sub { walk(&d, files, limit); }
}

pub fn index(db_path: Option<&Path>) -> Result<IndexStats, String> {
    let t0 = std::time::Instant::now();
    let dbp = db_path.map(Path::to_path_buf).unwrap_or_else(default_db);
    let conn = open_db(&dbp)?;
    let mut files = vec![];
    for r in roots() {
        walk(&r, &mut files, 8000);
    }
    let mut stats = IndexStats { db: dbp.display().to_string(), ..Default::default() };
    for p in files {
        let Some((mtime, size)) = file_mtime_size(&p) else { stats.skipped += 1; continue; };
        let path_s = p.to_string_lossy().into_owned();
        let stale = {
            let existing: Option<(i64, i64)> = conn
                .query_row("SELECT mtime, size FROM meta WHERE path=?1", params![&path_s], |r| Ok((r.get(0)?, r.get(1)?)))
                .optional()
                .map_err(|e| e.to_string())?;
            existing != Some((mtime, size))
        };
        if !stale { stats.files += 1; continue; }
        match extract_text(&p) {
            Ok(body) => {
                conn.execute("DELETE FROM docs WHERE path=?1", params![&path_s]).ok();
                let title = p.file_name().and_then(|s| s.to_str()).unwrap_or("").to_string();
                conn.execute(
                    "INSERT INTO docs(path, title, body) VALUES(?1, ?2, ?3)",
                    params![&path_s, &title, &body],
                ).map_err(|e| e.to_string())?;
                conn.execute(
                    "INSERT OR REPLACE INTO meta(path, mtime, size) VALUES(?1, ?2, ?3)",
                    params![&path_s, mtime, size],
                ).map_err(|e| e.to_string())?;
                stats.files += 1;
            }
            Err(_) => { stats.errors += 1; }
        }
    }
    stats.elapsed_ms = t0.elapsed().as_millis();
    Ok(stats)
}

pub fn query(q: &str, db_path: Option<&Path>, limit: usize) -> Result<Vec<Hit>, String> {
    let q = q.trim();
    if q.is_empty() { return Ok(vec![]); }
    let dbp = db_path.map(Path::to_path_buf).unwrap_or_else(default_db);
    if !dbp.is_file() {
        index(Some(&dbp))?;
    }
    let conn = open_db(&dbp)?;
    // 日本語は FTS unicode61 では1語にならないことが多いので LIKE を使う。
    let terms: Vec<String> = q.split_whitespace().filter(|t| !t.is_empty()).map(|s| s.to_string()).collect();
    if terms.is_empty() { return Ok(vec![]); }
    let mut sql = String::from("SELECT path, title, body FROM docs WHERE ");
    let mut params_vec: Vec<String> = vec![];
    for (i, term) in terms.iter().enumerate() {
        if i > 0 { sql.push_str(" AND "); }
        sql.push_str(&format!("(body LIKE ?{a} OR title LIKE ?{b})", a=i*2+1, b=i*2+2));
        let pat = format!("%{term}%");
        params_vec.push(pat.clone());
        params_vec.push(pat);
    }
    sql.push_str(&format!(" LIMIT {}", limit.max(1)));
    let mut stmt = conn.prepare(&sql).map_err(|e| e.to_string())?;
    let qparams = rusqlite::params_from_iter(params_vec.iter());
    let mut rows = stmt.query(qparams).map_err(|e| e.to_string())?;
    let mut hits = vec![];
    while let Some(r) = rows.next().map_err(|e| e.to_string())? {
        let path: String = r.get(0).unwrap_or_default();
        let title: String = r.get(1).unwrap_or_default();
        let body: String = r.get(2).unwrap_or_default();
        hits.push(Hit { path, title, snippet: make_snippet(&body, &terms) });
    }
    Ok(hits)
}

fn make_snippet(body: &str, terms: &[String]) -> String {
    let chars: Vec<char> = body.chars().collect();
    let mut pos = 0usize;
    for term in terms {
        let t: Vec<char> = term.chars().collect();
        if t.is_empty() { continue; }
        if let Some(i) = chars.windows(t.len()).position(|w| w == t.as_slice()) {
            pos = i;
            break;
        }
    }
    let start = pos.saturating_sub(20);
    let end = (pos + 40).min(chars.len());
    let mut s: String = chars[start..end].iter().collect();
    for term in terms {
        if term.is_empty() { continue; }
        s = s.replace(term, &format!("【{term}】"));
    }
    if start > 0 { s = format!("…{s}"); }
    if end < chars.len() { s.push('…'); }
    s
}

pub fn format_hits(hits: &[Hit]) -> String {
    if hits.is_empty() {
        return "本文からは見つかりませんでした。ファイル名で探す場合は「履歴書を探して」のように頼んでください。".into();
    }
    let mut lines = vec![format!("{} 件見つかりました(本文検索・読み取り専用)。", hits.len())];
    for h in hits {
        lines.push(format!("・{}  ({})\n  {}", h.title, h.path, h.snippet));
    }
    lines.join("\n")
}

pub fn wants_content_search(text: &str) -> bool {
    regex::Regex::new(r"について書いた|本文で|内容で探|中身を探|中身で探|書いてあるファイル|書いたファイル").unwrap().is_match(text)
}

pub fn extract_content_query(text: &str) -> Option<String> {
    let pats = [
        r"「([^」]+)」(?:について書いた|について書い|と書いてある|という内容|の内容で|本文で|中身で|中身を探|内容で探|書いてあるファイル|書いたファイル)",
        r"(.+?)(?:について書いたファイル|について書いた|について書い|と書いてあるファイル|と書いてある|という内容|の内容で探|本文で探|中身で探|中身を探|内容で探|書いてあるファイル|書いたファイル)",
    ];
    for pat in pats {
        let re = regex::Regex::new(pat).ok()?;
        if let Some(c) = re.captures(text) {
            let q = c.get(1).map(|m| m.as_str().trim()).unwrap_or("");
            let q = regex::Regex::new(r"^(?:ホームの|ダウンロードの|デスクトップの)").unwrap().replace(q, "");
            let q = q.trim().trim_start_matches('「').trim_end_matches('」').trim();
            if q.is_empty() || q.chars().count() > 80 { continue; }
            return Some(q.to_string());
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn index_and_query_txt() {
        let tmp = std::env::temp_dir().join(format!("ai-fs-{}-{}", std::process::id(), std::time::SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos()));
        fs::create_dir_all(&tmp).unwrap();
        let docs = tmp.join("Documents");
        fs::create_dir_all(&docs).unwrap();
        fs::write(docs.join("旅行メモ.md"), "来年の春に京都へ行く計画。お寺と和菓子。").unwrap();
        fs::write(docs.join("買い物.txt"), "牛乳と卵を買う。").unwrap();
        set_root_for_test(Some(docs.clone()));
        let db = tmp.join("idx.sqlite");
        set_db_path_for_test(Some(db.clone()));
        let st = index(Some(&db)).unwrap();
        assert!(st.files >= 2, "{st:?}");
        let hits = query("京都", Some(&db), 10).unwrap();
        assert!(hits.iter().any(|h| h.path.contains("旅行メモ")), "{hits:?}");
        assert!(wants_content_search("京都について書いたファイルを探して"));
        assert_eq!(extract_content_query("京都について書いたファイルを探して").unwrap(), "京都");
        set_root_for_test(None);
        set_db_path_for_test(None);
        let _ = fs::remove_dir_all(&tmp);
    }
    #[test]
    fn strip_docx_like_xml() {
        let t = strip_xml("<w:p><w:t>こんにちは</w:t></w:p>");
        assert!(t.contains("こんにちは"), "{t}");
    }
}
