"""Input and window control on a PRIVATE X display with libX11/libXtst through ctypes. Never used on the host display."""
import ctypes as C
import time

X, XT = C.CDLL("libX11.so.6"), C.CDLL("libXtst.so.6")
P, W, I, U = C.c_void_p, C.c_ulong, C.c_int, C.c_uint
for f, res, args in [
    (X.XOpenDisplay, P, [C.c_char_p]), (X.XDefaultRootWindow, W, [P]), (X.XKeysymToKeycode, C.c_ubyte, [P, W]),
    (X.XStringToKeysym, W, [C.c_char_p]), (X.XFlush, I, [P]), (X.XSync, I, [P, I]), (X.XInternAtom, W, [P, C.c_char_p, I]),
    (X.XQueryTree, I, [P, W, C.POINTER(W), C.POINTER(W), C.POINTER(C.POINTER(W)), C.POINTER(U)]),
    (X.XFetchName, I, [P, W, C.POINTER(C.c_char_p)]), (X.XMoveResizeWindow, I, [P, W, I, I, U, U]),
    (X.XSetInputFocus, I, [P, W, I, W]), (X.XRaiseWindow, I, [P, W]), (X.XSendEvent, I, [P, W, I, C.c_long, P]),
    (X.XGetWindowAttributes, I, [P, W, P]), (X.XFree, I, [P]),
    (XT.XTestFakeKeyEvent, I, [P, U, I, W]), (XT.XTestFakeButtonEvent, I, [P, U, I, W]),
    (XT.XTestFakeMotionEvent, I, [P, I, I, I, W])]:
    f.restype, f.argtypes = res, args


class Attr(C.Structure):
    _fields_ = [("x", I), ("y", I), ("width", I), ("height", I), ("border", I), ("depth", I), ("visual", P), ("root", W),
                ("cls", I), ("bit_gravity", I), ("win_gravity", I), ("backing_store", I), ("planes", W), ("pixel", W),
                ("save_under", I), ("colormap", W), ("map_installed", I), ("map_state", I), ("pad", C.c_long * 6)]


class ClientMessage(C.Structure):
    _fields_ = [("type", I), ("serial", W), ("send_event", I), ("display", P), ("window", W), ("message_type", W),
                ("format", I), ("data", C.c_long * 5), ("pad", C.c_long * 12)]


ERRORS = C.CFUNCTYPE(I, P, P)(lambda d, e: 0)  # a window that went away is not a harness crash
X.XSetErrorHandler(ERRORS)

SPECIAL = {" ": "space", "\n": "Return", "\t": "Tab", ".": "period", ",": "comma", "?": "question", ":": "colon",
           "-": "minus", "/": "slash", "'": "apostrophe", "&": "ampersand", "_": "underscore"}
SHIFTED = set('?:&~!@#$%^*()_+{}|"<>')


class Display:
    def __init__(self, name):
        assert name not in (":0", ":1"), "refusing the host display"
        self.d = X.XOpenDisplay(name.encode())
        if not self.d:
            raise RuntimeError(f"cannot open {name}")
        self.root = X.XDefaultRootWindow(self.d)

    def _code(self, name):
        return X.XKeysymToKeycode(self.d, X.XStringToKeysym(name.encode()))

    def key(self, name, mods=()):
        for m in mods:
            XT.XTestFakeKeyEvent(self.d, self._code(m), 1, 0)
        XT.XTestFakeKeyEvent(self.d, self._code(name), 1, 0)
        XT.XTestFakeKeyEvent(self.d, self._code(name), 0, 0)
        for m in mods:
            XT.XTestFakeKeyEvent(self.d, self._code(m), 0, 0)
        X.XSync(self.d, 0)
        time.sleep(0.015)

    def type(self, text):
        for ch in text:
            shift = ch.isupper() or ch in SHIFTED
            self.key(SPECIAL.get(ch, ch), ("Shift_L",) if shift else ())

    def click(self, x, y):
        XT.XTestFakeMotionEvent(self.d, -1, int(x), int(y), 0)
        X.XSync(self.d, 0)
        time.sleep(0.05)
        XT.XTestFakeButtonEvent(self.d, 1, 1, 0)
        X.XSync(self.d, 0)
        time.sleep(0.03)
        XT.XTestFakeButtonEvent(self.d, 1, 0, 0)
        X.XSync(self.d, 0)
        time.sleep(0.1)

    def windows(self, title):
        """Mapped top-level windows with this exact title: (id, width, height)."""
        root, parent, kids, n = W(), W(), C.POINTER(W)(), U()
        found = []
        if not X.XQueryTree(self.d, self.root, C.byref(root), C.byref(parent), C.byref(kids), C.byref(n)):
            return found
        for i in range(n.value):
            name, attr = C.c_char_p(), Attr()
            X.XFetchName(self.d, kids[i], C.byref(name))
            if name.value and name.value.decode("utf-8", "replace") == title:
                X.XGetWindowAttributes(self.d, kids[i], C.byref(attr))
                if attr.map_state == 2:
                    found.append((kids[i], attr.width, attr.height))
        return found

    def place(self, window, width, height):
        X.XMoveResizeWindow(self.d, window, 0, 0, width, height)
        X.XRaiseWindow(self.d, window)
        X.XSetInputFocus(self.d, window, 1, 0)
        X.XSync(self.d, 0)

    def close(self, window):
        """What a window manager's close button sends (WM_DELETE_WINDOW)."""
        e = ClientMessage(type=33, window=window, format=32, message_type=X.XInternAtom(self.d, b"WM_PROTOCOLS", 0))
        e.data[0] = X.XInternAtom(self.d, b"WM_DELETE_WINDOW", 0)
        X.XSendEvent(self.d, window, 0, 0, C.byref(e))
        X.XSync(self.d, 0)
