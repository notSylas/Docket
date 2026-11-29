import codecs
import json

import pytest

from docket.infra.parsing.filecheck import InvalidFileError, check_file_signature
from docket.infra.parsing.text_family import TextFamilyParser, chunk_text, decode_text


@pytest.mark.parametrize("data,encoding,lossy,expected", [
    (b"hello", "utf-8", False, "hello"),
    ("नमस्ते বাংলা".encode(), "utf-8", False, "नमस्ते বাংলা"),
    (codecs.BOM_UTF8 + b"hello", "utf-8-sig", False, "hello"),
    (codecs.BOM_UTF16_LE + "hello".encode("utf-16-le"), "utf-16", False, "hello"),
    (codecs.BOM_UTF16_BE + "hello".encode("utf-16-be"), "utf-16", False, "hello"),
    ("hello".encode("utf-16-le"), "utf-16-le", False, "hello"),
    ("hello".encode("utf-16-be"), "utf-16-be", False, "hello"),
    (b"caf\xe9", "cp1252-fallback", True, "café"),
    (b"bad\x81", "cp1252-fallback", True, "bad\ufffd"),
    (codecs.BOM_UTF16_LE + b"x", "utf-16", True, "\ufffd"),
    ("hello".encode("utf-32"), "utf-32", False, "hello"),
])
def test_encodings(data, encoding, lossy, expected):
    decoded = decode_text(data)
    assert (decoded.encoding, decoded.lossy, decoded.text) == (encoding, lossy, expected)


@pytest.mark.parametrize("text,value,column", [
    ('name,note\nAda,"first\nsecond"\n', "first\nsecond", "note"),
    ('code,amount\n0012,"1,23,456.78"\n', "1,23,456.78", "amount"),
    ('code,amount\n0012,20\n', "0012", "code"),
    ('name;note\nAda;hello\n', "hello", "note"),
    ('name\tnote\nAda\thello\n', "hello", "note"),
    ('name|note\nAda|hello\n', "hello", "note"),
    ('name,note\nAda,"say ""hello"""\n', 'say "hello"', "note"),
    ('name,note\nAda,=WEBSERVICE("http://invalid")\n', '=WEBSERVICE("http://invalid")', "note"),
    ('name,note\nAda,+SUM(A1:A2)\n', "+SUM(A1:A2)", "note"),
    ('name,note\nAda,@cmd\n', "@cmd", "note"),
    ('name,note\r\nAda,"x\r\ny"\r\n', "x\r\ny", "note"),
    ('name,note\nAda,-1+2\n', "-1+2", "note"),
])
def test_csv_cells(tmp_path, text, value, column):
    """RR-CSV-1: one block per record, holding the header record and the record exactly as written."""
    path = tmp_path / "table.csv"
    original = text.encode()
    path.write_bytes(original)
    parsed = TextFamilyParser().parse("source", path)
    block = next(b for b in parsed.blocks if b.locator["record"] == 2)
    assert value in block.text or value.replace('"', '""') in block.text   # raw record keeps CSV quoting
    assert column in block.locator["column_names"]
    assert block.text.split("\n", 1)[0] == text.split("\n", 1)[0].rstrip("\r")   # header record, verbatim
    assert block.text.endswith(text.split("\n", 1)[1].rstrip("\r\n"))              # record, verbatim
    assert path.read_bytes() == original
    units, chunks = chunk_text(parsed)
    assert any(value in c.text or value.replace('"', '""') in c.text for c in chunks)
    assert all(json.loads(u.locator_json)["decoded_text_version"] == 1 for u in units)


def test_csv_one_block_per_record_with_header_and_columns_together(tmp_path):
    path = tmp_path / "sales.csv"
    path.write_text("region,month,units\nNorth,March,455\nSouth,March,310\n")
    blocks = TextFamilyParser().parse("s", path).blocks
    assert [b.text for b in blocks] == [
        "region,month,units\nNorth,March,455", "region,month,units\nSouth,March,310"]
    assert [b.locator["record"] for b in blocks] == [2, 3]
    assert blocks[0].locator["column_names"] == ["region", "month", "units"]
    assert all(b.kind == "csv_row" for b in blocks)


def test_csv_header_only_file_keeps_its_header(tmp_path):
    path = tmp_path / "empty.csv"
    path.write_text("region,month,units\n")
    blocks = TextFamilyParser().parse("s", path, csv_has_header=True).blocks
    assert [b.text for b in blocks] == ["region,month,units"]


def test_csv_headerless_duplicate_and_ragged_columns(tmp_path):
    path = tmp_path / "table.csv"
    path.write_text("0012,0034\n0056,0078,0090\n")
    blocks = TextFamilyParser().parse("source", path, csv_has_header=False).blocks
    assert [(b.text, b.locator["record"]) for b in blocks] == [("0012,0034", 1), ("0056,0078,0090", 2)]
    path.write_text("name,name\na,b\n")
    blocks = TextFamilyParser().parse("s", path, csv_has_header=True).blocks
    assert [(b.text, b.locator["record"]) for b in blocks] == [("name,name\na,b", 2)]


def test_html_never_fetches_or_exposes_active_content(tmp_path, monkeypatch):
    import socket

    monkeypatch.setattr(socket, "socket", lambda *a, **kw: pytest.fail("network access"))
    path = tmp_path / "hostile.html"
    path.write_text('''<head><title>Secret title</title></head><h1>Safety</h1>
      <!-- INJECT COMMENT --><script>fetch('http://invalid');</script>
      <style>INJECT STYLE</style><iframe src="http://invalid">INJECT FRAME</iframe>
      <object>INJECT OBJECT</object><svg><text>INJECT SVG</text></svg>
      <p hidden>HIDDEN</p><div style="display:none">HIDDEN</div>
      <p onclick="alert(1)">Keep <a href="http://invalid">link text</a> &amp; facts.</p>
      <img src="http://invalid" alt="INJECT ALT"><h2>Details</h2><p>Answer is 42.</p>''')
    parsed = TextFamilyParser().parse("s", path)
    text = " ".join(b.text for b in parsed.blocks)
    assert text == "Safety Keep link text & facts. Details Answer is 42."
    assert parsed.blocks[-1].locator["heading_path"] == ["Safety", "Details"]


@pytest.mark.parametrize("data", [b"a\x00b\x01c", b"%PDF-1.4", b"PK\x03\x04junk", b"\x89PNG\r\n\x1a\n"])
def test_binary_disguised_as_text_rejected(tmp_path, data):
    path = tmp_path / "binary.txt"
    path.write_bytes(data)
    with pytest.raises(InvalidFileError):
        check_file_signature(path)


@pytest.mark.parametrize("suffix,text", [
    (".txt", "A line.\nAnother exact  line.\n"),
    (".md", "# Parent\nBody.\n## Child\nMore exact  words.\n```\n# code\n```\n"),
    (".html", "<h1>Parent</h1><p>Some exact words here.</p>"),
    (".csv", 'name,note\nAda,"Exact  quoted\nwords here"\n'),
])
def test_chunk_quotes_are_exact_substrings(tmp_path, suffix, text):
    class Counter:
        def count(self, text):
            return len(text)

    path = tmp_path / ("doc" + suffix)
    path.write_bytes(text.encode())
    parsed = TextFamilyParser().parse("s", path)
    units, chunks = chunk_text(parsed, counter=Counter(), max_tokens=15)
    for unit, chunk in zip(units, chunks):
        loc = json.loads(unit.locator_json)
        candidates = [b for b in parsed.blocks if all(
            b.locator.get(k) == loc.get(k) for k in ("record", "column", "block", "heading_path"))]
        if unit.unit_kind == "csv_row":
            # A row, or a marked part of one: the header (when repeated) followed by
            # an exact slice of the record.
            (block,) = candidates
            offset = block.locator["record_offset"]
            header, record = block.text[:offset], block.text[offset:]
            if loc["row_complete"]:
                assert chunk.text == block.text
            else:
                prefix = header if loc["header_repeated"] else ""
                assert chunk.text == prefix + record[loc["record_char_start"]:loc["record_char_end"]]
        else:
            assert any(b.text[loc["char_start"]:loc["char_end"]] == chunk.text for b in candidates)
        assert len(chunk.text) <= 15
    assert path.read_bytes() == text.encode()


class _JitterCounter:
    """About 3 characters per token, not strictly monotonic, like a real tokenizer.
    Records how much text it was asked to tokenize."""

    def __init__(self):
        self.seen = 0

    def count(self, text):
        self.seen += len(text)
        return len(text) // 3 + (2 if len(text) % 7 == 0 else 0)


def _log_text(lines):
    return "".join(f"2027-03-15 02:00 node-{i % 50:02d} heartbeat {i} completed, queue depth {i % 17}.\n" for i in range(lines))


def test_chunking_a_large_plain_text_file_tokenizes_linear_work(tmp_path):
    path = tmp_path / "journal.log.txt"
    path.write_text(_log_text(4000))
    parsed = TextFamilyParser().parse("s", path)
    counter = _JitterCounter()
    _, chunks = chunk_text(parsed, counter=counter, max_tokens=200)
    size = len(parsed.decoded.text)
    assert len(chunks) > 300
    # Counting the whole remainder per chunk tokenized thousands of times the file size.
    assert counter.seen < 60 * size, counter.seen / size


@pytest.mark.parametrize("cap", [1, 7, 64, 200])
def test_chunk_boundaries_match_a_search_over_the_whole_remainder(tmp_path, cap):
    path = tmp_path / "mixed.txt"
    path.write_text(_log_text(120) + "x" * 4000 + "\n\n" + "short\n" * 50 + "tail without newline")
    parsed = TextFamilyParser().parse("s", path)
    text = parsed.blocks[0].text
    counter, expected, start = _JitterCounter(), [], 0
    while start < len(text):
        end = len(text)
        if counter.count(text[start:end]) > cap:
            low, high = start + 1, end
            while low < high:
                mid = (low + high + 1) // 2
                if counter.count(text[start:mid]) <= cap:
                    low = mid
                else:
                    high = mid - 1
            end = low
            boundary = max(text.rfind("\n", start, end), text.rfind(" ", start, end))
            if boundary > start:
                end = boundary + 1
        if text[start:end].strip():
            expected.append((text[start:end], 1 + text[:start].count("\n")))
        start = end
    units, _ = chunk_text(parsed, counter=_JitterCounter(), max_tokens=cap)
    assert [(u.text, json.loads(u.locator_json)["line_start"]) for u in units] == expected
