"""The Python tests with the language model unreachable, so a test run can never use a model generation by accident."""
import pathlib, sys, unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kivon.common import CONFIG

CONFIG["model"]["ollama_url"] = "http://127.0.0.1:9"      # the discard port: nothing listens
unittest.main(module=None, argv=["run_tests", "discover", "-s", str(ROOT / "tests"), *sys.argv[1:]])
