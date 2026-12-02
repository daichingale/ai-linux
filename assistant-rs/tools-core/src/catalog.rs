//! アプリとアップデートのカタログ(/usr/share/ai-linux/catalog.json)。アプリセンターと「〇〇入れて」で共有する。
use serde::{Deserialize, Serialize};
use unicode_normalization::UnicodeNormalization;

pub const CATALOG_PATH: &str = "/usr/share/ai-linux/catalog.json";

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct App {
    pub id: String,
    pub name: String,
    pub category: String,
    pub desc: String,
    /// bundled(ISO に同梱) / apt / flatpak / web(サイトを開く) / local(同梱の自作アプリ)
    pub kind: String,
    #[serde(default)]
    pub size_mb: u64,
    #[serde(default)]
    pub replaces: String,
    #[serde(default)]
    pub apt: Option<String>,
    #[serde(default)]
    pub flatpak: Option<String>,
    #[serde(default)]
    pub exec: Option<String>,
    #[serde(default)]
    pub url: Option<String>,
    #[serde(default)]
    pub aliases: Vec<String>,
    /// kind=download のときの SHA-256(ai-linux-fetch-app が確認する)
    #[serde(default)]
    pub sha256: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Catalog {
    pub version: u32,
    pub apps: Vec<App>,
}

pub fn load(path: Option<&str>) -> Catalog {
    let p = path.map(String::from).or_else(|| std::env::var("AI_LINUX_CATALOG").ok()).unwrap_or_else(|| CATALOG_PATH.into());
    std::fs::read_to_string(p).ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or_default()
}

fn norm(s: &str) -> String {
    s.nfkc().collect::<String>().to_lowercase().chars().filter(|c| !c.is_whitespace() && *c != '・').collect()
}

/// 文の中にアプリ名・別名が含まれていれば、その項目を返す(長い名前を優先)。
pub fn find<'a>(cat: &'a Catalog, text: &str) -> Option<&'a App> {
    let t = norm(text);
    let mut best: Option<(&App, usize)> = None;
    for a in &cat.apps {
        let mut keys: Vec<String> = a.aliases.iter().map(|x| norm(x)).collect();
        keys.push(norm(&a.id));
        keys.push(norm(a.name.split(['(', '（']).next().unwrap_or(&a.name)));
        for k in keys {
            if k.chars().count() >= 2 && t.contains(&k) && best.map(|(_, l)| k.len() > l).unwrap_or(true) {
                best = Some((a, k.len()));
            }
        }
    }
    best.map(|(a, _)| a)
}

pub fn search<'a>(cat: &'a Catalog, q: &str) -> Vec<&'a App> {
    let q = norm(q);
    cat.apps.iter().filter(|a| {
        q.is_empty() || [&a.name, &a.desc, &a.replaces, &a.category, &a.id].iter().any(|f| norm(f).contains(&q)) || a.aliases.iter().any(|x| norm(x).contains(&q))
    }).collect()
}

/// 入れるコマンド(確認ダイアログに出す文字列と、実際の argv)。apt は root-helper 経由、Flatpak は利用者の領域へ。
pub fn install_argv(a: &App) -> Option<Vec<String>> {
    let s = |v: &[&str]| v.iter().map(|x| x.to_string()).collect::<Vec<_>>();
    match a.kind.as_str() {
        "apt" | "bundled" => a.apt.as_ref().map(|p| { let mut v = s(&["sudo", "-A", "/usr/lib/ai-linux/root-helper", "apt-install"]); v.push(p.clone()); v }),
        "flatpak" => a.flatpak.as_ref().map(|id| {
            vec!["sh".into(), "-c".into(), format!("flatpak remote-add --user --if-not-exists flathub /usr/share/ai-linux/flathub.flatpakrepo && flatpak install --user -y --noninteractive flathub {id}")]
        }),
        "download" => Some(vec!["ai-linux-fetch-app".into(), a.id.clone()]),
        _ => None,
    }
}

pub fn is_installed(a: &App) -> bool {
    match a.kind.as_str() {
        "web" => true,
        "download" => a.exec.as_ref().map(|e| exe_exists(e) || std::env::var_os("HOME").map(|h| std::path::Path::new(&h).join(".local/bin").join(e).exists()).unwrap_or(false)).unwrap_or(false),
        "local" => a.exec.as_ref().map(|e| exe_exists(e)).unwrap_or(true),
        "flatpak" => a.flatpak.as_ref().map(|id| flatpak_installed(id)).unwrap_or(false),
        _ => a.apt.as_ref().map(|p| dpkg_installed(p)).unwrap_or(false) || a.exec.as_ref().map(|e| exe_exists(e)).unwrap_or(false),
    }
}

fn exe_exists(exec: &str) -> bool {
    let bin = exec.split_whitespace().next().unwrap_or("");
    if bin.starts_with('/') { return std::path::Path::new(bin).exists(); }
    std::env::var("PATH").unwrap_or_default().split(':').any(|d| std::path::Path::new(d).join(bin).exists())
}

pub fn dpkg_installed(pkg: &str) -> bool {
    std::process::Command::new("dpkg-query").args(["-W", "-f=${Status}", pkg]).output()
        .map(|o| String::from_utf8_lossy(&o.stdout).contains("install ok installed")).unwrap_or(false)
}

pub fn flatpak_installed(id: &str) -> bool {
    std::process::Command::new("flatpak").args(["info", id]).stdout(std::process::Stdio::null()).stderr(std::process::Stdio::null())
        .status().map(|s| s.success()).unwrap_or(false)
}

/// 起動コマンド
pub fn launch_argv(a: &App) -> Option<Vec<String>> {
    if let Some(e) = &a.exec { return Some(e.split_whitespace().map(String::from).collect()); }
    if let Some(id) = &a.flatpak { return Some(vec!["flatpak".into(), "run".into(), id.clone()]); }
    a.url.as_ref().map(|u| vec!["xdg-open".into(), u.clone()])
}

#[cfg(test)]
mod tests {
    use super::*;
    fn cat() -> Catalog {
        serde_json::from_str(include_str!("../../../data/catalog.json")).unwrap()
    }
    #[test]
    fn finds_by_alias() {
        let c = cat();
        assert_eq!(find(&c, "ミューズスコア4入れて").unwrap().id, "musescore4");
        assert_eq!(find(&c, "VLCを入れて").unwrap().id, "vlc");
        assert_eq!(find(&c, "vs code を入れて").unwrap().id, "vscode");
        assert!(find(&c, "こんにちは").is_none());
    }
    #[test]
    fn install_commands() {
        let c = cat();
        let v = install_argv(find(&c, "gimp入れて").unwrap()).unwrap();
        assert_eq!(v[..4], ["sudo", "-A", "/usr/lib/ai-linux/root-helper", "apt-install"]);
        let f = install_argv(find(&c, "discord入れて").unwrap()).unwrap();
        assert!(f[2].contains("flatpak install --user") && f[2].ends_with("com.discordapp.Discord"));
        assert!(search(&c, "楽譜").len() >= 2);
    }
}
