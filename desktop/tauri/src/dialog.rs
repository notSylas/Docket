//! The native confirmation. Plain GTK text: nothing in it is read as markup, and the web view cannot reach it.
use crate::approval::{Choice, Proposal};
use gtk::prelude::*;
use std::sync::mpsc::Sender;
use std::time::Duration;

/// Approve stays off this long, so a key press or click meant for something else cannot confirm.
pub const ARM_AFTER: Duration = Duration::from_millis(1200);

pub fn show(parent: Option<&gtk::ApplicationWindow>, shown: &Proposal, answer: Sender<Choice>) -> gtk::Dialog {
    let dialog = gtk::Dialog::new();
    dialog.set_title("Kivon: confirm this action");
    dialog.set_modal(true);
    // Tall enough to show a whole short message without scrolling: what is approved should be in view.
    let room = gtk::gdk::Display::default().and_then(|d| d.primary_monitor()).map_or(700, |m| m.geometry().height());
    dialog.set_default_size(640, (room - 160).clamp(420, 760));
    if let Some(p) = parent {
        dialog.set_transient_for(Some(p));
    }
    dialog.add_button("Later", gtk::ResponseType::Close);
    dialog.add_button("Reject", gtk::ResponseType::Reject);
    let approve = dialog.add_button("Approve", gtk::ResponseType::Accept);
    approve.set_sensitive(false);
    dialog.set_default_response(gtk::ResponseType::Close);

    let body = gtk::Box::new(gtk::Orientation::Vertical, 10);
    body.set_margin(18);
    let row = |text: &str, name: bool| {
        let label = gtk::Label::new(Some(text));
        label.set_xalign(0.0);
        label.set_line_wrap(true);
        label.set_line_wrap_mode(gtk::pango::WrapMode::WordChar);
        label.set_max_width_chars(60);
        label.set_selectable(false);
        if name {
            // A field name is set apart by weight, not faded: everything here is meant to be read.
            let bold = gtk::pango::AttrList::new();
            bold.insert(gtk::pango::AttrInt::new_weight(gtk::pango::Weight::Bold));
            label.set_attributes(Some(&bold));
        }
        label
    };
    body.pack_start(&row("Kivon will do exactly this, once, if you approve:", false), false, false, 0);
    for (name, value) in &shown.rows {
        body.pack_start(&row(name, true), false, false, 0);
        body.pack_start(&row(value, false), false, false, 0);
    }
    let lapses = row(&lapses_in(shown.expires_in), false);
    body.pack_start(&lapses, false, false, 0);
    let wait = row("Approve can be pressed in a moment.", false);
    let scroll = gtk::ScrolledWindow::new(gtk::Adjustment::NONE, gtk::Adjustment::NONE);
    scroll.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
    scroll.add(&body);
    dialog.content_area().pack_start(&scroll, true, true, 0);
    wait.set_margin_start(18);
    wait.set_margin_end(18);
    dialog.content_area().pack_start(&wait, false, false, 6);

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
            wait.set_text(""); // the line keeps its place, so nothing moves under the pointer
        }
    });
    dialog
}

fn lapses_in(left: Duration) -> String {
    match left.as_secs().div_ceil(60) {
        0 | 1 => "This request lapses in under a minute.".into(),
        m if m < 120 => format!("This request lapses in about {m} minutes."),
        m => format!("This request lapses in about {} hours.", m / 60),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_time_left_is_said_in_words() {
        assert_eq!(lapses_in(Duration::from_secs(30)), "This request lapses in under a minute.");
        assert_eq!(lapses_in(Duration::from_secs(600)), "This request lapses in about 10 minutes.");
        assert_eq!(lapses_in(Duration::from_secs(4 * 3600)), "This request lapses in about 4 hours.");
    }
}
