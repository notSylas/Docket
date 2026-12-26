"""Offline, string-only readers. Locators describe the decoded representation.

Original bytes remain in the evidence store. Decoding metadata is repeated in
each unit locator so historical citations do not depend on a mutable sidecar.
CSV record numbers include the header record and never count physical lines.
"""
from __future__ import annotations

import codecs
import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

from docket.core.config import settings
from docket.documents.parsing.chunker import ChunkDraft, EvidenceUnitDraft
from docket.documents.parsing.tokens import get_token_counter

TEXT_EXTENSIONS = {".txt", ".md", ".csv", ".html", ".htm"}
DECODED_TEXT_VERSION = 1
CSV_HEADER_LEAD = "Columns: "
CSV_LABEL_CHARS = 120


@dataclass(frozen=True)
class DecodedText:
    text: str
    encoding: str
    lossy: bool = False


def decode_text(data: bytes) -> DecodedText:
    """Deterministic BOM/UTF detection; fallback is explicitly uncertain.

    No statistical charset claim is made: cp1252 is a best-effort fallback,
    marked lossy even when its byte mapping happens to be reversible.
    """
    for bom, encoding in ((codecs.BOM_UTF32_LE, "utf-32"),
                          (codecs.BOM_UTF32_BE, "utf-32"),
                          (codecs.BOM_UTF8, "utf-8-sig"),
                          (codecs.BOM_UTF16_LE, "utf-16"),
                          (codecs.BOM_UTF16_BE, "utf-16")):
        if data.startswith(bom):
            try:
                return DecodedText(data.decode(encoding), encoding)
            except UnicodeError:
                return DecodedText(data.decode(encoding, errors="replace"), encoding, True)
    sample = data[:4096]
    if len(sample) >= 4 and b"\x00" in sample:
        even, odd = sample[::2], sample[1::2]
        encoding = None
        if odd.count(0) / len(odd) > .6 and even.count(0) / len(even) < .1:
            encoding = "utf-16-le"
        elif even.count(0) / len(even) > .6 and odd.count(0) / len(odd) < .1:
            encoding = "utf-16-be"
        if encoding:
            try:
                return DecodedText(data.decode(encoding), encoding)
            except UnicodeError:
                return DecodedText(data.decode(encoding, errors="replace"), encoding, True)
    try:
        return DecodedText(data.decode("utf-8"), "utf-8")
    except UnicodeError:
        return DecodedText(data.decode("cp1252", errors="replace"), "cp1252-fallback", True)


def is_text_bytes(data: bytes) -> bool:
    if data.startswith((b"%PDF-", b"PK\x03\x04", b"\x7fELF", b"\x89PNG", b"\xff\xd8\xff")):
        return False
    text = decode_text(data).text
    if not text:
        return True
    controls = sum(ord(c) < 32 and c not in "\t\n\r\f" for c in text)
    return "\x00" not in text and controls / len(text) < .01


@dataclass
class TextBlock:
    text: str
    locator: dict
    kind: str
    #: CSV rows only: ``(column, label, value)`` of every non-empty field, in order.
    fields: tuple = ()


@dataclass
class ParsedText:
    decoded: DecodedText
    blocks: list[TextBlock]
    source_path: str | None = None


def _lines(text: str, markdown: bool) -> list[TextBlock]:
    blocks, stack = [], []
    current, start = [], 1

    def flush(end):
        if current and "".join(current).strip():
            blocks.append(TextBlock("".join(current), {
                "line_start": start, "line_end": end,
                "heading_path": [h for _, h in stack],
            }, "text_lines"))
        current.clear()

    # Heading detection does not interpret fenced code as headings.
    fence = None
    lines = text.splitlines(keepends=True)
    for number, line in enumerate(lines, 1):
        marker = re.match(r"^\s{0,3}(`{3,}|~{3,})", line) if markdown else None
        heading = re.match(r"^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$", line) if markdown and not fence else None
        if heading:
            flush(number - 1)
            start = number
            level = len(heading[1])
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, heading[2]))
        if not current:
            start = number
        current.append(line)
        if marker:
            if fence and marker[1][0] == fence[0] and len(marker[1]) >= len(fence):
                fence = None
            elif not fence:
                fence = marker[1]
    flush(len(lines))
    return blocks


def csv_rows(text: str):
    """``(records, dialect)``: every record of a decoded CSV file."""
    try:
        dialect = csv.Sniffer().sniff(text[:65536], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return list(csv.reader(io.StringIO(text, newline=""), dialect, strict=True)), dialect


_NUMBERLIKE = re.compile(r"[+\-]?\(?[$€£]?\d[\d.,]*\)?%?|[+\-]?\.\d+")


def csv_header_record(records: list[list[str]]) -> int:
    """The 1-based number of the record that holds the column headings when the file opens
    with a one-line title: 2 if record 1 is a lone non-empty field (a title) over a table at
    least three fields wide, record 2 is full width with every field a non-empty,
    non-numeric heading, and record 3 is full width and holds a number. Otherwise 0 (the
    ordinary reading applies). A longer preamble is never guessed."""
    from docket.core.config import settings
    if not getattr(settings, "heading_recovery", False) or len(records) < 3:
        return 0
    # Leading comment records ("# Title: ...", "# Units: ..."): the file's own comment marker says they are not data.
    comments = 0
    while comments < len(records) - 2 and sum(bool(v.strip()) for v in records[comments]) == 1 \
            and records[comments][0].lstrip().startswith("#"):
        comments += 1
    if comments:
        head, first = records[comments], records[comments + 1]
        if len(head) >= 2 and all(v.strip() and not _NUMBERLIKE.fullmatch(v.strip()) for v in head) \
                and len(first) == len(head) and any(_NUMBERLIKE.fullmatch(v.strip()) for v in first):
            return comments + 1
        return 0
    title, head, first = records[0], records[1], records[2]
    width = len(head)
    if sum(bool(v.strip()) for v in title) != 1 or width < 3 or len(title) > width:
        return 0
    if not all(v.strip() and not _NUMBERLIKE.fullmatch(v.strip()) for v in head):
        return 0
    if len(first) != width or not any(_NUMBERLIKE.fullmatch(v.strip()) for v in first):
        return 0
    return 2


def _csv_blocks(text: str, *, has_header: bool | None = None) -> list[TextBlock]:
    rows, dialect = csv_rows(text)
    if not rows:
        return []
    header_record = csv_header_record(rows) if has_header is not False else 0
    if header_record:
        has_header = True
    if has_header is None:
        try:
            has_header = csv.Sniffer().has_header(text[:65536])
        except csv.Error:
            has_header = False
        # All-text, rectangular CSV is ambiguous: use named first-row
        # columns, recording the decision. Callers can explicitly opt out.
        if not has_header and len(rows) > 1:
            has_header = all(c.strip() and not re.fullmatch(r"[+\-\d., ]+", c) for c in rows[0])
    headers = rows[(header_record or 1) - 1] if has_header else []
    blocks = []
    for record, row in enumerate(rows, 1):
        key = next((" ".join(v.split())[:60] for v in row if v.strip()), "")
        is_header = bool(has_header and record == (header_record or 1))
        fields = []
        for column, value in enumerate(row, 1):
            if not value.strip():
                continue
            named = column <= len(headers) and headers[column - 1] and record >= (header_record or 1)
            name = headers[column - 1] if named else f"Column {column}"
            label = "" if is_header else " ".join(name.split())[:CSV_LABEL_CHARS] + ": "
            fields.append((column, label, value))
        if not fields:
            continue
        locator = {
            "record": record, "columns": [c for c, _, _ in fields],
            "delimiter": dialect.delimiter, "has_header": bool(has_header), "is_header": is_header,
            "heading_path": [f"Record {record}"], "row_key": key,
        }
        if header_record:
            locator["header_record"] = header_record
        lead = CSV_HEADER_LEAD if is_header else ""
        blocks.append(TextBlock(lead + "; ".join(label + value for _, label, value in fields), locator,
                                "csv_row", tuple(fields)))
    return blocks


def _row_parts(block: TextBlock, counter, cap: int) -> list[tuple[str, list[int], int, int]]:
    """``(text, columns, char_start, char_end)`` of the passages of one CSV row: the whole row when it fits the cap,
    else whole ``name: value`` fields packed in order. A field that alone exceeds the cap is cut, its name repeated
    before every piece. Offsets are into ``block.text``; no value is dropped."""
    columns = [c for c, _, _ in block.fields]
    if counter.count(block.text) <= cap:
        return [(block.text, columns, 0, len(block.text))]
    lead = CSV_HEADER_LEAD if block.locator["is_header"] else ""
    parts, text, held, start, end = [], "", [], 0, 0
    at = len(lead)
    for index, (column, label, value) in enumerate(block.fields):
        at += 2 if index else 0
        piece = label + value
        if held and counter.count(f"{text}; {piece}") <= cap:
            text, end = f"{text}; {piece}", at + len(piece)
            held.append(column)
        else:
            if held:
                parts.append((text, held, start, end))
                held = []
            own = piece if parts else lead + piece
            if counter.count(own) <= cap:
                text, held, end = own, [column], at + len(piece)
                start = at if parts else at - len(lead)
            else:
                head = label if counter.count(label) < cap else ""
                done = 0
                while done < len(value):
                    joined = head + value[done:]
                    size = _longest_fit(joined, 0, counter, cap)
                    if size < len(joined):
                        boundary = max(joined.rfind("\n", len(head), size), joined.rfind(" ", len(head), size))
                        if boundary > len(head):
                            size = boundary + 1
                    take = max(size - len(head), 1)
                    cut = value[done:done + take]
                    if cut.strip():
                        offset = at + len(label) + done
                        parts.append((head + cut, [column], offset, offset + len(cut)))
                    done += take
        at += len(piece)
    if held:
        parts.append((text, held, start, end))
    return parts


class _VisibleHTML(HTMLParser):
    _blocked = {"script", "style", "iframe", "object", "embed", "template", "noscript", "svg", "head", "form"}
    _void = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
    _blocks = {"p", "div", "section", "article", "li", "tr", "pre", "blockquote", "header", "footer", "main"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.blocks, self.stack, self.suppressed = [], [], [], []
        self.heading = None

    def flush(self):
        text = re.sub(r"\s+", " ", "".join(self.parts)).strip()
        self.parts.clear()
        if text:
            if self.heading:
                level = int(self.heading[1])
                while self.stack and self.stack[-1][0] >= level:
                    self.stack.pop()
                self.stack.append((level, text))
            self.blocks.append(TextBlock(text, {
                "block": len(self.blocks) + 1, "heading_path": [h for _, h in self.stack],
            }, "html_block"))

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        hidden = "hidden" in attrs or attrs.get("aria-hidden", "").lower() == "true"
        hidden |= bool(re.search(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", attrs.get("style", ""), re.I))
        if self.suppressed or tag in self._blocked or hidden:
            if tag not in self._void:
                self.suppressed.append(tag)
            return
        if tag in self._blocks or re.fullmatch(r"h[1-6]", tag):
            self.flush()
        if re.fullmatch(r"h[1-6]", tag):
            self.heading = tag
        if tag == "br":
            self.parts.append(" ")
        if tag in ("td", "th") and "".join(self.parts).strip():
            self.parts.append(" | ")  # one passage per table row, so a name and its figure are found together

    def handle_endtag(self, tag):
        if self.suppressed:
            if tag in self.suppressed:
                del self.suppressed[self.suppressed.index(tag):]
            return
        if tag in self._blocks or re.fullmatch(r"h[1-6]", tag):
            self.flush()
        if tag == self.heading:
            self.heading = None

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self._void:
            self.handle_endtag(tag)

    def handle_data(self, data):
        if not self.suppressed:
            self.parts.append(data)


class TextFamilyParser:
    parser_name = "offline-text"
    parser_version = "1"

    def parse(self, source_id: str, path: Path, *, csv_has_header: bool | None = None) -> ParsedText:
        from docket.documents.parsing.filecheck import check_file_signature

        check_file_signature(path)
        decoded = decode_text(path.read_bytes())
        suffix = path.suffix.lower()
        if suffix == ".csv":
            blocks = _csv_blocks(decoded.text, has_header=csv_has_header)
        elif suffix in {".html", ".htm"}:
            parser = _VisibleHTML()
            parser.feed(decoded.text)
            parser.close()
            parser.flush()
            blocks = parser.blocks
        else:
            blocks = _lines(decoded.text, suffix == ".md")
        for block in blocks:
            block.locator.update(encoding=decoded.encoding, lossy=decoded.lossy,
                                 decoded_text_version=DECODED_TEXT_VERSION)
        return ParsedText(decoded, blocks, str(path))


def _longest_fit(text: str, start: int, counter, cap: int) -> int:
    """End of the slice from `start` that a binary search finds to fit `cap`
    tokens (at least one character).

    A plain-text file is one block, so counting the whole remainder at every step
    made large files take quadratic time. A growing probe first finds a position
    that is far over the cap (twice over, as token counts are only roughly
    monotonic); positions from there on are known not to fit and are never
    tokenized. The search steps are otherwise the same as over the whole
    remainder, so the chunk boundaries do not change."""
    size, step = len(text), max(cap, 1)
    while True:
        limit = min(start + step, size)
        tokens = counter.count(text[start:limit])
        if limit == size and tokens <= cap:
            return size
        if limit == size or tokens > 2 * cap:
            break
        step *= 2
    low, high = start + 1, size
    while low < high:
        mid = (low + high + 1) // 2
        if mid < limit and counter.count(text[start:mid]) <= cap:
            low = mid
        else:
            high = mid - 1
    return low


def chunk_text(parsed: ParsedText, *, counter=None, max_tokens: int | None = None):
    """Cut exact substrings, including whitespace, rather than normalizing quotes."""
    counter = counter or get_token_counter()
    cap = max_tokens or settings.chunk_max_tokens
    units, chunks = [], []
    def add(text, locator, kind):
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        trail = locator["heading_path"]
        heading = trail[-1] if trail else None
        index = len(units)
        units.append(EvidenceUnitDraft(index, heading, text, digest,
                     unit_kind=kind, locator_json=json.dumps(locator, sort_keys=True)))
        chunks.append(ChunkDraft(index, index, heading, text, digest))

    for block in parsed.blocks:
        if block.kind == "csv_row":
            parts = _row_parts(block, counter, cap)
            key = block.locator.get("row_key")
            for number, (text, columns, start, end) in enumerate(parts, 1):
                locator = dict(block.locator, columns=columns, char_start=start, char_end=end)
                locator.pop("row_key", None)
                if number > 1 and key:  # a later passage of a long row still says which row it is
                    locator["heading_path"] = [f"Record {locator['record']}: {key}"]
                if len(parts) > 1:
                    locator.update(part=number, of=len(parts))
                add(text, locator, block.kind)
            continue
        start = 0
        lines_before = 0  # newlines in block.text[:start]
        while start < len(block.text):
            end = _longest_fit(block.text, start, counter, cap)
            if end < len(block.text):
                # Prefer a line/word boundary, preserving it in this slice.
                boundary = max(block.text.rfind("\n", start, end), block.text.rfind(" ", start, end))
                if boundary > start:
                    end = boundary + 1
            text = block.text[start:end]
            if text.strip():
                locator = dict(block.locator, char_start=start, char_end=end)
                if "line_start" in locator:
                    locator["line_start"] += lines_before
                    locator["line_end"] = locator["line_start"] + text.rstrip("\r\n").count("\n")
                add(text, locator, block.kind)
            lines_before += text.count("\n")
            start = end
    return units, chunks
