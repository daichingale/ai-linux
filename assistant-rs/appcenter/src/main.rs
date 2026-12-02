//! ai-appcenter: 「アプリとアップデート」。
//!   アプリ   … カタログ(同梱 / apt / Flathub / 自作アプリ)を検索し、確認のうえワンクリックで入れる・開く
//!   アップデート … 背景でダウンロード済みの更新を確認つきで適用(更新前スナップショット・再起動後の自己チェック・自動で戻す)、
//!                 直前の apt 操作の取り消し、スナップショットへ戻す
//!   モデル   … 音声(whisper)と AI(Ollama)のモデル、返事の読み上げ
//!   AI入りLinux … 公開の更新チャネルから署名つきの部品を取得し、確認のうえ入れ替える(前の版へ戻せる)
//! オプション: --tab updates|models|system / --notify(タイマー用: 更新があれば通知)
use ai_assistant::confirm_ui::confirm_dialog;
use ai_assistant::Request;
use ai_linux_tools::catalog::{self, App};
use gtk::prelude::*;
use std::path::PathBuf;
use std::process::{Command, Stdio};

const APP_ID: &str = "jp.ailinux.AppCenter";
const HELPER: &str = "/usr/lib/ai-linux/root-helper";
const STATUS: &str = "/var/cache/ai-linux/updates/status.json";
const CHANNEL_CONF: &str = "/etc/ai-linux/update-channel.conf";
const COMPONENTS: &str = "/usr/share/ai-linux/components.json";
const KEYRING: &str = "/usr/share/keyrings/ai-linux-release.gpg";
const CSS: &str = r#"
.appname { font-weight: bold; font-size: 11.5pt; }
.dim { color: alpha(currentColor, 0.65); font-size: 9.5pt; }
.badge { background: #e8f2ff; color: #0a5bd3; border-radius: 8px; padding: 1px 8px; font-size: 9pt; }
.badge.ok { background: #e6f7ea; color: #1b7f3b; }
.header { font-size: 15pt; font-weight: bold; }
"#;

fn run(argv: &[String]) -> (i32, String) {
    match Command::new(&argv[0]).args(&argv[1..]).stdin(Stdio::null()).output() {
        Ok(o) => (o.status.code().unwrap_or(1), format!("{}{}", String::from_utf8_lossy(&o.stdout), if o.status.success() { String::new() } else { String::from_utf8_lossy(&o.stderr).to_string() })),
        Err(e) => (127, e.to_string()),
    }
}

fn helper(args: &[&str]) -> Vec<String> {
    let mut v: Vec<String> = vec!["sudo".into(), "-A".into(), HELPER.into()];
    v.extend(args.iter().map(|s| s.to_string()));
    v
}

fn json_last(out: &str) -> serde_json::Value {
    out.lines().rev().find_map(|l| serde_json::from_str(l).ok()).unwrap_or(serde_json::Value::Null)
}

/// 重い処理を別スレッドで実行し、終わったら主スレッドで done を呼ぶ
fn spawn_job<F: FnOnce((i32, String)) + 'static>(argv: Vec<String>, done: F) {
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || { let _ = tx.send(run(&argv)); });
    let mut done = Some(done);
    glib::timeout_add_local(std::time::Duration::from_millis(150), move || match rx.try_recv() {
        Ok(r) => { if let Some(d) = done.take() { d(r); } glib::ControlFlow::Break }
        Err(std::sync::mpsc::TryRecvError::Empty) => glib::ControlFlow::Continue,
        Err(_) => glib::ControlFlow::Break,
    });
}

fn confirm(title: &str, why: &str, command: &str, reasons: &[&str], explanation: &str) -> bool {
    let mut r = Request::with_why_changes("appcenter", command, reasons.iter().map(|s| s.to_string()).collect(), why, vec![]);
    r.title = title.into();
    r.explanation = explanation.into();
    confirm_dialog(None, &r)
}

fn label(text: &str, class: &str) -> gtk::Label {
    let l = gtk::Label::new(Some(text));
    l.set_xalign(0.0);
    l.set_line_wrap(true);
    if !class.is_empty() { l.style_context().add_class(class); }
    l
}

fn kind_text(a: &App) -> String {
    match a.kind.as_str() {
        "bundled" => "最初から入っています".into(),
        "local" => "自作アプリ(同梱)".into(),
        "web" => "ウェブ版(ネット)".into(),
        "apt" => format!("Debian・約{}MB", a.size_mb),
        "flatpak" => format!("Flathub・約{}MB", a.size_mb),
        k => k.into(),
    }
}

// ---------------- アプリ ----------------
fn app_row(a: &App, status: &gtk::Label) -> gtk::ListBoxRow {
    let row = gtk::ListBoxRow::new();
    let hb = gtk::Box::new(gtk::Orientation::Horizontal, 12);
    hb.set_margin_top(8); hb.set_margin_bottom(8); hb.set_margin_start(12); hb.set_margin_end(12);
    let vb = gtk::Box::new(gtk::Orientation::Vertical, 2);
    let top = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    top.pack_start(&label(&a.name, "appname"), false, false, 0);
    let installed = catalog::is_installed(a);
    let badge = label(&kind_text(a), "badge");
    if installed { badge.style_context().add_class("ok"); }
    top.pack_start(&badge, false, false, 0);
    vb.pack_start(&top, false, false, 0);
    vb.pack_start(&label(&a.desc, ""), false, false, 0);
    if !a.replaces.is_empty() { vb.pack_start(&label(&format!("代わりになるもの: {}", a.replaces), "dim"), false, false, 0); }
    hb.pack_start(&vb, true, true, 0);
    let btn = gtk::Button::with_label(if installed { "開く" } else { "入れる" });
    btn.set_valign(gtk::Align::Center);
    if !installed { btn.style_context().add_class("suggested-action"); }
    let a2 = a.clone();
    let status = status.clone();
    btn.connect_clicked(move |b| {
        if catalog::is_installed(&a2) {
            if let Some(argv) = catalog::launch_argv(&a2) {
                let _ = Command::new(&argv[0]).args(&argv[1..]).stdin(Stdio::null()).spawn();
                status.set_text(&format!("{} を開きました", a2.name));
            }
            return;
        }
        let Some(argv) = catalog::install_argv(&a2) else { return };
        let src = if a2.kind == "flatpak" { "Flathub から(この利用者だけに)" } else { "Debian の公式パッケージから(管理者権限)" };
        if !confirm(&format!("{} を入れますか?", a2.name), &format!("{} を入れる(約{}MB)", a2.name, a2.size_mb), &argv.join(" "),
                    &["パッケージ変更", "ネットワーク"], &format!("{src}ダウンロードして入れます。あとで「アップデート」→「直前の変更を取り消す」で外せます。")) {
            status.set_text("入れるのをやめました");
            return;
        }
        b.set_sensitive(false);
        b.set_label("入れています…");
        status.set_text(&format!("{} を入れています…", a2.name));
        let b2 = b.clone();
        let st = status.clone();
        let name = a2.name.clone();
        spawn_job(argv, move |(rc, out)| {
            b2.set_sensitive(true);
            if rc == 0 { b2.set_label("開く"); st.set_text(&format!("{name} を入れました")); }
            else { b2.set_label("入れる"); st.set_text(&format!("入れられませんでした: {}", out.lines().last().unwrap_or(""))); }
        });
    });
    hb.pack_start(&btn, false, false, 0);
    row.add(&hb);
    row
}

fn apps_page(status: &gtk::Label) -> gtk::Widget {
    let cat = catalog::load(None);
    let vb = gtk::Box::new(gtk::Orientation::Vertical, 6);
    vb.set_margin_start(12); vb.set_margin_end(12); vb.set_margin_top(10);
    let search = gtk::SearchEntry::new();
    search.set_placeholder_text(Some("アプリを探す(例: 楽譜、Word、動画、Photoshop)"));
    let cats = gtk::ComboBoxText::new();
    cats.append(Some(""), "すべて");
    let mut seen: Vec<String> = Vec::new();
    for a in &cat.apps { if !seen.contains(&a.category) { seen.push(a.category.clone()); cats.append(Some(&a.category), &a.category); } }
    cats.set_active_id(Some(""));
    let top = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    top.pack_start(&search, true, true, 0);
    top.pack_start(&cats, false, false, 0);
    vb.pack_start(&top, false, false, 0);
    let list = gtk::ListBox::new();
    list.set_selection_mode(gtk::SelectionMode::None);
    let sw = gtk::ScrolledWindow::new(gtk::Adjustment::NONE, gtk::Adjustment::NONE);
    sw.add(&list);
    vb.pack_start(&sw, true, true, 0);
    let fill = {
        let list = list.clone();
        let status = status.clone();
        let cat = cat.clone();
        move |q: &str, c: &str| {
            for ch in list.children() { list.remove(&ch); }
            for a in catalog::search(&cat, q) {
                if !c.is_empty() && a.category != c { continue; }
                list.add(&app_row(a, &status));
            }
            list.show_all();
        }
    };
    fill("", "");
    let fill = std::rc::Rc::new(fill);
    {
        let fill = fill.clone();
        let cats = cats.clone();
        search.connect_search_changed(move |s| fill(&s.text(), &cats.active_id().map(|x| x.to_string()).unwrap_or_default()));
    }
    {
        let search = search.clone();
        cats.connect_changed(move |c| fill(&search.text(), &c.active_id().map(|x| x.to_string()).unwrap_or_default()));
    }
    vb.upcast()
}

// ---------------- アップデート ----------------
fn read_status() -> serde_json::Value {
    std::fs::read_to_string(STATUS).ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or(serde_json::Value::Null)
}

fn status_summary(st: &serde_json::Value) -> (usize, usize, String) {
    let pk = st["packages"].as_array().map(|a| a.len()).unwrap_or(0);
    let sec = st["packages"].as_array().map(|a| a.iter().filter(|p| p["security"].as_bool() == Some(true)).count()).unwrap_or(0);
    let fp = st["flatpak"].as_array().map(|a| a.len()).unwrap_or(0);
    let checked = st["checked"].as_str().unwrap_or("まだ確認していません");
    let dl = if st["downloaded"].as_bool() == Some(true) { "・ダウンロード済み" } else { "" };
    (pk + fp, sec, format!("最終確認: {checked}  /  システム {pk} 件(うちセキュリティ {sec} 件)・アプリ {fp} 件{dl}"))
}

fn updates_page(status: &gtk::Label) -> gtk::Widget {
    let vb = gtk::Box::new(gtk::Orientation::Vertical, 10);
    vb.set_margin_start(18); vb.set_margin_end(18); vb.set_margin_top(14);
    vb.pack_start(&label("アップデート", "header"), false, false, 0);
    let summary = label("", "");
    let detail = gtk::TextView::new();
    detail.set_editable(false);
    detail.set_monospace(true);
    let sw = gtk::ScrolledWindow::new(gtk::Adjustment::NONE, gtk::Adjustment::NONE);
    sw.set_min_content_height(200);
    sw.add(&detail);
    let refresh = {
        let summary = summary.clone();
        let detail = detail.clone();
        move || {
            let st = read_status();
            let (_, _, text) = status_summary(&st);
            summary.set_text(&text);
            let mut lines = Vec::new();
            for p in st["packages"].as_array().cloned().unwrap_or_default() {
                lines.push(format!("{}{}  {} → {}", if p["security"].as_bool() == Some(true) { "[安全] " } else { "" }, p["name"].as_str().unwrap_or(""), p["current"].as_str().unwrap_or(""), p["new"].as_str().unwrap_or("")));
            }
            for f in st["flatpak"].as_array().cloned().unwrap_or_default() { lines.push(format!("[アプリ] {}", f.as_str().unwrap_or(""))); }
            if lines.is_empty() { lines.push("更新はありません(毎日自動で確認し、見つかったら背景でダウンロードしておきます)".into()); }
            if let Some(b) = detail.buffer() { b.set_text(&lines.join("\n")); }
        }
    };
    refresh();
    let refresh = std::rc::Rc::new(refresh);
    vb.pack_start(&summary, false, false, 0);
    vb.pack_start(&sw, true, true, 0);
    vb.pack_start(&label("適用の前に自動でスナップショットを取り、再起動後の自己チェックで問題があれば更新前に自動で戻します。前のカーネルも残るので、起動メニューの「詳細」からも起動できます。", "dim"), false, false, 0);
    let bb = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    let check = gtk::Button::with_label("今すぐ確認");
    let apply = gtk::Button::with_label("更新する");
    apply.style_context().add_class("suggested-action");
    let undo = gtk::Button::with_label("直前の変更を取り消す");
    let snaps = gtk::Button::with_label("スナップショットへ戻す");
    for b in [&check, &apply, &undo, &snaps] { bb.pack_start(b, false, false, 0); }
    vb.pack_start(&bb, false, false, 6);
    {
        let refresh = refresh.clone();
        let status = status.clone();
        check.connect_clicked(move |b| {
            b.set_sensitive(false);
            status.set_text("更新を確認・ダウンロードしています…");
            let b2 = b.clone(); let r = refresh.clone(); let st = status.clone();
            spawn_job(helper(&["updates-download"]), move |(rc, _)| { b2.set_sensitive(true); r(); st.set_text(if rc == 0 { "確認しました" } else { "確認できませんでした(ネット接続を確認してください)" }); });
        });
    }
    {
        let refresh = refresh.clone();
        let status = status.clone();
        apply.connect_clicked(move |b| {
            let st = read_status();
            let (n, sec, text) = status_summary(&st);
            if n == 0 { status.set_text("適用する更新はありません"); return; }
            if !confirm("更新を適用しますか?", &format!("{n} 件の更新(セキュリティ {sec} 件)"), "root-helper updates-apply", &["管理者権限", "パッケージ変更"],
                        &format!("{text}\n更新前のスナップショットを自動で取ります。")) { return; }
            b.set_sensitive(false);
            status.set_text("更新しています…(電源を切らないでください)");
            let b2 = b.clone(); let r = refresh.clone(); let stl = status.clone();
            spawn_job(helper(&["updates-apply"]), move |(rc, out)| {
                b2.set_sensitive(true); r();
                let j = json_last(&out);
                stl.set_text(&if rc == 0 { format!("{} 件を更新しました{}", j["changed"], if j["reboot_recommended"].as_bool() == Some(true) { "。再起動してください" } else { "" }) } else { "更新に失敗しました。スナップショットへ戻せます".into() });
            });
        });
    }
    {
        let status = status.clone();
        undo.connect_clicked(move |_| {
            let (_, out) = run(&helper(&["apt-undo-plan"]));
            let p = json_last(&out);
            if p["ok"].as_bool() != Some(true) { status.set_text(p["reason"].as_str().unwrap_or("取り消せる操作がありません")); return; }
            let list = |k: &str| p[k].as_array().map(|a| a.iter().filter_map(|x| x.as_str()).collect::<Vec<_>>().join(" ")).unwrap_or_default();
            let ex = format!("日時: {}\n操作: {}\n旧版へ戻す: {}\n外す: {}\n戻せない(キャッシュに無い): {}", p["date"].as_str().unwrap_or(""), p["cmd"].as_str().unwrap_or(""), list("downgrade"), list("remove"), list("missing"));
            if !confirm("直前の変更を取り消しますか?", "直前の apt 操作を取り消す", "root-helper apt-undo", &["管理者権限", "パッケージ変更"], &ex) { return; }
            let st = status.clone();
            status.set_text("取り消しています…");
            spawn_job(helper(&["apt-undo"]), move |(rc, _)| st.set_text(if rc == 0 { "取り消しました" } else { "取り消せませんでした" }));
        });
    }
    {
        let status = status.clone();
        snaps.connect_clicked(move |_| {
            let (_, out) = run(&helper(&["snapshot", "list"]));
            let list = json_last(&out);
            let Some(last) = list.as_array().and_then(|a| a.last()).cloned() else { status.set_text("スナップショットがありません"); return; };
            let sid = last["id"].as_str().unwrap_or("").to_string();
            let (_, pout) = run(&helper(&["snapshot", "plan", &sid]));
            let plan = json_last(&pout);
            let ex = format!("{} 「{}」に戻します。\n外すパッケージ: {}\n戻すパッケージ: {}\n設定ファイル: {}", last["ts"].as_str().unwrap_or(""), last["label"].as_str().unwrap_or(""), plan["packages_to_remove"], plan["packages_to_install"], plan["files"]);
            if !confirm("スナップショットへ戻しますか?", "直近のスナップショットへ戻す", &format!("root-helper snapshot rollback {sid}"), &["管理者権限", "パッケージ変更", "設定ファイルの変更"], &ex) { return; }
            let st = status.clone();
            spawn_job(helper(&["snapshot", "rollback", &sid]), move |(rc, _)| st.set_text(if rc == 0 { "戻しました。再起動してください" } else { "戻せませんでした" }));
        });
    }
    vb.upcast()
}

// ---------------- モデル ----------------
fn models_page(status: &gtk::Label) -> gtk::Widget {
    let vb = gtk::Box::new(gtk::Orientation::Vertical, 8);
    vb.set_margin_start(18); vb.set_margin_end(18); vb.set_margin_top(14);
    let mem = ai_voice::mem_gb();
    vb.pack_start(&label("音声入力のモデル(whisper.cpp、PC の中だけで処理)", "header"), false, false, 0);
    vb.pack_start(&label(&format!("この PC のメモリ: 約{mem}GB。おすすめ: {}", ai_voice::recommended_model(mem).label), "dim"), false, false, 0);
    let dirs = [std::path::Path::new(ai_voice::DOWNLOAD_DIR), std::path::Path::new(ai_voice::BUNDLED_DIR)];
    let cfg = ai_voice::load_config();
    let current = ai_voice::choose_model(&cfg, mem, &dirs).map(|x| x.0).unwrap_or_default();
    for m in ai_voice::MODELS {
        let hb = gtk::Box::new(gtk::Orientation::Horizontal, 10);
        let have = ai_voice::model_path_in(&dirs, m.name).is_some();
        hb.pack_start(&label(&format!("{}{}", m.label, if m.name == current { "  ← 使用中" } else { "" }), ""), true, true, 0);
        let btn = gtk::Button::with_label(if have { "これを使う" } else { "ダウンロード" });
        let name = m.name.to_string();
        let mb = m.bytes / 1_000_000;
        let status = status.clone();
        btn.connect_clicked(move |b| {
            let dirs = [std::path::Path::new(ai_voice::DOWNLOAD_DIR), std::path::Path::new(ai_voice::BUNDLED_DIR)];
            if ai_voice::model_path_in(&dirs, &name).is_some() {
                let mut c = ai_voice::load_config(); c.model = name.clone(); let _ = ai_voice::save_config(&c);
                status.set_text(&format!("音声モデルを {name} にしました")); return;
            }
            if !confirm("音声モデルをダウンロードしますか?", &format!("{name}(約{mb}MB)"), &format!("root-helper whisper-pull {name}"), &["管理者権限", "ネットワーク"],
                        "Hugging Face(ggerganov/whisper.cpp)から取得し、決まった SHA-256 と一致したときだけ使います。") { return; }
            b.set_sensitive(false); b.set_label("ダウンロード中…");
            let b2 = b.clone(); let st = status.clone(); let n = name.clone();
            spawn_job(helper(&["whisper-pull", &name]), move |(rc, out)| {
                b2.set_sensitive(true);
                if rc == 0 { b2.set_label("これを使う"); st.set_text(&format!("{n} を入れました")); } else { b2.set_label("ダウンロード"); st.set_text(&format!("失敗: {}", json_last(&out)["error"].as_str().unwrap_or(""))); }
            });
        });
        hb.pack_start(&btn, false, false, 0);
        vb.pack_start(&hb, false, false, 0);
    }
    let tts = gtk::CheckButton::with_label("AI の返事を声で読み上げる(Open JTalk、声で頼んだときだけ)");
    tts.set_active(cfg.tts);
    tts.connect_toggled(|c| { let mut v = ai_voice::load_config(); v.tts = c.is_active(); let _ = ai_voice::save_config(&v); });
    vb.pack_start(&tts, false, false, 6);
    vb.pack_start(&gtk::Separator::new(gtk::Orientation::Horizontal), false, false, 6);
    vb.pack_start(&label("AI(Ollama)のモデル", "header"), false, false, 0);
    let llms: [(&str, &str, u64); 3] = [("qwen2.5:1.5b", "軽い(メモリ 4〜6GB 向け、約1.0GB)", 0), ("qwen2.5:3b", "標準(同梱、約1.9GB)", 6), ("qwen2.5:7b", "賢い(メモリ 14GB 以上向け、約4.7GB)", 14)];
    for (name, desc, need) in llms {
        let hb = gtk::Box::new(gtk::Orientation::Horizontal, 10);
        let rec = if mem >= need && (need == 14 || (need == 6 && mem < 14) || (need == 0 && mem < 6)) { "  ← おすすめ" } else { "" };
        hb.pack_start(&label(&format!("{name}  {desc}{rec}"), ""), true, true, 0);
        let btn = gtk::Button::with_label("ダウンロード");
        let status = status.clone();
        btn.connect_clicked(move |b| {
            if !confirm("AI モデルをダウンロードしますか?", &format!("{name} を取得"), &format!("ai-linux-model-pull {name}"), &["ネットワーク"], "Ollama の公式配布から取得します。使うモデルはアシスタントの設定で切り替えます。") { return; }
            b.set_sensitive(false);
            let b2 = b.clone(); let st = status.clone();
            spawn_job(vec!["ai-linux-model-pull".into(), name.to_string()], move |(rc, _)| { b2.set_sensitive(true); st.set_text(if rc == 0 { "入れました" } else { "取得できませんでした" }); });
        });
        hb.pack_start(&btn, false, false, 0);
        vb.pack_start(&hb, false, false, 0);
    }
    vb.upcast()
}

// ---------------- AI入りLinux の部品 ----------------
fn channel_url() -> String {
    std::fs::read_to_string(CHANNEL_CONF).ok().and_then(|s| s.lines().find_map(|l| l.strip_prefix("URL=").map(|v| v.trim().trim_matches('"').to_string())))
        .unwrap_or_else(|| "https://github.com/daichingale/ai-linux-updates/releases/latest/download".into())
}

fn installed_version() -> String {
    std::fs::read_to_string(COMPONENTS).ok().and_then(|s| serde_json::from_str::<serde_json::Value>(&s).ok())
        .and_then(|v| v["version"].as_str().map(String::from)).unwrap_or_else(|| "不明".into())
}

/// SHA256SUMS(署名つき)と manifest.json を取って検証する。戻り値: (manifest, 保存先ディレクトリ)
fn fetch_manifest() -> Result<(serde_json::Value, PathBuf), String> {
    let base = channel_url();
    let dir = PathBuf::from(std::env::var("HOME").unwrap_or_else(|_| "/tmp".into())).join(".cache/ai-linux/components");
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    for f in ["SHA256SUMS", "SHA256SUMS.sig", "manifest.json"] {
        let (rc, out) = run(&["curl".into(), "-fsSL".into(), "-o".into(), dir.join(f).to_string_lossy().into(), format!("{base}/{f}")]);
        if rc != 0 { return Err(format!("更新チャネルに接続できません({f}): {}", out.lines().last().unwrap_or(""))); }
    }
    let (rc, _) = run(&["gpgv".into(), "--keyring".into(), KEYRING.into(), dir.join("SHA256SUMS.sig").to_string_lossy().into(), dir.join("SHA256SUMS").to_string_lossy().into()]);
    if rc != 0 { return Err("署名が正しくありません。更新は行いません".into()); }
    let (rc, _) = run(&["sh".into(), "-c".into(), format!("cd '{}' && grep ' manifest.json$' SHA256SUMS | sha256sum -c --status", dir.display())]);
    if rc != 0 { return Err("manifest.json のハッシュが一致しません".into()); }
    let m: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(dir.join("manifest.json")).map_err(|e| e.to_string())?).map_err(|e| e.to_string())?;
    Ok((m, dir))
}

fn system_page(status: &gtk::Label) -> gtk::Widget {
    let vb = gtk::Box::new(gtk::Orientation::Vertical, 8);
    vb.set_margin_start(18); vb.set_margin_end(18); vb.set_margin_top(14);
    vb.pack_start(&label("AI入りLinux の部品(アシスタント・音声入力など)", "header"), false, false, 0);
    vb.pack_start(&label(&format!("いまの版: {}\n更新チャネル: {}", installed_version(), channel_url()), "dim"), false, false, 0);
    vb.pack_start(&label("署名(AI-Linux Release Signing)と SHA-256 が合うときだけ、確認のうえ入れ替えます。入れ替える前の版は保存され、いつでも戻せます。", "dim"), false, false, 0);
    let info = label("", "");
    vb.pack_start(&info, false, false, 4);
    let bb = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    let check = gtk::Button::with_label("新しい版を確認して入れる");
    check.style_context().add_class("suggested-action");
    let back = gtk::Button::with_label("前の版に戻す");
    bb.pack_start(&check, false, false, 0);
    bb.pack_start(&back, false, false, 0);
    vb.pack_start(&bb, false, false, 0);
    {
        let status = status.clone();
        let info = info.clone();
        check.connect_clicked(move |_| {
            let (m, dir) = match fetch_manifest() { Ok(x) => x, Err(e) => { info.set_text(&e); return; } };
            let ver = m["version"].as_str().unwrap_or("").to_string();
            if ver == installed_version() { info.set_text(&format!("最新です({ver})")); return; }
            let bundle = m["bundle"].as_str().unwrap_or("").to_string();
            if bundle.is_empty() || bundle.contains('/') { info.set_text("manifest が不正です"); return; }
            if !confirm("AI入りLinux の部品を更新しますか?", &format!("{} → {ver}", installed_version()), &format!("root-helper component-apply {bundle}"), &["管理者権限", "ネットワーク"],
                        m["notes"].as_str().unwrap_or("")) { return; }
            let base = channel_url();
            let path = dir.join(&bundle);
            let (rc, _) = run(&["curl".into(), "-fsSL".into(), "-o".into(), path.to_string_lossy().into(), format!("{base}/{bundle}")]);
            if rc != 0 { info.set_text("ダウンロードできませんでした"); return; }
            let st = status.clone();
            spawn_job(helper(&["component-apply", &path.to_string_lossy()]), move |(rc, out)| st.set_text(&if rc == 0 { format!("{ver} に更新しました。再ログインで反映されます") } else { format!("更新しませんでした: {}", out.lines().last().unwrap_or("")) }));
        });
    }
    {
        let status = status.clone();
        back.connect_clicked(move |_| {
            if !confirm("前の版に戻しますか?", "部品を前の版に戻す", "root-helper component-rollback", &["管理者権限"], "") { return; }
            let st = status.clone();
            spawn_job(helper(&["component-rollback"]), move |(rc, _)| st.set_text(if rc == 0 { "前の版に戻しました" } else { "戻せませんでした" }));
        });
    }
    vb.upcast()
}

fn notify_if_pending() -> i32 {
    let st = read_status();
    let (n, sec, _) = status_summary(&st);
    if n == 0 { return 0; }
    let stamp = PathBuf::from(std::env::var("XDG_RUNTIME_DIR").unwrap_or_else(|_| "/tmp".into())).join("ai-appcenter-notified");
    let key = format!("{}-{n}", st["checked"].as_str().unwrap_or(""));
    if std::fs::read_to_string(&stamp).ok().as_deref() == Some(key.as_str()) { return 0; }
    let _ = std::fs::write(&stamp, &key);
    let body = format!("{n} 件の更新をダウンロードしてあります(セキュリティ {sec} 件)。適用前に自動でスナップショットを取ります。");
    let out = Command::new("notify-send").args(["-a", "アプリとアップデート", "-i", "system-software-update", "-A", "open=開く", "-w", "更新の準備ができました", &body]).output();
    if let Ok(o) = out { if String::from_utf8_lossy(&o.stdout).trim() == "open" { let _ = Command::new("ai-appcenter").args(["--tab", "updates"]).spawn(); } }
    0
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.iter().any(|a| a == "--notify") { std::process::exit(notify_if_pending()); }
    let tab = args.iter().position(|a| a == "--tab").and_then(|i| args.get(i + 1)).cloned().unwrap_or_default();
    let app = gtk::Application::builder().application_id(APP_ID).build();
    app.connect_activate(move |app| {
        if let Some(w) = app.active_window() { w.present(); return; }
        let provider = gtk::CssProvider::new();
        let _ = provider.load_from_data(CSS.as_bytes());
        if let Some(s) = gtk::gdk::Screen::default() { gtk::StyleContext::add_provider_for_screen(&s, &provider, gtk::STYLE_PROVIDER_PRIORITY_APPLICATION); }
        let win = gtk::ApplicationWindow::new(app);
        win.set_title("アプリとアップデート");
        win.set_default_size(860, 620);
        win.set_icon_name(Some("system-software-install"));
        let vb = gtk::Box::new(gtk::Orientation::Vertical, 0);
        let status = label("", "dim");
        status.set_margin_start(12); status.set_margin_bottom(6); status.set_margin_top(4);
        let nb = gtk::Notebook::new();
        nb.append_page(&apps_page(&status), Some(&gtk::Label::new(Some("アプリ"))));
        let (n, _, _) = status_summary(&read_status());
        nb.append_page(&updates_page(&status), Some(&gtk::Label::new(Some(&if n > 0 { format!("アップデート({n})") } else { "アップデート".into() }))));
        nb.append_page(&models_page(&status), Some(&gtk::Label::new(Some("モデル"))));
        nb.append_page(&system_page(&status), Some(&gtk::Label::new(Some("AI入りLinux"))));
        vb.pack_start(&nb, true, true, 0);
        vb.pack_start(&status, false, false, 0);
        win.add(&vb);
        win.show_all();
        match tab.as_str() { "updates" => nb.set_current_page(Some(1)), "models" => nb.set_current_page(Some(2)), "system" => nb.set_current_page(Some(3)), _ => {} }
    });
    let code: i32 = app.run_with_args(&["ai-appcenter"]).into();
    std::process::exit(code);
}
