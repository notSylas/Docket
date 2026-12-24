import os
import sys
import tempfile
from pathlib import Path

import pytest

# The unit suite must never download the embedding tokenizer. Set before
# `docket.core.config.settings` is first imported.
os.environ.setdefault("DOCKET_EMBED_TOKENIZER", "heuristic")
# The release defaults switch the structured-evidence pipeline on; the older tests describe the plain pipeline and
# state any flag they exercise themselves. Tests that need a release default pass it to Settings explicitly.
for _flag in ("STRUCTURED_EVIDENCE", "TABLE_QUERY_ENABLED", "UNIFIED_ENGINE_ENABLED", "TABLE_ROW_YEARS_NEED_TABLE",
              "SPREADSHEET_RECOVERY_ENABLED", "PDF_TABLE_CAPTION_CONTEXT", "EXPLICIT_SOURCE_RESOLUTION",
              "ADAPTIVE_THINKING_ENABLED", "DETERMINISTIC_CITATIONS", "NATIVE_DOCUMENT_CHUNKING"):
    os.environ.setdefault("DOCKET_" + _flag, "false")

# Ordinary tests never reach the model. A live-model run says so, and names the ledger and the cap it is counted against.
_APP = Path(__file__).resolve().parents[3] / "scripts" / "alpha"
sys.path.append(str(_APP))
import ledger  # noqa: E402

LIVE_MODEL = os.environ.get("DOCKET_LIVE_MODEL") == "1"
if LIVE_MODEL:
    if not (os.environ.get("ALPHA_GEN_LOG") and os.environ.get("ALPHA_GEN_CAP")):
        raise RuntimeError("DOCKET_LIVE_MODEL=1 needs ALPHA_GEN_LOG and ALPHA_GEN_CAP")
    ledger.install()
else:
    # Fixture traffic (stand-in provider servers on local ports) must never reach the canonical generation ledger:
    # deterministic runs count into a throwaway file, so only real model requests are accounted in research/ledgers.
    os.environ["ALPHA_GEN_LOG"] = os.path.join(tempfile.mkdtemp(prefix="docket-tests-ledger-"), "fixture-generations.jsonl")
    os.environ.pop("ALPHA_GEN_CAP", None)
    os.environ["OLLAMA_HOST"] = "http://127.0.0.1:9"      # for child processes, which the socket guard does not reach
    ledger.block_model()

# SAFETY NET: no test may ever resolve the real user data directory. Opening
# the app against it runs database migrations on the user's live data (a test
# bug once did exactly that). Point every test process at a throwaway dir
# BEFORE `docket.core.config.settings` is imported; individual tests still
# override DOCKET_DATA_DIR with their own tmp_path via monkeypatch.
_REAL_DATA_DIR = Path.home() / ".local" / "share" / "docket"
# The same holds for the socket, the runtime folder and the programs: nothing is taken from the person's session or PATH.
from tests.isolation import isolate  # noqa: E402

isolate()


@pytest.fixture(autouse=True)
def _never_touch_real_data_dir():
    """Fail loudly (before any code runs) if a test's data dir is the real one."""
    configured = os.environ.get("DOCKET_DATA_DIR")
    if configured and Path(configured).expanduser().resolve() == _REAL_DATA_DIR.resolve():
        pytest.fail(f"test would use the real data dir {_REAL_DATA_DIR}", pytrace=False)
    yield


class WordCounter:
    """Deterministic stand-in for the embedding tokenizer: one token per word."""

    name = "test:words"

    def count(self, text: str) -> int:
        return len(text.split())


@pytest.fixture(scope="session", autouse=True)
def _offline_token_counter():
    # Chunker default counter -> whitespace words, so no test touches the
    # network and the 512-token default cap never alters word-window tests.
    from docket.documents.parsing import tokens

    patch = pytest.MonkeyPatch()
    patch.setattr(tokens, "load_token_counter", lambda model: WordCounter())
    tokens.get_token_counter.cache_clear()
    yield
    patch.undo()
    tokens.get_token_counter.cache_clear()


def _ollama_available() -> bool:
    try:
        import ollama

        ollama.list()
        return True
    except Exception:
        return False


@pytest.fixture(scope="session")
def ollama_available() -> bool:
    return _ollama_available()


def pytest_collection_modifyitems(config, items):
    if not any("integration" in item.keywords for item in items):
        return
    if _ollama_available():
        return
    skip_integration = pytest.mark.skip(reason="Ollama not reachable")
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip_integration)


@pytest.fixture(autouse=True)
def _publication_gate_off_where_marked(request, monkeypatch):
    """Tests of other stages drive them with scripted answers that no cited passage supports; marked ones run without the
    publication gate, which `test_audit_publication.py` covers. Their assertions are unchanged."""
    if request.node.get_closest_marker("without_publication_gate"):
        from docket.intelligence.query.service import QueryService

        monkeypatch.setattr(QueryService, "_gated", lambda self: False)
