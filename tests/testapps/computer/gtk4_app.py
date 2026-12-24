"""Disposable GTK4 test application for the linux-atspi acceptance run. Launch only on a private display and bus."""
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib
GLib.set_prgname("docket-gtk4-app")


def activate(app):
    w = Gtk.ApplicationWindow(application=app, title="Docket GTK4 App")
    w.set_default_size(320, 400)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    name = Gtk.Entry()
    name.update_property([Gtk.AccessibleProperty.LABEL], ["Name"])
    save = Gtk.Button(label="Save")
    agree = Gtk.CheckButton(label="Agree")
    result = Gtk.Label(label="idle")
    locked = Gtk.Button(label="Locked")
    locked.set_sensitive(False)
    save.connect("clicked", lambda _b: result.set_label("saved:" + name.get_text()))
    rows = Gtk.ListBox()
    for i in range(30):
        rows.append(Gtk.Label(label="row %d" % i))
    pane = Gtk.ScrolledWindow()
    pane.set_min_content_height(80)
    pane.set_child(rows)
    for widget in (name, save, agree, locked, result, pane):
        box.append(widget)
    w.set_child(box)
    w.present()


app = Gtk.Application(application_id="org.docket.TestGtk4")
app.connect("activate", activate)
app.run()
