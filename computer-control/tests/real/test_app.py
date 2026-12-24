"""Disposable GTK3 test application for the linux-atspi acceptance run. Launch only on a private display and bus.
Usage: test_app.py [accessible application name]"""
import sys
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib
GLib.set_prgname(sys.argv[1] if len(sys.argv) > 1 else "docket-test-app")


def named(widget, name):
    widget.get_accessible().set_name(name)
    return widget


w = Gtk.Window(title="Docket Test App")
w.set_default_size(320, 300)
box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
name = named(Gtk.Entry(), "Name")
pw = named(Gtk.Entry(), "Passphrase"); pw.set_visibility(False)
save = Gtk.Button(label="Save")
chk = Gtk.CheckButton(label="Agree")
result = Gtk.Label(label="idle")
rename = Gtk.Button(label="Rename")        # stands for "the screen changed underneath the plan"
delete = Gtk.Button(label="Delete")        # opens a modal confirmation dialog
status = Gtk.Label(label="kept")


def on_save(_b):
    result.set_text("saved:" + name.get_text())


def on_delete(_b):
    d = Gtk.Dialog(title="Confirm delete", transient_for=w, modal=True)
    d.add_button("Cancel", Gtk.ResponseType.CANCEL)
    d.add_button("Confirm", Gtk.ResponseType.OK)
    d.get_content_area().add(Gtk.Label(label="Delete the record?"))

    def respond(dialog, response):
        if response == Gtk.ResponseType.OK:
            status.set_text("deleted")
        dialog.destroy()
    d.connect("response", respond)
    d.show_all()


save.connect("clicked", on_save)
rename.connect("clicked", lambda _b: save.set_label("Erase"))
delete.connect("clicked", on_delete)
lst = Gtk.ListBox()
for i in range(30):
    lst.add(Gtk.Label(label="row %d" % i))
sc = Gtk.ScrolledWindow(); sc.set_min_content_height(80); sc.add(lst)
for x in (name, pw, save, chk, result, rename, delete, status, sc):
    box.pack_start(x, False, False, 0)
w.add(box)
if len(sys.argv) > 1:
    w.move(680, 340)          # the second instance stays out of the way in the screenshot
w.connect("destroy", Gtk.main_quit)
w.show_all()

# A second window of the same application, so a window has to be identified and not assumed.
notes = Gtk.Window(title="Docket Notes")
notes.set_default_size(200, 80)
notes.add(Gtk.Button(label="Archive"))
notes.move(400, 560)
notes.show_all()
Gtk.main()
