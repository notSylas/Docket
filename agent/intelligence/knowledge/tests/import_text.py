"""The Python side of `import_text.rs`: each file of a folder parsed and chunked as ingestion does, as JSON."""
import json
import pathlib
import sys

from docket.documents.parsing.text_family import TextFamilyParser, chunk_text

folder, cap = pathlib.Path(sys.argv[1]), int(sys.argv[2])
found = {}
for path in sorted(folder.iterdir()):
    try:
        units, _ = chunk_text(TextFamilyParser().parse("s", path), max_tokens=cap)
        found[path.name] = [[u.text, u.locator_json, u.heading] for u in units]
    except Exception as error:  # noqa: BLE001 - a file Python refuses
        found[path.name] = type(error).__name__
json.dump(found, sys.stdout)
