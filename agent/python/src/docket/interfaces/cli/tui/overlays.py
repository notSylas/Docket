"""Modal overlays for Screen A.

Every overlay renders itself into a list of fixed-width rows (a bordered box),
handles a small set of abstract keys, and talks to the application only through
the ``ui`` object (see ``app.TuiApp``). Overlays never touch a backend directly:
what they show comes from ``ui`` (world, readiness, job, answers) and the
backend protocol attributes (modes, models, labels).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

from docket.interfaces.cli.tui import fake_data as fd
from docket.interfaces.cli.tui.model import Scope, coverage_text
from docket.interfaces.cli.tui.textfmt import (
    Row,
    cw,
    fit_row,
    inline_tokens,
    middle_ellipsis,
    pad_cell,
    plain,
    render_grid,
    render_markdown,
    row_width,
    truncate,
    unique_path_labels,
    wrap_text,
    wrap_tokens,
)
from docket.interfaces.cli.tui.theme import THEME_LABELS, THEMES, Glyphs

SEL = "class:selected"
MUTED = "class:muted"
TEXT = "class:text"


@dataclass
class Btn:
    key: str
    label: str
    enabled: bool = True
    why: str = ""
    hot: str = ""


@dataclass
class Entry:
    key: str
    label: str
    sub: str = ""
    tag: str = ""
    tag_style: str = MUTED
    enabled: bool = True
    hint: str = ""
    data: Any = None
    extra: Any = None


MAX_OVERLAY_WIDTH = 100


def overlay_width(cols: int) -> int:
    """One rule for every overlay: capped at 100, two columns short of the
    terminal from 80 up (centred by the float), the whole width below 80."""
    if cols >= 80:
        return min(MAX_OVERLAY_WIDTH, cols - 2)
    return cols


def kv_rows(items: list[tuple[str, str, str]], iw: int, label_w: int | None = None) -> list[Row]:
    """Two-column label/value rows; values wrap under the value column.

    Items are (label, value, style). An empty label continues the previous value.
    """
    if not items:
        return []
    lw = label_w if label_w is not None else min(max(cw(k) for k, _v, _s in items) + 2, 26)
    rows: list[Row] = []
    for k, v, style in items:
        label = (k + " " * max(lw - cw(k), 0)) if k else " " * lw
        rows.extend(wrap_tokens([(MUTED, label)] + inline_tokens(v, style or TEXT), iw, " " * lw, ""))
    return rows


def status_style(status: str) -> str:
    return {fd.READY: "class:ready", fd.FAILED: "class:failed", fd.DISCONNECTED: "class:disconnected"}.get(status, MUTED)


class Overlay:
    name = "overlay"
    title = "Overlay"
    filterable = False  # typed characters go to the filter / input field
    has_list = True
    placeholder = "type to filter"

    def __init__(self, ui: Any) -> None:
        self.ui = ui
        self.sel = 0
        self.scroll = 0
        self.filter_text = ""
        self.msg = ""
        self.msg_style = "class:attention"
        self.stop = 0
        self.stop = self._initial_stop()

    # ---- to override -----------------------------------------------------
    def entries(self) -> list[Entry]:
        return []

    def buttons(self) -> list[Btn]:
        return [Btn("close", "Close")]

    def hint(self) -> str:
        return "Esc close"

    def preface(self, iw: int) -> list[Row]:
        return []

    def postface(self, iw: int) -> list[Row]:
        return []

    def entry_row(self, e: Entry, selected: bool, iw: int) -> Row:
        mark = "▸ " if selected else "  "
        style = TEXT if e.enabled else MUTED
        row: Row = [(style, mark + e.label)]
        tail = ""
        if e.sub:
            tail = e.sub
        left_w = row_width(row)
        tag_w = cw(e.tag) + 2 if e.tag else 0
        room = iw - left_w - tag_w - 2
        if tail and room > 3:
            shown_tail = middle_ellipsis(tail, room) if "/" in tail else truncate(tail, room)
            row.append((MUTED, "  " + shown_tail))
        used = row_width(row)
        if e.tag:
            row.append(("", " " * max(iw - used - cw(e.tag), 1)))
            row.append((e.tag_style, e.tag))
        row = fit_row(row, iw)
        if selected:
            row = [(SEL + " " + s if s else SEL, t) for s, t in row]
        return row

    def activate(self, entry: Entry) -> None:
        pass

    def press(self, key: str) -> None:
        if key == "close":
            self.ui.close_top()

    def on_enter_input(self) -> None:
        es = self.entries()
        if es:
            self.activate(es[min(self.sel, len(es) - 1)])

    def can_close(self) -> bool:
        return True

    def left_right(self, delta: int) -> None:
        """Left/Right while a list row is selected (settings fields)."""

    # ---- structure -------------------------------------------------------
    def stops(self) -> list[tuple[str, int]]:
        out: list[tuple[str, int]] = []
        if self.has_list:
            out.append(("list", 0))
        out.extend(("buttons", i) for i in range(len(self.buttons())))
        return out

    def _initial_stop(self) -> int:
        return 0

    @property
    def zone(self) -> str:
        s = self.stops()
        return s[min(self.stop, len(s) - 1)][0] if s else "list"

    @property
    def btn_index(self) -> int:
        s = self.stops()
        return s[min(self.stop, len(s) - 1)][1] if s else 0

    # ---- keys ------------------------------------------------------------
    def key(self, k: str) -> None:
        self.msg = ""
        handler = getattr(self, "k_" + k.replace("-", "_"), None)
        if handler:
            handler()

    def _clamp_sel(self) -> None:
        n = len(self.entries())
        self.sel = 0 if n == 0 else max(0, min(self.sel, n - 1))

    def k_up(self) -> None:
        if self.zone == "list" and self.has_list:
            self.sel -= 1
            self._clamp_sel()
        else:
            self.scroll = max(0, self.scroll - 1)

    def k_down(self) -> None:
        if self.zone == "list" and self.has_list:
            self.sel += 1
            self._clamp_sel()
        else:
            self.scroll += 1

    def k_pageup(self) -> None:
        self.scroll = max(0, self.scroll - 8)

    def k_pagedown(self) -> None:
        self.scroll += 8

    def k_home(self) -> None:
        if self.zone == "list":
            self.sel = 0
        self.scroll = 0

    def k_end(self) -> None:
        if self.zone == "list":
            self.sel = max(len(self.entries()) - 1, 0)

    def k_tab(self) -> None:
        n = len(self.stops())
        if n:
            self.stop = (self.stop + 1) % n

    def k_s_tab(self) -> None:
        n = len(self.stops())
        if n:
            self.stop = (self.stop - 1) % n

    def k_left(self) -> None:
        if self.zone == "buttons":
            first = next((i for i, s in enumerate(self.stops()) if s[0] == "buttons"), 0)
            self.stop = max(first, self.stop - 1)
        elif self.zone == "list":
            self.left_right(-1)

    def k_right(self) -> None:
        if self.zone == "buttons":
            self.stop = min(len(self.stops()) - 1, self.stop + 1)
        elif self.zone == "list":
            self.left_right(1)

    def k_enter(self) -> None:
        if self.zone == "buttons":
            btns = self.buttons()
            if not btns:
                return
            b = btns[min(self.btn_index, len(btns) - 1)]
            if not b.enabled:
                self.msg = b.why or "Unavailable."
                return
            self.press(b.key)
        else:
            self.on_enter_input()

    def k_backspace(self) -> None:
        if self.filterable and self.filter_text:
            self.filter_text = self.filter_text[:-1]
            self.sel = 0

    def k_c_u(self) -> None:
        if self.filterable:
            self.filter_text = ""
            self.sel = 0

    def text(self, s: str) -> None:
        self.msg = ""
        if self.filterable:
            self.filter_text += s.replace("\n", " ")
            self.sel = 0
            return
        if len(s) == 1:
            for b in self.buttons():
                if b.hot and b.hot == s.lower():
                    if b.enabled:
                        self.press(b.key)
                    else:
                        self.msg = b.why or "Unavailable."
                    return

    # ---- rendering -------------------------------------------------------
    def build_body(self, iw: int) -> tuple[list[Row], int | None]:
        rows = list(self.preface(iw))
        sel_row = None
        es = self.entries()
        self._clamp_sel()
        for i, e in enumerate(es):
            if i == self.sel:
                sel_row = len(rows)
            rows.append(self.entry_row(e, i == self.sel and self.zone == "list", iw))
        if not es and self.has_list and self.empty_text():
            rows.append([(MUTED, self.empty_text())])
        rows.extend(self.postface(iw))
        return rows, sel_row

    def empty_text(self) -> str:
        return "Nothing matches."

    def filter_row(self, iw: int) -> Row:
        shown = self.filter_text if self.filter_text else self.placeholder
        style = TEXT if self.filter_text else MUTED
        cursor = "▏" if self.zone == "list" else ""
        return [(MUTED, "Find: "), (style, shown), ("class:accent", cursor)]

    def compose(self, w: int, hmax: int, g: Glyphs, fill: bool = False) -> list[Row]:
        pad = 2 if w >= 80 else 1
        iw = max(w - 2 - 2 * pad, 10)
        body, sel_row = self.build_body(iw)
        if self.filterable:
            body = [self.filter_row(iw), []] + body
            sel_row = None if sel_row is None else sel_row + 2
        # chrome: buttons (wrapped), blank, hint, msg
        btn_rows = self._button_rows(iw)
        hint_rows = wrap_text(self.hint(), iw, MUTED)
        msg_rows = wrap_text(self.msg, iw, self.msg_style) if self.msg else []
        chrome = 2 + 1 + len(btn_rows) + len(hint_rows) + len(msg_rows)
        avail = max(hmax - chrome, 1)
        more = ""
        if len(body) > avail:
            avail = max(avail - 1, 1)  # one row for the "n above / n below" line
            self.scroll = max(0, min(self.scroll, len(body) - avail))
            if sel_row is not None and self.zone == "list":
                if sel_row < self.scroll:
                    self.scroll = sel_row
                elif sel_row >= self.scroll + avail:
                    self.scroll = sel_row - avail + 1
            shown = body[self.scroll : self.scroll + avail]
            above, below = self.scroll, len(body) - self.scroll - avail
            more = f"{above} above · {below} below · PgUp/PgDn to scroll"
        else:
            self.scroll = 0
            shown = body
        out: list[Row] = []
        title = f" {self.title} "
        top_fill = max(w - 2 - 1 - cw(title), 0)
        out.append(
            [("class:border.focus", g.tl + g.h), ("class:title", title), ("class:border.focus", g.h * top_fill + g.tr)]
        )

        def line(content: Row) -> Row:
            inner = fit_row(content, iw)
            return [
                ("class:border", g.v),
                ("", " " * pad),
                *inner,
                ("", " " * pad),
                ("class:border", g.v),
            ]

        for r in shown:
            out.append(line(r))
        if more:
            out.append(line([(MUTED, more)]))
        if fill:
            used = 1 + len(shown) + (1 if more else 0) + 1 + len(btn_rows) + len(msg_rows) + len(hint_rows) + 1
            for _ in range(max(hmax - used, 0)):
                out.append(line([]))
        out.append(line([]))
        for r in btn_rows:
            out.append(line(r))
        for r in msg_rows:
            out.append(line(r))
        for r in hint_rows:
            out.append(line(r))
        out.append([("class:border", g.bl + g.h * (w - 2) + g.br)])
        return out

    def _button_rows(self, iw: int) -> list[Row]:
        toks = []
        btns = self.buttons()
        for i, b in enumerate(btns):
            focused = self.zone == "buttons" and self.btn_index == i
            if not b.enabled:
                style = "class:button.disabled"
            elif focused:
                style = "class:button.focus"
            else:
                style = "class:button"
            # one shape for every state: [ Label ]; a leading arrow marks focus
            mark = "▸" if focused else " "
            label = f"{mark}[ {b.label} ]"
            toks.append((style, label))
            toks.append(("", " "))
        rows: list[Row] = [[]]
        used = 0
        for style, label in toks:
            if label == " ":
                if used:
                    rows[-1].append(("", " "))
                    used += 1
                continue
            if used + cw(label) > iw and rows[-1]:
                rows.append([])
                used = 0
            rows[-1].append((style, label))
            used += cw(label)
        return [r for r in rows if r] or [[]]


# ---------------------------------------------------------------------------
# Command palette
# ---------------------------------------------------------------------------


class PaletteOverlay(Overlay):
    name = "palette"
    title = "Commands"
    filterable = True
    placeholder = "type a command or description"

    def _query(self) -> tuple[str, str]:
        text = self.filter_text.strip().lstrip("/")
        token, _, arg = text.partition(" ")
        return token.lower(), arg.strip()

    def entries(self) -> list[Entry]:
        q, _arg = self._query()
        out: list[tuple[int, Entry]] = []
        for e in self.ui.palette_entries():
            aliases = (e.data or "").lower().split()
            if not q:
                rank = 4
            elif q == e.key or q in aliases:
                rank = 0
            elif e.key.startswith(q):
                rank = 1
            elif any(a.startswith(q) for a in aliases):
                rank = 2
            elif q in f"{e.key} {e.sub}".lower():
                rank = 3
            else:
                continue
            out.append((rank, e))
        out.sort(key=lambda t: t[0])
        return [e for _r, e in out]

    def empty_text(self) -> str:
        return "No command matches. Backspace to widen the search."

    def entry_row(self, e: Entry, selected: bool, iw: int) -> Row:
        if not e.enabled:
            e = Entry(e.key, e.label, e.sub, "unavailable", "class:attention", False, e.hint, e.data)
        return super().entry_row(e, selected, iw)

    def buttons(self) -> list[Btn]:
        return [Btn("close", "Close")]

    def hint(self) -> str:
        return "Type to filter · Up/Down select · Enter run · Esc close"

    def postface(self, iw: int) -> list[Row]:
        es = self.entries()
        if es and 0 <= self.sel < len(es) and not es[self.sel].enabled:
            return [[], [("class:attention", "Unavailable: "), (MUTED, es[self.sel].hint)]]
        return []

    def activate(self, entry: Entry) -> None:
        if not entry.enabled:
            self.msg = entry.hint or "Unavailable."
            return
        _q, arg = self._query()
        self.ui.close_top()
        self.ui.run_command(entry.key, arg)

    def on_enter_input(self) -> None:
        if not self.entries() and self.filter_text.strip():
            # Not in the palette: treat it as a typed command so the usual
            # unknown-command / "did you mean" feedback applies.
            text = self.filter_text.strip().lstrip("/")
            self.ui.close_top()
            self.ui.run_text("/" + text)
            return
        super().on_enter_input()


# ---------------------------------------------------------------------------
# Scope picker
# ---------------------------------------------------------------------------


class ScopeOverlay(Overlay):
    name = "scope"
    title = "Search scope"
    filterable = True
    placeholder = "filter sources and folders"

    def __init__(self, ui: Any) -> None:
        self.files_mode = False
        super().__init__(ui)

    def entries(self) -> list[Entry]:
        q = self.filter_text.strip().lower()
        cur = self.ui.scope
        out: list[Entry] = []
        if not self.files_mode:
            if not q or "all" in q:
                out.append(Entry("all", "All ready sources", "everything searchable", "current" if cur.kind == "all" else "", data=Scope()))
            for s in self.ui.world.sources:
                if q and q not in s.name.lower() and q not in s.path.lower():
                    continue
                ok = s.status == fd.READY
                tag = "current" if cur.kind == "source" and cur.source_id == s.id else ""
                out.append(
                    Entry(
                        s.id,
                        s.name,
                        s.path if ok else f"{fd.STATUS_LABEL[s.status]} — not searchable",
                        tag,
                        "class:accent",
                        ok,
                        "This source is not searchable until it is ready.",
                        Scope("source", s.id),
                    )
                )
            out.extend(self._folder_entries(q, cur))
        else:
            names: dict[str, int] = {}
            for s in self.ui.world.sources:
                if s.status == fd.READY:
                    for f in s.files:
                        if f.status == fd.FILE_READY:
                            names[f.path.rsplit("/", 1)[-1]] = names.get(f.path.rsplit("/", 1)[-1], 0) + 1
            for s in self.ui.world.sources:
                if s.status != fd.READY:
                    continue
                for f in s.files:
                    if f.status != fd.FILE_READY:
                        continue
                    base = f.path.rsplit("/", 1)[-1]
                    if q and q not in f.path.lower():
                        continue
                    sub = s.path + "/" + f.path if names.get(base, 0) > 1 else s.name
                    out.append(Entry(f"{s.id}:{f.path}", f.path, sub, "", MUTED, True, "", Scope("file", s.id, f.path)))
        return out

    # Without a filter, list folders only when there are few of them; with a
    # filter, list every folder that matches.
    _FOLDERS_UNFILTERED_MAX = 30

    def _folder_entries(self, q: str, cur: Any) -> list[Entry]:
        found: list[tuple[Any, str]] = []
        for s in self.ui.world.sources:
            if s.status != fd.READY:
                continue
            seen: set[str] = set()
            for f in s.files:
                if f.status != fd.FILE_READY:
                    continue
                parts = f.path.split("/")[:-1]
                for i in range(1, len(parts) + 1):
                    seen.add("/".join(parts[:i]))
            found.extend((s, d) for d in sorted(seen))
        if not q and len(found) > self._FOLDERS_UNFILTERED_MAX:
            return []
        out: list[Entry] = []
        for s, d in found:
            if q and q not in d.lower() and q not in s.name.lower():
                continue
            tag = "current" if cur.kind == "folder" and cur.source_id == s.id and cur.file_path == d else ""
            out.append(Entry(f"{s.id}:{d}/", f"{s.name} / {d}/", "folder", tag, MUTED, True, "", Scope("folder", s.id, d)))
        return out

    def empty_text(self) -> str:
        return "No file, folder or source matches that text."

    def buttons(self) -> list[Btn]:
        if self.files_mode:
            return [Btn("sources", "Back to sources", hot="b"), Btn("close", "Close")]
        return [Btn("files", "Find a file", hot="f"), Btn("close", "Close")]

    def hint(self) -> str:
        if self.files_mode:
            return "Type to search files · Enter select · Esc close"
        return "Type to filter · Up/Down select · Enter select · Tab actions · Esc close"

    def press(self, key: str) -> None:
        if key == "files":
            self.files_mode = True
            self.filter_text, self.sel = "", 0
            self.stop = 0
        elif key == "sources":
            self.files_mode = False
            self.filter_text, self.sel = "", 0
            self.stop = 0
        else:
            super().press(key)

    def activate(self, entry: Entry) -> None:
        if not entry.enabled:
            self.msg = entry.hint
            return
        self.ui.close_top()
        self.ui.set_scope(entry.data)


# ---------------------------------------------------------------------------
# Mode picker
# ---------------------------------------------------------------------------


class ModeOverlay(Overlay):
    name = "mode"
    title = "Answering mode"

    def entries(self) -> list[Entry]:
        out = []
        for key, label, desc, ok, why in self.ui.backend.modes:
            out.append(
                Entry(
                    key,
                    label,
                    desc,
                    "current" if key == self.ui.mode else ("unavailable" if not ok else ""),
                    "class:attention" if not ok else "class:accent",
                    ok,
                    why,
                )
            )
        return out

    def postface(self, iw: int) -> list[Row]:
        es = self.entries()
        if es and not es[self.sel].enabled:
            return [[], [("class:attention", "Unavailable: "), (MUTED, es[self.sel].hint)]]
        return []

    def hint(self) -> str:
        return "Up/Down select · Enter accept · Esc close"

    def activate(self, entry: Entry) -> None:
        if not entry.enabled:
            self.msg = entry.hint
            return
        self.ui.close_top()
        self.ui.set_mode(entry.key)


# ---------------------------------------------------------------------------
# Sources panel
# ---------------------------------------------------------------------------


class SourcesOverlay(Overlay):
    name = "sources"
    title = "Sources"
    filterable = True
    placeholder = "filter sources"

    def __init__(self, ui: Any) -> None:
        self.expanded = False
        super().__init__(ui)

    def entries(self) -> list[Entry]:
        q = self.filter_text.strip().lower()
        out = []
        if not self.ui.world.sources and not q:
            for path, n, types in getattr(self.ui, "suggested_folders", ()):
                name = path.rstrip("/").rsplit("/", 1)[-1] or path
                sub = f"{n} document{'s' if n != 1 else ''}" + (f" ({types})" if types else "")
                out.append(Entry(path, name, sub, "", MUTED, True, data=("suggest", path)))
            return out
        for s in self.ui.world.sources:
            if q and q not in s.name.lower() and q not in s.path.lower():
                continue
            if s.status == fd.READY:
                sub = f"{s.searchable} searchable" + (f" · {s.count(fd.FILE_FAILED)} failed" if s.count(fd.FILE_FAILED) else "")
            else:
                sub = ""
            out.append(Entry(s.id, s.name, sub, fd.STATUS_LABEL[s.status], status_style(s.status), True, data=s))
        return out

    def empty_text(self) -> str:
        if not self.ui.world.sources:
            return "No sources yet. Choose Add folder to register one and start indexing."
        return "No source matches that text."

    def _selected(self):
        es = self.entries()
        data = es[min(self.sel, len(es) - 1)].data if es else None
        return None if isinstance(data, tuple) else data

    def buttons(self) -> list[Btn]:
        s = self._selected()
        none = "Select a source first."
        return [
            Btn("add", "Add folder", hot="a"),
            Btn("refresh", "Refresh", s is not None and s.status == fd.READY, none if s is None else "Only a Ready source can be refreshed.", "r"),
            Btn("retry", "Retry", s is not None and s.status == fd.FAILED, none if s is None else "Retry applies to a Failed source.", "t"),
            Btn("reconnect", "Reconnect", s is not None and s.status == fd.DISCONNECTED, none if s is None else "Reconnect applies to a Disconnected source.", "c"),
            Btn(
                "disconnect",
                "Disconnect",
                s is not None and s.status in (fd.READY, fd.FAILED),
                none if s is None else ("This source is already disconnected." if s.status == fd.DISCONNECTED else "This source cannot be disconnected from here."),
                "d",
            ),
            Btn("details", "Hide details" if self.expanded else "Details", s is not None, none, "i"),
            Btn(
                "failed",
                "Failed files",
                s is not None and s.count(fd.FILE_FAILED) > 0,
                none if s is None else "No file in this folder needs attention.",
                "f",
            ),
            Btn(
                "narrow",
                "Narrow...",
                s is not None and s.status == fd.READY and not self.ui.backend.demo,
                none if s is None else "Narrowing applies to a Ready folder.",
                "n",
            ),
            Btn("update", "Update now", self._can_update(), self._update_why(), "u"),
            *self._pause_buttons(s),
            Btn("close", "Close"),
        ]

    def _pause_buttons(self, s) -> list[Btn]:
        """[Pause updates] / [Resume updates] for the selected folder; only
        where automatic updates exist (not in the demo)."""
        if not getattr(self.ui, "freshness_supported", False):
            return []
        paused = s is not None and s.updates_paused
        return [
            Btn(
                "pause",
                "Resume updates" if paused else "Pause updates",
                s is not None and s.status in (fd.READY, fd.FAILED),
                "Select a folder first." if s is None else "Only a connected folder can be paused.",
                "p",
            )
        ]

    def _can_update(self) -> bool:
        h = self.ui.health
        return h is not None and not h.empty and not self.ui.busy

    def _update_why(self) -> str:
        h = self.ui.health
        if self.ui.busy:
            return "Wait for the current work to finish."
        if h is None:
            return "Docket is still checking."
        return "Everything is up to date."

    def hint(self) -> str:
        return "Type to filter · Tab actions · Enter toggles details · Esc close"

    FILE_SHORT = {fd.FILE_READY: "Ready", fd.FILE_FAILED: "Failed", fd.FILE_PENDING: "Pending", fd.FILE_EMPTY: "No text"}

    def detail_rows(self, s, iw: int) -> list[Row]:
        counts = (
            f"{s.count(fd.FILE_READY)} ready · {s.count(fd.FILE_FAILED)} failed · "
            f"{s.count(fd.FILE_PENDING)} pending · {s.count(fd.FILE_EMPTY)} no text"
        )
        lw = 13
        short = middle_ellipsis(s.path, max(iw - lw, 8))
        items = [
            ("Path", short, TEXT),
            ("State", fd.STATUS_LABEL[s.status], status_style(s.status)),
            ("Last indexed", s.last_indexed, TEXT),
            ("Files", counts, TEXT),
        ]
        if s.updates_paused:
            items.append(("Updates", "Paused - resume to keep it current", "class:attention"))
        if self.expanded and short != s.path:
            items.insert(1, ("Full path", s.path, TEXT))
        rows: list[Row] = [[("class:title", s.name)]] + kv_rows(items, iw, lw)
        if s.note:
            rows.extend(wrap_text(s.note, iw, "class:attention"))
        files = s.files if self.expanded else [f for f in s.files if f.status in (fd.FILE_FAILED, fd.FILE_EMPTY)]
        if files:
            rows.append([])
            rows.append([(MUTED, "All files" if self.expanded else "Needs a look")])
            name_w = max(min(max(cw(f.path) for f in files), max(iw // 2, 14)), 8)
            for f in files:
                style = "class:failed" if f.status == fd.FILE_FAILED else (MUTED if f.status != fd.FILE_READY else "class:ready")
                extra = f.error if f.error else (f"{f.chunks} chunks" if f.status == fd.FILE_READY else "")
                rows.extend(
                    wrap_tokens(
                        [
                            (TEXT, pad_cell(middle_ellipsis(f.path, name_w), name_w, False)),
                            ("", "  "),
                            (style, pad_cell(self.FILE_SHORT[f.status], 8, False)),
                            ("", "  "),
                            *inline_tokens(extra, MUTED),
                        ],
                        iw,
                        " " * (2 + name_w + 2 + 8 + 2),
                        "  ",
                    )
                )
        return rows

    def build_body(self, iw: int) -> tuple[list[Row], int | None]:
        rows, sel = self._build_list_body(iw)
        line = self.ui.health_line()
        if line:
            h = self.ui.health
            style = "class:attention" if h is not None and not h.empty else MUTED
            rows = [[(MUTED, "Library health: "), (style, line)], []] + rows
            sel = None if sel is None else sel + 2
        return rows, sel

    def _build_list_body(self, iw: int) -> tuple[list[Row], int | None]:
        es = self.entries()
        self._clamp_sel()
        s = self._selected()
        lw = 34 if iw >= 74 else iw
        list_rows: list[Row] = []
        sel_row = None
        for i, e in enumerate(es):
            selected = i == self.sel and self.zone == "list"
            if i == self.sel:
                sel_row = len(list_rows)
            head = Entry(e.key, e.label, "", e.tag, e.tag_style, e.enabled, e.hint, e.data)
            list_rows.append(self.entry_row(head, selected, lw))
            if e.sub:
                sub = fit_row([(MUTED, "    " + truncate(e.sub, lw - 4))], lw)
                if selected:
                    sub = [(SEL + " " + st if st else SEL, t) for st, t in sub]
                list_rows.append(sub)
        if not es:
            list_rows = [[(MUTED, self.empty_text())]]
        detail = self.detail_rows(s, iw if iw < 74 else iw - 37) if s else []
        if iw >= 74:
            rw = iw - 37
            rows: list[Row] = []
            n = max(len(list_rows), len(detail))
            for i in range(n):
                left = fit_row(list_rows[i], lw) if i < len(list_rows) else [("", " " * lw)]
                right = detail[i] if i < len(detail) else []
                rows.append(left + [("class:border", " │ ")] + fit_row(right, rw))
            return rows, sel_row
        rows = list_rows + ([[]] + detail if detail else [])
        return rows, sel_row

    def press(self, key: str) -> None:
        s = self._selected()
        if key == "add":
            self.ui.push(AddFolderOverlay(self.ui))
        elif key == "details":
            self.expanded = not self.expanded
        elif key == "refresh" and s:
            self.ui.start_job(s, "Refreshing", "")
        elif key == "retry" and s:
            self.ui.start_job(s, "Retrying", "ready")
        elif key == "reconnect" and s:
            self.ui.reconnect_source(s)
        elif key == "update":
            self.ui.close_top()
            self.ui.update_now()
        elif key == "failed" and s:
            self.ui.push(FailedFilesOverlay(self.ui, s.id))
        elif key == "narrow" and s:
            self.ui.begin_narrow(s)
        elif key == "pause" and s:
            self.ui.toggle_updates(s)
        elif key == "disconnect" and s:
            self.ui.push(
                ConfirmOverlay(
                    self.ui,
                    f"Disconnect {s.name}?",
                    f"{s.name} will stop being searched. Your original files and Docket's stored copies are kept, and you can reconnect later."
                    + (" (Demo: nothing is changed on disk.)" if self.ui.backend.demo else ""),
                    [("Disconnect", lambda: self.ui.disconnect_source(s.id)), ("Keep connected", None)],
                    default=1,
                )
            )
        else:
            super().press(key)

    def activate(self, entry: Entry) -> None:
        if isinstance(entry.data, tuple):  # a suggested folder (empty library)
            self.ui.open_folder(entry.data[1])
            return
        self.expanded = not self.expanded


# ---------------------------------------------------------------------------
# Failed files: the stored reason in plain words, Retry, Ignore this file
# ---------------------------------------------------------------------------


class FailedFilesOverlay(Overlay):
    name = "failed-files"
    title = "Files that need attention"

    def __init__(self, ui: Any, source_id: str) -> None:
        self.source_id = source_id
        super().__init__(ui)

    def _source(self):
        return self.ui.world.find(self.source_id)

    def entries(self) -> list[Entry]:
        s = self._source()
        if s is None:
            return []
        return [
            Entry(f.path, f.path, f.error or "Docket could not read this file.", "Failed", "class:failed", data=f)
            for f in s.files
            if f.status == fd.FILE_FAILED
        ]

    def empty_text(self) -> str:
        return "No file needs attention. Everything here was read."

    def entry_row(self, e: Entry, selected: bool, iw: int) -> Row:
        return super().entry_row(Entry(e.key, e.label), selected, iw)

    def build_body(self, iw: int) -> tuple[list[Row], int | None]:
        rows: list[Row] = []
        sel_row = None
        self._clamp_sel()
        es = self.entries()
        s = self._source()
        if s is not None:
            rows.extend(wrap_text(f"In {s.name}. Retry reads a file again; Ignore this file leaves it out for good (the file itself is never touched).", iw, MUTED))
            rows.append([])
        for i, e in enumerate(es):
            if i == self.sel:
                sel_row = len(rows)
            rows.append(self.entry_row(e, i == self.sel and self.zone == "list", iw))
            rows.extend(wrap_tokens(inline_tokens(e.sub, "class:failed"), iw, "    "))
        if not es:
            rows.append([(MUTED, self.empty_text())])
        return rows, sel_row

    def _selected(self):
        es = self.entries()
        return es[min(self.sel, len(es) - 1)].data if es else None

    def buttons(self) -> list[Btn]:
        f = self._selected()
        none = "Select a file first."
        return [
            Btn("retry", "Retry", f is not None, none, "r"),
            Btn("ignore", "Ignore this file", f is not None, none, "i"),
            Btn("close", "Close"),
        ]

    def hint(self) -> str:
        return "Up/Down choose a file · Tab actions · Esc close"

    def activate(self, entry: Entry) -> None:
        self.press("retry")

    def press(self, key: str) -> None:
        f = self._selected()
        s = self._source()
        if key == "retry" and f and s:
            self.ui.close_top()
            self.ui.retry_file(s, f.path)
        elif key == "ignore" and f and s:
            self.ui.ignore_file(s, f.path)
            if not self.entries():
                self.ui.close_top()
        else:
            super().press(key)


# ---------------------------------------------------------------------------
# Add folder
# ---------------------------------------------------------------------------


class AddFolderOverlay(Overlay):
    name = "add"
    title = "Add folder"
    filterable = True
    placeholder = "/path/to/folder"

    def __init__(self, ui: Any) -> None:
        self.broad_ok = False
        self.waiting = False  # a native folder dialog is open (Browse...)
        self._wait_token = 0
        super().__init__(ui)

    def entries(self) -> list[Entry]:
        t = self._path()
        if not t:
            return []
        return [Entry(p, p, "", "", MUTED, True, "", p) for p in self.ui.backend.folder_suggestions(t)]

    def _path(self) -> str:
        t = self.filter_text.strip()
        if len(t) >= 2 and t[0] == t[-1] and t[0] in "'\"":
            t = t[1:-1]
        return t.replace("\\ ", " ")

    def filter_row(self, iw: int) -> Row:
        shown = self.filter_text or self.placeholder
        return [(MUTED, "Folder: "), (TEXT if self.filter_text else MUTED, shown), ("class:accent", "▏")]

    def empty_text(self) -> str:
        return ""

    def preface(self, iw: int) -> list[Row]:
        rows = wrap_text(
            f"Docket reads {self.ui.backend.supported_formats} in this folder and its subfolders, then starts indexing right away. Original files are never changed.",
            iw,
            MUTED,
        )
        rows.append([])
        if self.waiting:
            rows.append([("class:attention", "Waiting for the folder dialog... Esc stops waiting.")])
            rows.append([])
        return rows

    def build_body(self, iw: int):
        rows, sel = super().build_body(iw)
        if self.entries():
            # label the suggestion rows (they follow the explanatory note)
            at = len(self.preface(iw))
            rows.insert(at, [(MUTED, "Suggestions (Enter fills the path):")])
            sel = None if sel is None else sel + 1
        return rows, sel

    def buttons(self) -> list[Btn]:
        out = [Btn("add", "Add and index")]
        if self.ui.picker_available():
            out.append(Btn("browse", "Browse...", not self.waiting, "The folder dialog is already open."))
        out.append(Btn("cancel", "Cancel"))
        return out

    def hint(self) -> str:
        return "Paste or type a path (quotes and spaces are fine) · Enter add · Esc cancel"

    def consume_escape(self) -> bool:
        """Esc while waiting for the dialog only stops waiting; a dialog that
        is still open is left to the user."""
        if self.waiting:
            self.waiting = False
            self._wait_token += 1
            self.msg = "Stopped waiting. If the dialog is still open, close it there."
            return True
        return False

    def _browse(self) -> None:
        if self.waiting:
            return
        self.waiting = True
        self._wait_token += 1
        token = self._wait_token
        self.ui.browse_folder(self._path(), lambda res: self._picked(token, res))

    def _picked(self, token: int, res: Any) -> None:
        if token != self._wait_token or not self.waiting:
            return  # stopped waiting; the late answer is ignored
        self.waiting = False
        if getattr(res, "path", None):
            self.submit_path(res.path)
        elif getattr(res, "cancelled", False):
            self.msg = "No folder was chosen."
        else:
            why = getattr(res, "error", "") or getattr(res, "unavailable", "") or "The folder dialog could not be used."
            self.msg = f"{why} You can still type the path."

    def submit_path(self, path: str) -> None:
        """Fill the path and run the same check/plan flow as Enter."""
        self.filter_text = path
        self.sel = 0
        self.broad_ok = False
        self._submit()

    def on_enter_input(self) -> None:
        es = self.entries()
        if es and 0 <= self.sel < len(es):
            self.filter_text = es[self.sel].data
            self.sel = 0
            return
        self._submit()

    def press(self, key: str) -> None:
        if key == "add":
            self._submit()
        elif key == "browse":
            self._browse()
        else:
            self.ui.close_top()

    def _submit(self) -> None:
        path = self._path()
        if not path:
            self.msg = "Enter a folder path first."
            return
        if self.ui.backend.is_broad_location(path) and not self.broad_ok:
            self.broad_ok = True
            self.msg = "That is a very broad location. Press Enter again to add it anyway."
            return
        check = self.ui.backend.check_folder(path)
        if not check.ok:
            self.msg = check.message
            return
        self.ui.close_top()
        self.ui.add_folder(check.path)


# ---------------------------------------------------------------------------
# Indexing progress
# ---------------------------------------------------------------------------


class IndexingOverlay(Overlay):
    name = "indexing"
    has_list = False

    @property
    def title(self) -> str:  # type: ignore[override]
        j = self.ui.job
        return f"{j.verb} {j.source_name}" if j else "Indexing"

    def buttons(self) -> list[Btn]:
        j = self.ui.job
        if j is None:
            return [Btn("close", "Close")]
        if j.state == "running":
            return [Btn("hide", "Hide progress", hot="h"), Btn("stop", "Stop indexing", hot="s")]
        if j.state == "stopping":
            return [Btn("hide", "Hide progress", hot="h"), Btn("stop", "Stop indexing", False, "Stop was already requested.")]
        out = [Btn("ask", "Start asking", j.state in ("done", "stopped"), "Nothing is searchable yet.", "a")]
        if j.kind == "update" and j.state in ("failed", "stopped", "busy"):
            out.append(Btn("retry", "Update again", hot="r"))
        elif j.kind == "index" and (j.failed or j.state in ("failed", "stopped", "busy")):
            out.append(Btn("retry", "Retry indexing", hot="r"))
        out.append(Btn("close", "Close"))
        return out

    def hint(self) -> str:
        j = self.ui.job
        extra = " · N advance (reduced motion)" if self.ui.reduced_motion and j and j.active else ""
        return "Hide returns to chat; work continues" + extra + " · Esc hides" if j and j.active else "Esc close"

    def build_body(self, iw: int):
        j = self.ui.job
        if j is None:
            return [[(MUTED, "No indexing job is running.")]], None
        rows: list[Row] = []
        bar_w = max(min(iw - 14, 40), 10)
        frac = j.file_index / j.total if j.total else 0
        filled = int(bar_w * frac)
        bar = [("class:accent", "█" * filled), (MUTED, "░" * (bar_w - filled)), (TEXT, f" {j.file_index}/{j.total} files")]
        if j.active:
            file_text = (
                f"{min(j.file_index + 1, j.total)} of {j.total} · {j.current_file}"
                if j.total
                else (j.current_file or "Looking for supported files") + "..."
            )
            items = [("File", file_text, TEXT)]
            if j.stage:  # a real run only knows file events, so it shows no stage
                items.append(("Stage", j.stage, TEXT))
            items.append(("Elapsed", j.elapsed_label, TEXT))
            if j.kind == "index":
                items.append(("So far", f"{j.indexed} indexed · {j.unchanged} unchanged · {j.failed} failed", TEXT))
            rows.extend(kv_rows(items, iw, 10))
            rows.append([])
            rows.append(bar)
            rows.append([(MUTED, "Files vary in processing time; this is a file count, not a time estimate.")])
            if j.paused and j.state != "stopping":
                rows.append([("class:attention", "Paused while a question is answered; it resumes by itself. Stop still works.")])
            if j.state == "stopping":
                rows.append([])
                if j.real:
                    rows.append([("class:attention", "Stopping after the current file finishes...")])
                    rows.append([(MUTED, "A large file can take a while. Completed files are kept; the rest can be retried.")])
                else:
                    rows.append([("class:attention", "Stopping after the current operation...")])
                    rows.append([(MUTED, "Completed files are kept. Unfinished files stay unavailable and can be retried.")])
            return rows, None
        if j.state == "busy":
            rows.extend(wrap_text(j.reason, iw, "class:attention"))
            rows.append([(MUTED, "No files were changed by this request. Retry when the other window finishes.")])
            return rows, None
        if j.state == "failed":
            rows.append([("class:failed", "Failed: "), (TEXT, j.reason or "Indexing could not start.")])
            if j.kind == "index":
                rows.append([(MUTED, f"{j.source_name} stays registered. Repair the problem, then Retry indexing.")])
            else:
                rows.append([(MUTED, "Nothing was lost; the index was left as it was.")])
            return rows, None
        done_word = "Indexing finished" if j.kind == "index" else "Update finished"
        headline = done_word if j.state == "done" else "Stopped before finishing"
        style = "class:ready" if j.state == "done" and not j.failed else "class:attention"
        label = "Completed" if j.state == "done" and not j.failed else ("Partial" if j.state == "done" else "Cancelled")
        rows.append([(style, f"{label}: "), (TEXT, headline)])
        if j.kind == "index":
            rows.append([(TEXT, f"{j.indexed} indexed · {j.unchanged} unchanged · {j.failed} failed")])
            rows.append([(MUTED, f"{j.file_index} of {j.total} files processed in {j.elapsed_label}")])
        else:
            rows.append([(TEXT, f"{j.indexed} done · {j.failed} could not be read")])
            rows.append([(MUTED, f"Finished in {j.elapsed_label}")])
            for line in j.notices:
                rows.extend(wrap_text(line, iw, MUTED))
        if j.state == "stopped":
            rows.append([(MUTED, "Completed files were kept; the rest are unavailable until you retry.")])
        if j.failures:
            rows.append([])
            rows.append([("class:title", "Failures")])
            for name, reason in j.failures:
                rows.extend(wrap_tokens([(TEXT, name), (" ", " "), ("class:failed", "Failed"), (MUTED, f" — {reason}")], iw, "  "))
            rows.append(
                [(MUTED, "Recovery: fix or replace the file, then retry it from Sources, or ignore it there.")]
            )
        return rows, None

    def press(self, key: str) -> None:
        j = self.ui.job
        if key == "hide":
            self.ui.close_top()
        elif key == "stop":
            self.ui.stop_job()
        elif key == "retry" and j and j.kind == "update":
            self.ui.close_top()
            self.ui.update_now()
        elif key == "retry" and j:
            src = self.ui.world.find(j.source_id)
            self.ui.close_top()
            if src:
                self.ui.start_job(src, "Retrying", j.on_done)
        elif key == "ask":
            self.ui.close_top()
            self.ui.notice("Ready. Ask a question below.")
        else:
            self.ui.close_top()

    def text(self, s: str) -> None:
        if s.lower() == "n" and self.ui.reduced_motion:
            self.ui.tick()
            return
        super().text(s)


# ---------------------------------------------------------------------------
# Evidence and answer details
# ---------------------------------------------------------------------------


def claims_for(text: str, n: int) -> list[str]:
    """The answer sentences/bullets that cite passage `n` (tables are skipped)."""
    marker = f"[{n}]"
    out: list[str] = []
    for line in text.split("\n"):
        ln = line.strip()
        if not ln or ln.startswith("|") or marker not in ln:
            continue
        ln = re.sub(r"^([-*]|\d+\.)\s+", "", ln)
        out.extend(p for p in re.split(r"(?<=[.!?])\s+", ln) if marker in p)
    return out


def compress_cells(cells: tuple[str, ...]) -> str:
    """('C8','C9','C10') -> 'C8:C10'; anything else is listed."""
    if len(cells) > 1:
        col = {"".join(ch for ch in c if ch.isalpha()) for c in cells}
        nums = sorted(int("".join(ch for ch in c if ch.isdigit())) for c in cells)
        if len(col) == 1 and nums == list(range(nums[0], nums[0] + len(nums))):
            letter = next(iter(col))
            return f"{letter}{nums[0]}:{letter}{nums[-1]}"
    return ", ".join(cells)


class EvidenceOverlay(Overlay):
    name = "evidence"
    has_list = False

    def __init__(self, ui: Any, answer_pos: int, cit: int = 0) -> None:
        self.answer_pos = answer_pos
        self.cit = cit
        self.show_details = False
        super().__init__(ui)

    def _answer(self):
        answers = self.ui.answers()
        return answers[self.answer_pos].answer if 0 <= self.answer_pos < len(answers) else None

    @property
    def title(self) -> str:  # type: ignore[override]
        a = self._answer()
        n = len(a.citations) if a else 0
        return f"Evidence [{self.cit + 1}] of {n}"

    def _cit(self):
        a = self._answer()
        if a is None or not a.citations:
            return None
        return a.citations[max(0, min(self.cit, len(a.citations) - 1))]

    def buttons(self) -> list[Btn]:
        c = self._cit()
        a = self._answer()
        n = len(a.citations) if a else 0
        return [
            Btn("prev", "Previous", self.cit > 0, "This is the first citation.", "p"),
            Btn("next", "Next", self.cit < n - 1, "This is the last citation.", "n"),
            Btn(
                "open",
                "Open original",
                bool(c and c.available and self.ui.backend.can_open_original),
                "Unavailable: this citation's stored version cannot be resolved."
                if self.ui.backend.can_open_original
                else "Opening the original file is not available in this screen yet.",
                "o",
            ),
            Btn("details", "Hide details" if self.show_details else "Details", c is not None, "", "d"),
            Btn("close", "Close"),
        ]

    def hint(self) -> str:
        return "P N O D shortcuts · PgUp/PgDn scroll · Esc close"

    def position_text(self) -> str:
        a = self._answer()
        n = len(a.citations) if a else 0
        return f"{self.cit + 1} of {n}" if n else ""

    def build_body(self, iw: int):
        c = self._cit()
        a = self._answer()
        if c is None or a is None:
            return [[(MUTED, "This answer has no citations.")]], None
        label = unique_path_labels([x.rel_path for x in a.citations])[max(0, min(self.cit, len(a.citations) - 1))]
        pos = self.position_text()
        head: Row = [("class:title", truncate(label, max(iw - cw(pos) - 2, 8)))]
        head.append(("", " " * max(iw - row_width(head) - cw(pos), 1)))
        head.append((MUTED, pos))
        rows: list[Row] = [head]
        items: list[tuple[str, str, str]] = []
        if c.source:
            items.append(("Source", c.source, TEXT))
        if not c.available:
            items.append(("Status", "Unavailable: this evidence can no longer be shown.", "class:attention"))
        else:
            items.append(("Location", c.location or "Location not extracted for this passage", TEXT if c.location else "class:attention"))
            items.append(("Indexed", f"{c.indexed} · {c.version_label}", TEXT))
            if c.original_note:
                items.append(("Original", c.original_note, "class:attention"))
        claims = claims_for(a.text, self.cit + 1)
        for i, claim in enumerate(claims):
            items.append(("Supports" if i == 0 else "", f"\u201c{claim}\u201d", MUTED))
        rows.extend(kv_rows(items, iw, 10))
        rows.append([])
        if not c.available:
            rows.extend(wrap_text(c.reason, iw, MUTED))
            rows.append([])
            rows.extend(wrap_text("The answer text is unchanged; only the passage behind this citation is missing.", iw, MUTED))
        elif c.table:
            origin = c.table_origin or "A1"
            cited = frozenset(self._cited_indexes(c))
            letters = "".join(ch for ch in origin if ch.isalpha())
            first_row = int("".join(ch for ch in origin if ch.isdigit()) or "1")
            note = f"Cells {fd.table_range(origin, c.table)}"
            if c.cited:
                note += f" · cited cells shown in [ ]: {compress_cells(c.cited)}"
            rows.append([(MUTED, note)])
            rows.extend(render_grid([list(r) for r in c.table], iw, first_row=first_row, first_col=letters, cited=cited, ascii_mode=self.ui.ascii_mode))
        else:
            rows.append([(MUTED, "Passage (verbatim)")])
            for para in c.passage.split("\n"):
                if not para:
                    rows.append([("class:border", "│")])
                    continue
                for r in wrap_text(para, iw - 2, TEXT):
                    rows.append([("class:border", "│ ")] + r)
        if self.show_details:
            rows.append([])
            rows.append([("class:title", "Details")])
            full = [("File", c.rel_path, TEXT), ("Chunk", c.chunk_id, TEXT), ("Version", c.version_label, TEXT)]
            if c.source:
                full.insert(0, ("Source", c.source, TEXT))
            full.append(("Confidence", "Not calibrated; no percentage is shown.", MUTED))
            rows.extend(kv_rows(full, iw, 10))
        return rows, None

    @staticmethod
    def _cited_indexes(c) -> list[tuple[int, int]]:
        out: list[tuple[int, int]] = []
        origin = c.table_origin or "A1"
        for r in range(len(c.table)):
            for col in range(max(len(x) for x in c.table)):
                if fd.cell_address(origin, r, col) in c.cited:
                    out.append((r, col))
        return out

    def press(self, key: str) -> None:
        if key == "prev":
            self.cit = max(0, self.cit - 1)
            self.scroll = 0
        elif key == "next":
            a = self._answer()
            self.cit = min(self.cit + 1, (len(a.citations) if a else 1) - 1)
            self.scroll = 0
        elif key == "open":
            c = self._cit()
            self.msg_style = "class:accent"
            self.msg = self.ui.backend.open_original_note(c) if c else ""
        elif key == "details":
            self.show_details = not self.show_details
        else:
            super().press(key)


class DetailsOverlay(Overlay):
    name = "details"
    title = "Answer details"
    has_list = False

    def __init__(self, ui: Any, answer_pos: int) -> None:
        self.answer_pos = answer_pos
        super().__init__(ui)

    def buttons(self) -> list[Btn]:
        a = self._a()
        return [Btn("evidence", "Evidence", bool(a and a.citations), "This answer has no citations.", "e"), Btn("close", "Close")]

    def _a(self):
        answers = self.ui.answers()
        return answers[self.answer_pos].answer if 0 <= self.answer_pos < len(answers) else None

    def build_body(self, iw: int):
        a = self._a()
        if a is None:
            return [[(MUTED, "There is no answer yet.")]], None
        avail = [c for c in a.citations if c.available]
        files = len({c.rel_path for c in avail})
        known = a.searched >= 0  # a backend that cannot count what it searched reports -1
        tail = f", {a.searched} searched" if known else ""
        if known and a.searched == 0:
            passages = "None (no search was made)"
        elif not avail:
            passages = "None used" + tail
        else:
            passages = f"{len(avail)} passage{'s' if len(avail) != 1 else ''} from {files} file{'s' if files != 1 else ''}{tail}"
        cov = coverage_text(a.index_coverage)
        cits = f"{len(a.citations)} · syntax valid; meaning not machine-verified" if a.citations else "None"
        items: list[tuple[str, str, str]] = [
            ("Status", a.status, TEXT),
            ("Mode", a.mode_label, TEXT),
            ("Model", a.model, TEXT),
            ("Scope", a.scope_label, TEXT),
            ("Elapsed", f"{a.elapsed:.1f} s", TEXT),
            ("Passages used", passages, TEXT),
            ("Follow-up", a.rewrite or "Not rewritten", TEXT),
            ("Period", a.ambiguity or "None noticed", TEXT),
            ("Computation", a.compute, TEXT),
            ("Citations", cits, TEXT),
            ("Confidence", "Not calibrated", TEXT),
        ]
        if cov:
            items.append(("Index coverage", cov[0].upper() + cov[1:], "class:attention"))
        if a.abstained:
            items.append(("Why no answer", a.abstain_reason, "class:attention"))
        for w in a.warnings:
            items.append(("Warning", w, "class:attention"))
        return kv_rows(items, iw, 15), None

    def press(self, key: str) -> None:
        if key == "evidence":
            self.ui.close_top()
            self.ui.open_evidence(self.answer_pos, 0)
        else:
            super().press(key)


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

SETTINGS_TABS = ("answering", "appearance", "history", "library", "system")
TAB_LABELS = {"answering": "Answering", "appearance": "Appearance", "history": "History", "library": "Library", "system": "System"}


class SettingsOverlay(Overlay):
    name = "settings"
    title = "Settings"

    def __init__(self, ui: Any, tab: str = "answering") -> None:
        self.tab = tab
        self.pending: dict[str, Any] = dict(ui.settings_values())
        super().__init__(ui)

    def tabs(self) -> tuple[str, ...]:
        """The Library tab only exists where automatic updates do."""
        if getattr(self.ui, "freshness_supported", False):
            return SETTINGS_TABS
        return tuple(t for t in SETTINGS_TABS if t != "library")

    # stops: tabs, list, buttons
    def stops(self) -> list[tuple[str, int]]:
        out: list[tuple[str, int]] = [("tabs", 0)]
        if self.entries():
            out.append(("list", 0))
        out.extend(("buttons", i) for i in range(len(self.buttons())))
        return out

    @property
    def dirty(self) -> bool:
        return self.pending != self.ui.settings_values()

    def can_close(self) -> bool:
        return not self.dirty

    def entries(self) -> list[Entry]:
        p = self.pending
        e: list[Entry] = []
        if self.tab == "answering":
            think = self.ui.backend.thinking_levels
            model_note = next((n for m, ok, n in self.ui.backend.answer_models if m == p["model"]), "")
            e.append(Entry("model", "Answer model", f"‹ {p['model']} ›", "", MUTED, True, model_note))
            mode_label = next((lbl for k, lbl, *_ in self.ui.backend.modes if k == p["mode"]), p["mode"])
            e.append(Entry("mode", "Answering mode", f"‹ {mode_label} ›"))
            e.append(Entry("thinking", "Answer thinking", f"‹ {think[p['thinking']]} ›", hint="Slower and more careful as you move right."))
            e.append(Entry("embed", "Embedding model", f"{self.ui.backend.embed_model} (read-only)", enabled=False, hint="Read-only here. Changing it needs a rebuild of the search index, offered under Maintenance."))
        elif self.tab == "appearance":
            e.append(Entry("theme", "Appearance", f"‹ {THEME_LABELS[p['theme']]} ›"))
            e.append(Entry("density", "Density", "Comfortable (read-only)", enabled=False, hint="Density and animation preferences arrive in a later release."))
        elif self.tab == "library":
            e.append(
                Entry(
                    "auto_refresh",
                    "Keep my library up to date automatically",
                    f"‹ {'On' if p['auto_refresh'] else 'Off'} ›",
                    hint="While Docket is open it notices added, changed and deleted files and updates the library. Nothing runs after you close it.",
                )
            )
        elif self.tab == "history":
            e.append(Entry("history", "Input history", f"‹ {'On' if p['history'] else 'Off'} ›", hint="Stores what you type, not answers. DOCKET_NO_HISTORY turns it off for the whole process."))
        else:
            for k, v in self.ui.backend.system_rows(self.ui.world, self.ui.readiness):
                e.append(Entry(k, k, v, enabled=False, hint="Read-only information."))
        return e

    def entry_row(self, e: Entry, selected: bool, iw: int) -> Row:
        mark = "▸ " if selected else "  "
        label = f"{e.label:<18}"
        style = TEXT if e.enabled else MUTED
        value = middle_ellipsis(e.sub, max(iw - 2 - 18, 8)) if "/" in e.sub else e.sub
        row: Row = [(style, mark + label), (style if e.enabled else MUTED, value)]
        row = fit_row(row, iw)
        if selected:
            row = [(SEL, t) for _s, t in row]
        return row

    def preface(self, iw: int) -> list[Row]:
        tabs: Row = []
        for t in self.tabs():
            focused = self.zone == "tabs" and t == self.tab
            style = SEL if t == self.tab else MUTED
            if focused:
                style = "class:button.focus"
            tabs.append((style, f" {TAB_LABELS[t]} "))
            tabs.append(("", " "))
        return [tabs, []]

    def postface(self, iw: int) -> list[Row]:
        es = self.entries()
        rows: list[Row] = []
        if self.tab == "answering":
            for m, ok, note in self.ui.backend.answer_models:
                if not ok:
                    rows.append([(MUTED, f"{m}: {note}")])
        if es and self.zone == "list" and es[min(self.sel, len(es) - 1)].hint:
            rows.append([])
            rows.extend(wrap_text(es[min(self.sel, len(es) - 1)].hint, iw, MUTED))
        if self.tab == "system" and self.ui.readiness.message:
            rows.append([])
            rows.append([(MUTED, self.ui.readiness.message)])
        if self.tab == "history":
            rows.append([])
            rows.extend(wrap_text("Conversation memory is kept in this session only; it is not saved when you exit.", iw, MUTED))
        if self.tab == "appearance":
            rows.append([])
            rows.extend(wrap_text("The terminal font and size are set by your terminal, not by Docket.", iw, MUTED))
        if self.dirty:
            rows.append([])
            rows.append([("class:attention", "Unsaved changes")])
        return rows

    def buttons(self) -> list[Btn]:
        return [
            Btn("save", "Save", self.dirty, "Nothing to save."),
            Btn("check", "Check readiness"),
            Btn("cancel", "Cancel"),
        ]

    def hint(self) -> str:
        return "Tab move · Left/Right change · Enter activate · Esc cancel"

    def _initial_stop(self) -> int:
        return 1 if self.entries() else 0

    def k_down(self) -> None:
        if self.zone == "tabs" and self.entries():
            self.stop = 1
        else:
            super().k_down()

    def k_up(self) -> None:
        if self.zone == "list" and self.sel == 0:
            self.stop = 0
        else:
            super().k_up()

    def k_left(self) -> None:
        if self.zone == "tabs":
            tabs = self.tabs()
            i = tabs.index(self.tab)
            self._set_tab(tabs[max(0, i - 1)])
        else:
            super().k_left()

    def k_right(self) -> None:
        if self.zone == "tabs":
            tabs = self.tabs()
            i = tabs.index(self.tab)
            self._set_tab(tabs[min(len(tabs) - 1, i + 1)])
        else:
            super().k_right()

    def _set_tab(self, t: str) -> None:
        self.tab, self.sel = t, 0

    def on_enter_input(self) -> None:
        self.left_right(1)

    def left_right(self, delta: int) -> None:
        es = self.entries()
        if not es:
            return
        e = es[min(self.sel, len(es) - 1)]
        if not e.enabled:
            self.msg = e.hint
            return
        p = self.pending
        if e.key == "model":
            installed = [m for m, ok, _ in self.ui.backend.answer_models if ok]
            if p["model"] in installed:
                p["model"] = installed[(installed.index(p["model"]) + delta) % len(installed)]
        elif e.key == "mode":
            avail = [k for k, _l, _d, ok, _w in self.ui.backend.modes if ok]
            p["mode"] = avail[(avail.index(p["mode"]) + delta) % len(avail)]
        elif e.key == "thinking":
            p["thinking"] = (p["thinking"] + delta) % len(self.ui.backend.thinking_levels)
        elif e.key == "theme":
            p["theme"] = THEMES[(THEMES.index(p["theme"]) + delta) % len(THEMES)]
        elif e.key == "history":
            p["history"] = not p["history"]
        elif e.key == "auto_refresh":
            p["auto_refresh"] = not p["auto_refresh"]

    def press(self, key: str) -> None:
        if key == "save":
            self.ui.apply_settings(dict(self.pending))
            self.ui.close_top(force=True)
        elif key == "check":
            self.ui.refresh_readiness()
            self.tab = "system"  # the result is shown there
        else:
            self.ui.close_top()


# ---------------------------------------------------------------------------
# Welcome / readiness, confirmations, jobs
# ---------------------------------------------------------------------------


class WelcomeOverlay(Overlay):
    name = "welcome"
    title = "Welcome to Docket"
    has_list = False

    def __init__(self, ui: Any, blocked: bool = False) -> None:
        plan = getattr(ui, "session_plan", None)
        self.plan_suggestions: tuple[tuple[str, int], ...] = tuple(getattr(plan, "suggestions", ()) or ())
        super().__init__(ui)

    @property
    def suggestions(self) -> tuple[tuple[str, int, str], ...]:
        """(path, documents, type summary): the launch folder's subfolders
        first, then what the background look at well-known places found."""
        out: list[tuple[str, int, str]] = [(p, n, "") for p, n in self.plan_suggestions]
        seen = {p for p, _n, _t in out}
        for p, n, t in getattr(self.ui, "suggested_folders", ()):
            if p not in seen:
                out.append((p, n, t))
                seen.add(p)
        return tuple(out)

    @property
    def has_list(self) -> bool:  # type: ignore[override]
        return bool(self.suggestions)

    @property
    def blocked(self) -> bool:
        return self.ui.readiness.blocked

    def entries(self) -> list[Entry]:
        out: list[Entry] = []
        for path, n, types in self.suggestions:
            name = path.rstrip("/").rsplit("/", 1)[-1] or path
            sub = f"{n} document{'s' if n != 1 else ''}" + (f" ({types})" if types else "")
            out.append(Entry(path, name, sub, data=path))
        return out

    def activate(self, entry: Entry) -> None:
        self.ui.open_folder(entry.data)

    def buttons(self) -> list[Btn]:
        return [
            Btn("add", "Add a folder", hot="a"),
            Btn("check", "Check again", hot="c"),
            Btn("settings", "Settings", hot="s"),
            Btn("close", "Close"),
        ]

    def hint(self) -> str:
        if self.suggestions:
            return "Up/Down choose a folder · Enter read it · Tab actions · Esc close"
        return "Tab move · Enter activate · Esc close"

    def build_body(self, iw: int):
        rows = wrap_text("Ask questions about documents stored on this PC.", iw, TEXT)
        rows.append([])
        rep_ = self.ui.readiness
        rows.extend(kv_rows([(i.label, i.value, "class:attention" if i.bad else TEXT) for i in rep_.items], iw))
        if rep_.blocked:
            rows.append([])
            rows.extend(wrap_text(rep_.help, iw, "class:attention"))
            rows.extend(wrap_text("Docket never installs models or starts services for you.", iw, MUTED))
        if rep_.message:
            rows.append([])
            rows.append([(MUTED, rep_.message)])
        health = self.ui.health_line()
        if health:
            rows.append([])
            rows.append([(MUTED, "Library health: "), (TEXT, health)])
        sel_row = None
        es = self.entries()
        if es:
            rows.append([])
            rows.append([(MUTED, "Folders that look like they hold documents:")])
            self._clamp_sel()
            for i, e in enumerate(es):
                if i == self.sel:
                    sel_row = len(rows)
                rows.append(self.entry_row(e, i == self.sel and self.zone == "list", iw))
        return rows, sel_row

    def press(self, key: str) -> None:
        if key == "add":
            self.ui.push(AddFolderOverlay(self.ui))
        elif key == "check":
            self.ui.refresh_readiness()
        elif key == "settings":
            self.ui.push(SettingsOverlay(self.ui, "system"))
        else:
            super().press(key)


_TYPE_LABELS = {".pdf": "PDF", ".docx": "Word", ".xlsx": "Excel", ".pptx": "PowerPoint",
                ".txt": "Text", ".md": "Markdown", ".csv": "CSV", ".html": "HTML", ".htm": "HTML", ".eml": "Email", ".mbox": "Mailbox"}


def _plural(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _size_text(n: int) -> str:
    value = float(n)
    for unit in ("bytes", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{int(value)} bytes" if unit == "bytes" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{n} bytes"


class FolderConsentOverlay(Overlay):
    """First folder-first launch in a data directory: one key to agree."""

    name = "folder-consent"
    title = "Read this folder?"
    has_list = False

    def __init__(self, ui: Any, plan: Any) -> None:
        self.plan = plan
        super().__init__(ui)

    def build_body(self, iw: int):
        n = self.plan.documents
        rows = wrap_text(
            f"Docket will read {_plural(n, 'document')} in {self.plan.name} and make "
            "them searchable on this PC. Your files are not changed.",
            iw,
            TEXT,
        )
        rows.append([])
        rows.extend(wrap_text("You will only be asked this once.", iw, MUTED))
        return rows, None

    def buttons(self) -> list[Btn]:
        return [Btn("go", "Continue", hot="c"), Btn("no", "Not now", hot="n")]

    def hint(self) -> str:
        return "Enter continue · Esc not now"

    def text(self, s: str) -> None:
        if s.lower() == "y":
            self.press("go")
            return
        super().text(s)

    def press(self, key: str) -> None:
        if key == "go":
            self.ui.consent_accepted(self.plan)
        else:
            self.ui.close_top()

    def on_dismiss(self) -> None:
        self.ui.consent_declined()


class FolderPreviewOverlay(Overlay):
    """A broad or large folder: counts by type and subfolder, skipped counts,
    a time estimate, and a checkbox per subfolder (unticked ones are saved as
    exclude rules on the new source)."""

    name = "folder-preview"
    title = "Choose what to read"

    def __init__(self, ui: Any, plan: Any, narrow: Any = None) -> None:
        self.plan = plan
        self.narrow = narrow  # a NarrowPlan: this preview edits an existing source
        left_out = set(getattr(narrow, "unticked", ()) or ())
        self.ticked: dict[str, bool] = {
            name: name not in left_out for name, _n in plan.scan.subfolders
        }
        if narrow is not None:
            self.title = f"Narrow {plan.name}"
        super().__init__(ui)

    # ---- numbers ---------------------------------------------------------
    def selected(self) -> int:
        scan = self.plan.scan
        return scan.root_documents + sum(n for name, n in scan.subfolders if self.ticked.get(name))

    def excluded(self) -> tuple[str, ...]:
        return tuple(name for name, on in self.ticked.items() if not on)

    # ---- content ---------------------------------------------------------
    def entries(self) -> list[Entry]:
        out: list[Entry] = []
        for name, n in self.plan.scan.subfolders:
            box = "[x]" if self.ticked.get(name) else "[ ]"
            out.append(Entry(name, f"{box} {name}/", _plural(n, "document"), data=name))
        return out

    def preface(self, iw: int) -> list[Row]:
        from docket.knowledge.sources.scan import format_duration

        scan = self.plan.scan
        more = " or more" if scan.incomplete else ""
        rows = wrap_text(
            f"{self.plan.name} holds {_plural(scan.documents, 'document')}{more} "
            f"({_size_text(scan.total_bytes)}).",
            iw,
            TEXT,
        )
        if self.narrow is not None:
            rows.extend(
                wrap_text(
                    "Choose the folders to keep. Documents in the others are removed from the "
                    "index (nothing is re-read, and your files are not touched). Nothing "
                    "changes until you confirm.",
                    iw,
                    MUTED,
                )
            )
        types = " · ".join(
            f"{n} {_TYPE_LABELS.get(ext, ext.lstrip('.'))}"
            for ext, n in sorted(scan.by_type.items(), key=lambda kv: -kv[1])
        )
        if types:
            rows.extend(wrap_text("By type: " + types, iw, MUTED))
        total = max(scan.documents, 1)
        est = scan.estimated_seconds * (self.selected() / total)
        if self.narrow is None:
            rows.extend(wrap_text(f"Reading the ticked folders would take {format_duration(est)}.", iw, MUTED))
        skipped: list[str] = []
        if scan.skipped.get("ignored_folders"):
            skipped.append(f"{_plural(scan.skipped['ignored_folders'], 'folder')} Docket never reads")
        if scan.skipped.get("ignored_files"):
            skipped.append(_plural(scan.skipped["ignored_files"], "ignored file"))
        if scan.skipped.get("invalid_files"):
            skipped.append(f"{_plural(scan.skipped['invalid_files'], 'file')} that are not real documents")
        if skipped:
            rows.extend(wrap_text("Skipped: " + ", ".join(skipped) + ".", iw, MUTED))
        if scan.incomplete:
            rows.extend(wrap_text("Only part of this folder was checked; there may be more.", iw, "class:attention"))
        rows.append([])
        if scan.subfolders:
            rows.extend(wrap_text("Untick a folder to leave it out (Space).", iw, MUTED))
        return rows

    def postface(self, iw: int) -> list[Row]:
        n = self.plan.scan.root_documents
        if n:
            return [[], *wrap_text(f"Plus {_plural(n, 'document')} directly in this folder.", iw, MUTED)]
        return []

    def buttons(self) -> list[Btn]:
        n = self.selected()
        if self.narrow is not None:
            return [
                Btn("go", f"Keep {_plural(n, 'document')}", n > 0, "Tick at least one folder first.", hot="k"),
                Btn("cancel", "Cancel", hot="n"),
            ]
        return [
            Btn("go", f"Index {_plural(n, 'document')}", n > 0, "Tick at least one folder first.", hot="i"),
            Btn("other", "Choose another folder", hot="c"),
            Btn("cancel", "Cancel", hot="n"),
        ]

    def hint(self) -> str:
        return "Space tick or untick · Enter toggles · Tab actions · Esc cancel"

    # ---- keys ------------------------------------------------------------
    def _toggle(self, name: str) -> None:
        self.ticked[name] = not self.ticked.get(name, True)

    def activate(self, entry: Entry) -> None:
        self._toggle(entry.data)

    def text(self, s: str) -> None:
        if s == " " and self.zone == "list":
            es = self.entries()
            if es:
                self._toggle(es[min(self.sel, len(es) - 1)].data)
            return
        super().text(s)

    def press(self, key: str) -> None:
        if key == "go" and self.narrow is not None:
            kept = tuple(name for name, on in self.ticked.items() if on)
            self.ui.close_top(force=True)
            self.ui.narrow_confirmed(self.narrow, kept)
        elif key == "go":
            self.ui.begin_folder(self.plan, self.excluded())
        elif key == "other":
            self.ui.close_top()
            self.ui.push(AddFolderOverlay(self.ui))
        else:
            self.ui.close_top()

    def on_dismiss(self) -> None:
        if self.narrow is None:  # cancelling a narrow changes nothing
            self.ui.consent_declined()


class ConfirmOverlay(Overlay):
    name = "confirm"
    has_list = False

    def __init__(self, ui: Any, title: str, message: str, actions: list[tuple[str, Callable[[], None] | None]], default: int = 0) -> None:
        self._title = title
        self.message = message
        self.actions = actions
        super().__init__(ui)
        self.stop = default

    @property
    def title(self) -> str:  # type: ignore[override]
        return self._title

    def build_body(self, iw: int):
        return wrap_text(self.message, iw, TEXT), None

    def buttons(self) -> list[Btn]:
        return [Btn(str(i), label) for i, (label, _cb) in enumerate(self.actions)]

    def hint(self) -> str:
        return "Left/Right choose · Enter confirm · Esc go back"

    def press(self, key: str) -> None:
        cb = self.actions[int(key)][1]
        self.ui.close_top(force=True)
        if cb:
            cb()


class FeedbackOverlay(Overlay):
    name = "feedback"
    title = "Private feedback"
    filterable = True
    placeholder = "optional one-line correction"

    def __init__(self, ui, message):
        self.message = message
        super().__init__(ui)

    def build_body(self, iw):
        return wrap_text("Rate this answer. Your question, answer and cited passage versions stay in the private local feedback folder. Nothing is sent or trained.", iw, TEXT), None

    def filter_row(self, iw):
        return [(MUTED, "Correction: "), (TEXT, truncate(self.filter_text or self.placeholder, iw - 12))]

    def text(self, s):
        super().text(" ".join(s.splitlines()))
        self.filter_text = self.filter_text[:500]

    def buttons(self):
        return [Btn("good", "Good"), Btn("not_good", "Not good"), Btn("cancel", "Cancel")]

    def on_enter_input(self):
        self.stop = 1  # choose a label explicitly; typing a correction does not submit it

    def hint(self):
        return "Tab choose label · Enter save · Esc cancel"

    def press(self, key):
        self.ui.close_top(force=True)
        if key != "cancel":
            self.ui.save_feedback(self.message, key, self.filter_text)


class JobsOverlay(Overlay):
    name = "jobs"
    title = "Jobs"

    STATE_STYLE = {
        "Completed": "class:ready",
        "Running": "class:accent",
        "Stopping": "class:attention",
        "Partial": "class:attention",
        "Interrupted": "class:attention",
        "Failed": "class:failed",
    }
    NAME_W, STATE_W, WHEN_W = 14, 12, 19

    def entries(self) -> list[Entry]:
        out: list[Entry] = []
        j = self.ui.job
        if j is not None:
            state = {"running": "Running", "stopping": "Stopping", "done": "Completed", "stopped": "Cancelled", "failed": "Failed"}[j.state]
            out.append(Entry("current", j.source_name, f"{j.file_index}/{j.total} files", state, self.STATE_STYLE.get(state, MUTED), data="current", hint="Now"))
        for rec in self.ui.backend.job_history(running=bool(j and j.active)):
            out.append(
                Entry(
                    rec.name,
                    rec.name,
                    rec.summary,
                    rec.state,
                    self.STATE_STYLE.get(rec.state, MUTED),
                    data=rec.summary,
                    hint=rec.when,
                    extra=tuple(rec.details),
                )
            )
        return out

    def empty_text(self) -> str:
        return "No indexing jobs yet."

    def preface(self, iw: int) -> list[Row]:
        head = "  " + pad_cell("Source", self.NAME_W, False) + pad_cell("Result", self.STATE_W, False) + "When"
        if iw >= 78:
            head = "  " + pad_cell("Source", self.NAME_W, False) + pad_cell("Result", self.STATE_W, False) + pad_cell("When", self.WHEN_W, False) + "Summary"
        return [[(MUTED, head)], [(MUTED, "─" * iw)]]

    def entry_row(self, e: Entry, selected: bool, iw: int) -> Row:
        mark = "▸ " if selected else "  "
        row: Row = [
            (TEXT, mark + pad_cell(truncate(e.label, self.NAME_W - 1), self.NAME_W, False)),
            (e.tag_style, pad_cell(e.tag, self.STATE_W, False)),
            (TEXT, e.hint),
        ]
        if iw >= 78:  # the summary column; below that it is shown under the table
            row = [*row[:2], (TEXT, pad_cell(e.hint, self.WHEN_W, False)), (MUTED, e.sub)]
        row = fit_row(row, iw)
        if selected:
            row = [(SEL, t) for _s, t in row]
        return row

    def postface(self, iw: int) -> list[Row]:
        es = self.entries()
        if not es:
            return []
        e = es[min(self.sel, len(es) - 1)]
        rows = [[], *kv_rows([("Summary", f"{e.label}: {e.sub}", TEXT)], iw, 9)]
        details = e.extra or ()
        if details:
            rows.append([])
            rows.append([(MUTED, "Files in this run:")])
            for line in details:
                rows.extend(wrap_text("  " + line, iw, "class:attention"))
        return rows

    def buttons(self) -> list[Btn]:
        return [Btn("results", "Results", hot="r"), Btn("close", "Close")]

    def hint(self) -> str:
        note = self.ui.backend.jobs_hint
        return "Up/Down select · Enter results · Esc close" + (f" ({note})" if note else "")

    def activate(self, entry: Entry) -> None:
        if entry.data == "current":
            self.ui.close_top()
            self.ui.push(IndexingOverlay(self.ui))
        else:
            self.msg_style = "class:text"
            note = self.ui.backend.jobs_note
            self.msg = f"{entry.key}: {entry.data}" + (f" {note}" if note else "")

    def press(self, key: str) -> None:
        if key == "results":
            es = self.entries()
            if es:
                self.activate(es[min(self.sel, len(es) - 1)])
        else:
            super().press(key)
