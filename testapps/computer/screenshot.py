"""Save the root window of the display this process is started on. Only the disposable test display is ever named."""
import os, sys
import gi
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk

number = os.environ.get("DISPLAY", "").lstrip(":").split(".")[0]
if not number.isdigit() or int(number) < 10:
    raise SystemExit("refusing: not a disposable display")
root = Gdk.get_default_root_window()
Gdk.pixbuf_get_from_window(root, 0, 0, 1024, 768).savev(sys.argv[1], "png", [], [])
