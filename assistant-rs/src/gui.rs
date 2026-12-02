//! GTK3 の小さなチャットウィンドウ。Super+Space / D-Bus で開閉する。
use crate::agent::Agent;
use crate::confirm_ui;
use crate::ollama_client;
use crate::request::Request;
use crate::settings_flow;
use gtk::prelude::*;
use gtk::{Application, ApplicationWindow, Orientation};
use std::cell::RefCell;
use std::rc::Rc;
use std::sync::mpsc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;

/// 音声入力から来た頼みごと。返事を読み上げる(設定でオンのとき)目印にする。
static VOICE_PENDING: AtomicBool = AtomicBool::new(false);
static INITIAL_ASK: Mutex<Option<String>> = Mutex::new(None);

pub fn set_initial_ask(text: String) {
    if let Ok(mut g) = INITIAL_ASK.lock() { *g = Some(text); }
}

fn tts_enabled() -> bool {
    let base = std::env::var_os("XDG_CONFIG_HOME").map(std::path::PathBuf::from).unwrap_or_else(|| {
        std::env::var_os("HOME").map(std::path::PathBuf::from).unwrap_or_default().join(".config")
    });
    std::fs::read_to_string(base.join("ai-linux/voice.json")).ok()
        .and_then(|s| serde_json::from_str::<serde_json::Value>(&s).ok())
        .and_then(|v| v.get("tts").and_then(|b| b.as_bool())).unwrap_or(false)
}

fn speak(text: &str) {
    let t: String = text.chars().filter(|c| !matches!(c, '*' | '#' | '`')).take(400).collect();
    if t.trim().is_empty() { return; }
    let _ = std::process::Command::new("/usr/local/bin/ai-linux-say").arg(t).stdin(std::process::Stdio::null()).spawn();
}

pub const APP_ID: &str = "jp.ailinux.Assistant.Gui";

const CSS: &[u8] = br#"
textview, entry { font-size: 11pt; }
entry { border-radius: 10px; min-height: 30px; padding: 2px 10px; }
button { border-radius: 8px; padding: 4px 14px; min-height: 26px; }
textview { padding: 4px; }
scrolledwindow { border-radius: 10px; }
notebook > header { padding: 0 4px; }
notebook > header > tabs > tab { border-radius: 8px; padding: 4px 14px; }
.dim-label { opacity: 0.65; }
"#;

const WELCOME: &str = "「PDFのファイルを探して」「音量を30%にして」「メモリの空きを教えて」など話しかけてください。\n入力支援: Super+J または /変換 /校正 /敬語 /続き\n設定: 「ダークモードにして」「音量を30%に」「元に戻して」\n\n";

enum UiMsg {
    Append { tag: Option<String>, text: String },
    Done,
    Status(String),
    Confirm { req: Request, tx: mpsc::Sender<bool> },
}

struct Widgets {
    win: ApplicationWindow,
    view: gtk::TextView,
    entry: gtk::Entry,
    btn: gtk::Button,
    status: gtk::Label,
    busy: bool,
}

fn apply_css() {
    let Some(screen) = gdk::Screen::default() else { return };
    let provider = gtk::CssProvider::new();
    if provider.load_from_data(CSS).is_err() { return; }
    gtk::StyleContext::add_provider_for_screen(&screen, &provider, gtk::STYLE_PROVIDER_PRIORITY_APPLICATION);
}

fn insert_maybe_tagged(buf: &gtk::TextBuffer, text: &str, tag: Option<&str>) {
    let mut end = buf.end_iter();
    let start_off = end.offset();
    buf.insert(&mut end, text);
    if let Some(tag) = tag {
        let start = buf.iter_at_offset(start_off);
        let end = buf.end_iter();
        buf.apply_tag_by_name(tag, &start, &end);
    }
}

fn append(view: &gtk::TextView, tag: Option<&str>, text: &str) {
    let Some(buf) = view.buffer() else { return };
    insert_maybe_tagged(&buf, text, tag);
    if let Some(mark) = buf.create_mark(None, &buf.end_iter(), false) {
        view.scroll_to_mark(&mark, 0.0, false, 0.0, 0.0);
    }
}

fn build_window(app: &Application, ui_tx: glib::Sender<UiMsg>) -> Widgets {
    apply_css();
    let win = ApplicationWindow::builder()
        .application(app)
        .title("AIアシスタント")
        .default_width(620)
        .default_height(700)
        .icon_name("ai-assistant")
        .build();
    win.connect_delete_event(|w, _| {
        w.hide();
        glib::Propagation::Stop
    });
    win.connect_key_press_event(|w, ev| {
        if ev.keyval() == gdk::keys::constants::Escape {
            w.hide();
            glib::Propagation::Stop
        } else {
            glib::Propagation::Proceed
        }
    });

    let vbox = gtk::Box::new(Orientation::Vertical, 6);
    vbox.set_margin_top(8); vbox.set_margin_bottom(14); vbox.set_margin_start(10); vbox.set_margin_end(10);
    win.add(&vbox);

    let status = gtk::Label::new(None);
    status.set_xalign(0.0);
    vbox.pack_start(&status, false, false, 0);

    let sw = gtk::ScrolledWindow::new(None::<&gtk::Adjustment>, None::<&gtk::Adjustment>);
    sw.set_vexpand(true);
    let view = gtk::TextView::builder()
        .editable(false)
        .wrap_mode(gtk::WrapMode::WordChar)
        .left_margin(10)
        .right_margin(10)
        .top_margin(6)
        .bottom_margin(6)
        .pixels_below_lines(3)
        .pixels_above_lines(1)
        .build();
    if let Some(buf) = view.buffer() {
        if let Some(table) = buf.tag_table() {
            table.add(&gtk::TextTag::builder().name("user").weight(700).foreground("#1a5fb4").build());
            table.add(&gtk::TextTag::builder().name("ai").weight(700).foreground("#26a269").build());
            table.add(&gtk::TextTag::builder().name("tool").foreground("#77767b").scale(0.9).build());
        }
    }
    sw.add(&view);
    vbox.pack_start(&sw, true, true, 0);

    let row = gtk::Box::new(Orientation::Horizontal, 6);
    let entry = gtk::Entry::builder().placeholder_text("AIに頼みたいことを入力して Enter").build();
    let btn = gtk::Button::with_label("送信");
    row.pack_start(&entry, true, true, 0);
    row.pack_start(&btn, false, false, 0);
    let ime = gtk::Button::with_label("入力支援");
    ime.set_tooltip_text(Some("文章の変換・校正・敬語・続き (Super+J)"));
    let app_ime = app.clone();
    ime.connect_clicked(move |_| {
        let _ = gio::prelude::ActionGroupExt::activate_action(&app_ime, "ime", None);
    });
    row.pack_start(&ime, false, false, 0);
    let panel_btn = gtk::Button::with_label("履歴・元に戻す");
    panel_btn.set_tooltip_text(Some("変更履歴と、直前の変更を元に戻す"));
    let app_p = app.clone();
    panel_btn.connect_clicked(move |_| {
        let _ = gio::prelude::ActionGroupExt::activate_action(&app_p, "panel", None);
    });
    row.pack_start(&panel_btn, false, false, 0);
    vbox.pack_start(&row, false, false, 0);

    let hint = gtk::Label::new(Some(
        "危険な操作は実行前に確認します。Esc で閉じます。\n記録: ~/.local/share/ai-assistant/audit.log",
    ));
    hint.set_xalign(0.0);
    hint.set_line_wrap(true);
    hint.set_line_wrap_mode(pango::WrapMode::Char);
    hint.set_max_width_chars(48);
    hint.set_width_chars(48);
    hint.set_margin_top(4);
    hint.set_margin_bottom(6);
    hint.set_selectable(true);
    hint.style_context().add_class("dim-label");
    vbox.pack_start(&hint, false, false, 0);

    append(&view, Some("ai"), "AIアシスタント\n");
    append(&view, None, WELCOME);

    let widgets_tx = ui_tx.clone();
    let entry_c = entry.clone();
    let send = move || {
        let text = entry_c.text().trim().to_string();
        if text.is_empty() { return; }
        entry_c.set_text("");
        let _ = widgets_tx.send(UiMsg::Append { tag: Some("user".into()), text: "あなた: ".into() });
        let _ = widgets_tx.send(UiMsg::Append { tag: None, text: format!("{text}\n") });
        let _ = widgets_tx.send(UiMsg::Append { tag: Some("ai".into()), text: "AI: ".into() });
        let ui_tx = widgets_tx.clone();
        let voice = VOICE_PENDING.swap(false, Ordering::SeqCst);
        std::thread::spawn(move || {
            let reply = std::sync::Arc::new(Mutex::new(String::new()));
            let reply_t = reply.clone();
            let ui_tok = ui_tx.clone();
            let on_token = move |t: &str| {
                if let Ok(mut r) = reply_t.lock() { r.push_str(t); }
                let _ = ui_tok.send(UiMsg::Append { tag: None, text: t.to_string() });
            };
            let ui_tool = ui_tx.clone();
            let on_tool = move |name: &str, args: &serde_json::Value, result: &str| {
                let short = if result.len() < 400 { result.to_string() } else { format!("{} …", result.chars().take(400).collect::<String>()) };
                let _ = ui_tool.send(UiMsg::Append { tag: Some("tool".into()), text: format!("\n[{name}] {args}\n{short}\n") });
                let _ = ui_tool.send(UiMsg::Append { tag: Some("ai".into()), text: "AI: ".into() });
            };
            let ui_conf = ui_tx.clone();
            let confirm = move |req: &Request| {
                let (tx, rx) = mpsc::channel();
                let _ = ui_conf.send(UiMsg::Confirm { req: req.clone(), tx });
                rx.recv().unwrap_or(false)
            };
            let mut agent = Agent::new(confirm, Some(on_token), Some(on_tool), None);
            match agent.ask(&text) {
                Ok(_) => {}
                Err(e) => { let _ = ui_tx.send(UiMsg::Append { tag: None, text: format!("\n[エラー] {e}\n") }); }
            }
            if voice && tts_enabled() {
                if let Ok(r) = reply.lock() { speak(&r); }
            }
            let _ = ui_tx.send(UiMsg::Done);
        });
    };

    let send = std::rc::Rc::new(send);
    {
        let send = send.clone();
        entry.connect_activate(move |_| send());
    }
    {
        let send = send;
        btn.connect_clicked(move |_| send());
    }

    // status in background
    let st_tx = ui_tx;
    std::thread::spawn(move || {
        let msg = match ollama_client::list_models() {
            Ok(models) => {
                let m = ollama_client::default_model();
                if models.iter().any(|x| x == &m || x.starts_with(&format!("{m}:"))) || models.iter().any(|x| x.contains(&m)) {
                    format!("モデル: {m}")
                } else {
                    format!("モデル: {m}  (未取得: ai-linux-model-pull を実行)")
                }
            }
            Err(_) => "Ollama に接続できません (起動中の可能性があります)".into(),
        };
        let _ = st_tx.send(UiMsg::Status(msg));
    });

    Widgets { win, view, entry, btn, status, busy: false }
}

struct AppState {
    win: Option<Widgets>,
    show_on_start: bool,
    hold: Option<gio::ApplicationHoldGuard>,
    panel: Option<gtk::Window>,
    ime: Option<gtk::Window>,
}

pub fn run(show: bool, ime: bool, panel: bool, setup: bool) -> i32 {
    glib::set_prgname(Some("ai-assistant"));
    // GDK の呼び出しは GtkApplication::run のあと(activate 以降)に限る
    let app = Application::builder().application_id(APP_ID).build();
    let state = Rc::new(RefCell::new(AppState {
        win: None, show_on_start: show, hold: None, panel: None, ime: None,
    }));

    app.connect_startup({
        let state = state.clone();
        move |app| {
            state.borrow_mut().hold = Some(app.hold());
            for name in ["ime", "panel", "setup"] {
                let action = gio::SimpleAction::new(name, None);
                let app_c = app.clone();
                let state_c = state.clone();
                let name_s = name.to_string();
                action.connect_activate(move |_, _| handle_action(&app_c, &state_c, &name_s));
                app.add_action(&action);
            }
            let ask = gio::SimpleAction::new("ask", Some(glib::VariantTy::STRING));
            let app_c = app.clone();
            let state_c = state.clone();
            ask.connect_activate(move |_, p| {
                if let Some(t) = p.and_then(|v| v.str()) { ask_from_voice(&app_c, &state_c, t); }
            });
            app.add_action(&ask);
        }
    });

    app.connect_activate({
        let state = state.clone();
        move |app| {
            ensure_window(app, &state);
            let mut st = state.borrow_mut();
            let show_now = st.show_on_start;
            st.show_on_start = true;
            if !show_now { return; }
            if let Some(w) = st.win.as_ref() {
                if w.win.is_visible() && w.win.is_active() {
                    w.win.hide();
                } else {
                    show_win_ref(&w.win, &w.entry);
                }
            }
        }
    });

    if panel {
        let state = state.clone();
        let app_c = app.clone();
        glib::idle_add_local_once(move || { handle_action(&app_c, &state, "panel"); });
    }
    if setup {
        let state = state.clone();
        let app_c = app.clone();
        glib::idle_add_local_once(move || {
            ensure_window(&app_c, &state);
            if let Some(w) = state.borrow().win.as_ref() {
                show_win_ref(&w.win, &w.entry);
                w.entry.set_text("おまかせセットアップ");
                w.entry.emit_activate();
            }
        });
    }
    if let Some(t) = INITIAL_ASK.lock().ok().and_then(|mut g| g.take()) {
        let state = state.clone();
        let app_c = app.clone();
        glib::idle_add_local_once(move || ask_from_voice(&app_c, &state, &t));
    }
    if ime {
        let state = state.clone();
        let app_c = app.clone();
        glib::idle_add_local_once(move || { handle_action(&app_c, &state, "ime"); });
    }

    // 自前の --no-show などを Gio に渡すと未知の引数で常駐が即終了する
    app.run_with_args(&["ai-assistant"]).into()
}

fn ensure_window(app: &Application, state: &Rc<RefCell<AppState>>) {
    if state.borrow().win.is_some() { return; }
    let (ui_tx, ui_rx) = glib::MainContext::channel(glib::Priority::DEFAULT);
    let widgets = build_window(app, ui_tx);
    let view = widgets.view.clone();
    let btn = widgets.btn.clone();
    let entry = widgets.entry.clone();
    let status = widgets.status.clone();
    let state_w = state.clone();
    ui_rx.attach(None, move |msg| {
        match msg {
            UiMsg::Append { tag, text } => append(&view, tag.as_deref(), &text),
            UiMsg::Status(s) => status.set_text(&s),
            UiMsg::Done => {
                append(&view, None, "\n\n");
                btn.set_sensitive(true);
                entry.grab_focus();
                if let Some(w) = state_w.borrow_mut().win.as_mut() { w.busy = false; }
            }
            UiMsg::Confirm { req, tx } => {
                let ok = confirm_ui::confirm_dialog(None, &req);
                let _ = tx.send(ok);
            }
        }
        glib::ControlFlow::Continue
    });
    state.borrow_mut().win = Some(widgets);
}

fn show_win_ref(win: &ApplicationWindow, entry: &gtk::Entry) {
    win.show_all();
    win.present();
    entry.grab_focus();
}

/// 音声で聞き取った文を、入力欄に入れて送る(通常の入力と同じ確認の流れ)。
fn ask_from_voice(app: &Application, state: &Rc<RefCell<AppState>>, text: &str) {
    ensure_window(app, state);
    if let Some(w) = state.borrow().win.as_ref() {
        show_win_ref(&w.win, &w.entry);
        if w.busy { w.entry.set_text(text); return; }
        VOICE_PENDING.store(true, Ordering::SeqCst);
        w.entry.set_text(text);
        w.entry.emit_activate();
    }
}

fn handle_action(app: &Application, state: &Rc<RefCell<AppState>>, name: &str) {
    match name {
        "panel" => open_panel(app, state),
        "ime" => open_ime(app, state),
        "setup" => {
            ensure_window(app, state);
            if let Some(w) = state.borrow().win.as_ref() {
                show_win_ref(&w.win, &w.entry);
                w.entry.set_text("おまかせセットアップ");
                w.entry.emit_activate();
            }
        }
        _ => {}
    }
}

fn open_panel(_app: &Application, state: &Rc<RefCell<AppState>>) {
    if let Some(p) = state.borrow().panel.as_ref() {
        p.present();
        return;
    }
    let win = gtk::Window::new(gtk::WindowType::Toplevel);
    win.set_title("変更履歴");
    win.set_default_size(480, 420);
    win.set_icon_name(Some("ai-assistant"));
    let vbox = gtk::Box::new(Orientation::Vertical, 8);
    vbox.set_margin_top(10); vbox.set_margin_bottom(10); vbox.set_margin_start(10); vbox.set_margin_end(10);
    win.add(&vbox);
    let sw = gtk::ScrolledWindow::new(None::<&gtk::Adjustment>, None::<&gtk::Adjustment>);
    sw.set_vexpand(true);
    let view = gtk::TextView::builder().editable(false).wrap_mode(gtk::WrapMode::WordChar).build();
    sw.add(&view);
    vbox.pack_start(&sw, true, true, 0);
    let fill = Rc::new({
        let view = view.clone();
        move || {
            let text = settings_flow::history_text(20);
            if let Some(buf) = view.buffer() { buf.set_text(&text); }
        }
    });
    fill();
    let row = gtk::Box::new(Orientation::Horizontal, 8);
    let undo = gtk::Button::with_label("直前の変更を元に戻す");
    let fill2 = fill.clone();
    undo.connect_clicked(move |_| {
        // メインスレッドなので confirm_from_thread (invoke+recv) は使わない
        let msg = settings_flow::undo_last(|req| confirm_ui::confirm_dialog(None, req));
        let dlg = gtk::MessageDialog::new(None::<&gtk::Window>, gtk::DialogFlags::MODAL, gtk::MessageType::Info, gtk::ButtonsType::Ok, &msg);
        dlg.run();
        dlg.hide();
        fill2();
    });
    row.pack_start(&undo, false, false, 0);
    vbox.pack_start(&row, false, false, 0);
    let note = gtk::Label::new(Some("提案・診断・OS進化のサンドボックスは、常駐しない付属ツールとして残しています。"));
    note.set_line_wrap(true);
    note.set_xalign(0.0);
    note.style_context().add_class("dim-label");
    vbox.pack_start(&note, false, false, 0);
    win.connect_delete_event(|w, _| { w.hide(); glib::Propagation::Stop });
    win.show_all();
    state.borrow_mut().panel = Some(win);
}

fn open_ime(_app: &Application, state: &Rc<RefCell<AppState>>) {
    if let Some(p) = state.borrow().ime.as_ref() {
        if p.is_visible() && p.is_active() { p.hide(); return; }
        p.present();
        return;
    }
    let win = gtk::Window::new(gtk::WindowType::Toplevel);
    win.set_title("入力支援");
    win.set_default_size(440, 280);
    win.set_icon_name(Some("ai-assistant"));
    let vbox = gtk::Box::new(Orientation::Vertical, 8);
    vbox.set_margin_top(10); vbox.set_margin_bottom(10); vbox.set_margin_start(10); vbox.set_margin_end(10);
    win.add(&vbox);
    let entry = gtk::Entry::builder().placeholder_text("変換・校正したい文(日本語入力は fcitx5)").build();
    // prefill selection
    if let Some(sel) = read_selection() { entry.set_text(&sel); }
    vbox.pack_start(&entry, false, false, 0);
    let modes = gtk::Box::new(Orientation::Horizontal, 6);
    let out = gtk::TextView::builder().editable(false).wrap_mode(gtk::WrapMode::WordChar).build();
    let sw = gtk::ScrolledWindow::new(None::<&gtk::Adjustment>, None::<&gtk::Adjustment>);
    sw.set_vexpand(true);
    sw.add(&out);
    let (ime_tx, ime_rx) = glib::MainContext::channel(glib::Priority::DEFAULT);
    {
        let out = out.clone();
        ime_rx.attach(None, move |res: String| {
            if let Some(buf) = out.buffer() { buf.set_text(&res); }
            glib::ControlFlow::Continue
        });
    }
    for (label, mode) in [("変換", "convert"), ("校正", "fix"), ("敬語", "polite"), ("続き", "continue")] {
        let b = gtk::Button::with_label(label);
        let entry = entry.clone();
        let ime_tx = ime_tx.clone();
        let mode = mode.to_string();
        b.connect_clicked(move |_| {
            let text = entry.text().to_string();
            if text.trim().is_empty() { return; }
            let _ = ime_tx.send("考えています…".into());
            let ime_tx = ime_tx.clone();
            let mode = mode.clone();
            std::thread::spawn(move || {
                let res = ime_suggest(&mode, &text);
                let _ = ime_tx.send(res);
            });
        });
        modes.pack_start(&b, false, false, 0);
    }
    vbox.pack_start(&modes, false, false, 0);
    vbox.pack_start(&sw, true, true, 0);
    let hint = gtk::Label::new(Some("候補は選択して Ctrl+C でコピーできます。入力は fcitx5 が使えます。"));
    hint.set_xalign(0.0);
    hint.style_context().add_class("dim-label");
    vbox.pack_start(&hint, false, false, 0);
    win.connect_delete_event(|w, _| { w.hide(); glib::Propagation::Stop });
    win.show_all();
    entry.grab_focus();
    state.borrow_mut().ime = Some(win);
}

fn read_selection() -> Option<String> {
    let out = std::process::Command::new("xclip").args(["-o", "-selection", "primary"]).output().ok()?;
    let s = String::from_utf8_lossy(&out.stdout).trim().to_string();
    if s.is_empty() { None } else { Some(s) }
}

fn ime_suggest(mode: &str, text: &str) -> String {
    let sys = match mode {
        "convert" => "あなたは日本語入力の変換エンジンです。入力されたひらがなを、文脈に合う正しい漢字かな交じり文に直します。変換した文だけを1行で出力し、説明は書きません。",
        "fix" => "あなたは日本語の校正者です。誤字・脱字・同音異義語の誤変換・助詞の誤りだけを直します。直した文だけを1行で出力します。",
        "polite" => "文を意味を変えずに丁寧な言葉に書き直します。1行目は丁寧語、2行目はビジネス敬語、3行目はビジネスメール向け。説明や番号は書きません。",
        _ => "文の続きを自然に、1行に1つ、3通り出力します。元の文は繰り返さず、説明は書きません。",
    };
    let msgs = vec![
        serde_json::json!({"role":"system","content": sys}),
        serde_json::json!({"role":"user","content": format!("入力: {text}")}),
    ];
    match ollama_client::chat_stream(&msgs, None, None, None, Some(serde_json::json!({"num_predict": 80, "temperature": 0.2})), None) {
        Ok((c, _)) => c,
        Err(e) => format!("[エラー] {e}"),
    }
}
