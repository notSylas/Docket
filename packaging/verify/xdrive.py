#!/usr/bin/env python3
"""Minimal X11 driver for the isolated check (XTEST through ctypes; no xdotool needed). Talks only to the display named by
DISPLAY, which in the check is a private Xvfb. Commands: windows | click X Y | type TEXT | key NAME | move X Y."""
import ctypes, ctypes.util, os, sys, time

x11 = ctypes.CDLL(ctypes.util.find_library("X11")); xtst = ctypes.CDLL(ctypes.util.find_library("Xtst"))
x11.XOpenDisplay.restype = ctypes.c_void_p
x11.XDefaultRootWindow.restype = ctypes.c_ulong; x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
x11.XStringToKeysym.restype = ctypes.c_ulong; x11.XStringToKeysym.argtypes = [ctypes.c_char_p]
x11.XKeysymToKeycode.restype = ctypes.c_ubyte; x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
x11.XFlush.argtypes = [ctypes.c_void_p]
d = x11.XOpenDisplay(None)
if not d:
    sys.exit("cannot open display " + os.environ.get("DISPLAY", "(unset)"))

class Attr(ctypes.Structure):
    _fields_ = [(n, ctypes.c_int) for n in ("x", "y", "width", "height", "border_width", "depth")] + [("visual", ctypes.c_void_p), ("root", ctypes.c_ulong)] + \
               [(n, ctypes.c_int) for n in ("cls", "bit_gravity", "win_gravity", "backing_store")] + [("bp", ctypes.c_ulong), ("bpix", ctypes.c_ulong), ("save_under", ctypes.c_int),
               ("colormap", ctypes.c_ulong), ("map_installed", ctypes.c_int), ("map_state", ctypes.c_int)] + [("all_ev", ctypes.c_long), ("your_ev", ctypes.c_long), ("dnp", ctypes.c_long)] + \
               [("override_redirect", ctypes.c_int), ("screen", ctypes.c_void_p)]

def windows():
    root = x11.XDefaultRootWindow(d)
    r, p, kids, n = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.POINTER(ctypes.c_ulong)(), ctypes.c_uint()
    x11.XQueryTree(ctypes.c_void_p(d), ctypes.c_ulong(root), ctypes.byref(r), ctypes.byref(p), ctypes.byref(kids), ctypes.byref(n))
    out = []
    for i in range(n.value):
        a = Attr(); x11.XGetWindowAttributes(ctypes.c_void_p(d), ctypes.c_ulong(kids[i]), ctypes.byref(a))
        name = ctypes.c_char_p()
        x11.XFetchName(ctypes.c_void_p(d), ctypes.c_ulong(kids[i]), ctypes.byref(name))
        if a.map_state == 2 and a.width > 100:
            out.append((kids[i], a.x, a.y, a.width, a.height, (name.value or b"").decode("utf-8", "replace")))
    return out

def move(x, y):
    xtst.XTestFakeMotionEvent(ctypes.c_void_p(d), -1, int(x), int(y), 0); x11.XFlush(ctypes.c_void_p(d)); time.sleep(0.15)

def click(x, y):
    move(x, y)
    for down in (1, 0):
        xtst.XTestFakeButtonEvent(ctypes.c_void_p(d), 1, down, 0); x11.XFlush(ctypes.c_void_p(d)); time.sleep(0.08)

def key(name, shift=False):
    ks = x11.XStringToKeysym(name.encode())
    kc = x11.XKeysymToKeycode(ctypes.c_void_p(d), ks)
    if not kc: raise SystemExit(f"no key for {name!r}")
    shift_kc = x11.XKeysymToKeycode(ctypes.c_void_p(d), x11.XStringToKeysym(b"Shift_L"))
    if shift: xtst.XTestFakeKeyEvent(ctypes.c_void_p(d), shift_kc, 1, 0)
    xtst.XTestFakeKeyEvent(ctypes.c_void_p(d), kc, 1, 0); xtst.XTestFakeKeyEvent(ctypes.c_void_p(d), kc, 0, 0)
    if shift: xtst.XTestFakeKeyEvent(ctypes.c_void_p(d), shift_kc, 0, 0)
    x11.XFlush(ctypes.c_void_p(d)); time.sleep(0.03)

NAMES = {" ": "space", "?": "question", ".": "period", ",": "comma", "-": "minus", ":": "colon", "'": "apostrophe"}
def type_text(text):
    for ch in text:
        key(NAMES.get(ch, ch), shift=ch.isupper() or ch in "?:")

cmd = sys.argv[1]
if cmd == "windows":
    for w in windows(): print(*w[:5], w[5])
elif cmd == "click": click(sys.argv[2], sys.argv[3])
elif cmd == "move": move(sys.argv[2], sys.argv[3])
elif cmd == "type": type_text(sys.argv[2])
elif cmd == "key": key(sys.argv[2])
else: sys.exit("unknown command")
