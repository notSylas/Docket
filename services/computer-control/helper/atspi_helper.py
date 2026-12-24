"""Fixed AT-SPI helper for the Docket computer-control `linux-atspi` backend.

Not a general tool: two operations only (`observe`, `perform`), JSON on stdin/stdout, run by the Rust backend with a
cleared environment (DISPLAY and DBUS_SESSION_BUS_ADDRESS of a disposable session only). It uses accessibility actions
only. No synthetic keyboard or pointer events are generated, so nothing here can bypass a compositor restriction.
"""
import json, os, sys
import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi

MAX_DEPTH, MAX_NODES = 12, 600
CLICK = ("click", "press", "activate", "toggle", "check", "uncheck", "select")


def child(node, i):
    return node.get_child_at_index(i)


def resolve(path):
    n = Atspi.get_desktop(0)
    for p in path.split("/"):
        i = int(p)
        if i < 0 or i >= n.get_child_count():
            return None
        n = child(n, i)
        if n is None:
            return None
    return n


def states(n):
    return {s.value_nick for s in n.get_state_set().get_states()}


def text_of(n):
    try:
        return Atspi.Text.get_text(n, 0, Atspi.Text.get_character_count(n))
    except Exception:
        return None


def conv(n, path, budget, depth):
    budget[0] -= 1
    st = sorted(states(n))
    role = n.get_role_name()
    d = {"path": path, "role": role, "name": n.get_name() or "", "states": st}
    if role != "password text" and ("editable" in st or role in ("text", "entry")):
        t = text_of(n)
        if t is not None:
            d["text"] = t
    try:
        e = Atspi.Component.get_extents(n, Atspi.CoordType.SCREEN)
        d["extents"] = {"x": e.x, "y": e.y, "width": e.width, "height": e.height}
    except Exception:
        pass
    kids = []
    if depth < MAX_DEPTH:
        for i in range(n.get_child_count()):
            if budget[0] <= 0:
                break
            c = child(n, i)
            if c is not None:
                kids.append(conv(c, path + "/" + str(i), budget, depth + 1))
    d["children"] = kids
    return d


def observe(req):
    allow = set(req.get("apps") or [])
    desk = Atspi.get_desktop(0)
    out, budget = [], [MAX_NODES]
    for ai in range(desk.get_child_count()):
        app = child(desk, ai)
        if app is None:
            continue
        name = app.get_name() or ""
        if not name or (allow and name not in allow):
            continue
        wins = [conv(child(app, wi), "%d/%d" % (ai, wi), budget, 0) for wi in range(app.get_child_count()) if child(app, wi) is not None]
        out.append({"app": name, "windows": wins})
    return {"ok": True, "apps": out}


def fail(msg):
    return {"ok": False, "error": msg}


def do_named(n, names):
    a = Atspi.Action.get_n_actions(n) if hasattr(Atspi, "Action") else 0
    for i in range(a):
        if (Atspi.Action.get_action_name(n, i) or "").lower() in names:
            return bool(Atspi.Action.do_action(n, i))
    return None


def perform(req):
    n = resolve(req["path"])
    if n is None:
        return fail("target no longer exists")
    role, name = n.get_role_name(), n.get_name() or ""
    if role not in req["roles"] or name != req["name"]:
        return fail("identity changed: now %s %r" % (role, name))
    st = states(n)
    if role == "password text":
        return fail("secret field")
    if not ({"showing", "visible"} <= st and {"enabled", "sensitive"} <= st):
        return fail("target not visible and enabled")
    op = req["op"]
    if op == "click":
        r = do_named(n, CLICK)
        return {"ok": True} if r else fail("no click-like accessible action on target")
    if op == "focus":
        return {"ok": True} if Atspi.Component.grab_focus(n) else fail("focus refused")
    if op == "select_item":
        p = n.get_parent()
        if p is not None:
            try:
                if Atspi.Selection.select_child(p, n.get_index_in_parent()):
                    return {"ok": True}
            except Exception:
                pass
        r = do_named(n, ("select", "click", "activate"))
        return {"ok": True} if r else fail("select refused")
    if op == "type_text":
        if "focused" not in st:
            return fail("target not focused")
        if "editable" not in st:
            return fail("target not editable")
        t = req["text"]
        pos = Atspi.Text.get_character_count(n)
        return {"ok": True} if Atspi.EditableText.insert_text(n, pos, t, len(t.encode("utf-8"))) else fail("insert refused")
    if op == "scroll":
        kind = Atspi.ScrollType.BOTTOM_EDGE if req["dy"] > 0 else Atspi.ScrollType.TOP_EDGE
        # Ask the target itself, then its nearest ancestors (a row inside a scrolled window is scrolled by the window).
        cur, hops = n, 0
        while cur is not None and hops < 6:
            try:
                if Atspi.Component.scroll_to(cur, kind):
                    return {"ok": True}
            except Exception:
                pass
            cur, hops = cur.get_parent(), hops + 1
        return fail("scroll refused by toolkit")
    return fail("unsupported operation")


def main():
    mode = sys.argv[1]
    req = json.loads(sys.stdin.read() or "{}")
    try:
        res = observe(req) if mode == "observe" else perform(req) if mode == "perform" else fail("bad mode")
    except Exception as e:  # noqa
        res = fail("%s: %s" % (type(e).__name__, e))
    sys.stdout.write(json.dumps(res))


main()
