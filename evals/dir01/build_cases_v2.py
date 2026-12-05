"""cases_v2.json = the frozen DIR-01 dev cases with ONE correction (audit F1): d22's oracle was wrongly declared inexpressible.
The original cases.json is kept untouched; nothing else changes."""
import hashlib, json
from pathlib import Path
H = Path(__file__).parent
d = json.loads((H / "cases.json").read_text())
SA = "Billions of chained (2017) dollars, seasonally adjusted at annual rates"
for c in d["cases"]:
    if c["id"] == "d22":
        c.update(expressible=True, inexpressible_reason=None, correction="audit F1: oracle executes (2.3); earlier inexpressible label came from a truncated print",
                 oracle={"table": {"file": "bea_personal_income_outlays_2024_06.pdf", "index": 7}, "operation": "lookup",
                         "filters": [{"column": SA, "op": "eq", "value": "Percent change from preceding period in chained (2017) dollars, seasonally adjusted at monthly rates / Durable goods"}],
                         "columns": ["2024 / May r / " + SA]})
body = json.dumps(d, indent=1, sort_keys=True)
(H / "cases_v2.json").write_text(body)
print(hashlib.sha256(body.encode()).hexdigest())
