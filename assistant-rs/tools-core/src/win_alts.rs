//! Windows アプリ名から Linux 側の代替を引く(組み込み表。LLM を使わない)。
use regex::Regex;
use std::sync::LazyLock;
use unicode_normalization::UnicodeNormalization;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Alt {
    pub name: &'static str,
    pub included: bool,
    pub apt: Option<&'static str>,
    pub flatpak: Option<&'static str>,
    pub note: Option<&'static str>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct WinApp {
    pub id: &'static str,
    pub label: &'static str,
    pub aliases: &'static [&'static str],
    pub alts: &'static [Alt],
}

pub static APPS: &[WinApp] = &[
    WinApp { id: "word", label: "Word", aliases: &["word", "ワード", "winword", "microsoft word", "ms word", "マイクロソフトワード"],
        alts: &[
            Alt { name: "LibreOffice Writer", included: false, apt: Some("libreoffice-writer"), flatpak: Some("org.libreoffice.LibreOffice"), note: None },
            Alt { name: "OnlyOffice", included: false, apt: None, flatpak: Some("org.onlyoffice.desktopeditors"), note: None },
        ]},
    WinApp { id: "excel", label: "Excel", aliases: &["excel", "エクセル", "microsoft excel", "ms excel"],
        alts: &[
            Alt { name: "LibreOffice Calc", included: false, apt: Some("libreoffice-calc"), flatpak: Some("org.libreoffice.LibreOffice"), note: None },
        ]},
    WinApp { id: "powerpoint", label: "PowerPoint", aliases: &["powerpoint", "パワーポイント", "ppt", "pptx"],
        alts: &[
            Alt { name: "LibreOffice Impress", included: false, apt: Some("libreoffice-impress"), flatpak: Some("org.libreoffice.LibreOffice"), note: None },
        ]},
    WinApp { id: "outlook", label: "Outlook", aliases: &["outlook", "アウトルック", "microsoft outlook"],
        alts: &[
            Alt { name: "Thunderbird", included: false, apt: Some("thunderbird"), flatpak: Some("org.mozilla.Thunderbird"), note: None },
        ]},
    WinApp { id: "access", label: "Access", aliases: &["access", "アクセス", "microsoft access"],
        alts: &[
            Alt { name: "LibreOffice Base", included: false, apt: Some("libreoffice-base"), flatpak: Some("org.libreoffice.LibreOffice"), note: Some("複雑な Access データベースはそのままでは開かないことがあります") },
        ]},
    WinApp { id: "publisher", label: "Publisher", aliases: &["publisher", "パブリッシャー"],
        alts: &[
            Alt { name: "Scribus", included: false, apt: Some("scribus"), flatpak: Some("net.scribus.Scribus"), note: None },
            Alt { name: "LibreOffice Draw", included: false, apt: Some("libreoffice-draw"), flatpak: Some("org.libreoffice.LibreOffice"), note: None },
        ]},
    WinApp { id: "paint", label: "ペイント", aliases: &["paint", "ペイント", "mspaint", "ms paint", "ペイント3d"],
        alts: &[
            Alt { name: "Pinta", included: false, apt: Some("pinta"), flatpak: Some("com.github.PintaProject.Pinta"), note: None },
            Alt { name: "GIMP", included: false, apt: Some("gimp"), flatpak: Some("org.gimp.GIMP"), note: None },
        ]},
    WinApp { id: "photoshop", label: "Photoshop", aliases: &["photoshop", "フォトショップ", "adobe photoshop", "adobe ps"],
        alts: &[
            Alt { name: "GIMP", included: false, apt: Some("gimp"), flatpak: Some("org.gimp.GIMP"), note: None },
            Alt { name: "Krita", included: false, apt: Some("krita"), flatpak: Some("org.kde.krita"), note: Some("イラスト寄りの代替") },
        ]},
    WinApp { id: "lightroom", label: "Lightroom", aliases: &["lightroom", "ライトルーム", "adobe lightroom"],
        alts: &[
            Alt { name: "Darktable", included: false, apt: Some("darktable"), flatpak: Some("org.darktable.Darktable"), note: None },
            Alt { name: "RawTherapee", included: false, apt: Some("rawtherapee"), flatpak: Some("com.rawtherapee.RawTherapee"), note: None },
        ]},
    WinApp { id: "illustrator", label: "Illustrator", aliases: &["illustrator", "イラストレーター", "イラレ", "adobe illustrator"],
        alts: &[
            Alt { name: "Inkscape", included: false, apt: Some("inkscape"), flatpak: Some("org.inkscape.Inkscape"), note: None },
        ]},
    WinApp { id: "premiere", label: "Premiere", aliases: &["premiere", "プレミア", "adobe premiere", "premiere pro"],
        alts: &[
            Alt { name: "Shotcut", included: true, apt: None, flatpak: None, note: Some("最初から入っています") },
            Alt { name: "Kdenlive", included: false, apt: Some("kdenlive"), flatpak: Some("org.kde.kdenlive"), note: None },
        ]},
    WinApp { id: "itunes", label: "iTunes", aliases: &["itunes", "アイチューンズ", "アイチューン"],
        alts: &[
            Alt { name: "Rhythmbox", included: false, apt: Some("rhythmbox"), flatpak: None, note: None },
            Alt { name: "Parole", included: true, apt: None, flatpak: None, note: Some("動画・音楽の再生は最初から入っています") },
        ]},
    WinApp { id: "wmp", label: "Windows Media Player", aliases: &["windows media player", "メディアプレーヤー", "メディアプレイヤー", "wmp"],
        alts: &[
            Alt { name: "Parole", included: true, apt: None, flatpak: None, note: Some("最初から入っています") },
            Alt { name: "VLC", included: false, apt: Some("vlc"), flatpak: Some("org.videolan.VLC"), note: None },
        ]},
    WinApp { id: "notepad", label: "メモ帳", aliases: &["notepad", "メモ帳", "ノートパッド"],
        alts: &[
            Alt { name: "Mousepad", included: true, apt: None, flatpak: None, note: Some("最初から入っています") },
        ]},
    WinApp { id: "wordpad", label: "WordPad", aliases: &["wordpad", "ワードパッド"],
        alts: &[
            Alt { name: "Mousepad", included: true, apt: None, flatpak: None, note: Some("最初から入っています") },
            Alt { name: "LibreOffice Writer", included: false, apt: Some("libreoffice-writer"), flatpak: Some("org.libreoffice.LibreOffice"), note: None },
        ]},
    WinApp { id: "explorer", label: "エクスプローラー", aliases: &["explorer", "エクスプローラー", "エクスプローラ", "windows explorer"],
        alts: &[
            Alt { name: "Thunar", included: true, apt: None, flatpak: None, note: Some("最初から入っています") },
        ]},
    WinApp { id: "edge", label: "Edge / Chrome / IE", aliases: &["edge", "microsoft edge", "chrome", "google chrome", "internet explorer", "ie", "クロム"],
        alts: &[
            Alt { name: "Firefox", included: true, apt: None, flatpak: None, note: Some("最初から入っています") },
        ]},
    WinApp { id: "cmd", label: "コマンドプロンプト / PowerShell", aliases: &["cmd", "command prompt", "コマンドプロンプト", "powershell", "パワーシェル"],
        alts: &[
            Alt { name: "Xfce ターミナル", included: true, apt: None, flatpak: None, note: Some("最初から入っています") },
        ]},
    WinApp { id: "discord", label: "Discord", aliases: &["discord", "ディスコード"],
        alts: &[
            Alt { name: "Discord", included: false, apt: None, flatpak: Some("com.discordapp.Discord"), note: None },
        ]},
    WinApp { id: "line", label: "LINE", aliases: &["line", "ライン"],
        alts: &[
            Alt { name: "ブラウザ版 LINE", included: true, apt: None, flatpak: None, note: Some("公式の Linux アプリはありません。Firefox で https://line.me のブラウザ版を使えます") },
        ]},
    WinApp { id: "obs", label: "OBS Studio", aliases: &["obs", "obs studio", "obsスタジオ"],
        alts: &[
            Alt { name: "OBS Studio", included: false, apt: Some("obs-studio"), flatpak: Some("com.obsproject.Studio"), note: None },
        ]},
    WinApp { id: "steam", label: "Steam", aliases: &["steam", "スチーム"],
        alts: &[
            Alt { name: "Steam", included: false, apt: Some("steam-installer"), flatpak: Some("com.valvesoftware.Steam"), note: Some("確認のうえ入れます") },
        ]},
    WinApp { id: "winrar", label: "WinRAR / 7-Zip", aliases: &["winrar", "winzip", "7zip", "7-zip", "7-zip", "圧縮", "解凍ソフト"],
        alts: &[
            Alt { name: "Xarchiver", included: true, apt: None, flatpak: None, note: Some("最初から入っています(zip 対応)") },
        ]},
    WinApp { id: "acrobat", label: "Adobe Acrobat", aliases: &["acrobat", "adobe reader", "adobe acrobat", "アクロバット"],
        alts: &[
            Alt { name: "Firefox", included: true, apt: None, flatpak: None, note: Some("PDF 表示は最初からできます") },
        ]},
    WinApp { id: "teams", label: "Teams", aliases: &["teams", "microsoft teams", "チームズ"],
        alts: &[
            Alt { name: "Teams for Linux", included: false, apt: None, flatpak: Some("com.github.IsmaelMartinez.teams_for_linux"), note: Some("非公式クライアントです。ブラウザ版も使えます") },
        ]},
    WinApp { id: "zoom", label: "Zoom", aliases: &["zoom", "ズーム"],
        alts: &[
            Alt { name: "Zoom", included: false, apt: None, flatpak: Some("us.zoom.Zoom"), note: None },
        ]},
    WinApp { id: "slack", label: "Slack", aliases: &["slack", "スラック"],
        alts: &[
            Alt { name: "Slack", included: false, apt: None, flatpak: Some("com.slack.Slack"), note: None },
        ]},
    WinApp { id: "skype", label: "Skype", aliases: &["skype", "スカイプ"],
        alts: &[
            Alt { name: "Skype", included: false, apt: None, flatpak: Some("com.skype.Client"), note: Some("サービス終了の案内が出ていることがあります。他の通話アプリも検討してください") },
        ]},
    WinApp { id: "calculator", label: "電卓", aliases: &["calculator", "電卓", "calc"],
        alts: &[
            Alt { name: "Galculator", included: false, apt: Some("galculator"), flatpak: None, note: None },
        ]},
    WinApp { id: "snipping", label: "切り取りツール", aliases: &["snipping tool", "snipping", "切り取りツール", "スクリーンショットツール"],
        alts: &[
            Alt { name: "xfce4-screenshooter", included: true, apt: None, flatpak: None, note: Some("最初から入っています。アシスタントに「スクリーンショットを撮って」とも頼めます") },
        ]},
    WinApp { id: "taskmgr", label: "タスクマネージャー", aliases: &["task manager", "タスクマネージャー", "タスクマネージャ"],
        alts: &[
            Alt { name: "xfce4-taskmanager", included: false, apt: Some("xfce4-taskmanager"), flatpak: None, note: None },
        ]},
    WinApp { id: "control", label: "コントロールパネル", aliases: &["control panel", "コントロールパネル", "windowsの設定"],
        alts: &[
            Alt { name: "Xfce 設定マネージャー", included: true, apt: None, flatpak: None, note: Some("最初から入っています") },
        ]},
    WinApp { id: "rdp", label: "リモートデスクトップ", aliases: &["remote desktop", "mstsc", "リモートデスクトップ"],
        alts: &[
            Alt { name: "Remmina", included: false, apt: Some("remmina"), flatpak: Some("org.remmina.Remmina"), note: None },
        ]},
    WinApp { id: "onedrive", label: "OneDrive", aliases: &["onedrive", "ワンドライブ", "one drive"],
        alts: &[
            Alt { name: "rclone", included: false, apt: Some("rclone"), flatpak: None, note: Some("公式同期クライアントはありません。ブラウザでも使えます") },
        ]},
    WinApp { id: "dropbox", label: "Dropbox", aliases: &["dropbox", "ドロップボックス"],
        alts: &[
            Alt { name: "Dropbox", included: false, apt: None, flatpak: Some("com.dropbox.Client"), note: None },
        ]},
    WinApp { id: "notepadpp", label: "Notepad++", aliases: &["notepad++", "notepadpp"],
        alts: &[
            Alt { name: "Mousepad", included: true, apt: None, flatpak: None, note: Some("最初から入っています") },
            Alt { name: "VSCodium", included: false, apt: None, flatpak: Some("com.vscodium.codium"), note: None },
        ]},
];

fn norm(s: &str) -> String {
    s.nfkc().collect::<String>().to_lowercase().replace(['　', ' ', '\t'], "")
}

/// 発話から Windows アプリ名を取り出す。見つからなければ None。
pub fn extract_query(text: &str) -> Option<String> {
    let t = text.trim();
    static PATS: LazyLock<Vec<Regex>> = LazyLock::new(|| {
        [
            r"(?i)windows(?:の)?(.+?)の代わり",
            r"(?i)(.+?)の(?:linux)?(?:での)?代わり(?:のアプリ|は|って|を)?",
            r"(?i)(.+?)に相当する(?:アプリ|ソフト)?",
            r"(?i)(.+?)をlinuxで(?:使う|開く|やる)には",
        ]
        .iter()
        .map(|p| Regex::new(p).unwrap())
        .collect()
    });
    for re in PATS.iter() {
        if let Some(c) = re.captures(&t.to_lowercase()) {
            let q = c.get(1).map(|m| m.as_str().trim()).unwrap_or("");
            let q = q.trim_matches('は').trim();
            if q.is_empty() || q.chars().count() > 40 { continue; }
            return Some(q.to_string());
        }
    }
    None
}

pub fn lookup(query: &str) -> Option<&'static WinApp> {
    let q = norm(query);
    if q.is_empty() { return None; }
    let mut best: Option<(&WinApp, usize)> = None;
    for app in APPS {
        for a in app.aliases.iter().chain(std::iter::once(&app.label)) {
            let al = norm(a);
            if al.is_empty() { continue; }
            if q == al {
                return Some(app);
            }
            if q.contains(&al) || al.contains(&q) {
                let score = al.chars().count();
                if best.map(|(_, s)| score > s).unwrap_or(true) {
                    best = Some((app, score));
                }
            }
        }
    }
    best.map(|(a, _)| a)
}

/// 確認してから入れるときのコマンド(apt を優先。無ければ Flatpak)。
pub fn install_command(alt: &Alt) -> Option<String> {
    if alt.included { return None; }
    if let Some(p) = alt.apt {
        if p.chars().all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '.') {
            return Some(format!("sudo -A apt-get install -y --no-install-recommends {p}"));
        }
    }
    if let Some(id) = alt.flatpak {
        if Regex::new(r"^[A-Za-z0-9_]+(\.[A-Za-z0-9_-]+){2,}$").unwrap().is_match(id) {
            return Some(format!(
                "flatpak remote-add --user --if-not-exists flathub /usr/share/ai-linux/flathub.flatpakrepo && flatpak install --user -y --noninteractive flathub {id}"
            ));
        }
    }
    None
}

pub fn format_answer(app: &WinApp) -> String {
    let mut lines = vec![format!("Windows の {} の代わりとして、次が使えます。", app.label)];
    for (i, a) in app.alts.iter().enumerate() {
        let mut bits = vec![a.name.to_string()];
        if a.included {
            bits.push("最初から入っています".into());
        } else if a.apt.is_some() && a.flatpak.is_some() {
            bits.push(format!("apt: {} / Flatpak: {}", a.apt.unwrap(), a.flatpak.unwrap()));
        } else if let Some(p) = a.apt {
            bits.push(format!("apt: {p}"));
        } else if let Some(p) = a.flatpak {
            bits.push(format!("Flatpak: {p}"));
        }
        if let Some(n) = a.note { bits.push(n.to_string()); }
        lines.push(format!("{}. {}", i + 1, bits.join(" — ")));
    }
    if app.alts.iter().any(|a| !a.included && install_command(a).is_some()) {
        lines.push("入れてほしければ「入れて」と添えてください。確認ダイアログのあとでインストールします。".into());
    }
    lines.join("\n")
}

/// 「入れて」などが含まれるか。
pub fn wants_install(text: &str) -> bool {
    Regex::new(r"入れて|インストール|導入して|入れてくれ").unwrap().is_match(text)
}

/// 最初の「まだ入っていない」代替を返す。
pub fn primary_installable(app: &WinApp) -> Option<&'static Alt> {
    app.alts.iter().find(|a| !a.included && install_command(a).is_some())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn word_and_photoshop() {
        assert_eq!(lookup("Word").unwrap().id, "word");
        assert_eq!(lookup("windowsのエクセル").unwrap().id, "excel");
        assert_eq!(lookup("Photoshop").unwrap().id, "photoshop");
        assert_eq!(lookup("ディスコード").unwrap().id, "discord");
        assert_eq!(lookup("OBS").unwrap().id, "obs");
        assert_eq!(lookup("ライン").unwrap().id, "line");
        assert!(lookup("Word").unwrap().alts[0].apt.unwrap().contains("libreoffice-writer"));
    }
    #[test]
    fn extract_patterns() {
        assert_eq!(extract_query("WindowsのWordの代わりは？").unwrap().to_lowercase().contains("word"), true);
        assert!(extract_query("Excelの代わりのアプリは？").is_some());
        assert!(lookup(&extract_query("WindowsのPhotoshopの代わりを入れて").unwrap()).unwrap().id == "photoshop");
    }
    #[test]
    fn included_apps_have_no_install() {
        let a = lookup("メモ帳").unwrap();
        assert!(a.alts[0].included);
        assert!(install_command(&a.alts[0]).is_none());
    }
}
