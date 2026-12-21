"""Deterministic reproductions against the UNMODIFIED gateway code (or a patched copy given as argv[1]). No model, no network."""
import pathlib, sys

ROOT = pathlib.Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parents[2] / "voice-rd"
sys.path.insert(0, str(ROOT))
from kivon import common, gateway, intent
from kivon.router import Route

common.CONFIG["model"]["ollama_url"] = "http://127.0.0.1:9"


def decide(said):
    a = gateway.Assistant("/nonexistent", "connected")
    a.names = lambda: []
    a.pending = {"tool": "web", "query": "bakery opening hours"}
    a.understood = lambda q, cancel: Route("documents", q, by="stub")      # what would happen to an ordinary question
    r = a.decide({"question": said}, None)
    return f"{r.name}/{r.args.get('do') or r.args.get('decision') or ''}"


CASES = [  # utterance, what a user means
    ("No, what was revenue in March?", "a new question"),
    ("Stop by the sales sheet and tell me April's figure", "a new question"),
    ("Don't search, what does my handbook say about leave?", "a new question"),
    ("cancel that and show my documents", "a new request"),
    ("okay", "not an approval"),
    ("ok", "not an approval"),
    ("yes", "an approval"),
    ("yes, go ahead", "an approval"),
    ("no", "a refusal"),
    ("no thanks", "a refusal"),
]
for said, meant in CASES:
    print(f"{said!r:58} meant: {meant:16} -> {decide(said)}")
