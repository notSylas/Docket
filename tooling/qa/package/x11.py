"""X11 helpers for the private display: list mapped top-level windows and ask one to close (WM_DELETE_WINDOW), which is
what a window manager's close button does. No window manager is needed. Usage: x11.py windows | close ID"""
import ctypes, ctypes.util, sys

x = ctypes.CDLL(ctypes.util.find_library("X11"))
P, W = ctypes.c_void_p, ctypes.c_ulong
x.XOpenDisplay.restype, x.XOpenDisplay.argtypes = P, [ctypes.c_char_p]
x.XDefaultRootWindow.restype, x.XDefaultRootWindow.argtypes = W, [P]
x.XQueryTree.argtypes = [P, W, ctypes.POINTER(W), ctypes.POINTER(W), ctypes.POINTER(ctypes.POINTER(W)), ctypes.POINTER(ctypes.c_uint)]
x.XGetWindowAttributes.argtypes = [P, W, P]
x.XFetchName.argtypes = [P, W, ctypes.POINTER(ctypes.c_char_p)]
x.XInternAtom.restype, x.XInternAtom.argtypes = W, [P, ctypes.c_char_p, ctypes.c_int]
x.XSendEvent.argtypes = [P, W, ctypes.c_int, ctypes.c_long, P]
x.XFlush.argtypes = [P]
display = x.XOpenDisplay(None)
if not display:
    sys.exit("cannot open the display")


class Attributes(ctypes.Structure):
    _fields_ = [("head", ctypes.c_int * 5), ("pad", ctypes.c_byte * 72), ("map_state", ctypes.c_int), ("rest", ctypes.c_byte * 64)]


def windows():
    root, parent, kids, count = W(), W(), ctypes.POINTER(W)(), ctypes.c_uint()
    x.XQueryTree(display, x.XDefaultRootWindow(display), ctypes.byref(root), ctypes.byref(parent), ctypes.byref(kids), ctypes.byref(count))
    for i in range(count.value):
        a = Attributes()
        x.XGetWindowAttributes(display, kids[i], ctypes.byref(a))
        name = ctypes.c_char_p()
        x.XFetchName(display, kids[i], ctypes.byref(name))
        width, height = a.head[2], a.head[3]
        if a.map_state == 2 and width > 100:
            yield kids[i], width, height, (name.value or b"").decode("utf-8", "replace")


class ClientMessage(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", W), ("send_event", ctypes.c_int), ("display", P), ("window", W),
                ("message_type", W), ("format", ctypes.c_int), ("data", ctypes.c_long * 5), ("pad", ctypes.c_long * 12)]


def close(window):
    event = ClientMessage(type=33, send_event=1, display=display, window=window, format=32,
                          message_type=x.XInternAtom(display, b"WM_PROTOCOLS", 0))
    event.data[0] = x.XInternAtom(display, b"WM_DELETE_WINDOW", 0)
    x.XSendEvent(display, window, 0, 0, ctypes.byref(event))
    x.XFlush(display)


if sys.argv[1] == "windows":
    for w in windows():
        print(*w, sep="\t")
else:
    close(int(sys.argv[2]))
