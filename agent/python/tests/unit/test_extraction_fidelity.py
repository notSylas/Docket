"""RI-010, RI-011, RI-022 to RI-028, RI-030, RI-031, RI-056, PERF-005."""
import json
import math
from types import SimpleNamespace

import docx
import pytest

from docket.documents.parsing import docling_wrapper, fast_text, normalize, text_family
from docket.documents.parsing.chunker import _table_chunks
from docket.documents.parsing.tokens import HeuristicTokenCounter, split_to_fit
from docket.inference.providers import gateway
from docket.knowledge.index.context import build_index_text
from docket.knowledge.retrieval.resolver import format_location

COUNTER = HeuristicTokenCounter()


@pytest.mark.parametrize("status", ["partial_success", "failure"])
def test_a_partial_conversion_is_not_accepted(status):
    result = SimpleNamespace(status=SimpleNamespace(value=status), errors=[SimpleNamespace(error_message="page 3 failed")])
    with pytest.raises(docling_wrapper.IncompleteConversionError, match="page 3 failed"):
        docling_wrapper._require_complete(result)
    docling_wrapper._require_complete(SimpleNamespace(status=SimpleNamespace(value="success"), errors=[]))


def test_merged_docx_cells_keep_later_values_in_their_columns(tmp_path):
    document = docx.Document()
    table = document.add_table(rows=2, cols=3)
    table.rows[0].cells[0].text, table.rows[0].cells[1].text, table.rows[0].cells[2].text = "Jan", "Feb", "Mar"
    table.rows[1].cells[0].merge(table.rows[1].cells[1]).text = "closed"
    table.rows[1].cells[2].text = "a|b"
    path = tmp_path / "t.docx"
    document.save(path)
    assert "| closed |  | a\\|b |" in fast_text.parse_docx_text(path).text


def test_unescaping_leaves_code_alone():
    source = "evidence\\_id and `re\\.match` then\n\n```\nC:\\_temp \\* x\n```\nafter\\."
    assert normalize.unescape_markdown(source) == "evidence_id and `re\\.match` then\n\n```\nC:\\_temp \\* x\n```\nafter."


def table(header, rows, cap):
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)] + ["| " + " | ".join(r) + " |" for r in rows]
    return [text for text, _, _ in _table_chunks(lines, None, COUNTER, cap)[0]]


def test_every_slice_of_a_wide_row_names_its_row():
    header = ["Region"] + [f"Measure number {n}" for n in range(8)]
    parts = table(header, [["Northern"] + [str(1000 + n) for n in range(8)]], cap=60)
    assert len(parts) > 2 and all("Northern" in p and "Region" in p for p in parts)


def test_headings_too_long_to_repeat_still_label_every_part():
    header = [f"A very long column heading about measure {n} in constant prices" for n in range(4)]
    parts = table(header, [[str(n * 4 + i) for i in range(4)] for n in range(3)], cap=50)
    assert all("column heading" in p for p in parts)


def test_csv_cells_and_html_rows_carry_their_row(tmp_path):
    csv = tmp_path / "a.csv"
    csv.write_text("name,salary\nAsha,120\n")
    cell = text_family.TextFamilyParser().parse("s", csv).blocks[-1]
    assert cell.text == "120" and cell.locator["heading_path"] == ["Record 2: Asha", "salary"]
    page = tmp_path / "a.html"
    page.write_text("<table><tr><th>name</th><th>salary</th></tr><tr><td>Asha</td><td>120</td></tr></table>")
    assert [b.text for b in text_family.TextFamilyParser().parse("s", page).blocks] == ["name | salary", "Asha | 120"]


@pytest.mark.parametrize("text, at_least", [("預算已經核准" * 10, 60), ("9481726350" * 6, 30), ("{[(<>)]};" * 6, 27)])
def test_the_fallback_token_estimate_does_not_undercount_other_scripts_and_symbols(text, at_least):
    assert COUNTER.count(text) >= at_least


def test_a_long_heading_neither_bypasses_the_split_nor_swells_the_embedded_text():
    pieces = split_to_fit("word " * 400, COUNTER, cap=60, prefix="Heading " * 40)
    assert len(pieces) > 5 and all(COUNTER.count(p) <= 30 for p in pieces)
    index_text = build_index_text("/x/report.pdf", ["H" * 2000, "Nearest"], "body")
    assert len(index_text) < 320 and index_text.startswith("report.pdf") and "Nearest\nbody" in index_text


def test_vectors_are_unit_length_and_bad_ones_are_refused():
    (vector,) = gateway.checked_vectors([[3, 4]], 1)
    assert vector == [0.6, 0.8]
    for bad in ([[0, 0]], [[]], [[math.nan, 1]], [[1, 0], [1, 0, 0]], [["x"]], [[1.0]] * 3):
        with pytest.raises(gateway.InferenceError):
            gateway.checked_vectors(bad, 2 if len(bad) == 2 else 1)


def test_ollama_calls_have_a_deadline():
    import ollama

    backend = gateway.OllamaGateway(config=SimpleNamespace(gen_model="m", embed_model="m", inference_provider="ollama"))._backend()
    assert backend is gateway._ollama
    assert ollama._client._client.timeout.read and ollama._client._client.timeout.connect


def test_uncertain_decoding_is_said_where_the_passage_is_cited(tmp_path):
    path = tmp_path / "a.txt"
    path.write_bytes("Caf\u00e9 budget".encode("cp1252"))
    locator = text_family.TextFamilyParser().parse("s", path).blocks[0].locator
    assert locator["lossy"] is True
    assert "encoding uncertain" in format_location(
        file_name="a.txt", heading=None, unit_kind=None, locator_json=json.dumps(locator))
