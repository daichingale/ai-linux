//! 確認ダイアログ(GTK3)。設定変更は「項目: 今 → 変更後」の表を出す。Enter 連打では実行しない。
use crate::request::Request;
use gtk::prelude::*;
use gtk::{ButtonsType, DialogFlags, MessageDialog, MessageType, ResponseType, Window};

fn escape_markup(s: &str) -> String {
    s.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;")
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

pub fn confirm_dialog(parent: Option<&Window>, req: &Request) -> bool {
    let has_diff = !req.diff.is_empty();
    let has_changes = !req.changes.is_empty();
    let title = if !req.title.is_empty() {
        req.title.clone()
    } else if has_changes && req.tool == "change_settings" {
        "設定を変更しますか?".into()
    } else if req.tool == "undo" {
        "元に戻しますか?".into()
    } else {
        "この操作を実行しますか?".into()
    };
    let d = MessageDialog::new(parent, DialogFlags::MODAL, MessageType::Warning, ButtonsType::None, &title);
    d.set_title("確認");
    let why = if req.why.is_empty() { String::new() } else { format!("目的: {}\n", req.why) };
    d.set_secondary_text(Some(&format!("{}種類: {}", why, req.reasons.join(" / "))));
    let area = d.message_area();
    if has_changes {
        let grid = gtk::Grid::new();
        grid.set_column_spacing(14);
        grid.set_row_spacing(6);
        grid.set_margin_top(8);
        grid.set_margin_bottom(4);
        for (c, h) in ["項目", "今", "", "変更後"].iter().enumerate() {
            let lab = gtk::Label::new(Some(h));
            lab.set_xalign(0.0);
            lab.style_context().add_class("dim-label");
            grid.attach(&lab, c as i32, 0, 1, 1);
        }
        for (r, (name, before, after)) in req.changes.iter().enumerate() {
            let r = (r + 1) as i32;
            let n = gtk::Label::new(Some(name)); n.set_xalign(0.0); n.set_line_wrap(true); n.set_max_width_chars(22);
            grid.attach(&n, 0, r, 1, 1);
            let b = gtk::Label::new(Some(before)); b.set_xalign(0.0); b.set_line_wrap(true); b.set_max_width_chars(26);
            grid.attach(&b, 1, r, 1, 1);
            grid.attach(&gtk::Label::new(Some("→")), 2, r, 1, 1);
            let a = gtk::Label::new(None);
            a.set_xalign(0.0); a.set_line_wrap(true); a.set_max_width_chars(30);
            a.set_markup(&format!("<b>{}</b>", escape_markup(after)));
            grid.attach(&a, 3, r, 1, 1);
        }
        if let Some(box_) = area.downcast_ref::<gtk::Box>() {
            box_.pack_start(&grid, false, false, 0);
        }
    }
    if has_diff {
        let sw = gtk::ScrolledWindow::new(None::<&gtk::Adjustment>, None::<&gtk::Adjustment>);
        sw.set_min_content_height(170);
        sw.set_min_content_width(560);
        sw.set_hexpand(true);
        sw.set_vexpand(true);
        let tv = gtk::TextView::new();
        tv.set_editable(false);
        tv.set_monospace(true);
        tv.set_left_margin(6);
        tv.set_right_margin(6);
        if let Some(buf) = tv.buffer() {
            if let Some(table) = buf.tag_table() {
                table.add(&gtk::TextTag::builder().name("add").foreground("#26a269").build());
                table.add(&gtk::TextTag::builder().name("del").foreground("#c01c28").build());
                table.add(&gtk::TextTag::builder().name("hdr").foreground("#77767b").build());
            }
            for line in req.diff.split_inclusive('\n') {
                let tag = if line.starts_with('+') && !line.starts_with("+++") { Some("add") }
                    else if line.starts_with('-') && !line.starts_with("---") { Some("del") }
                    else if line.starts_with("@@") || line.starts_with("---") || line.starts_with("+++") { Some("hdr") }
                    else { None };
                insert_maybe_tagged(&buf, line, tag);
            }
        }
        sw.add(&tv);
        if let Some(box_) = area.downcast_ref::<gtk::Box>() {
            let lab = gtk::Label::new(Some("追加される内容(差分):"));
            lab.set_xalign(0.0);
            lab.set_margin_top(6);
            box_.pack_start(&lab, false, false, 0);
            box_.pack_start(&sw, true, true, 0);
        }
    }
    if !req.explanation.is_empty() {
        let ex = gtk::Label::new(Some(&req.explanation));
        ex.set_xalign(0.0);
        ex.set_line_wrap(true);
        ex.set_selectable(true);
        ex.set_max_width_chars(70);
        ex.set_margin_top(6);
        if let Some(box_) = area.downcast_ref::<gtk::Box>() { box_.pack_start(&ex, false, false, 0); }
    }
    if !req.command.is_empty() {
        if has_changes || has_diff {
            let exp = gtk::Expander::new(Some("実行されるコマンドを見る"));
            let body = gtk::Label::new(Some(&req.command));
            body.set_selectable(true);
            body.set_xalign(0.0);
            body.set_line_wrap(true);
            exp.add(&body);
            if let Some(box_) = area.downcast_ref::<gtk::Box>() { box_.pack_start(&exp, false, false, 0); }
        } else {
            d.set_secondary_text(Some(&format!("{}種類: {}\n\n実行されるコマンド:", why, req.reasons.join(" / "))));
            let body = gtk::Label::new(Some(&req.command));
            body.set_selectable(true);
            body.set_xalign(0.0);
            body.set_line_wrap(true);
            body.set_margin_start(24);
            body.set_margin_end(24);
            body.set_margin_bottom(8);
            if let Some(box_) = area.downcast_ref::<gtk::Box>() { box_.pack_start(&body, false, false, 0); }
        }
    }
    let cancel = if req.tool == "evolution" || req.tool == "undo" { "やめる" } else { "実行しない" };
    let ok = if req.tool == "evolution" { "適用する" } else if req.tool == "undo" { "元に戻す" } else { "実行する" };
    d.add_button(cancel, ResponseType::Cancel);
    d.add_button(ok, ResponseType::Ok);
    d.set_default_response(ResponseType::Cancel);
    if has_diff { d.set_default_size(640, 520); }
    d.show_all();
    let r = d.run();
    d.hide();
    r == ResponseType::Ok
}

/// ワーカスレッドから主スレッドの確認ダイアログを呼び、結果を待つ。
pub fn confirm_from_thread(req: &Request) -> bool {
    let (tx, rx) = std::sync::mpsc::channel();
    let req = req.clone();
    glib::MainContext::default().invoke(move || {
        let ok = confirm_dialog(None, &req);
        let _ = tx.send(ok);
    });
    rx.recv().unwrap_or(false)
}

/// sudo -A 用のパスワード入力。常駐プロセスとは別プロセスで開き、OK なら標準出力へ出す。
pub fn askpass(prompt: &str) -> i32 {
    if gtk::init().is_err() {
        eprintln!("GTK を初期化できません");
        return 1;
    }
    let d = MessageDialog::new(
        None::<&Window>,
        DialogFlags::MODAL,
        MessageType::Question,
        ButtonsType::None,
        "管理者パスワードが必要です",
    );
    d.set_title("確認");
    d.set_secondary_text(Some(if prompt.is_empty() { "sudo" } else { prompt }));
    let e = gtk::Entry::builder().visibility(false).activates_default(true).build();
    if let Some(box_) = d.message_area().downcast_ref::<gtk::Box>() {
        box_.pack_start(&e, false, false, 0);
    }
    d.add_button("キャンセル", ResponseType::Cancel);
    d.add_button("OK", ResponseType::Ok);
    d.set_default_response(ResponseType::Ok);
    d.show_all();
    e.grab_focus();
    let r = d.run();
    let text = e.text().to_string();
    d.hide();
    if r == ResponseType::Ok {
        println!("{text}");
        0
    } else {
        1
    }
}
