"""The window as assistive technology sees it (AT-SPI): roles, names, text, screen rectangles and states."""
import time

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402

STATES = ("SHOWING", "VISIBLE", "FOCUSED", "FOCUSABLE", "ENABLED", "SENSITIVE", "EXPANDED", "PRESSED", "EDITABLE")


class Node:
    def __init__(self, obj, depth, parent):
        self.obj, self.depth, self.parent = obj, depth, parent
        self.role, self.name = obj.get_role_name(), obj.get_name() or ""
        e = obj.get_extents(Atspi.CoordType.SCREEN) if obj.get_component_iface() else None
        self.rect = (e.x, e.y, e.width, e.height) if e else (0, 0, 0, 0)
        text = obj.get_text_iface()
        self.text = ""
        if text:
            self.text = Atspi.Text.get_text(text, 0, Atspi.Text.get_character_count(text)).replace("\ufffc", "").strip()
        states = obj.get_state_set()
        self.states = {s for s in STATES if states.contains(getattr(Atspi.StateType, s))}

    @property
    def label(self):
        return self.name or self.text

    @property
    def centre(self):
        x, y, w, h = self.rect
        return x + w // 2, y + h // 2


def tree(app_name):
    """Every node of the named application, depth first. [] while it is not there."""
    out = []

    def walk(obj, depth, parent):
        try:
            node = Node(obj, depth, parent)
            out.append(node)
            for i in range(obj.get_child_count()):
                child = obj.get_child_at_index(i)
                if child is not None:
                    walk(child, depth + 1, node)
        except Exception:  # the page changed under us
            pass

    try:
        desktop = Atspi.get_desktop(0)
        desktop.clear_cache()
        for i in range(desktop.get_child_count()):
            app = desktop.get_child_at_index(i)
            if app is not None and app.get_name() == app_name:
                app.clear_cache()
                walk(app, 0, None)
    except Exception:
        pass
    return out


class App:
    def __init__(self, name):
        self.name = name

    def nodes(self):
        return tree(self.name)

    def text(self):
        return "\n".join(n.label for n in self.nodes() if n.label)

    def find(self, label=None, role=None, contains=None):
        for n in self.nodes():
            if role and n.role != role:
                continue
            if label is not None and n.label != label:
                continue
            if contains is not None and contains not in n.label:
                continue
            return n
        return None

    def wait(self, what, seconds=30, **kw):
        end = time.time() + seconds
        while True:
            n = self.find(**kw)
            if n:
                return n
            if time.time() > end:
                raise TimeoutError(f"not on screen after {seconds}s: {what}")
            time.sleep(0.3)

    def wait_text(self, what, seconds=30):
        end = time.time() + seconds
        while True:
            text = self.text()
            if what in text:
                return text
            if time.time() > end:
                raise TimeoutError(f"text not on screen after {seconds}s: {what!r}")
            time.sleep(0.3)

    def focused(self):
        hit = [n for n in self.nodes() if "FOCUSED" in n.states]
        return hit[-1] if hit else None
