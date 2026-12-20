//! The native confirmation. Plain GTK text: nothing in it is read as markup, and the web view cannot reach it.
use crate::approval::{Choice, Proposal};
use gtk::prelude::*;
use std::sync::mpsc::Sender;
use std::time::Duration;

/// Approve stays off this long, so a key press or click meant for something else cannot confirm.
pub const ARM_AFTER: Duration = Duration::from_millis(1200);

pub fn show(parent: Option<&gtk::ApplicationWindow>, shown: &Proposal, answer: Sender<Choice>) -> gtk::Dialog {
    let dialog = gtk::Dialog::new();
    dialog.set_title("Docket: confirm this action");
    dialog.set_modal(true);
    // Tall enough to show a whole short message without scrolling: what is approved should be in view.
    let room = gtk::gdk::Display::default().and_then(|d| d.primary_monitor()).map_or(700, |m| m.geometry().height());
    dialog.set_default_size(640, (room - 160).clamp(420, 760));
    if let Some(p) = parent {
        dialog.set_transient_for(Some(p));
    }
    dialog.add_button("Not now", gtk::ResponseType::Close);
    dialog.add_button("Reject", gtk::ResponseType::Reject);
    let approve = dialog.add_button("Approve", gtk::ResponseType::Accept);
    approve.set_sensitive(false);
    dialog.set_default_response(gtk::ResponseType::Close);

    let body = gtk::Box::new(gtk::Orientation::Vertical, 10);
    body.set_margin(18);
    let row = |text: &str, faint: bool| {
        let label = gtk::Label::new(Some(text));
        label.set_xalign(0.0);
        label.set_line_wrap(true);
        label.set_line_wrap_mode(gtk::pango::WrapMode::WordChar);
        label.set_max_width_chars(60);
        label.set_selectable(false);
        if faint {
            label.set_opacity(0.65);
        }
        label
    };
    body.pack_start(&row("Docket will do exactly this, once, if you approve:", false), false, false, 0);
    for (name, value) in &shown.rows {
        body.pack_start(&row(name, true), false, false, 0);
        body.pack_start(&row(value, false), false, false, 0);
    }
    let scroll = gtk::ScrolledWindow::new(gtk::Adjustment::NONE, gtk::Adjustment::NONE);
    scroll.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
    scroll.add(&body);
    dialog.content_area().pack_start(&scroll, true, true, 0);

    let once = std::cell::Cell::new(Some(answer));
    dialog.connect_response(move |d, response| {
        let choice = match response {
            gtk::ResponseType::Accept => Choice::Approve,
            gtk::ResponseType::Reject => Choice::Reject,
            _ => Choice::Close,
        };
        if let Some(tx) = once.take() {
            let _ = tx.send(choice);
        }
        // SAFETY: the dialog is owned here and used no further.
        unsafe { d.destroy() };
    });
    dialog.show_all();
    let button = approve.downgrade();
    gtk::glib::timeout_add_local_once(ARM_AFTER, move || {
        if let Some(b) = button.upgrade() {
            b.set_sensitive(true);
        }
    });
    dialog
}
