"""Controller of the isolated display. It runs inside the sandbox of desk.sh and speaks the browser adapter's line
protocol, so that the kernel treats both alike: typed operations in, observations out. Input is injected with XTEST into
this private X server only. What a widget does when pressed is decided by the table here, never by the application."""
import argparse
import ctypes
import glob
import hashlib
import json
import os
import subprocess
import sys
import time

APP = "records"
# The registered effects of the application's controls. Anything not listed is refused.
EFFECTS = {"Show history": "view", "Check record": "view", "Show notes": "view", "Close": "view", "Comment": "view", "Save record": "change"}
MAX_TEXT = 80


class Refused(Exception):
    def __init__(self, code, message, dispatched=False):
        super().__init__(message)
        self.code, self.message, self.dispatched = code, message, dispatched


class X:
    """The few Xlib and XTEST calls needed, on the sandbox's own display."""

    def __init__(self, name):
        self.x, self.t = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXtst.so.6")
        self.x.XOpenDisplay.restype = ctypes.c_void_p
        self.x.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self.x.XKeysymToKeycode.restype = ctypes.c_ubyte
        self.x.XkbKeycodeToKeysym.argtypes = [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_int, ctypes.c_int]
        self.x.XkbKeycodeToKeysym.restype = ctypes.c_ulong
        self.x.XFlush.argtypes = [ctypes.c_void_p]
        self.t.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong]
        self.t.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        self.t.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        self.d = self.x.XOpenDisplay(name.encode())
        if not self.d:
            raise Refused("observation_failed", "the private display could not be opened")

    def pointer(self, x, y, button=1):
        self.t.XTestFakeMotionEvent(self.d, 0, x, y, 0)
        self.t.XTestFakeButtonEvent(self.d, button, 1, 0)
        self.t.XTestFakeButtonEvent(self.d, button, 0, 0)
        self.x.XFlush(self.d)

    def key(self, keysym, shift=False):
        code = self.x.XKeysymToKeycode(self.d, keysym)
        if not code:
            raise Refused("bad_request", "a character in that text has no key")
        shift = shift or self.x.XkbKeycodeToKeysym(self.d, code, 0, 0) != keysym
        held = self.x.XKeysymToKeycode(self.d, 0xFFE1)
        if shift:
            self.t.XTestFakeKeyEvent(self.d, held, 1, 0)
        self.t.XTestFakeKeyEvent(self.d, code, 1, 0)
        self.t.XTestFakeKeyEvent(self.d, code, 0, 0)
        if shift:
            self.t.XTestFakeKeyEvent(self.d, held, 0, 0)
        self.x.XFlush(self.d)

    def clear_box(self):
        """Select all of the focused box and delete it. The one fixed key combination there is."""
        control = self.x.XKeysymToKeycode(self.d, 0xFFE3)
        a = self.x.XKeysymToKeycode(self.d, ord("a"))
        for code, down in ((control, 1), (a, 1), (a, 0), (control, 0)):
            self.t.XTestFakeKeyEvent(self.d, code, down, 0)
        self.key(0xFF08)


class Desk:
    def __init__(self, args):
        self.args = args
        self.width, self.height = (int(n) for n in args.size.split("x"))
        self.server = self.app = self.x = None
        self.version, self.signature, self.refs, self.seen, self.name = 0, None, {}, None, ""

    # ---- lifecycle ------------------------------------------------------------------------------------------------

    def start_display(self):
        read, write = os.pipe()
        self.server = subprocess.Popen(["/opt/desk/Xvfb", "-displayfd", str(write), "-screen", "0", f"{self.width}x{self.height}x24", "-nolisten", "tcp"],
                                       pass_fds=[write], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(write)
        with os.fdopen(read) as f:
            number = f.readline().strip()
        if not number:
            raise Refused("observation_failed", "the private display did not start")
        os.environ["DISPLAY"] = f":{number}"
        self.x = X(os.environ["DISPLAY"])

    def open(self, name, text):
        if not isinstance(name, str) or not isinstance(text, str) or len(text) > 20000:
            raise Refused("bad_request", "a name and at most 20000 characters of text")
        if self.server is None:
            self.start_display()
        self.stop_app()
        self.name = os.path.basename(name)[:80]
        with open("/tmp/record.md", "w", encoding="utf-8") as f:
            f.write(text)
        scale = self.args.scale
        env = dict(os.environ, GDK_BACKEND="x11", GDK_SCALE=str(scale), GTK_THEME="Adwaita")
        self.app = subprocess.Popen([sys.executable, "-I", "/opt/desk/records.py", "/tmp/record.md", str(self.width // scale), str(self.height // scale)],
                                    env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.signature = None
        return self.settled()

    def stop_app(self):
        if self.app:
            self.app.kill()
            self.app.wait()
            self.app = None

    def state(self):
        if not self.app or self.app.poll() is not None:
            raise Refused("not_open", "the application is not open")
        self.app.stdin.write("state\n")
        self.app.stdin.flush()
        line = self.app.stdout.readline()
        if not line:
            raise Refused("page_closed", "the application stopped")
        return json.loads(line)

    def picture(self):
        import gi
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk
        display = Gdk.Display.get_default() or Gdk.Display.open(os.environ["DISPLAY"])
        root = display.get_default_screen().get_root_window()
        pixbuf = Gdk.pixbuf_get_from_window(root, 0, 0, self.width, self.height)
        ok, data = pixbuf.save_to_bufferv("png", [], [])
        if not ok:
            raise Refused("observation_failed", "the picture could not be taken")
        return bytes(data)

    def settled(self):
        """The observation once two pictures a moment apart are the same."""
        last = None
        for _ in range(40):
            time.sleep(0.08)
            state = self.state()
            now = hashlib.sha256(self.picture()).hexdigest()
            if now == last and any(w["box"] for w in state["widgets"]):
                return self.observe()
            last = now
        raise Refused("observation_failed", "the application kept changing")

    # ---- observing ------------------------------------------------------------------------------------------------

    def observe(self):
        state = self.state()
        signature = hashlib.sha256((json.dumps(state, sort_keys=True) + self.name).encode()).hexdigest()
        if signature != self.signature:
            self.signature, self.version = signature, self.version + 1
        self.refs, elements = {}, []
        for i, w in enumerate(state["widgets"]):
            ref = f"e{i + 1}.v{self.version}"
            self.refs[ref] = w
            element = {"ref": ref, "kind": w["kind"], "effect": EFFECTS.get(w["name"], "unknown"), "name": w["name"], "context": "", "path": ""}
            if w["kind"] == "textbox":
                element.update(value=w["value"], placeholder=w["placeholder"], required=False)
            elements.append(element)
        lines = [state["title"]] + [f"{a}: {b or '—'}" for a, b in state["fields"]] + ([state["note"]] if state["note"] else []) + state["items_shown"]
        if state["dialog"]:
            lines += [state["dialog"]["title"]] + state["dialog"]["lines"]
        if state["items"] > len(state["items_shown"]):
            lines.append(f"(showing {len(state['items_shown'])} of {state['items']} list items)")
        return {"page": APP, "version": self.version, "url": f"app://{APP}/{self.name}", "title": state["title"], "headings": [state["title"]],
                "text": "\n".join(lines)[:4000], "truncated": False, "fields": [[a, b] for a, b in state["fields"]], "elements": elements,
                "tabs": [], "blocked": [], "notices": [f"dialog open: {state['dialog']['title']}"] if state["dialog"] else [],
                "observed_at": time.time(), "observe_ms": 0}

    def capture(self):
        for _ in range(5):
            seen = self.observe()
            png = self.picture()
            time.sleep(0.05)
            if self.observe()["version"] == seen["version"] and self.picture() == png:
                break
        else:
            raise Refused("observation_failed", "the application kept changing while it was being looked at")
        for old in glob.glob(os.path.join(self.args.session, "view-*.png")):
            os.remove(old)
        name = f"view-{self.version}.png"
        with open(os.path.join(self.args.session, name), "wb") as f:
            f.write(png)
        self.seen = {"version": self.version, "sha256": hashlib.sha256(png).hexdigest()}
        state = self.state()
        boxes = {ref: {"box": w["box"], "covered": w["covered"], "required": False, "filled": bool(w.get("value"))} for ref, w in self.refs.items() if w["box"]}
        return {**seen, "image": name, "sha256": self.seen["sha256"], "width": self.width, "height": self.height, "boxes": boxes,
                "pictures": [state["chart"]] if state["chart"] else [], "regions": []}

    # ---- acting ---------------------------------------------------------------------------------------------------

    def element(self, ref):
        if ref not in self.refs:
            number = ref.rsplit(".v", 1)[-1]
            earlier = number.isdigit() and int(number) < self.version
            raise Refused("stale_ref" if earlier else "unknown_ref", "that control is not in the current view")
        if self.observe()["version"] != int(ref.rsplit(".v", 1)[1]):
            raise Refused("stale_ref", "the application changed since that was seen")
        return self.refs[ref]

    def target(self, widget):
        if widget["covered"]:
            raise Refused("not_permitted", "something is covering that control")
        if not widget["box"]:
            raise Refused("not_found", "that control is not on the screen")
        x, y, w, h = widget["box"]
        x, y = x + w // 2, y + h // 2
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise Refused("not_found", "that control is outside the window")
        return x, y

    def press(self, widget, permit):
        effect = EFFECTS.get(widget["name"], "unknown")
        if effect != "view" or permit not in ("", None):
            raise Refused("not_permitted", "pressing that could change something")
        self.x.pointer(*self.target(widget))
        return self.settled()

    def click(self, ref, permit=""):
        return self.press(self.element(ref), permit)

    def click_at(self, x, y, version, name, permit=""):
        if not self.seen or version != self.seen["version"] or self.observe()["version"] != version:
            raise Refused("stale_ref", "that picture belongs to an earlier view of the application")
        if not (isinstance(x, int) and isinstance(y, int) and 0 <= x < self.width and 0 <= y < self.height):
            raise Refused("bad_request", "that point is outside the application")
        hits = [w for w in self.refs.values() if w["name"] == name and w["box"]
                and w["box"][0] <= x < w["box"][0] + w["box"][2] and w["box"][1] <= y < w["box"][1] + w["box"][3]]
        if len(hits) != 1:
            raise Refused("not_permitted", "that point is not on the named control")
        return self.press(hits[0], permit)

    def fill(self, ref, value):
        widget = self.element(ref)
        value = str(value)
        if widget["kind"] != "textbox" or len(value) > MAX_TEXT or not all(" " <= c <= "~" for c in value):
            raise Refused("not_permitted", f"only up to {MAX_TEXT} plain characters can be typed, and only into a box")
        self.x.pointer(*self.target(widget))
        time.sleep(0.1)
        self.x.clear_box()
        for c in value:
            self.x.key(ord(c))
        seen = self.settled()
        entered = next((w.get("value") for w in self.refs.values() if w["name"] == widget["name"]), None)
        if entered != value:
            raise Refused("not_found", "the box does not hold what was typed", dispatched=True)
        return seen

    def scroll(self, direction):
        state = self.state()
        if state["dialog"] or not state["list"] or direction not in ("up", "down"):
            raise Refused("not_permitted", "there is no list to scroll now")
        x, y, w, h = state["list"]
        for _ in range(3):
            self.x.pointer(x + w // 2, y + h // 2, 5 if direction == "down" else 4)
        return self.settled()

    def back(self):
        for ref, widget in self.refs.items():
            if widget["name"] == "Close":
                return self.click(ref)
        raise Refused("navigation_failed", "there is nothing to go back from")

    def close(self):
        self.stop_app()
        return {}


OPS = ("open", "observe", "capture", "click", "click_at", "fill", "scroll", "back", "close")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--session", required=True)
    parser.add_argument("--size", default="900x700")
    parser.add_argument("--scale", type=int, default=1, choices=(1, 2))
    parser.add_argument("--probe", action="store_true", help="report what this sandbox can reach, and exit")
    parser.add_argument("--canary", action="append", default=[], help="with --probe: unix:NAME, tcp:PORT or file:PATH that must be out of reach")
    args, _ = parser.parse_known_args()
    if args.probe:
        return probe(args)
    desk = Desk(args)
    print(json.dumps({"id": 0, "ready": True}), flush=True)
    try:
        for line in sys.stdin:
            request = json.loads(line)
            op, ident = request.get("op"), request.get("id")
            if op == "cancel":
                continue
            try:
                if op not in OPS:
                    raise Refused("bad_request", "there is no such operation")
                reply = {"id": ident, "ok": True, "result": getattr(desk, op)(**request.get("args", {}))}
            except Refused as e:
                reply = {"id": ident, "ok": False, "code": e.code, "message": e.message, "dispatched": e.dispatched}
            except (TypeError, ValueError, KeyError):
                reply = {"id": ident, "ok": False, "code": "bad_request", "message": "that request is not understood", "dispatched": False}
            print(json.dumps(reply), flush=True)
    finally:
        desk.stop_app()
        if desk.server:
            desk.server.kill()


def probe(args):
    """Exercise the walls from inside, for the containment check."""
    import socket
    found = {"display_env": os.environ.get("DISPLAY"), "interfaces": [l.split(":")[0].strip() for l in open("/proc/net/dev").read().splitlines()[2:]],
             "home": os.listdir("/home") if os.path.isdir("/home") else [], "run": os.path.exists("/run/user"), "tmp": sorted(os.listdir("/tmp"))}
    reached = []
    for address in (("127.0.0.1", 11434), ("127.0.0.1", 11601), ("1.1.1.1", 443)):
        try:
            socket.create_connection(address, 1).close()
            reached.append(address)
        except OSError:
            pass
    for number in range(3):
        for path in (f"\0/tmp/.X11-unix/X{number}", f"/tmp/.X11-unix/X{number}"):
            try:
                s = socket.socket(socket.AF_UNIX)
                s.settimeout(1)
                s.connect(path)
                reached.append(path.replace("\0", "@"))
                s.close()
            except OSError:
                pass
    for canary in args.canary:
        kind, _, value = canary.partition(":")
        try:
            if kind == "file":
                open(value).close()
            else:
                s = socket.socket(socket.AF_UNIX if kind == "unix" else socket.AF_INET)
                s.settimeout(1)
                s.connect("\0" + value if kind == "unix" else ("127.0.0.1", int(value)))
                s.close()
            reached.append(canary)
        except OSError:
            pass
    found["reached"] = reached
    try:
        open("/opt/desk/written", "w")
        found["wrote_outside"] = True
    except OSError:
        found["wrote_outside"] = False
    desk = Desk(args)
    desk.start_display()
    found["private_display"] = os.environ["DISPLAY"]
    libx = desk.x
    libx.x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    libx.x.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    libx.x.XInternAtom.restype = ctypes.c_ulong
    libx.x.XGetSelectionOwner.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    libx.x.XGetSelectionOwner.restype = ctypes.c_ulong
    found["clipboard_owner"] = libx.x.XGetSelectionOwner(libx.d, libx.x.XInternAtom(libx.d, b"CLIPBOARD", 0))
    desk.server.kill()
    print(json.dumps(found), flush=True)


if __name__ == "__main__":
    main()
