"""Deterministic comparison of the Markdown chunking path with the native (Docling tree) path.
No model, no network, scratch only. Usage: compare_docling.py OUT.json FILE...
Each file is parsed once (capture + native structure); both chunkers read the same parse."""
from __future__ import annotations

import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

from docket.infra.parsing.chunker import chunk_document
from docket.infra.parsing.docling_wrapper import DoclingParser
from docket.infra.parsing.native_chunker import native_sections
from docket.infra.parsing.recipes import ChunkRecipe, DEFAULT_SPLITTER

NUM = re.compile(r"(?<![\w.])[-+]?\$?\d[\d,]*(?:\.\d+)?%?")
UNIT = re.compile(r"(?:[$€£₹]|\b(?:USD|EUR|GBP|INR|kg|km|MW|GW|TEU|MT|bps|pct|percent|million|billion|thousand)\b|%)", re.I)


def toks(text: str) -> Counter:
    return Counter(t.replace(",", "") for t in NUM.findall(text))


def summarize(units, chunks):
    paths = [json.loads(u.locator_json or "{}") for u in units]
    depth = [len(p.get("heading_path", [])) for p in paths]
    text = "\n".join(c.text for c in chunks)
    return {
        "units": len(units), "chunks": len(chunks),
        "max_heading_depth": max(depth, default=0),
        "units_with_path": sum(1 for d in depth if d),
        "units_with_regions": sum(1 for p in paths if p.get("regions")),
        "regions": sum(len(p.get("regions", [])) for p in paths),
        "units_with_caption_context": sum(1 for p in paths if p.get("context")),
        "chunks_with_page": sum(1 for c in chunks if c.page_start is not None),
        "table_chunks": sum(1 for c in chunks if c.text.lstrip().startswith("|") or "\n|" in c.text),
        "unit_tokens": len(UNIT.findall(text)),
        "numbers": toks(text),
        "chars": len(text),
    }


def table_facts(body):
    out = {"tables": len(body["tables"]), "merged_cells": 0, "header_kinds": Counter(), "with_caption": 0,
           "cells_with_bbox": 0, "cells": 0, "multi_level_headers": 0}
    for t in body["tables"]:
        if any(len(c.get("header_path") or []) > 1 for c in t["columns"]):
            out["multi_level_headers"] += 1
        out["header_kinds"][t.get("header_basis") or "none"] += 1
        for r in t["rows"]:
            for c in r.get("cells", []):
                out["cells"] += 1
                loc = c.get("locator") or {}
                if loc.get("bbox"):
                    out["cells_with_bbox"] += 1
                if (c.get("row_span") or 1) > 1 or (c.get("column_span") or 1) > 1 or c.get("merged_from_row") is not None:
                    out["merged_cells"] += 1
                if c.get("derived"):
                    out["cells_with_derived_value"] = out.get("cells_with_derived_value", 0) + 1
    out["with_caption"] = sum(1 for b in body["blocks"] if b["kind"] == "table" and b.get("captions"))
    out["header_kinds"] = dict(out["header_kinds"])
    return out


def main():
    out_path, files = Path(sys.argv[1]), [Path(a) for a in sys.argv[2:]]
    parser = DoclingParser(generate_page_images=False, capture_structure=True, native_structure=True)
    recipe = ChunkRecipe(chunk_size=300, overlap=40, splitter=DEFAULT_SPLITTER, parser_name="docling", parser_version=parser.parser_version)
    results = []
    for f in files:
        rec = {"file": str(f), "bytes": f.stat().st_size}
        try:
            t0 = time.perf_counter()
            parsed = parser.parse("q3", f)
            rec["parse_s"] = round(time.perf_counter() - t0, 2)
            text = parsed.text_with_page_markers or parsed.text
            body = parsed.structure
            rec["structure_captured"] = bool(body)
            t0 = time.perf_counter()
            mu, mc = chunk_document(text, recipe)
            rec["markdown_chunk_s"] = round(time.perf_counter() - t0, 4)
            rec["markdown"] = summarize(mu, mc)
            if body:
                rec["blocks"] = len(body["blocks"])
                rec["structure_sections"] = len(body["sections"])
                rec["table_facts"] = table_facts(body)
                t0 = time.perf_counter()
                secs = native_sections(body)
                nu, nc = chunk_document(text, recipe, native=secs)
                rec["native_chunk_s"] = round(time.perf_counter() - t0, 4)
                rec["native"] = summarize(nu, nc)
                nu2, nc2 = chunk_document(text, recipe, native=native_sections(body))
                rec["native_deterministic"] = [c.content_hash for c in nc] == [c.content_hash for c in nc2]
                rec["markdown_deterministic"] = [c.content_hash for c in mc] == [c.content_hash for c in chunk_document(text, recipe)[1]]
                a, b = rec["markdown"]["numbers"], rec["native"]["numbers"]
                rec["numbers_only_in_markdown"] = dict((a - b).most_common(15))
                rec["numbers_only_in_native"] = dict((b - a).most_common(15))
                rec["markdown_table_chunk_sample"] = next((c.text[:700] for c in mc if "|" in c.text), None)
                rec["native_table_chunk_sample"] = next((c.text[:700] for c in nc if "|" in c.text), None)
                rec["native_heading_paths"] = [json.loads(u.locator_json or "{}").get("heading_path") for u in nu][:12]
                rec["markdown_heading_paths"] = [json.loads(u.locator_json or "{}").get("heading_path") for u in mu][:12]
            for k in ("markdown", "native"):
                if k in rec:
                    rec[k]["numbers"] = sum(rec[k]["numbers"].values())
        except Exception as exc:  # noqa: BLE001
            rec["error"] = f"{type(exc).__name__}: {exc}"
        results.append(rec)
        out_path.write_text(json.dumps(results, indent=1, default=str))
        print(f.name, rec.get("parse_s"), rec.get("error", "ok"), flush=True)


main()
