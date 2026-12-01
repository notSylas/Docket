#!/usr/bin/env python3
"""X11-only review helper: interact with and capture ONLY the named Docket window.
Requires system libX11/libXtst and Pillow for PNG encoding. No app dependency.
Usage: capture_window.py screenshot.png [--keys Ctrl+2] [--click x y] [--size w h]
Coordinates are relative to this window. Never captures the root desktop.
"""
import argparse
import ctypes as C
import time
from pathlib import Path
from PIL import Image

X = C.CDLL('libX11.so.6')
T = C.CDLL('libXtst.so.6')
Display = C.c_void_p
Window = C.c_ulong
X.XOpenDisplay.restype = Display
X.XOpenDisplay.argtypes = [C.c_char_p]
X.XDefaultRootWindow.restype = Window
X.XDefaultRootWindow.argtypes = [Display]
X.XQueryTree.argtypes = [Display, Window, C.POINTER(Window), C.POINTER(Window), C.POINTER(C.POINTER(Window)), C.POINTER(C.c_uint)]
X.XFetchName.argtypes = [Display, Window, C.POINTER(C.c_void_p)]
X.XFree.argtypes = [C.c_void_p]
X.XSetInputFocus.argtypes = [Display, Window, C.c_int, C.c_ulong]
X.XRaiseWindow.argtypes = [Display, Window]
X.XFlush.argtypes = [Display]
X.XSync.argtypes = [Display, C.c_int]
X.XStringToKeysym.argtypes = [C.c_char_p]
X.XStringToKeysym.restype = C.c_ulong
X.XKeysymToKeycode.argtypes = [Display, C.c_ulong]
X.XKeysymToKeycode.restype = C.c_uint
X.XResizeWindow.argtypes = [Display, Window, C.c_uint, C.c_uint]
X.XGetGeometry.argtypes = [Display, Window, C.POINTER(Window), C.POINTER(C.c_int), C.POINTER(C.c_int), C.POINTER(C.c_uint), C.POINTER(C.c_uint), C.POINTER(C.c_uint), C.POINTER(C.c_uint)]
X.XTranslateCoordinates.argtypes = [Display, Window, Window, C.c_int, C.c_int, C.POINTER(C.c_int), C.POINTER(C.c_int), C.POINTER(Window)]
T.XTestFakeKeyEvent.argtypes = [Display, C.c_uint, C.c_int, C.c_ulong]
T.XTestFakeMotionEvent.argtypes = [Display, C.c_int, C.c_int, C.c_int, C.c_ulong]
T.XTestFakeButtonEvent.argtypes = [Display, C.c_uint, C.c_int, C.c_ulong]

class XImage(C.Structure):
    _fields_ = [('width', C.c_int), ('height', C.c_int), ('xoffset', C.c_int), ('format', C.c_int), ('data', C.c_void_p), ('byte_order', C.c_int), ('bitmap_unit', C.c_int), ('bitmap_bit_order', C.c_int), ('bitmap_pad', C.c_int), ('depth', C.c_int), ('bytes_per_line', C.c_int), ('bits_per_pixel', C.c_int), ('red_mask', C.c_ulong), ('green_mask', C.c_ulong), ('blue_mask', C.c_ulong)]
X.XGetImage.argtypes = [Display, Window, C.c_int, C.c_int, C.c_uint, C.c_uint, C.c_ulong, C.c_int]
X.XGetImage.restype = C.POINTER(XImage)
X.XDestroyImage.argtypes = [C.POINTER(XImage)]


def name(d, w):
    p = C.c_void_p()
    if X.XFetchName(d, w, C.byref(p)) and p.value:
        s = C.string_at(p.value).decode('utf-8', errors='replace')
        X.XFree(p)
        return s
    return ''


def find(d, w, title, depth=0):
    candidate = w if title in name(d, w) else None
    if depth > 3:
        return candidate
    root, parent, children, n = Window(), Window(), C.POINTER(Window)(), C.c_uint()
    if not X.XQueryTree(d, w, C.byref(root), C.byref(parent), C.byref(children), C.byref(n)):
        return None
    found = None
    for child in list(children[:n.value]):
        found = find(d, child, title, depth + 1)
        if found:
            break
    if children:
        X.XFree(children)
    return found or candidate


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('output', type=Path)
    ap.add_argument('--title', default='Docket — UI prototype')
    ap.add_argument('--keys', action='append', default=[])
    ap.add_argument('--click', nargs=2, type=int)
    ap.add_argument('--size', nargs=2, type=int)
    ap.add_argument('--drag', nargs=4, type=int, metavar=('FROM_X', 'FROM_Y', 'TO_X', 'TO_Y'))
    ap.add_argument('--scroll', nargs=3, type=int, metavar=('X', 'Y', 'STEPS'))
    ap.add_argument('--wait', type=float, default=.6)
    args = ap.parse_args()
    d = X.XOpenDisplay(None)
    if not d:
        raise SystemExit('No accessible X11 display')
    root = X.XDefaultRootWindow(d)
    w = find(d, root, args.title)
    if not w:
        raise SystemExit('Named Docket window not found')
    X.XRaiseWindow(d, w)
    X.XSetInputFocus(d, w, 1, 0)
    X.XFlush(d)
    time.sleep(.15)
    if args.size:
        X.XResizeWindow(d, w, *args.size)
        X.XSync(d, 0)
        time.sleep(.6)
    names = {'Ctrl': 'Control_L', 'Shift': 'Shift_L', 'Alt': 'Alt_L', 'Enter': 'Return', 'Esc': 'Escape'}
    for chord in args.keys:
        codes = [X.XKeysymToKeycode(d, X.XStringToKeysym(names.get(k, k).encode())) for k in chord.split('+')]
        if not all(codes):
            raise SystemExit(f'Unknown key in {chord}')
        for c in codes:
            T.XTestFakeKeyEvent(d, c, 1, 0)
        for c in reversed(codes):
            T.XTestFakeKeyEvent(d, c, 0, 0)
        X.XFlush(d)
        time.sleep(.15)
    if args.click:
        x, y, child = C.c_int(), C.c_int(), Window()
        X.XTranslateCoordinates(d, w, root, *args.click, C.byref(x), C.byref(y), C.byref(child))
        T.XTestFakeMotionEvent(d, -1, x.value, y.value, 0)
        T.XTestFakeButtonEvent(d, 1, 1, 0)
        T.XTestFakeButtonEvent(d, 1, 0, 0)
        X.XFlush(d)
    def move(x0, y0):
        x, y, child = C.c_int(), C.c_int(), Window()
        X.XTranslateCoordinates(d, w, root, x0, y0, C.byref(x), C.byref(y), C.byref(child))
        T.XTestFakeMotionEvent(d, -1, x.value, y.value, 0)
        X.XFlush(d)

    if args.drag:
        fx, fy, tx, ty = args.drag
        move(fx, fy)
        T.XTestFakeButtonEvent(d, 1, 1, 0)
        X.XFlush(d)
        time.sleep(.1)
        for step in range(1, 13):
            move(round(fx + (tx - fx) * step / 12), round(fy + (ty - fy) * step / 12))
            time.sleep(.03)
        T.XTestFakeButtonEvent(d, 1, 0, 0)
        X.XFlush(d)
    if args.scroll:
        sx, sy, steps = args.scroll
        move(sx, sy)
        for _ in range(abs(steps)):
            button = 4 if steps > 0 else 5
            T.XTestFakeButtonEvent(d, button, 1, 0)
            T.XTestFakeButtonEvent(d, button, 0, 0)
            X.XFlush(d)
            time.sleep(.04)
    time.sleep(args.wait)
    root2, x, y, width, height, border, depth = Window(), C.c_int(), C.c_int(), C.c_uint(), C.c_uint(), C.c_uint(), C.c_uint()
    X.XGetGeometry(d, w, C.byref(root2), C.byref(x), C.byref(y), C.byref(width), C.byref(height), C.byref(border), C.byref(depth))
    ptr = X.XGetImage(d, w, 0, 0, width.value, height.value, C.c_ulong(-1).value, 2)
    if not ptr:
        raise SystemExit('Window capture failed')
    im = ptr.contents
    if im.bits_per_pixel != 32 or im.red_mask != 0xff0000 or im.byte_order != 0:
        X.XDestroyImage(ptr)
        raise SystemExit('Unsupported X11 pixel format; no image written')
    data = C.string_at(im.data, im.bytes_per_line * im.height)
    image = Image.frombytes('RGB', (im.width, im.height), data, 'raw', 'BGRX', im.bytes_per_line, 1)
    X.XDestroyImage(ptr)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    image.save(args.output)
    print(f'Captured {name(d, w)}: {width.value}×{height.value} → {args.output}')

if __name__ == '__main__':
    main()
