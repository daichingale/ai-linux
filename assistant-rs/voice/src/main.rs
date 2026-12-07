//! ai-voice: オフライン音声入力。
//!   ai-voice dictate   … 聞き取った文を、いま使っているアプリへ入力(クリップボード経由の貼り付けで IME と競合しない)
//!   ai-voice command   … 聞き取った文を AI アシスタントに頼む(危険な操作は従来どおり確認ダイアログ、自己改変は拒否)
//! 録音中はもう一度同じホットキーで止まる。話し終わって無音が続くと自動で止まる。録音中は画面上部にマイク表示を出す。
//!   ai-voice --transcribe FILE.wav [--command]   … 端末で文字起こしだけ(検証用)
//!   ai-voice dictate --input FILE.wav            … マイクの代わりに WAV を流す(検証用)
use ai_voice::*;
use gio::prelude::*;
use gtk::prelude::*;
use std::cell::RefCell;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::rc::Rc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;

const APP_ID: &str = "jp.ailinux.Voice";
const CSS: &str = r#"
window.ai-voice { background-color: rgba(28,28,30,0.92); border-radius: 22px; }
window.ai-voice.opaque { background-color: #1c1c1e; border-radius: 0; }
.ai-voice label { color: #f5f5f7; font-size: 12pt; }
.ai-voice .mic { color: #ff453a; font-size: 16pt; }
.ai-voice .mic.dim { color: #ff9f0a; }
.ai-voice .hint { color: #aeaeb2; font-size: 9pt; }
.ai-voice levelbar block.filled { background-color: #30d158; }
.ai-voice button { color: #f5f5f7; background: transparent; border: none; box-shadow: none; }
"#;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Mode { Dictate, Command }

enum Msg {
    Level(f32),
    Recorded(VadEvent, Vec<i16>),
    Text(Result<String, String>),
}

struct Session {
    mode: Mode,
    stop: Arc<AtomicBool>,
    cancel: Arc<AtomicBool>,
    target_win: Option<String>,
    win: gtk::Window,
    mic: gtk::Label,
    text: gtk::Label,
    hint: gtk::Label,
    level: gtk::LevelBar,
}

fn model_dirs() -> Vec<PathBuf> {
    let mut v = Vec::new();
    if let Some(d) = std::env::var_os("AI_VOICE_MODEL_DIR") { v.push(PathBuf::from(d)); }
    v.push(PathBuf::from(DOWNLOAD_DIR));
    v.push(PathBuf::from(BUNDLED_DIR));
    v
}

fn whisper_cli() -> PathBuf {
    std::env::var_os("AI_VOICE_WHISPER").map(PathBuf::from).unwrap_or_else(|| PathBuf::from(WHISPER_CLI))
}

pub fn transcribe(wav: &Path, command: bool) -> Result<String, String> {
    let cfg = load_config();
    let dirs = model_dirs();
    let refs: Vec<&Path> = dirs.iter().map(|p| p.as_path()).collect();
    let (_name, model) = choose_model(&cfg, mem_gb(), &refs).ok_or("音声モデルが見つかりません(アプリとアップデート → モデル)")?;
    let cli = whisper_cli();
    let mut cmd = Command::new(&cli);
    if let Some(dir) = cli.parent() { cmd.env("LD_LIBRARY_PATH", dir); }
    let out = cmd
        .args(["-m"]).arg(&model)
        .args(["-l", "ja", "-t", &threads().to_string(), "-nt", "-np", "-bs", "2", "--prompt", prompt_for(command), "-f"]).arg(wav)
        .stdin(Stdio::null()).stderr(Stdio::piped()).output()
        .map_err(|e| format!("whisper-cli を起動できません: {e}"))?;
    if !out.status.success() {
        let err = String::from_utf8_lossy(&out.stderr);
        return Err(format!("文字起こしに失敗しました: {}", err.lines().last().unwrap_or("")));
    }
    Ok(clean_transcript(&String::from_utf8_lossy(&out.stdout)))
}

fn run_out(argv: &[&str]) -> Option<String> {
    let o = Command::new(argv[0]).args(&argv[1..]).stdin(Stdio::null()).stderr(Stdio::null()).output().ok()?;
    o.status.success().then(|| String::from_utf8_lossy(&o.stdout).trim().to_string())
}

fn spawn_recorder(input: Option<PathBuf>) -> Result<(Box<dyn Read + Send>, Option<std::process::Child>), String> {
    if let Some(path) = input {
        // 検証用: WAV(16kHz/mono/s16)を実時間で流し、最後に 2 秒の無音を足す
        let data = std::fs::read(&path).map_err(|e| e.to_string())?;
        let body = data.get(44..).unwrap_or(&[]).to_vec();
        struct Paced { data: Vec<u8>, pos: usize }
        impl Read for Paced {
            fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
                std::thread::sleep(Duration::from_millis(30));
                let n = buf.len().min(960);
                if self.pos >= self.data.len() { for b in buf[..n].iter_mut() { *b = 0; } return Ok(n); }
                let m = n.min(self.data.len() - self.pos);
                buf[..m].copy_from_slice(&self.data[self.pos..self.pos + m]);
                self.pos += m;
                Ok(m)
            }
        }
        return Ok((Box::new(Paced { data: body, pos: 0 }), None));
    }
    let tries: [&[&str]; 2] = [
        &["parec", "--raw", "--format=s16le", "--rate=16000", "--channels=1", "--latency-msec=30"],
        &["arecord", "-q", "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "raw"],
    ];
    for argv in tries {
        if let Ok(mut child) = Command::new(argv[0]).args(&argv[1..]).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null()).spawn() {
            let out = child.stdout.take().unwrap();
            return Ok((Box::new(out), Some(child)));
        }
    }
    Err("マイクを開けません(parec / arecord)".into())
}

fn record_thread(input: Option<PathBuf>, stop: Arc<AtomicBool>, cancel: Arc<AtomicBool>, tx: glib::Sender<Msg>) {
    std::thread::spawn(move || {
        let (mut reader, mut child) = match spawn_recorder(input) {
            Ok(r) => r,
            Err(e) => { let _ = tx.send(Msg::Text(Err(e))); return; }
        };
        let silence = load_config().silence_sec.unwrap_or(1.4);
        let mut vad = Vad::new(silence);
        let mut samples: Vec<i16> = Vec::with_capacity(16000 * 20);
        let mut buf = [0u8; 960];
        let mut pending: Vec<u8> = Vec::new();
        let mut ev = VadEvent::Continue;
        loop {
            if stop.load(Ordering::SeqCst) || cancel.load(Ordering::SeqCst) { ev = VadEvent::Stop; break; }
            let n = match reader.read(&mut buf) { Ok(0) | Err(_) => break, Ok(n) => n };
            pending.extend_from_slice(&buf[..n]);
            while pending.len() >= 960 {
                let frame: Vec<i16> = pending[..960].chunks_exact(2).map(|c| i16::from_le_bytes([c[0], c[1]])).collect();
                pending.drain(..960);
                let lv = rms(&frame);
                samples.extend_from_slice(&frame);
                let _ = tx.send(Msg::Level(lv));
                ev = vad.push(lv);
                if ev != VadEvent::Continue { break; }
            }
            if ev != VadEvent::Continue { break; }
        }
        if let Some(c) = child.as_mut() { let _ = c.kill(); let _ = c.wait(); }
        if !vad.started && ev == VadEvent::Stop && samples.len() > 16000 / 2 {
            // 手で止めた場合は、判定が始まっていなくても文字起こしする
        } else if !vad.started && ev != VadEvent::Stop {
            ev = VadEvent::NoSpeech;
        }
        let _ = tx.send(Msg::Recorded(ev, samples));
    });
}

fn build_indicator(mode: Mode) -> (gtk::Window, gtk::Label, gtk::Label, gtk::Label, gtk::LevelBar, gtk::Button) {
    let provider = gtk::CssProvider::new();
    let _ = provider.load_from_data(CSS.as_bytes());
    if let Some(screen) = gdk::Screen::default() {
        gtk::StyleContext::add_provider_for_screen(&screen, &provider, gtk::STYLE_PROVIDER_PRIORITY_APPLICATION);
    }
    // Popup(override-redirect)にしてフォーカスを奪わない。入力先のアプリはそのまま前面に残る
    let win = gtk::Window::new(gtk::WindowType::Popup);
    // 合成(コンポジタ)が有効なときだけ半透明の角丸にする。無効だと透明部分が描き直されず文字が重なるので不透明にする
    let composited = gdk::Screen::default().map(|s| s.is_composited()).unwrap_or(false);
    if composited {
        if let Some(v) = gdk::Screen::default().and_then(|s| s.rgba_visual()) { win.set_visual(Some(&v)); }
    }
    win.style_context().add_class("ai-voice");
    if !composited { win.style_context().add_class("opaque"); }
    win.set_keep_above(true);
    win.set_accept_focus(false);
    let hb = gtk::Box::new(gtk::Orientation::Horizontal, 10);
    hb.set_margin_start(18); hb.set_margin_end(10); hb.set_margin_top(10); hb.set_margin_bottom(10);
    let mic = gtk::Label::new(Some("●"));
    mic.style_context().add_class("mic");
    let vb = gtk::Box::new(gtk::Orientation::Vertical, 2);
    let text = gtk::Label::new(Some(match mode { Mode::Dictate => "🎤 聞いています… 話してください", Mode::Command => "🎤 AIに話しかけてください" }));
    text.set_xalign(0.0);
    text.set_max_width_chars(46);
    text.set_ellipsize(pango_ellipsize());
    let hint = gtk::Label::new(Some(match mode {
        Mode::Dictate => "話し終わると自動で入力します(もう一度 Super+V で止める)",
        Mode::Command => "話し終わるとAIに送ります。危険な操作は必ず確認が出ます",
    }));
    hint.style_context().add_class("hint");
    hint.set_xalign(0.0);
    let level = gtk::LevelBar::for_interval(0.0, 1.0);
    level.set_size_request(300, 6);
    vb.pack_start(&text, false, false, 0);
    vb.pack_start(&level, false, false, 2);
    vb.pack_start(&hint, false, false, 0);
    let close = gtk::Button::with_label("✕");
    close.set_tooltip_text(Some("取り消す"));
    hb.pack_start(&mic, false, false, 0);
    hb.pack_start(&vb, true, true, 0);
    hb.pack_start(&close, false, false, 0);
    win.add(&hb);
    win.show_all();
    if let Some(mon) = gdk::Display::default().and_then(|d| d.primary_monitor().or_else(|| d.monitor(0))) {
        let g = mon.workarea();
        let (w, _) = win.size();
        win.move_(g.x() + (g.width() - w.max(420)) / 2, g.y() + 36);
    }
    (win, mic, text, hint, level, close)
}

fn pango_ellipsize() -> pango::EllipsizeMode { pango::EllipsizeMode::End }

fn deliver_dictation(text: &str, target: Option<&str>) -> Result<(), String> {
    // v1.1: 確認ダイアログ(AI の操作の許可)には口述を入れない
    if let Some(w) = target {
        let name = run_out(&["xdotool", "getwindowname", w]).unwrap_or_default();
        if name.trim() == "確認" || name.contains("パスワード") {
            return Err("確認画面には入力しません".into());
        }
    }
    let old = run_out(&["timeout", "1", "xclip", "-o", "-selection", "clipboard"]);
    let mut child = Command::new("xclip").args(["-selection", "clipboard", "-i"]).stdin(Stdio::piped()).stdout(Stdio::null()).stderr(Stdio::null())
        .spawn().map_err(|e| format!("xclip がありません: {e}"))?;
    if let Some(mut si) = child.stdin.take() { use std::io::Write; let _ = si.write_all(text.as_bytes()); }
    let _ = child.wait();
    let class = target.and_then(|w| run_out(&["xdotool", "getwindowclassname", w])).unwrap_or_default();
    if let Some(w) = target { let _ = Command::new("xdotool").args(["windowactivate", "--sync", w]).status(); }
    std::thread::sleep(Duration::from_millis(120));
    let st = Command::new("xdotool").args(["key", "--clearmodifiers", paste_keys(&class)]).status().map_err(|e| e.to_string())?;
    std::thread::sleep(Duration::from_millis(450));
    // 元のクリップボードを戻す(文字のときだけ)
    if let Some(o) = old.filter(|o| !o.is_empty()) {
        if let Ok(mut c) = Command::new("xclip").args(["-selection", "clipboard", "-i"]).stdin(Stdio::piped()).stdout(Stdio::null()).stderr(Stdio::null()).spawn() {
            if let Some(mut si) = c.stdin.take() { use std::io::Write; let _ = si.write_all(o.as_bytes()); }
            let _ = c.wait();
        }
    }
    if st.success() { Ok(()) } else { Err("貼り付けに失敗しました".into()) }
}

fn send_to_assistant(text: &str) -> Result<(), String> {
    if let Ok(conn) = gio::bus_get_sync(gio::BusType::Session, gio::Cancellable::NONE) {
        let params: Vec<glib::Variant> = vec![text.to_variant()];
        let pd = glib::VariantDict::new(None).end();
        let r = conn.call_sync(Some("jp.ailinux.Assistant"), "/jp/ailinux/Assistant", "org.freedesktop.Application", "ActivateAction",
            Some(&("ask", params, pd).to_variant()), None, gio::DBusCallFlags::NONE, 3000, gio::Cancellable::NONE);
        if r.is_ok() { return Ok(()); }
    }
    Command::new("ai-assistant").args(["--ask", text]).stdin(Stdio::null()).spawn().map(|_| ()).map_err(|e| e.to_string())
}

fn finish_later(app: &gtk::Application, win: &gtk::Window, ms: u64) {
    let app = app.clone();
    let win = win.clone();
    glib::timeout_add_local_once(Duration::from_millis(ms), move || { win.close(); app.quit(); });
}

fn start(app: &gtk::Application, state: &Rc<RefCell<Option<Session>>>, mode: Mode, input: Option<PathBuf>) {
    let target = run_out(&["xdotool", "getactivewindow"]);
    let (win, mic, text, hint, level, close) = build_indicator(mode);
    app.add_window(&win);
    let stop = Arc::new(AtomicBool::new(false));
    let cancel = Arc::new(AtomicBool::new(false));
    {
        let cancel = cancel.clone();
        let app = app.clone();
        let win = win.clone();
        close.connect_clicked(move |_| { cancel.store(true, Ordering::SeqCst); win.close(); app.quit(); });
    }
    // 録音中の赤い点を点滅させる
    {
        let mic = mic.clone();
        let st = state.clone();
        glib::timeout_add_local(Duration::from_millis(500), move || {
            let rec = st.borrow().as_ref().map(|s| !s.stop.load(Ordering::SeqCst)).unwrap_or(false);
            if !rec { return glib::ControlFlow::Break; }
            mic.set_opacity(if mic.opacity() > 0.6 { 0.35 } else { 1.0 });
            glib::ControlFlow::Continue
        });
    }
    #[allow(deprecated)]
    let (tx, rx) = glib::MainContext::channel::<Msg>(glib::Priority::DEFAULT);
    record_thread(input, stop.clone(), cancel.clone(), tx.clone());
    *state.borrow_mut() = Some(Session { mode, stop: stop.clone(), cancel: cancel.clone(), target_win: target, win: win.clone(), mic, text, hint, level });
    let st = state.clone();
    let app_c = app.clone();
    rx.attach(None, move |msg| {
        let guard = st.borrow();
        let Some(s) = guard.as_ref() else { return glib::ControlFlow::Break };
        if s.cancel.load(Ordering::SeqCst) { return glib::ControlFlow::Break; }
        match msg {
            Msg::Level(lv) => s.level.set_value(((lv / 6000.0) as f64).clamp(0.0, 1.0)),
            Msg::Recorded(ev, samples) => {
                s.stop.store(true, Ordering::SeqCst);
                s.mic.set_opacity(1.0);
                if ev == VadEvent::NoSpeech {
                    s.text.set_text("声が聞き取れませんでした");
                    s.hint.set_text("マイクの音量やミュートを確認してください");
                    finish_later(&app_c, &s.win, 2200);
                    return glib::ControlFlow::Continue;
                }
                s.mic.set_text("…");
                s.mic.style_context().add_class("dim");
                s.text.set_text("文字にしています…(この PC の中だけで処理)");
                s.level.set_value(0.0);
                let tx = tx.clone();
                let command = s.mode == Mode::Command;
                std::thread::spawn(move || {
                    let dir = std::env::var_os("XDG_RUNTIME_DIR").map(PathBuf::from).unwrap_or_else(std::env::temp_dir);
                    let wav = dir.join(format!("ai-voice-{}.wav", std::process::id()));
                    let r = std::fs::write(&wav, wav_bytes(&samples, 16000)).map_err(|e| e.to_string()).and_then(|_| transcribe(&wav, command));
                    let _ = std::fs::remove_file(&wav);
                    let _ = tx.send(Msg::Text(r));
                });
            }
            Msg::Text(Ok(t)) if t.is_empty() => {
                s.text.set_text("言葉を聞き取れませんでした");
                finish_later(&app_c, &s.win, 1800);
            }
            Msg::Text(Ok(t)) => {
                s.mic.set_text("✓");
                s.text.set_text(&t);
                let r = match s.mode {
                    Mode::Dictate => { s.hint.set_text("入力しました"); s.win.hide(); deliver_dictation(&t, s.target_win.as_deref()) }
                    Mode::Command => { s.hint.set_text("AIアシスタントに送りました"); send_to_assistant(&t) }
                };
                if let Err(e) = r { s.win.show(); s.hint.set_text(&e); }
                println!("{t}");
                finish_later(&app_c, &s.win, if s.mode == Mode::Dictate { 300 } else { 1500 });
            }
            Msg::Text(Err(e)) => {
                s.mic.set_text("!");
                s.text.set_text(&e);
                eprintln!("{e}");
                finish_later(&app_c, &s.win, 3500);
            }
        }
        glib::ControlFlow::Continue
    });
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.first().map(|s| s.as_str()) == Some("--transcribe") {
        let Some(f) = args.get(1) else { eprintln!("--transcribe FILE.wav"); std::process::exit(2) };
        match transcribe(Path::new(f), args.iter().any(|a| a == "--command")) {
            Ok(t) => { println!("{t}"); return; }
            Err(e) => { eprintln!("{e}"); std::process::exit(1); }
        }
    }
    if args.first().map(|s| s.as_str()) == Some("--models") {
        let dirs = model_dirs();
        let refs: Vec<&Path> = dirs.iter().map(|p| p.as_path()).collect();
        let mg = mem_gb();
        println!("メモリ {mg}GB / おすすめ: {}", recommended_model(mg).name);
        println!("使用中: {:?}", choose_model(&load_config(), mg, &refs).map(|x| x.0));
        for m in MODELS { println!("{}\t{}\t{}", m.name, m.label, if model_path_in(&refs, m.name).is_some() { "導入済み" } else { "未導入" }); }
        return;
    }
    if args.iter().any(|a| a == "-h" || a == "--help") {
        eprintln!("ai-voice dictate|command [--input FILE.wav] / --transcribe FILE.wav [--command] / --models");
        return;
    }
    let app = gtk::Application::builder().application_id(APP_ID).flags(gio::ApplicationFlags::HANDLES_COMMAND_LINE).build();
    let state: Rc<RefCell<Option<Session>>> = Rc::new(RefCell::new(None));
    app.connect_command_line(move |app, cl| {
        let argv: Vec<String> = cl.arguments().iter().skip(1).map(|a| a.to_string_lossy().to_string()).collect();
        let mode = if argv.iter().any(|a| a == "command") { Mode::Command } else { Mode::Dictate };
        let input = argv.iter().position(|a| a == "--input").and_then(|i| argv.get(i + 1)).map(PathBuf::from);
        let running = state.borrow().as_ref().map(|s| !s.stop.load(Ordering::SeqCst));
        match running {
            Some(true) => { if let Some(s) = state.borrow().as_ref() { s.stop.store(true, Ordering::SeqCst); } }
            Some(false) => {}
            None => {
                let hold = app.hold();
                start(app, &state, mode, input);
                std::mem::forget(hold);
            }
        }
        0
    });
    let code: i32 = app.run_with_args(&std::env::args().collect::<Vec<_>>()).into();
    std::process::exit(code);
}
