"""Count model calls from every Python in the project's environments.

    python3 tooling/alpha/guard.py install | status | remove

Writes one `.pth` line into each environment's site-packages, so the counting guard (ledger.py) is loaded at interpreter
start: tests, evaluation scripts, research utilities, the gateway and the worker alike. A Python outside these environments
is not covered; reconcile.py finds what was missed."""
import pathlib, sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
ENVS = ["services/document-worker/.venv", "services/document-worker/.venv-worker", *sorted(str(p.relative_to(ROOT)) for p in (ROOT / "services" / "voice").glob(".venv*"))]
NAME = "docket_inference_ledger.pth"


def main(action: str) -> int:
    missing = 0
    for env in ENVS:
        for site in (ROOT / env / "lib").glob("python3*/site-packages"):
            pth = site / NAME
            if action == "install":
                pth.write_text(f"import sys; sys.path.append({str(ROOT / 'tooling' / 'alpha')!r}); import ledger; ledger.install()\n")
            elif action == "remove":
                pth.unlink(missing_ok=True)
            missing += not pth.exists()
            print(f"{'on ' if pth.exists() else 'off'} {env}")
    return 1 if missing and action != "remove" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "status"))
