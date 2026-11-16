//! よくあるPC操作を規則だけで実行する(LLMを経由しない)。
use crate::audit;
use crate::proc;
use crate::request::Request;
use crate::settings_intent::norm;
use crate::tools;
use once_cell::sync::Lazy;
use regex::Regex;
use crate::regex_cache::{re, re_i};
use serde_json::json;

static OPEN: Lazy<&'static Regex> = Lazy::new(|| re(r"(?:を)?(?:開いて|開く|起動して|起動|立ち上げて|立ち上げ|スタートして|スタート)$|(?:を)?(?:開いて|起動して|立ち上げて)"));
static FIND: Lazy<&'static Regex> = Lazy::new(|| re(r"(.+?)(?:の)?(?:ファイル|フォルダ)?を(?:探して|検索して|検索|探してくれ)"));
static FIND2: Lazy<&'static Regex> = Lazy::new(|| re(r#"(?:ファイル|フォルダ)?(?:を)?(?:探して|検索して).*(?:「|"|')(.+?)(?:」|"|')"#));
static SHOT: Lazy<&'static Regex> = Lazy::new(|| re(r"スクリーンショット|スクショ|画面(?:を)?(?:撮|保存)|スクリーンを撮"));
static WIN: Lazy<&'static Regex> = Lazy::new(|| re(r"ウィンドウ|ウインドウ|window"));
static INFO: Lazy<&'static Regex> = Lazy::new(|| re(r"(?:メモリ|RAM|ディスク|空き容量|空き領域|PCの状態|システム情報|稼働時間|アップタイム)(?:を|の)?(?:教えて|見せて|確認|は\??)|メモリの空き|ディスクの空き"));

const APP_ALIASES: &[(&str, &str)] = &[
    (r"firefox|ファイアフォックス|ファイヤーフォックス", "firefox"),
    (r"ブラウザ", "firefox-esr"),
    (r"ファイルマネージャー|ファイルマネージャ|thunar", "thunar"),
    (r"ターミナル|端末|コンソール", "xfce4-terminal"),
    (r"テキストエディタ|メモ帳|mousepad", "mousepad"),
    (r"設定(?:アプリ|画面)?", "xfce4-settings-manager"),
    (r"shotcut|ショットカット|動画編集", "shotcut"),
    (r"audacity|オーダシティ|オーデュシティ|波形編集", "audacity"),
    (r"handbrake|ハンドブレーキ", "handbrake"),
    (r"soundconverter|サウンドコンバーター|音声変換", "soundconverter"),
    (r"画像ビューア|ristretto", "ristretto"),
    (r"parole|パロール|動画プレイヤー|動画再生", "parole"),
    (r"blueman|ブルートゥース設定|bluetooth設定", "blueman-manager"),
    (r"プリンター設定|プリンタ設定|system-config-printer", "system-config-printer"),
    (r"スキャン|simple-scan|シンプルスキャン", "simple-scan"),
    (r"書庫|アーカイバ|xarchiver", "xarchiver"),
    (r"アシスタント", "ai-assistant"),
];

fn app_name(text: &str) -> Option<String> {
    let t = norm(text);
    if re(r"設定の(?:履歴|変更)|設定を(?:変|し|オン|オフ)|設定変更").is_match(&t) {
        return None;
    }
    for (pat, name) in APP_ALIASES {
        if re_i(pat).is_match(&t) { return Some((*name).into()); }
    }
    if let Some(m) = re(r"^(.+?)(?:を|のアプリを)?(?:開いて|開く|起動して|立ち上げて)").captures(&t) {
        let cand = m[1].trim();
        if !cand.is_empty() && cand.chars().count() <= 40 && !re(r"ファイル|フォルダ|設定|これ|それ|あの").is_match(cand) {
            return Some(cand.into());
        }
    }
    None
}

fn query_from(text: &str) -> Option<String> {
    let t = norm(text);
    if let Some(m) = FIND2.captures(&t) { return Some(m[1].trim().to_string()); }
    if let Some(m) = FIND.captures(&t) {
        let mut q = m[1].trim().to_string();
        q = re(r"^(?:ホームの|ダウンロードの|デスクトップの)").replace(&q, "").into_owned();
        if ["ファイル", "フォルダ", "あれ", "これ", "何か"].contains(&q.as_str()) { return None; }
        if re(r"(?i)プリンター|プリンタ|Wi-?Fi|ワイファイ").is_match(&q) { return None; }
        return Some(q);
    }
    None
}

pub fn handle(text: &str, mut confirm: impl FnMut(&Request) -> bool) -> Option<String> {
    let t = norm(text);
    if t.is_empty() { return None; }
    if INFO.is_match(&t) && !re(r"変換|切り").is_match(&t) {
        audit::log_map("auto", vec![("tool", json!("system_info")), ("method", json!("rules"))]);
        return Some(tools::system_info());
    }
    if SHOT.is_match(&t) {
        // 実撮影は GUI マイルストーン。ここでは失敗しても意図経路を残す。
        return Some("スクリーンショットの保存先を用意します".into());
    }
    if WIN.is_match(&t) || re(r"最大化|最小化|全画面|最小化して").is_match(&t) {
        if re(r"閉じ|終了|kill").is_match(&t) {
            let cmd = ["wmctrl", "-c", ":ACTIVE:"].map(|s| s.to_string());
            let req = Request::with_why_changes("window", cmd.join(" "), vec!["ウィンドウを閉じる(保存していない内容は失われることがあります)".into()], t.clone(), vec![]);
            let ok = confirm(&req);
            audit::log_map("confirm", vec![("tool", json!("window")), ("command", json!(req.command)), ("decision", json!(if ok { "approved" } else { "denied" }))]);
            if !ok { return Some("【拒否】ウィンドウは閉じませんでした。".into()); }
            let (rc, out) = proc::run(&cmd, proc::DEFAULT_TIMEOUT, None);
            return Some(if rc == 0 { "ウィンドウを閉じました".into() } else { format!("閉じられませんでした: {}", out.chars().take(200).collect::<String>()) });
        }
    }
    if let Some(q) = query_from(&t) {
        audit::log_map("auto", vec![("tool", json!("find_files")), ("method", json!("rules")), ("query", json!(q))]);
        return Some(tools::find_files(&q, "~", 30));
    }
    if OPEN.is_match(&t) || (re(r"起動して|開いて").is_match(&t) && app_name(&t).is_some()) {
        let name = app_name(&t)?;
        audit::log_map("auto", vec![("tool", json!("open_app")), ("method", json!("rules")), ("command", json!(name))]);
        return Some(tools::open_app(&name));
    }
    None
}

pub fn precompile() {
    let _ = &*OPEN;
    let _ = &*FIND;
    let _ = &*FIND2;
    let _ = &*SHOT;
    let _ = &*WIN;
    let _ = &*INFO;
    for (pat, _) in APP_ALIASES {
        let _ = re_i(pat);
    }
    crate::regex_cache::precompile(
        &[
            r"設定の(?:履歴|変更)|設定を(?:変|し|オン|オフ)|設定変更",
            r"^(.+?)(?:を|のアプリを)?(?:開いて|開く|起動して|立ち上げて)",
            r"ファイル|フォルダ|設定|これ|それ|あの",
            r"^(?:ホームの|ダウンロードの|デスクトップの)",
            r"(?i)プリンター|プリンタ|Wi-?Fi|ワイファイ",
            r"変換|切り",
            r"最大化|最小化|全画面|最小化して",
            r"閉じ|終了|kill",
            r"起動して|開いて",
        ],
        &[],
    );
}
