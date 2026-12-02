//! 軽量常駐デーモン。jp.ailinux.Assistant を占有し、初回の Activate で
//! GTK 付きの ai-assistant を起動する。以降の開閉はそのプロセスへ転送する。
//! libgtk をリンクしないことで、常駐時の RSS を小さく保つ。
use gio::prelude::*;
use gio::{Application, ApplicationFlags, DBusCallFlags};
use glib::{Variant, VariantDict, VariantTy};
use std::cell::{Cell, RefCell};
use std::path::PathBuf;
use std::process::{Command, Stdio};

const APP_ID: &str = "jp.ailinux.Assistant";
const GUI_ID: &str = "jp.ailinux.Assistant.Gui";
const GUI_PATH: &str = "/jp/ailinux/Assistant/Gui";
const GUI_IFACE: &str = "org.freedesktop.Application";

thread_local! {
    static HOLD: RefCell<Option<gio::ApplicationHoldGuard>> = const { RefCell::new(None) };
    // g_application_run は起動時に必ず activate を一度出す。初回は常駐だけにし、GUI は開かない。
    static IGNORE_FIRST_ACTIVATE: Cell<bool> = const { Cell::new(true) };
}

fn sibling_or(name: &str, fallback: &str) -> PathBuf {
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            let p = dir.join(name);
            if p.exists() {
                return p;
            }
        }
    }
    PathBuf::from(fallback)
}

fn gui_bin() -> PathBuf {
    sibling_or("ai-assistant", "/usr/local/bin/ai-assistant")
}

fn session_bus() -> Option<gio::DBusConnection> {
    gio::bus_get_sync(gio::BusType::Session, gio::Cancellable::NONE).ok()
}

fn name_has_owner(name: &str) -> bool {
    let Some(conn) = session_bus() else {
        return false;
    };
    let Ok(ty) = VariantTy::new("(b)") else {
        return false;
    };
    let Ok(reply) = conn.call_sync(
        Some("org.freedesktop.DBus"),
        "/org/freedesktop/DBus",
        "org.freedesktop.DBus",
        "NameHasOwner",
        Some(&(name,).to_variant()),
        Some(ty),
        DBusCallFlags::NONE,
        800,
        gio::Cancellable::NONE,
    ) else {
        return false;
    };
    reply.child_get::<bool>(0)
}

fn platform_data() -> Variant {
    VariantDict::new(None).end()
}

fn call_gui(method: &str, params: &Variant) -> bool {
    let Some(conn) = session_bus() else {
        return false;
    };
    conn.call_sync(
        Some(GUI_ID),
        GUI_PATH,
        GUI_IFACE,
        method,
        Some(params),
        None,
        DBusCallFlags::NONE,
        2000,
        gio::Cancellable::NONE,
    )
    .is_ok()
}

fn spawn_gui(args: &[&str]) {
    let mut cmd = Command::new(gui_bin());
    cmd.args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    if let Err(e) = cmd.spawn() {
        eprintln!("ai-assistant を起動できません: {e}");
    }
}

fn activate_gui() {
    if name_has_owner(GUI_ID) && call_gui("Activate", &(platform_data(),).to_variant()) {
        return;
    }
    spawn_gui(&[]);
}

fn activate_action(name: &str) {
    if name_has_owner(GUI_ID) {
        let params: Vec<Variant> = Vec::new();
        if call_gui(
            "ActivateAction",
            &(name, params, platform_data()).to_variant(),
        ) {
            return;
        }
    }
    match name {
        "ime" => spawn_gui(&["--ime"]),
        "panel" => spawn_gui(&["--panel"]),
        "setup" => spawn_gui(&["--setup"]),
        _ => spawn_gui(&[]),
    }
}

fn ask_gui(text: &str) {
    if name_has_owner(GUI_ID) {
        let params: Vec<Variant> = vec![text.to_variant()];
        if call_gui("ActivateAction", &("ask", params, platform_data()).to_variant()) {
            return;
        }
    }
    spawn_gui(&["--ask", text]);
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.iter().any(|a| a == "--help" || a == "-h") {
        eprintln!(
            "ai-assistant-daemon: 軽量常駐(D-Bus のみ。窓は初回のホットキーで ai-assistant を起動)"
        );
        return;
    }

    glib::set_prgname(Some("ai-assistant-daemon"));
    let app = Application::builder()
        .application_id(APP_ID)
        .flags(ApplicationFlags::empty())
        .build();

    app.connect_startup(|app| {
        HOLD.with(|h| *h.borrow_mut() = Some(app.hold()));
        for name in ["ime", "panel", "setup"] {
            let action = gio::SimpleAction::new(name, None);
            let name_s = name.to_string();
            action.connect_activate(move |_, _| activate_action(&name_s));
            app.add_action(&action);
        }
        // 音声入力(ai-voice command)から文を受け取り、GUI に渡す
        let ask = gio::SimpleAction::new("ask", Some(VariantTy::STRING));
        ask.connect_activate(|_, p| {
            if let Some(text) = p.and_then(|v| v.str()) { ask_gui(text); }
        });
        app.add_action(&ask);
    });

    app.connect_activate(|_| {
        if IGNORE_FIRST_ACTIVATE.with(|f| f.replace(false)) {
            return;
        }
        activate_gui();
    });

    // 未知の引数で Gio が即終了しないよう、自前の引数は渡さない
    let code: i32 = app.run_with_args(&["ai-assistant-daemon"]).into();
    std::process::exit(code);
}
