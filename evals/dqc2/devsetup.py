"""Development setup: the DQC-1 candidate flags plus the DQC-2 flags, scratch library only (no clean-tree gate: development)."""
import os, sys
from pathlib import Path
DQC1 = Path(__file__).resolve().parent.parent / "dqc1"
sys.path.insert(0, str(DQC1))
FLAGS = {k: "true" for k in (
    "SPREADSHEET_SECTION_EVIDENCE", "TABLE_UNIT_PROVENANCE", "PLANNER_REPEATED_LABELS", "HEADING_SINGLE_WORD_GROUNDING",
    "PLANNER_TYPED_SCHEMA", "PLANNER_SOURCE_GROUNDING", "TABLE_UNIT_SUFFIXES",
    "TABLE_ALTERNATIVES", "ANSWER_SOURCE_CONFLICT_NOTE", "HEADING_RECOVERY", "TABLE_HEADING_BODY_EXPANSION", "PDF_FORMAT_MARKS", "TABLE_RECOVERY", "TABLE_COMBINE", "TABLE_SOURCE_BOUND")}


def setup(work, dqc2=True):
    work = Path(work).resolve()
    assert ".local/share/docket" not in str(work), "refusing a real library"
    for k, v in FLAGS.items():
        if dqc2 or k not in ("TABLE_ALTERNATIVES", "ANSWER_SOURCE_CONFLICT_NOTE", "HEADING_RECOVERY", "TABLE_HEADING_BODY_EXPANSION", "PDF_FORMAT_MARKS", "TABLE_RECOVERY", "TABLE_COMBINE", "TABLE_SOURCE_BOUND"):
            os.environ["DOCKET_" + k] = v
    os.environ["DOCKET_DATA_DIR"] = str(work / "lib")
    import harness
    return harness
