"""Run QA suites into one run directory: python3 scripts/qa/run.py [--profile core] [--strict] SUITE... | all

Exit code: 0 nothing failed (which is not the same as passed: read the verdicts), 1 a suite or the report failed,
2 the harness itself failed (suite missing, killed or without results; report crashed or unreadable input),
3 --strict (the release gate) and the profile's overall verdict is not PASS."""
import argparse, json, os, pathlib, subprocess, sys, time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from qalib import candidate_identity  # noqa: E402
ORDER = ["doctor", "engineering", "intelligence", "security", "desktop", "voice", "computer", "browser", "performance", "package"]
CORE_ORDER = ["doctor", "engineering", "intelligence", "security"]  # see report/verdicts.py CORE


def run_dir(identity, profile):
    """A run directory belongs to one candidate and profile. A new one is never shared; a named one (QA_RUN) may be
    continued only for the same candidate."""
    wanted = {"candidate": identity, "profile": profile}
    named = os.environ.get("QA_RUN")
    if named:
        path = pathlib.Path(named)
        path.mkdir(parents=True, exist_ok=True)
    else:
        base = HERE.parents[1] / "research" / "automated-qualification"
        base.mkdir(parents=True, exist_ok=True)
        stem = time.strftime("%Y-%m-%d-%H%M%S") + "-" + identity["commit"][:8]
        for attempt in range(100):
            path = base / (stem if not attempt else f"{stem}-{attempt}")
            try:
                path.mkdir()
                break
            except FileExistsError:
                continue
    marker = path / "run.json"
    if marker.is_file():
        if json.loads(marker.read_text()).get("candidate") != identity:
            raise SystemExit(f"harness: {path} holds a run of another candidate; use a new directory")
    elif any(path.glob("*/results.json")):
        raise SystemExit(f"harness: {path} holds results with no recorded candidate; use a new directory")
    marker.write_text(json.dumps(wanted))
    return path


def child(command, expected):
    """The command's exit status, where being killed or not writing `expected` is a harness failure (2)."""
    expected.unlink(missing_ok=True)  # a result left by an earlier run in this directory is not this run's result
    code = subprocess.run([str(c) for c in command]).returncode
    if code < 0:
        print(f"harness: {command[1]} was killed by signal {-code}")
        return 2
    if code in (0, 3) and not expected.is_file():
        print(f"harness: {command[1]} exited {code} without writing {expected}")
        return 2
    return code


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=("full", "core"), default="full")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("names", nargs="*", default=["all"])
    args = parser.parse_args(argv)
    names = args.names
    if names == ["all"]:
        names = CORE_ORDER if args.profile == "core" else ORDER
    out, worst = run_dir(candidate_identity(), args.profile), 0
    for name in names:
        if args.profile == "core" and name not in CORE_ORDER:
            print(f"excluded by the core profile (not run, not passed): {name}")
            continue
        script = HERE / "suites" / f"{name}.py"
        if not script.exists():
            print(f"missing suite: {name}")
            worst = max(worst, 2)
            continue
        worst = max(worst, child([sys.executable, script, "--out", out], out / name / "results.json"))
    report = HERE / "report.py"
    if report.exists():
        extra = ["--strict"] if args.strict else []
        worst = max(worst, child([sys.executable, report, "--out", out, "--profile", args.profile, *extra], out / "results.json"))
    else:
        print("harness: report.py is missing")
        worst = max(worst, 2)
    print(f"run directory: {out}")
    return worst


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
