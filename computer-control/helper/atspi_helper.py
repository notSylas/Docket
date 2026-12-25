"""Fixed AT-SPI helper for the Docket computer-control `linux-atspi` backend.

Not a general tool: two operations only (`observe`, `perform`), JSON on stdin/stdout, run by the Rust backend with a
cleared environment (DISPLAY and DBUS_SESSION_BUS_ADDRESS of a disposable session only). It uses accessibility actions
only. No synthetic keyboard or pointer events are generated, so nothing here can bypass a compositor restriction.
"""
import json, os, sys, time
import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi

MAX_DEPTH, MAX_NODES = 12, 600
CLICK = ("click", "press", "activate", "toggle", "check", "uncheck", "select")


def child(node, i):
    return node.get_child_at_index(i)


def resolve(path, ancestors):
    """The node at `path` ("app@pid/window/..."), only if it is still the same process and every window and container
    above it is still called what it was when observed. A child index alone can come to mean another control."""
    first, *rest = path.split("/")
    index, _, pid = first.partition("@")
    n = Atspi.get_desktop(0)
    above = []
    for depth, p in enumerate([index] + rest):
        i = int(p)
        if i < 0 or i >= n.get_child_count():
            return None
        n = child(n, i)
        if n is None:
            return None
        if depth == 0:
            if str(n.get_process_id()) != pid:
                return None
        else:
            above.append(n.get_name() or "")
    # `above` ends with the target itself; the application is not part of the observed tree.
    return n if above[:-1] == ancestors else None


def states(n):
    st = {s.value_nick for s in n.get_state_set().get_states()}
    # GTK 4 reports SENSITIVE but never ENABLED; a disabled GTK 4 widget drops SENSITIVE (checked in the real tests).
    # Only for that toolkit: everywhere else both states are still required.
    if "sensitive" in st and "enabled" not in st and is_gtk4(n):
        st.add("enabled")
    return st


def is_gtk4(n):
    try:
        app = n.get_application()
        return app.get_toolkit_name() == "GTK" and (app.get_toolkit_version() or "").startswith("4.")
    except Exception:
        return False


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
        where = "%d@%d" % (ai, app.get_process_id())
        wins = [conv(child(app, wi), "%s/%d" % (where, wi), budget, 0) for wi in range(app.get_child_count()) if child(app, wi) is not None]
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


def scroll_bar_of(node, hops=8):
    """The vertical scroll bar of the nearest scroll pane holding `node` (or `node` itself), as (bar, value interface,
    viewport height). Only ancestors of the verified target are looked at, so this never reaches another window."""
    cur = node
    while cur is not None and hops >= 0:
        if cur.get_role_name() == "scroll pane":
            for i in range(cur.get_child_count()):
                bar = child(cur, i)
                if bar is None or bar.get_role_name() != "scroll bar":
                    continue
                st = states(bar)
                if "horizontal" in st or not {"visible", "enabled", "sensitive"} <= st:
                    continue
                value = bar.get_value_iface()
                if value is not None and value.get_maximum_value() > value.get_minimum_value():
                    extents = Atspi.Component.get_extents(bar, Atspi.CoordType.SCREEN)
                    return bar, value, extents.height
            return None
        cur, hops = cur.get_parent(), hops - 1
    return None


def scroll(n, dy):
    """GTK refuses Component.scroll_to on rows, so set the pane's scroll bar through the AT-SPI Value interface: the
    same accessibility channel, no synthetic input. Success only if the position is seen to have changed."""
    if dy == 0:
        return fail("nothing to scroll")
    found = scroll_bar_of(n)
    if found:
        bar, value, height = found
        low, high, now = value.get_minimum_value(), value.get_maximum_value(), value.get_current_value()
        # One unit of dy is most of a page, so a row is never skipped unseen.
        step = max(height * 0.8, value.get_minimum_increment(), 1.0)
        want = min(high, max(low, now + dy * step))
        if abs(want - now) < 0.5:
            return fail("already at the %s" % ("end" if dy > 0 else "start"))
        if not Atspi.Value.set_current_value(value, want):
            return fail("scroll bar refused the value")
        for _ in range(20):
            if hasattr(bar, "clear_cache_single"):
                bar.clear_cache_single()
            after = value.get_current_value()
            if (after - now) * dy > 0:
                return {"ok": True}
            time.sleep(0.05)
        return fail("scroll position did not change")
    kind = Atspi.ScrollType.BOTTOM_EDGE if dy > 0 else Atspi.ScrollType.TOP_EDGE
    # Toolkits without a readable scroll bar: ask the target itself, then its nearest ancestors.
    cur, hops = n, 0
    while cur is not None and hops < 6:
        try:
            if Atspi.Component.scroll_to(cur, kind):
                return {"ok": True}
        except Exception:
            pass
        cur, hops = cur.get_parent(), hops + 1
    return fail("scroll refused by toolkit")


def perform(req):
    n = resolve(req["path"], req["ancestors"])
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
        if "focused" in st:
            return {"ok": True}
        try:
            return {"ok": True} if Atspi.Component.grab_focus(n) else fail("focus refused")
        except Exception:
            # GTK 4.14 does not implement GrabFocus: say so, never claim it.
            return fail("this toolkit cannot move focus through accessibility")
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
        try:
            pos = Atspi.Text.get_character_count(n)
            return {"ok": True} if Atspi.EditableText.insert_text(n, pos, t, len(t.encode("utf-8"))) else fail("insert refused")
        except Exception:
            # WebKitGTK entries offer no EditableText interface.
            return fail("this control does not accept text through accessibility")
    if op == "scroll":
        return scroll(n, req["dy"])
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
