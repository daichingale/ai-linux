//! ユーザー文書の rsync + ハードリンク・スナップショット。削除は確認なしでは行わない。
use chrono::{Local, NaiveDate, TimeDelta};
use serde::{Deserialize, Serialize};
use std::cell::RefCell;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Config {
    pub target: String,
    #[serde(default)]
    pub sources: Vec<String>,
    #[serde(default = "default_keep")]
    pub keep: usize,
}
fn default_keep() -> usize { 14 }

thread_local! {
    static CONF_OVERRIDE: RefCell<Option<PathBuf>> = const { RefCell::new(None) };
}

pub fn set_config_path_for_test(p: Option<PathBuf>) { CONF_OVERRIDE.with(|s| *s.borrow_mut() = p); }


impl Default for Config {
    fn default() -> Self {
        Self { target: String::new(), sources: default_sources_strings(), keep: 14 }
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct Snap {
    pub id: String,
    pub path: String,
    pub created: String,
}

#[derive(Debug, Clone, Serialize, Default)]
pub struct Preview {
    pub id: String,
    pub would_update: Vec<String>,
    pub would_add: Vec<String>,
    pub would_delete: Vec<String>,
}

fn home() -> PathBuf {
    std::env::var_os("HOME").map(PathBuf::from).unwrap_or_else(|| PathBuf::from("/tmp"))
}

pub fn config_path() -> PathBuf {
    if let Some(p) = CONF_OVERRIDE.with(|s| s.borrow().clone()) { return p; }
    if let Some(p) = std::env::var_os("AI_LINUX_BACKUP_CONF") {
        return PathBuf::from(p);
    }
    let base = std::env::var_os("XDG_CONFIG_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| home().join(".config"));
    base.join("ai-linux/backup.json")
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

fn default_sources_strings() -> Vec<String> {
    vec![
        xdg_user_dir("DOCUMENTS", "Documents").display().to_string(),
        xdg_user_dir("DESKTOP", "Desktop").display().to_string(),
        xdg_user_dir("PICTURES", "Pictures").display().to_string(),
    ]
}

pub fn load_config() -> Config {
    let p = config_path();
    if let Ok(s) = fs::read_to_string(&p) {
        if let Ok(c) = serde_json::from_str::<Config>(&s) {
            return c;
        }
    }
    Config::default()
}

pub fn save_config(c: &Config) -> Result<(), String> {
    let p = config_path();
    if let Some(parent) = p.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    fs::write(&p, serde_json::to_string_pretty(c).map_err(|e| e.to_string())?).map_err(|e| e.to_string())
}

pub fn set_target(path: &str) -> Result<Config, String> {
    let pb = PathBuf::from(path.trim());
    if path.trim().is_empty() { return Err("バックアップ先が空です".into()); }
    // 危険な場所は拒否
    let s = pb.display().to_string();
    if s == "/" || s == "/boot" || s == "/etc" || s == "/usr" || s == home().to_string_lossy() {
        return Err("その場所には保存できません。外付けUSBや第2パーティションを指定してください。".into());
    }
    fs::create_dir_all(&pb).map_err(|e| format!("バックアップ先を作れません: {e}"))?;
    let probe = pb.join(".ai-linux-backup-writable");
    fs::write(&probe, b"ok").map_err(|e| format!("書き込めません: {e}"))?;
    let _ = fs::remove_file(&probe);
    let mut c = load_config();
    c.target = pb.display().to_string();
    if c.sources.is_empty() { c.sources = default_sources_strings(); }
    save_config(&c)?;
    Ok(c)
}

fn snaps_dir(c: &Config) -> PathBuf {
    PathBuf::from(&c.target).join("docs")
}

pub fn list_snaps(c: Option<&Config>) -> Vec<Snap> {
    let c = c.cloned().unwrap_or_else(load_config);
    let dir = snaps_dir(&c);
    let mut out = vec![];
    let Ok(rd) = fs::read_dir(&dir) else { return out };
    for ent in rd.flatten() {
        let p = ent.path();
        if !p.is_dir() { continue; }
        let id = ent.file_name().to_string_lossy().into_owned();
        if id.starts_with('.') { continue; }
        out.push(Snap { created: id.replace('T', " "), id: id.clone(), path: p.display().to_string() });
    }
    out.sort_by(|a, b| b.id.cmp(&a.id));
    out
}

pub fn resolve_when(when: &str, snaps: &[Snap]) -> Option<Snap> {
    if snaps.is_empty() { return None; }
    let t = when.trim();
    if t.is_empty() || t == "最後" || t == "最新" || t == "直前" {
        return snaps.first().cloned();
    }
    if let Some(s) = snaps.iter().find(|s| s.id == t || s.id.starts_with(t)) {
        return Some(s.clone());
    }
    let today = Local::now().date_naive();
    let target_date = if t.contains("おととい") || t.contains("一昨日") {
        today.checked_sub_signed(TimeDelta::days(2))
    } else if t.contains("昨日") || t.contains("きのう") {
        today.checked_sub_signed(TimeDelta::days(1))
    } else if let Some(n) = regex::Regex::new(r"(\d+)日前").unwrap().captures(t) {
        n.get(1).and_then(|m| m.as_str().parse::<i64>().ok()).and_then(|d| today.checked_sub_signed(TimeDelta::days(d)))
    } else if let Ok(d) = NaiveDate::parse_from_str(t, "%Y-%m-%d") {
        Some(d)
    } else {
        None
    }?;
    let prefix = target_date.format("%Y-%m-%d").to_string();
    snaps.iter().find(|s| s.id.starts_with(&prefix)).cloned()
        .or_else(|| {
            // その日が無ければ、それ以前で一番新しいもの
            snaps.iter().find(|s| s.id.as_str() < prefix.as_str()).cloned()
        })
        .or_else(|| snaps.first().cloned()) // まだ1世代しか無いときはそれを使う
}

fn source_exists(p: &str) -> bool { Path::new(p).is_dir() }

pub fn run_backup() -> Result<Snap, String> {
    let c = load_config();
    if c.target.trim().is_empty() {
        return Err("バックアップ先がまだ決まっていません。「バックアップ先をこのUSBに」のように指定してください。".into());
    }
    let dest_root = snaps_dir(&c);
    fs::create_dir_all(&dest_root).map_err(|e| e.to_string())?;
    let id = Local::now().format("%Y-%m-%dT%H%M%S").to_string();
    let dest = dest_root.join(&id);
    fs::create_dir_all(&dest).map_err(|e| e.to_string())?;
    let prev = list_snaps(Some(&c)).into_iter().find(|s| s.id != id);
    let sources: Vec<String> = c.sources.iter().filter(|s| source_exists(s)).cloned().collect();
    if sources.is_empty() {
        let _ = fs::remove_dir_all(&dest);
        return Err("バックアップするフォルダが見つかりません。".into());
    }
    for src in &sources {
        let name = Path::new(src).file_name().and_then(|s| s.to_str()).unwrap_or("src");
        let d = dest.join(name);
        let mut cmd = Command::new("rsync");
        cmd.args(["-aH", "--checksum", "--delete", "--numeric-ids"]);
        if let Some(p) = &prev {
            let link = Path::new(&p.path).join(name);
            if link.is_dir() {
                cmd.arg(format!("--link-dest={}", link.display()));
            }
        }
        cmd.arg(format!("{}/", src.trim_end_matches('/')));
        cmd.arg(format!("{}/", d.display()));
        cmd.stdin(Stdio::null());
        let out = cmd.output().map_err(|e| format!("rsync: {e}"))?;
        if !out.status.success() {
            let err = String::from_utf8_lossy(&out.stderr);
            return Err(format!("rsync に失敗しました: {}", err.chars().take(400).collect::<String>()));
        }
    }
    prune(&c)?;
    Ok(Snap { id: id.clone(), path: dest.display().to_string(), created: id.replace('T', " ") })
}

fn prune(c: &Config) -> Result<(), String> {
    let mut snaps = list_snaps(Some(c));
    if snaps.len() <= c.keep { return Ok(()); }
    snaps.sort_by(|a, b| a.id.cmp(&b.id)); // oldest first
    let drop_n = snaps.len().saturating_sub(c.keep);
    for s in snaps.into_iter().take(drop_n) {
        let _ = fs::remove_dir_all(&s.path);
    }
    Ok(())
}

/// snapshot 側と現在のホーム側を比較する。delete_extra で消えるファイルも数える(実際には消さない)。
pub fn preview(id: &str, delete_extra: bool) -> Result<Preview, String> {
    let c = load_config();
    let snap = list_snaps(Some(&c)).into_iter().find(|s| s.id == id).ok_or_else(|| "そのバックアップはありません".to_string())?;
    let mut pv = Preview { id: id.into(), ..Default::default() };
    for src in c.sources.iter().filter(|s| source_exists(s)) {
        let name = Path::new(src).file_name().and_then(|s| s.to_str()).unwrap_or("src");
        let from = Path::new(&snap.path).join(name);
        if !from.is_dir() { continue; }
        walk_preview(Path::new(&from), Path::new(src), Path::new(src), &mut pv);
        if delete_extra {
            walk_deletes(Path::new(src), Path::new(&from), Path::new(src), &mut pv);
        } else {
            // 削除はしないが、予告のためにリストする
            walk_deletes(Path::new(src), Path::new(&from), Path::new(src), &mut pv);
        }
    }
    Ok(pv)
}

fn walk_preview(snap_dir: &Path, dest_dir: &Path, dest_root: &Path, pv: &mut Preview) {
    let Ok(rd) = fs::read_dir(snap_dir) else { return };
    for ent in rd.flatten() {
        let s = ent.path();
        let d = dest_dir.join(ent.file_name());
        if s.is_dir() {
            walk_preview(&s, &d, dest_root, pv);
            continue;
        }
        let rel = d.display().to_string();
        if !d.exists() {
            pv.would_add.push(rel);
        } else if files_differ(&s, &d) {
            pv.would_update.push(rel);
        }
    }
}

fn walk_deletes(dest_dir: &Path, snap_dir: &Path, dest_root: &Path, pv: &mut Preview) {
    let Ok(rd) = fs::read_dir(dest_dir) else { return };
    for ent in rd.flatten() {
        let d = ent.path();
        let s = snap_dir.join(ent.file_name());
        if d.is_dir() {
            walk_deletes(&d, &s, dest_root, pv);
            continue;
        }
        if !s.exists() {
            pv.would_delete.push(d.display().to_string());
        }
    }
    let _ = dest_root;
}

fn files_differ(a: &Path, b: &Path) -> bool {
    match (fs::read(a), fs::read(b)) {
        (Ok(x), Ok(y)) => x != y,
        _ => true,
    }
}

pub fn format_preview(pv: &Preview, delete_extra: bool) -> String {
    let mut lines = vec![format!("バックアップ {} から戻すと、次のように変わります。", pv.id)];
    lines.push(format!("上書き: {} 件 / 追加: {} 件 / 削除: {} 件", pv.would_update.len(), pv.would_add.len(), pv.would_delete.len()));
    for (title, v) in [("上書きされるファイル", &pv.would_update), ("追加されるファイル", &pv.would_add)] {
        if v.is_empty() { continue; }
        lines.push(format!("{title}:"));
        for p in v.iter().take(30) { lines.push(format!("  ・{p}")); }
        if v.len() > 30 { lines.push(format!("  …他 {} 件", v.len() - 30)); }
    }
    if !pv.would_delete.is_empty() {
        lines.push("次のファイルは、いまのフォルダにだけあります。".into());
        if delete_extra {
            lines.push("「余分も消す」を確認した場合だけ削除します。".into());
        } else {
            lines.push("既定では削除しません。消す場合は改めて確認します。".into());
        }
        for p in pv.would_delete.iter().take(30) { lines.push(format!("  ・{p}")); }
        if pv.would_delete.len() > 30 { lines.push(format!("  …他 {} 件", pv.would_delete.len() - 30)); }
    }
    if pv.would_update.is_empty() && pv.would_add.is_empty() && pv.would_delete.is_empty() {
        lines.push("差分はありません。".into());
    }
    lines.join("\n")
}

/// 実際の復元。delete_extra=false なら --delete を付けない。
pub fn restore(id: &str, delete_extra: bool) -> Result<String, String> {
    let c = load_config();
    let snap = list_snaps(Some(&c)).into_iter().find(|s| s.id == id).ok_or_else(|| "そのバックアップはありません".to_string())?;
    for src in c.sources.iter().filter(|s| source_exists(s)) {
        let name = Path::new(src).file_name().and_then(|s| s.to_str()).unwrap_or("src");
        let from = Path::new(&snap.path).join(name);
        if !from.is_dir() { continue; }
        let mut cmd = Command::new("rsync");
        cmd.args(["-aH", "--checksum"]);
        if delete_extra { cmd.arg("--delete"); }
        cmd.arg(format!("{}/", from.display()));
        cmd.arg(format!("{}/", src.trim_end_matches('/')));
        cmd.stdin(Stdio::null());
        let out = cmd.output().map_err(|e| e.to_string())?;
        if !out.status.success() {
            return Err(format!("復元に失敗しました: {}", String::from_utf8_lossy(&out.stderr).chars().take(400).collect::<String>()));
        }
    }
    Ok(format!("{} から文書を戻しました。{}", snap.id, if delete_extra { "バックアップに無いファイルは削除しています。" } else { "バックアップに無いファイルはそのまま残しています。" }))
}

pub fn wants_restore(text: &str) -> bool {
    regex::Regex::new(r"戻して|復元して|リストア|元に戻して|昨日の状態|おとといの状態").unwrap().is_match(text)
}

pub fn wants_backup(text: &str) -> bool {
    regex::Regex::new(r"バックアップして|バックアップを(取|と)って|いまの文書を保存").unwrap().is_match(text)
}

pub fn wants_set_target(text: &str) -> bool {
    regex::Regex::new(r"バックアップ先|バックアップの(行き先|保存先)|USBにバックアップ").unwrap().is_match(text)
}

/// 文からパスらしい部分を拾う。
pub fn extract_target(text: &str) -> Option<String> {
    let re = regex::Regex::new(r"(/(?:media|mnt|run/media)/[^\s「」]+|/(?:home)/[^\s「」]+)").ok()?;
    re.captures(text).map(|c| c.get(1).unwrap().as_str().trim_end_matches(['。', '、', '/']).to_string())
}

pub fn list_candidate_targets() -> Vec<String> {
    let mut out = vec![];
    for base in ["/media", "/mnt", "/run/media"] {
        let p = Path::new(base);
        if let Ok(rd) = fs::read_dir(p) {
            for ent in rd.flatten() {
                let p = ent.path();
                if p.is_dir() {
                    // /media/user/LABEL or /run/media/user/LABEL
                    if let Ok(rd2) = fs::read_dir(&p) {
                        let kids: Vec<_> = rd2.flatten().map(|e| e.path()).filter(|x| x.is_dir()).collect();
                        if kids.is_empty() { out.push(p.display().to_string()); }
                        else { for k in kids { out.push(k.display().to_string()); } }
                    } else {
                        out.push(p.display().to_string());
                    }
                }
            }
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn resolve_yesterday() {
        let today = Local::now().date_naive();
        let y = today.checked_sub_signed(TimeDelta::days(1)).unwrap().format("%Y-%m-%dT120000").to_string();
        let snaps = vec![
            Snap { id: format!("{}T180000", today.format("%Y-%m-%d")), path: "/t/today".into(), created: "t".into() },
            Snap { id: y.clone(), path: "/t/y".into(), created: "y".into() },
        ];
        let got = resolve_when("昨日の状態に戻して", &snaps).unwrap();
        assert_eq!(got.id, y);
        assert_eq!(resolve_when("最新", &snaps).unwrap().id, snaps[0].id);
    }
    #[test]
    fn backup_and_restore_roundtrip() {
        let tmp = std::env::temp_dir().join(format!("ai-bk-{}-{}", std::process::id(), std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos()));
        let src = tmp.join("Documents");
        let tgt = tmp.join("usb");
        fs::create_dir_all(&src).unwrap();
        fs::write(src.join("note.txt"), "v1").unwrap();
        set_config_path_for_test(Some(tmp.join("backup.json")));
        set_target(tgt.to_str().unwrap()).unwrap();
        let mut c = load_config();
        c.sources = vec![src.display().to_string()];
        save_config(&c).unwrap();
        let snap = run_backup().unwrap();
        fs::write(src.join("note.txt"), "v2").unwrap();
        fs::write(src.join("new.txt"), "n").unwrap();
        let pv = preview(&snap.id, false).unwrap();
        assert!(pv.would_update.iter().any(|p| p.ends_with("note.txt")) || pv.would_add.iter().any(|p| p.ends_with("note.txt")), "{pv:?}");
        // default restore does not delete new.txt
        restore(&snap.id, false).unwrap();
        assert_eq!(fs::read_to_string(src.join("note.txt")).unwrap(), "v1");
        assert!(src.join("new.txt").exists());
        set_config_path_for_test(None);
        let _ = fs::remove_dir_all(&tmp);
    }
    #[test]
    fn refuses_root_target() {
        assert!(set_target("/").is_err());
    }
}
