"""DIR-01 shared setup: scratch library only (never a real one), candidate environment from evals/qual100/candidate.json."""
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
CORPUS = REPO / "local-archive" / "qual100-2026-12-05"
sys.path.insert(0, str(REPO / "evals" / "qual100"))
DOCS = ["seaborn_titanic.csv", "seaborn_planets.csv", "seaborn_penguins.csv", "census_nst_est2024_pop.xlsx",
        "eia_electricity_monthly_table_1_01.xlsx", "bea_personal_income_outlays_2024_03.pdf",
        "bea_personal_income_outlays_2024_06.pdf"]


def setup(work):
    import candidate
    work = Path(work).resolve()
    os.environ["DOCKET_DATA_DIR"] = str(work / "lib")
    candidate.apply_env()
    assert ".local/share/docket" not in str(work), "refusing a real library"
    return work


def context():
    from docket.interfaces.cli.context import AppContext
    return AppContext()


def import_corpus(work):
    work = setup(work)
    spec = json.loads((REPO / "evals/qual100/spec.json").read_text())["documents"]
    (work / "docs").mkdir(parents=True, exist_ok=True)
    for n in DOCS:
        shutil.copy2(CORPUS / "documents" / n, work / "docs" / n)
        assert hashlib.sha256((work / "docs" / n).read_bytes()).hexdigest() == spec[n]["sha256"], n
    ctx = context()
    sources = ctx.source_manager.list_sources()
    source = sources[0] if sources else ctx.source_manager.register_source(work / "docs")
    r = ctx.pipeline.run_ingestion_for_source(source.id)
    print("import", r.status, "processed", r.files_processed, "failed", r.files_failed)


if __name__ == "__main__":
    import_corpus(sys.argv[1])
