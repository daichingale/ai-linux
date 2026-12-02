//! よくあるPC操作を規則だけで実行する(LLMを経由しない)。
use crate::audit;
use crate::proc;
use crate::request::Request;
use crate::settings_intent::norm;
use crate::tools;
use ai_linux_tools::{backup, catalog, filesearch, win_alts};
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
    if let Some(msg) = handle_catalog_install(&t, &mut confirm) { return Some(msg); }
    if let Some(msg) = handle_win_alts(&t, &mut confirm) { return Some(msg); }
    if let Some(msg) = handle_content_search(&t) { return Some(msg); }
    if let Some(msg) = handle_backup(&t, &mut confirm) { return Some(msg); }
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


/// 「〇〇入れて」: アプリとアップデートのカタログにあるアプリを、確認のうえ入れる(規則のみ、LLM を使わない)。
fn handle_catalog_install(t: &str, confirm: &mut impl FnMut(&Request) -> bool) -> Option<String> {
    if !win_alts::wants_install(t) || t.contains("代わり") { return None; }
    let cat = catalog::load(None);
    let app = catalog::find(&cat, t)?;
    if catalog::is_installed(app) {
        return Some(format!("{} はもう入っています。アプリメニューか「{}を開いて」で使えます。", app.name, app.name));
    }
    let argv = catalog::install_argv(app)?;
    let cmd = argv.join(" ");
    let size = if app.size_mb > 0 { format!("(約{}MB のダウンロード)", app.size_mb) } else { String::new() };
    let req = Request::with_why_changes("install_app", cmd.clone(), vec!["パッケージ変更".into(), "ネットワーク".into()],
        format!("{} を入れる{size}", app.name), vec![]);
    let ok = confirm(&req);
    audit::log_map("confirm", vec![("tool", json!("install_app")), ("command", json!(cmd)), ("app", json!(app.id)),
        ("decision", json!(if ok { "approved" } else { "denied" }))]);
    if !ok { return Some(format!("【拒否】{} は入れていません。", app.name)); }
    let (rc, out) = proc::run(&argv, 3600.0, None);
    Some(if rc == 0 { format!("{} を入れました。", app.name) } else { format!("{} を入れられませんでした: {}", app.name, out.chars().take(240).collect::<String>()) })
}

fn handle_win_alts(t: &str, confirm: &mut impl FnMut(&Request) -> bool) -> Option<String> {
    let q = win_alts::extract_query(t)
        .or_else(|| if t.contains("代わり") { Some(t.to_string()) } else { None })?;
    let app = win_alts::lookup(&q)?;
    audit::log_map("auto", vec![("tool", json!("win_alts")), ("method", json!("rules")), ("app", json!(app.id))]);
    let mut msg = win_alts::format_answer(app);
    if win_alts::wants_install(t) {
        if let Some(alt) = win_alts::primary_installable(app) {
            if let Some(cmd) = win_alts::install_command(alt) {
                let req = Request::with_why_changes(
                    "install_app",
                    cmd.clone(),
                    vec!["パッケージ変更".into(), "ネットワーク".into()],
                    format!("{} を入れる", alt.name),
                    vec![],
                );
                let ok = confirm(&req);
                audit::log_map("confirm", vec![
                    ("tool", json!("install_app")), ("command", json!(cmd)),
                    ("decision", json!(if ok { "approved" } else { "denied" })),
                ]);
                if !ok {
                    msg.push_str("\n【拒否】インストールは行っていません。");
                } else {
                    let (rc, out) = proc::run(&["bash".into(), "-c".into(), cmd], proc::DEFAULT_TIMEOUT, None);
                    msg.push_str(&format!("\n{}", if rc == 0 { format!("{} を入れました。", alt.name) } else { format!("入れられませんでした: {}", out.chars().take(240).collect::<String>()) }));
                }
            }
        } else {
            msg.push_str("\nこの代替は最初から入っているか、自動では入れられません。");
        }
    }
    Some(msg)
}

fn handle_content_search(t: &str) -> Option<String> {
    if !filesearch::wants_content_search(t) { return None; }
    let q = filesearch::extract_content_query(t)?;
    audit::log_map("auto", vec![("tool", json!("search_content")), ("method", json!("rules")), ("query", json!(q))]);
    match filesearch::query(&q, None, 15) {
        Ok(hits) => Some(filesearch::format_hits(&hits)),
        Err(e) => Some(format!("本文検索に失敗しました: {e}")),
    }
}

fn handle_backup(t: &str, confirm: &mut impl FnMut(&Request) -> bool) -> Option<String> {
    if backup::wants_set_target(t) {
        if let Some(path) = backup::extract_target(t) {
            let req = Request::with_why_changes(
                "backup_target",
                format!("ai-backup set-target {path}"),
                vec!["バックアップ先の設定".into()],
                format!("文書の定期保存先を {path} にします"),
                vec![],
            );
            let ok = confirm(&req);
            audit::log_map("confirm", vec![("tool", json!("backup_target")), ("decision", json!(if ok { "approved" } else { "denied" }))]);
            if !ok { return Some("【拒否】バックアップ先は変えていません。".into()); }
            return Some(match backup::set_target(&path) {
                Ok(c) => format!("バックアップ先を {} にしました。アイドル時に文書を保存します。", c.target),
                Err(e) => e,
            });
        }
        let cands = backup::list_candidate_targets();
        let cur = backup::load_config();
        let mut msg = if cur.target.is_empty() {
            "バックアップ先はまだ決まっていません。外付けUSBや第2パーティションのパスを指定してください。".to_string()
        } else {
            format!("いまのバックアップ先は {} です。", cur.target)
        };
        if !cands.is_empty() {
            msg.push_str("\n見つかりそうな場所:\n");
            msg.push_str(&cands.iter().map(|p| format!("・{p}")).collect::<Vec<_>>().join("\n"));
        }
        return Some(msg);
    }
    if backup::wants_backup(t) && !backup::wants_restore(t) {
        let req = Request::with_why_changes(
            "backup",
            "ai-backup run",
            vec!["文書のバックアップ".into()],
            "ドキュメントなどのコピーを、決めた保存先に追加します。元のファイルは消しません。",
            vec![],
        );
        let ok = confirm(&req);
        audit::log_map("confirm", vec![("tool", json!("backup")), ("decision", json!(if ok { "approved" } else { "denied" }))]);
        if !ok { return Some("【拒否】バックアップは取っていません。".into()); }
        return Some(match backup::run_backup() {
            Ok(s) => format!("保存しました: {}", s.id),
            Err(e) => e,
        });
    }
    if backup::wants_restore(t) {
        let snaps = backup::list_snaps(None);
        let Some(s) = backup::resolve_when(t, &snaps) else {
            return Some("戻せる文書バックアップが見つかりません。先に保存先を決めてバックアップしてください。システムの設定を戻す場合は「システムを以前の状態に戻して」と頼んでください。".into());
        };
        let delete_extra = regex::Regex::new(r"余分(?:なファイル)?(?:も|を)?(?:消|削除)|完全に戻").unwrap().is_match(t);
        let pv = match backup::preview(&s.id, delete_extra) {
            Ok(p) => p,
            Err(e) => return Some(e),
        };
        let preview = backup::format_preview(&pv, delete_extra);
        let mut reasons = vec!["文書の復元".into(), "ファイルの上書き".into()];
        if delete_extra { reasons.push("バックアップに無いファイルの削除".into()); }
        let req = Request::with_why_changes(
            "backup_restore",
            format!("ai-backup restore {}{}", s.id, if delete_extra { " --delete-extra" } else { "" }),
            reasons,
            preview.clone(),
            vec![],
        );
        let ok = confirm(&req);
        audit::log_map("confirm", vec![
            ("tool", json!("backup_restore")), ("snapshot", json!(s.id)),
            ("delete_extra", json!(delete_extra)),
            ("decision", json!(if ok { "approved" } else { "denied" })),
        ]);
        if !ok { return Some("【拒否】ファイルは戻していません。".into()); }
        let mut msg = match backup::restore(&s.id, delete_extra) {
            Ok(m) => m,
            Err(e) => return Some(e),
        };
        msg.push_str("\nシステムのパッケージや設定を戻す操作は、別途確認のうえ「システムを以前の状態に戻して」で行います。この操作では文書コピーだけを戻しました。");
        let _ = preview;
        Some(msg)
    } else {
        None
    }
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
