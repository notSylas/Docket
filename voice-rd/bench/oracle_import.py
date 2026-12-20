"""Build the oracle's scratch library (voice-rd/data/dqc2lib) with only the documents the oracle and its controls read,
one file per process because parsing memory grows across files."""
import json, pathlib, re, shutil, subprocess, sys
ROOT = pathlib.Path(__file__).resolve().parents[2]
WORK = ROOT / "voice-rd/data/dqc2lib"


def wanted():
    spec = {q["id"]: q for q in json.loads((ROOT / "evals/dqc1/spec.json").read_text())["questions"]}
    chosen = json.loads((ROOT / "evals/dqc2/selection_diag.json").read_text())["chosen"]
    ids = {i for c, v in chosen.items() if c != "followup" for i in v}
    ids |= set(re.findall(r'"question": "(\w+)"', (ROOT / "evals/dqc2/oracle_controls.py").read_text()))
    return sorted({d for i in ids for d in spec[i]["docs"]}, key=lambda d: (WORK / "hold" / d).stat().st_size)


def one():
    sys.path += [str(ROOT / "evals/dqc2"), str(ROOT / "evals/dqc1")]
    import devsetup
    harness = devsetup.setup(WORK)
    ctx, _ = harness.make_context()
    assert str(ctx.settings.data_dir).startswith(str(WORK))
    sources = ctx.source_manager.list_sources()
    source = sources[0] if sources else ctx.source_manager.register_source(WORK / "docs")
    r = ctx.pipeline.run_ingestion_for_source(source.id)
    print("import", r.status, r.files_processed, r.files_failed, flush=True)


if __name__ == "__main__":  # parser subprocesses re-import this file
    if sys.argv[1:] == ["one"]:
        one()
    else:
        (WORK / "docs").rename(WORK / "hold") if not (WORK / "hold").exists() else None
        shutil.rmtree(WORK / "docs", ignore_errors=True)
        shutil.rmtree(WORK / "lib", ignore_errors=True)
        (WORK / "docs").mkdir()
        for name in wanted():
            shutil.copy2(WORK / "hold" / name, WORK / "docs" / name)
            run = subprocess.run([sys.executable, "-I", __file__, "one"], capture_output=True, text=True)
            last = [l for l in run.stdout.splitlines() if l.startswith("import")]
            print(name, run.returncode, last[-1] if last else run.stderr[-300:], flush=True)
