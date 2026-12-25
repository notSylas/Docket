#!/usr/bin/env python3
"""The Rust tests compare against expectations exported from the Python code and checked in. This regenerates each one from
the current Python and fails when the checked-in copy differs, so a Python change cannot leave Rust's copy behind unnoticed.
The working tree is left as it was (`--update` keeps the new output). No model, no network, scratch folders only.

    PYTHONPATH=scripts/alpha:agent/python/src python scripts/qa/parity_check.py [--update]"""
import argparse, os, pathlib, subprocess, sys, tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
QUERY = "agent/daemon/tests/fixtures/query"
#: generator -> the checked-in files it writes
EXPORTS = {
    f"{QUERY}/export_screen.py": ("agent/daemon/src/query/screen_patterns.json", f"{QUERY}/screen_cases.json",
                                  f"{QUERY}/screen_long_cases.json"),
    f"{QUERY}/export_support.py": (f"{QUERY}/support_cases.json",),
    f"{QUERY}/export_publication.py": (f"{QUERY}/publication_cases.json",),
    "agent/daemon/src/query/parity/generate_context_cases.py": ("agent/daemon/src/query/parity/context_cases.json",),
    "agent/intelligence/core/tests/fixtures/plan_parity/generate.py": (
        "agent/intelligence/core/tests/fixtures/plan_parity/cases.json",),
}


def check(root: pathlib.Path, exports: dict, update: bool = False) -> list[str]:
    """One line per stale artifact or failed generator; empty when everything matches."""
    problems = []
    with tempfile.TemporaryDirectory(prefix="dk-parity-") as scratch:
        env = dict(os.environ, DOCKET_DATA_DIR=f"{scratch}/data", DOCKET_ISOLATED="1", HF_HUB_OFFLINE="1",
                   DOCKET_EMBED_TOKENIZER="heuristic", ALPHA_GEN_LOG=f"{scratch}/calls.jsonl", OLLAMA_HOST="http://127.0.0.1:9",
                   PYTHONDONTWRITEBYTECODE="1")
        for generator, outputs in exports.items():
            before = {name: (root / name).read_bytes() if (root / name).exists() else None for name in outputs}
            done = subprocess.run([sys.executable, str(root / generator)], cwd=root, env=env, capture_output=True, text=True)
            if done.returncode:
                problems.append(f"{generator} failed: {done.stderr.strip()[-500:]}")
            for name, old in before.items():
                path = root / name
                new = path.read_bytes() if path.exists() else None
                if new != old and not done.returncode:
                    problems.append(f"{name} is not what {generator} produces from the current Python code")
                if done.returncode or not update:
                    if old is None:
                        path.unlink(missing_ok=True)
                    else:
                        path.write_bytes(old)
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--update", action="store_true", help="keep the regenerated files")
    args = parser.parse_args()
    problems = check(ROOT, EXPORTS, args.update)
    for line in problems:
        print(line)
    print(f"parity exports: {'STALE' if problems else 'current'} ({len(EXPORTS)} generators)")
    return 0 if args.update else int(bool(problems))


if __name__ == "__main__":
    sys.exit(main())
