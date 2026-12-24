"""Disposable WebKitGTK page in a GTK3 window: web content as an accessibility tree. Loads a string, no network."""
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gtk, WebKit2, GLib
GLib.set_prgname("docket-web-app")
PAGE = """<!doctype html><title>Docket Web App</title><body>
<label for=n>Name</label> <input id=n aria-label=Name>
<button onclick="var n=document.getElementById('n');n.value='saved:'+n.value;document.getElementById('r').textContent=n.value">Save</button>
<p id=r>idle</p></body>"""
w = Gtk.Window(title="Docket Web App")
w.set_default_size(360, 240)
w.move(640, 0)
view = WebKit2.WebView.new_with_context(WebKit2.WebContext.new_ephemeral())
view.load_html(PAGE, None)
w.add(view)
w.connect("destroy", Gtk.main_quit)
w.show_all()
Gtk.main()
