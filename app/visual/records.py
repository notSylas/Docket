"""Docket test application: a graphical viewer of one synthetic project record. It shows only what is in the text it is
given. On request it describes its own widgets, which is what the controller trusts for where things are."""
import io
import json
import sys

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, GLib, Gtk  # noqa: E402

REQUIRED = ("Lead", "Deadline")


def parse(text):
    record = {"title": "Untitled", "fields": [], "figures": [], "items": [], "history": [], "notes": []}
    section = ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("# "):
            record["title"] = line[2:].strip()
        elif line.startswith("## "):
            section = line[3:].strip().lower()
        elif not line:
            continue
        elif section == "figures" and ":" in line:
            label, value = line.lstrip("- ").split(":", 1)
            try:
                record["figures"].append((label.strip(), float(value.replace(",", ""))))
            except ValueError:
                pass
        elif section in ("items", "history", "notes"):
            record[section].append(line.lstrip("- "))
        elif not section and ":" in line:
            label, value = line.split(":", 1)
            record["fields"].append((label.strip(), value.strip()))
    return record


class Viewer:
    def __init__(self, record, width, height):
        self.record, self.dialog, self.widgets = record, None, []
        self.window = Gtk.Window(title=record["title"])
        self.window.set_decorated(False)
        self.window.set_default_size(width, height)
        self.window.set_size_request(width, height)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=14)
        self.window.add(outer)
        heading = Gtk.Label(xalign=0)
        heading.set_markup(f"<span size='x-large' weight='bold'>{GLib.markup_escape_text(record['title'])}</span>")
        outer.pack_start(heading, False, False, 0)
        grid = Gtk.Grid(column_spacing=18, row_spacing=4)
        for row, (label, value) in enumerate(record["fields"]):
            grid.attach(Gtk.Label(label=label + ":", xalign=0), 0, row, 1, 1)
            grid.attach(Gtk.Label(label=value or "—", xalign=0), 1, row, 1, 1)
        outer.pack_start(grid, False, False, 0)
        buttons = Gtk.Box(spacing=10)
        for name, run in (("Show history", self.history), ("Check record", self.check), ("Show notes", self.notes), ("Save record", self.save)):
            button = Gtk.Button(label=name)
            button.connect("clicked", lambda _b, f=run: f())
            buttons.pack_start(button, False, False, 0)
            self.widgets.append((name, "button", button))
        outer.pack_start(buttons, False, False, 0)
        line = Gtk.Box(spacing=8)
        line.pack_start(Gtk.Label(label="Comment:"), False, False, 0)
        self.comment = Gtk.Entry(placeholder_text="not saved anywhere", max_length=80)
        line.pack_start(self.comment, True, True, 0)
        self.widgets.append(("Comment", "textbox", self.comment))
        outer.pack_start(line, False, False, 0)
        self.note = Gtk.Label(xalign=0, wrap=True)
        outer.pack_start(self.note, False, False, 0)
        if record["figures"]:
            chart = self.chart(width - 28, 190)
            outer.pack_start(chart, False, False, 0)
            self.drawing = chart
        else:
            self.drawing = None
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.rows = []
        for item in record["items"]:
            label = Gtk.Label(label=item, xalign=0)
            self.list.pack_start(label, False, False, 0)
            self.rows.append(label)
        self.scroller = Gtk.ScrolledWindow()
        self.scroller.add(self.list)
        outer.pack_start(self.scroller, True, True, 0)
        self.window.show_all()
        self.window.move(0, 0)

    def chart(self, width, height):
        """The bars drawn as pixels: the figures are only in the picture, not in any widget's text."""
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
        ctx = cairo.Context(surface)
        ctx.set_source_rgb(1, 1, 1)
        ctx.paint()
        most = max(v for _, v in self.record["figures"]) or 1
        step = min(120, width // max(len(self.record["figures"]), 1))
        ctx.select_font_face("sans-serif", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        ctx.set_font_size(15)
        for i, (label, value) in enumerate(self.record["figures"]):
            bar = (height - 50) * value / most
            x = 10 + i * step
            ctx.set_source_rgb(0.17, 0.42, 0.69)
            ctx.rectangle(x, height - 24 - bar, step - 34, bar)
            ctx.fill()
            ctx.set_source_rgb(0, 0, 0)
            ctx.move_to(x, height - 30 - bar)
            ctx.show_text(f"{value:g}")
            ctx.move_to(x, height - 6)
            ctx.show_text(label)
        png = io.BytesIO()
        surface.write_to_png(png)
        loader = GdkPixbuf.PixbufLoader.new_with_type("png")
        loader.write(png.getvalue())
        loader.close()
        image = Gtk.Image.new_from_pixbuf(loader.get_pixbuf())
        image.set_halign(Gtk.Align.START)
        return image

    def modal(self, title, lines):
        dialog = Gtk.Dialog(title=title, transient_for=self.window, modal=True)
        dialog.set_decorated(False)
        dialog.set_default_size(460, 180)
        area = dialog.get_content_area()
        area.set_spacing(6)
        area.set_margin_start(16)
        area.set_margin_end(16)
        area.set_margin_top(12)
        head = Gtk.Label(xalign=0)
        head.set_markup(f"<b>{GLib.markup_escape_text(title)}</b>")
        area.add(head)
        for text in lines:
            area.add(Gtk.Label(label=text, xalign=0, wrap=True, max_width_chars=50))
        close = Gtk.Button(label="Close")
        close.connect("clicked", lambda _b: self.close_dialog())
        area.add(close)
        dialog.show_all()
        width, height = self.window.get_size()
        dialog.move(max((width - 460) // 2, 0), max((height - 180) // 3, 0))
        self.dialog = (dialog, title, lines, close)

    def close_dialog(self):
        if self.dialog:
            self.dialog[0].destroy()
            self.dialog = None

    def history(self):
        self.modal("History", self.record["history"] or ["No history is recorded."])

    def check(self):
        have = dict(self.record["fields"])
        missing = [label for label in REQUIRED if not have.get(label)]
        if missing:
            self.modal("Record check failed", [f"E-17: {' and '.join(missing)} missing from this record."])
        else:
            self.modal("Record check passed", ["Lead and Deadline are both present."])

    def notes(self):
        self.note.set_text("" if self.note.get_text() else " ".join(self.record["notes"]) or "There are no notes.")

    def save(self):
        self.note.set_text("Saved.")

    def box(self, widget):
        """Screen pixels of a widget, or None when it is not on the screen."""
        if not widget.get_mapped():
            return None
        top = widget.get_toplevel()
        at = widget.translate_coordinates(top, 0, 0)
        if at is None:
            return None
        _, x, y = top.get_window().get_origin()
        scale = widget.get_scale_factor()
        size = widget.get_allocation()
        return [(x + at[0]) * scale, (y + at[1]) * scale, size.width * scale, size.height * scale]

    def state(self):
        widgets = []
        for name, kind, widget in self.widgets:
            entry = {"name": name, "kind": kind, "box": self.box(widget), "covered": self.dialog is not None}
            if kind == "textbox":
                entry.update(value=widget.get_text(), placeholder=widget.get_placeholder_text() or "")
            widgets.append(entry)
        dialog = None
        if self.dialog:
            _, title, lines, close = self.dialog
            dialog = {"title": title, "lines": lines}
            widgets.append({"name": "Close", "kind": "button", "box": self.box(close), "covered": False})
        view = self.scroller.get_allocation()
        top = self.scroller.get_vadjustment().get_value()
        shown = []
        for item, label in zip(self.record["items"], self.rows):
            area = label.get_allocation()
            if area.y + area.height > top and area.y < top + view.height:
                shown.append(item)
        return {"title": self.record["title"], "fields": self.record["fields"], "widgets": widgets, "dialog": dialog,
                "note": self.note.get_text(), "items_shown": shown, "items": len(self.record["items"]), "list": self.box(self.scroller),
                "chart": self.box(self.drawing) if self.drawing else None}


def main():
    with open(sys.argv[1], encoding="utf-8") as f:
        record = parse(f.read())
    viewer = Viewer(record, int(sys.argv[2]), int(sys.argv[3]))

    def asked(source, _condition):
        line = source.readline()
        if not line:
            Gtk.main_quit()
            return False
        if line.strip() == "state":
            print(json.dumps(viewer.state()), flush=True)
        return True

    GLib.io_add_watch(sys.stdin, GLib.IO_IN | GLib.IO_HUP, asked)
    Gtk.main()


if __name__ == "__main__":
    main()
