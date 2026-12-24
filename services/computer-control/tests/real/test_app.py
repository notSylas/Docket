"""Disposable GTK3 test application for the linux-atspi acceptance run. Launch only on a private display and bus."""
import sys
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib
GLib.set_prgname(sys.argv[1] if len(sys.argv) > 1 else "docket-test-app")
w = Gtk.Window(title="Docket Test App")
w.set_default_size(320, 300)
box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
name = Gtk.Entry(); name.get_accessible().set_name("Name")
pw = Gtk.Entry(); pw.set_visibility(False); pw.get_accessible().set_name("Passphrase")
save = Gtk.Button(label="Save")
chk = Gtk.CheckButton(label="Agree")
result = Gtk.Label(label="idle")
out = open("/dev/null", "w")
def on_save(_b):
    result.set_text("saved:" + name.get_text())
save.connect("clicked", on_save)
lst = Gtk.ListBox()
for i in range(30):
    lst.add(Gtk.Label(label="row %d" % i))
sc = Gtk.ScrolledWindow(); sc.set_min_content_height(80); sc.add(lst)
for x in (name, pw, save, chk, result, sc):
    box.pack_start(x, False, False, 0)
w.add(box)
w.connect("destroy", Gtk.main_quit)
w.show_all()
Gtk.main()
