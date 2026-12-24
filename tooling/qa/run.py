"""Run QA suites into one run directory: python3 tooling/qa/run.py SUITE... | all"""
import os, pathlib, subprocess, sys, time

HERE = pathlib.Path(__file__).resolve().parent
ORDER = ["doctor", "engineering", "intelligence", "security", "desktop", "voice", "computer", "browser", "performance", "package"]


def run_dir():
    base = HERE.parents[1] / "research" / "automated-qualification"
    path = pathlib.Path(os.environ.get("QA_RUN") or base / time.strftime("%Y-%m-%d-%H%M"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def main(names):
    if names == ["all"]:
        names = ORDER
    out, worst = run_dir(), 0
    for name in names:
        script = HERE / "suites" / f"{name}.py"
        if not script.exists():
            print(f"missing suite: {name}")
            worst = 2
            continue
        worst = max(worst, subprocess.run([sys.executable, str(script), "--out", str(out)]).returncode)
    report = HERE / "report.py"
    if report.exists():
        subprocess.run([sys.executable, str(report), "--out", str(out)])
    print(f"run directory: {out}")
    return worst


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:] or ["all"]))
