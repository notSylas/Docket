#!/usr/bin/env python3
"""The real-model quality gate for promoting an engine, prompt or model change (EVAL-02, EVAL-03).

  real_gate.py plan   [--phrasings]                              what a run would cost, at most; no model
  real_gate.py run    --authorized-calls N --ledger FILE --out FILE [--phrasings]
  real_gate.py run    --scripted --out FILE                      mechanics with the stand-in model; never a pass
  real_gate.py verify --result FILE                              is there a passing run of exactly this candidate?

A real run happens only with an explicit allowance that covers the worst case and a named generation ledger. The result is
bound to the commit (clean tree), the docketd binary, the prompts, the question set and the model digests, so it cannot be
carried over to a later candidate. Exit status: 0 passed, 1 failed or not valid for this candidate, 2 refused to run.
"""
import argparse, hashlib, json, os, pathlib, subprocess, sys, time

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE / "rust")]
import real_probe as probe  # noqa: E402

MODELS = ("qwen3.5:9b-q4_K_M", "qwen3-embedding:0.6b")  # what real_probe asks


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def output(*command) -> str:
    done = subprocess.run(command, capture_output=True, text=True, timeout=30)
    if done.returncode:
        raise RuntimeError(f"{command[0]} failed: {done.stderr.strip()}")
    return done.stdout


def candidate(real: bool, run=output) -> dict:
    """What exactly is being measured."""
    models = {}
    if real:
        for line in run("ollama", "list").splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[0] in MODELS:
                models[parts[0]] = parts[1]
    binary = os.environ.get("DOCKET_TEST_DOCKETD", "")
    prompts = sorted([*ROOT.glob("agent/python/src/docket/prompts/*.py"), *ROOT.glob("agent/daemon/src/query/**/*.rs")])
    return {
        "commit": run("git", "-C", str(ROOT), "rev-parse", "HEAD").strip(),
        "dirty": bool(run("git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no").strip()),
        "docketd_sha256": sha(pathlib.Path(binary).read_bytes()) if pathlib.Path(binary).is_file() else None,
        "prompts_sha256": sha(b"".join(p.read_bytes() for p in prompts)),
        "questions_sha256": sha(json.dumps(probe.QUESTIONS, sort_keys=True).encode()),
        "models": models,
    }


def cases(phrasings: bool) -> list:
    return probe.with_phrasings(probe.QUESTIONS) if phrasings else probe.QUESTIONS


def lines(path: pathlib.Path) -> int:
    return sum(1 for line in path.read_text().splitlines() if line.strip()) if path.exists() else 0


def run_probe(command, env) -> int:
    return subprocess.run(command, env=env).returncode


def gate(args, *, probe_run=run_probe, bind=candidate) -> int:
    worst = probe.most_calls(cases(args.phrasings))
    real = not args.scripted
    env = {k: v for k, v in os.environ.items() if not k.startswith("ALPHA_")}
    before = 0
    if real:
        if args.authorized_calls is None or not args.ledger:
            print("refused: a real run needs --authorized-calls N and --ledger FILE; nothing was sent", file=sys.stderr)
            return 2
        if args.authorized_calls < worst:
            print(f"refused: this run can make {worst} generations and {args.authorized_calls} are authorized; "
                  "a partial run is not a gate", file=sys.stderr)
            return 2
    bound = bind(real)
    if real:
        if bound["dirty"]:
            print("refused: commit first; a result must name exact code", file=sys.stderr)
            return 2
        if set(bound["models"]) != set(MODELS) or not bound["docketd_sha256"]:
            print("refused: the model digests or DOCKET_TEST_DOCKETD could not be established", file=sys.stderr)
            return 2
        ledger = pathlib.Path(args.ledger).resolve()
        before = lines(ledger)
        env.update(ALPHA_GEN_LOG=str(ledger), ALPHA_GEN_CAP=str(before + args.authorized_calls))
    out = pathlib.Path(args.out).resolve()
    report_path = out.with_name(out.name + ".probe.json")
    report_path.unlink(missing_ok=True)
    command = [sys.executable, str(HERE / "rust/real_probe.py"), "--out", str(report_path)]
    command += (["--real"] if real else []) + (["--phrasings"] if args.phrasings else [])
    code = probe_run(command, env)
    try:
        report = json.loads(report_path.read_text())
    except (OSError, ValueError):
        report = {}
    summary = report.get("summary") or {}
    complete = summary.get("asked") == len(cases(args.phrasings)) and not report.get("not_run")
    passed = real and code == 0 and complete and summary.get("passed") == summary.get("asked")
    result = {
        "mode": "real" if real else "mechanics_only", "passed": passed, "complete": complete, "probe_exit": code,
        "phrasings": args.phrasings, "candidate": bound, "summary": summary,
        "authorized_calls": args.authorized_calls, "calls_used": lines(pathlib.Path(env["ALPHA_GEN_LOG"])) - before if real else 0,
        "finished": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    out.write_text(json.dumps(result, indent=2) + "\n")
    print(f"{result['mode']}: {'PASSED' if passed else 'not passed'}; {result['calls_used']} generations; {out}")
    if not real:
        return 0 if complete else 1
    return 0 if passed else 1


def verify(path: str, *, bind=candidate) -> int:
    try:
        result = json.loads(pathlib.Path(path).read_text())
    except (OSError, ValueError) as error:
        print(f"not valid: {error}", file=sys.stderr)
        return 1
    recorded, now = result.get("candidate") or {}, bind(True)
    problems = [] if result.get("mode") == "real" and result.get("passed") else ["not a passing real-model run"]
    if now["dirty"]:
        problems.append("the working tree has uncommitted changes")
    for key in ("commit", "prompts_sha256", "questions_sha256", "models", "docketd_sha256"):
        # without DOCKET_TEST_DOCKETD there is no binary to compare; the commit still binds the source
        if not (key == "docketd_sha256" and now[key] is None) and recorded.get(key) != now[key]:
            problems.append(f"{key} differs from the measured candidate")
    for problem in problems:
        print(f"not valid: {problem}", file=sys.stderr)
    return 1 if problems else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan")
    plan.add_argument("--phrasings", action="store_true")
    run = commands.add_parser("run")
    run.add_argument("--authorized-calls", type=int)
    run.add_argument("--ledger")
    run.add_argument("--out", required=True)
    run.add_argument("--phrasings", action="store_true")
    run.add_argument("--scripted", action="store_true")
    check = commands.add_parser("verify")
    check.add_argument("--result", required=True)
    args = parser.parse_args(argv)
    if args.command == "plan":
        for phrasings in ([args.phrasings] if args.phrasings else [False, True]):
            print(f"{'all phrasings' if phrasings else 'one phrasing each'}: {len(cases(phrasings))} questions, "
                  f"at most {probe.most_calls(cases(phrasings))} generations")
        return 0
    if args.command == "verify":
        return verify(args.result)
    return gate(args)


if __name__ == "__main__":
    sys.exit(main())
