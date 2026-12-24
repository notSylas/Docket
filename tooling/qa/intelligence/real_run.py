#!/usr/bin/env python3
"""The predefined real-model allocation, through the frozen application path (candidate docketd + production worker + kit).

  real_run.py build CANDIDATE_DIR                    git archive HEAD, release build, kit copy (no model)
  real_run.py start CANDIDATE_DIR RUN_DIR            fresh ingestion of the corpus into a scratch library (embeddings only)
  real_run.py ask   CANDIDATE_DIR RUN_DIR ORDER...   run these allocation items, each at most once (spends generations)
  real_run.py stop  CANDIDATE_DIR RUN_DIR

Callers hold qalib.gpu_lock() around start and ask."""
import json, os, pathlib, shutil, subprocess, sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ALLOC = json.loads(pathlib.Path(os.environ.get("DOCKET_QA_ALLOC") or HERE / "allocation_closure.json").read_text())
LEDGER = pathlib.Path(ALLOC["ledger"])
MAIN = pathlib.Path("/home/pc/Desktop/Rajdeep_Dev/Local_Agent/Docket")
GOLD = pathlib.Path(os.environ.get("DOCKET_QA_GOLD") or "/home/pc/Desktop/Rajdeep_Dev/qualification-withheld-2026-12-23-1726")
KIT_FROM = pathlib.Path(os.environ.get("DOCKET_QA_KIT") or "/home/pc/Desktop/Rajdeep_Dev/Local_Agent/Artifacts/evaluation-candidates/candidate-final6-2026-12-24/kit")


def lines() -> int:
    return sum(1 for l in LEDGER.read_text().splitlines() if l.strip())


def build(candidate: pathlib.Path) -> None:
    src = candidate / "src"
    src.mkdir(parents=True)
    tar = subprocess.Popen(["git", "-C", str(ROOT), "archive", "HEAD"], stdout=subprocess.PIPE)
    subprocess.run(["tar", "-x", "-C", str(src)], stdin=tar.stdout, check=True)
    assert tar.wait() == 0
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    (candidate / "FROZEN_HEAD.txt").write_text(head + "\n")
    env = dict(os.environ, CARGO_TARGET_DIR=str(candidate / "target"), DOCKET_OCR_VENV=str(MAIN / "services/document-worker/.venv"))
    subprocess.run(["cargo", "build", "--release", "--offline", "--locked", "-p", "docketd"], cwd=src, env=env, check=True)
    (candidate / "kit").mkdir()
    for f in KIT_FROM.iterdir():
        if f.is_file() and not f.name.startswith(".") and f.name != "SRC_TREE.sha256":
            shutil.copy(f, candidate / "kit" / f.name)


def kit(candidate, run, *argv, check=True):
    env = dict(os.environ, QUAL_DATA=str(run / "data"), ALPHA_GEN_LOG=str(LEDGER), ALPHA_GEN_CAP=str(ALLOC["ledger_cap"]))
    p = subprocess.run([str(candidate / "kit" / argv[0]), *argv[1:]], env=env, capture_output=True, text=True)
    if check and p.returncode:
        raise SystemExit(f"{argv[0]} failed ({p.returncode}): {p.stderr[-2000:]} {p.stdout[-2000:]}")
    return p


def questions() -> dict:
    return {q["id"]: q for q in map(json.loads, (GOLD / "key/questions.jsonl").read_text().splitlines())}


def ask(candidate, run, orders) -> None:
    qs = questions()
    (run / "raw").mkdir(exist_ok=True)
    env_sh = (run / "data/.qual/env.sh").read_text()
    # the two settings every request is counted and capped by, verified before anything is sent
    assert f"QUAL_LEDGER='{LEDGER}'" in env_sh and f"QUAL_CAP='{ALLOC['ledger_cap']}'" in env_sh, env_sh
    pid = (run / "data/.qual/docketd.pid").read_text().strip()
    live = dict(v.split("=", 1) for v in pathlib.Path(f"/proc/{pid}/environ").read_bytes().decode().split("\0") if "=" in v)
    assert live["ALPHA_GEN_LOG"] == str(LEDGER) and live["ALPHA_GEN_CAP"] == str(ALLOC["ledger_cap"]), "daemon is not counting into the canonical ledger"
    for order in orders:
        item = next(i for i in ALLOC["items"] if i["order"] == order)
        if (run / "raw" / f"{item['id']}.json").exists():
            print(order, item["id"], "already recorded; not run again")
            continue
        if lines() + item["planned"] > ALLOC["ledger_cap"]:
            print(order, item["id"], f"not started: {ALLOC['ledger_cap'] - lines()} generations left, {item['planned']} planned")
            continue
        conversation = "-"
        for qid in [*item.get("context", []), item["id"]]:
            q = item if "text" in item else qs[qid]
            argv = ["ask_turn.sh", conversation, q["text"], *q["authorized"]] if q.get("conversation") else ["ask_single.sh", q["text"], *q["authorized"]]
            p = kit(candidate, run, *argv, check=False)
            try:
                rec = json.loads(p.stdout)
            except ValueError:
                rec = {"unparsed_stdout": p.stdout[:3000]}
            rec.update(stderr=p.stderr[-1500:], rc=p.returncode)
            conversation = rec.get("conversation_id") or conversation
            (run / "raw" / f"{qid}.json").write_text(json.dumps({"meta": {"id": qid, "order": order}, "out": rec}, indent=1, ensure_ascii=False))
            row = {"order": order, "id": qid, "status": rec.get("status"), "answer": rec.get("answer"), "citations": rec.get("citations"),
                   "generations": rec.get("generations"), "wall_s": rec.get("wall_s"), "ledger_after": rec.get("ledger_after")}
            with open(run / "results.jsonl", "a") as out:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(json.dumps(row, ensure_ascii=False))


def main(argv) -> None:
    cmd, candidate = argv[0], pathlib.Path(argv[1]).resolve()
    if cmd == "build":
        build(candidate)
        return
    run = pathlib.Path(argv[2]).resolve()
    if cmd == "start":
        run.mkdir(parents=True, exist_ok=True)
        print(kit(candidate, run, "start_env.sh", str(run / "data"), str(ALLOC["ledger_cap"]), str(LEDGER)).stderr)
        print(kit(candidate, run, "config.sh", check=False).stdout, file=open(run / "config_printout.txt", "w"))
        before = lines()
        print(kit(candidate, run, "import_corpus.sh", os.environ.get("DOCKET_QA_CORPUS") or str(GOLD / "corpus")).stdout)
        assert lines() == before, "ingestion spent generations"
    elif cmd == "ask":
        ask(candidate, run, argv[3:])
    elif cmd == "stop":
        print(kit(candidate, run, "stop_env.sh", check=False).stdout)


if __name__ == "__main__":
    main(sys.argv[1:])
