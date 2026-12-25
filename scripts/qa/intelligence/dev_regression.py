#!/usr/bin/env python3
"""The predefined exposed development regression, on a candidate already started by real_run.py.

  DOCKET_QA_ALLOC=allocation_dev_regression.json dev_regression.py CANDIDATE_DIR RUN_DIR [--deadline EPOCH]

Each block (one question, or one conversation in turn order) runs once; a recorded question is never sent again.
The caller holds qalib.gpu_lock(). Spends generations; the ledger guard enforces the cap."""
import json, pathlib, sys, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import real_run  # noqa: E402

CUTOFF = time.mktime((2026, 12, 24, 20, 0, 0, 0, 0, -1))


def main(argv) -> None:
    candidate, run = pathlib.Path(argv[0]).resolve(), pathlib.Path(argv[1]).resolve()
    deadline = float(argv[argv.index("--deadline") + 1]) if "--deadline" in argv else float("inf")
    alloc, qs = real_run.ALLOC, real_run.questions()
    env_sh = (run / "data/.qual/env.sh").read_text()
    assert f"QUAL_LEDGER='{real_run.LEDGER}'" in env_sh and f"QUAL_CAP='{alloc['ledger_cap']}'" in env_sh, env_sh
    pid = (run / "data/.qual/docketd.pid").read_text().strip()
    live = dict(v.split("=", 1) for v in pathlib.Path(f"/proc/{pid}/environ").read_bytes().decode().split("\0") if "=" in v)
    assert live["ALPHA_GEN_LOG"] == str(real_run.LEDGER) and live["ALPHA_GEN_CAP"] == str(alloc["ledger_cap"])
    (run / "raw").mkdir(exist_ok=True)
    for tier, blocks in alloc["tiers"].items():
        for block in blocks:
            if time.time() > deadline or (tier == "if_time_permits" and time.time() > CUTOFF):
                print("time limit reached at", tier, block, flush=True)
                return
            if real_run.lines() + 6 * len(block) > alloc["ledger_cap"]:
                print("not started, too close to the cap:", block, flush=True)
                return
            conversation = "-"
            for qid in block:
                if (run / "raw" / f"{qid}.json").exists():
                    saved = real_run.recorded_conversation(run, qid)
                    if qs[qid].get("conversation"):
                        if not saved and qid != block[-1]:
                            print("not resumed, no saved conversation; run the block whole in a new run folder:", block, flush=True)
                            break
                        conversation = saved or conversation
                    continue
                q = qs[qid]
                argv_ = ["ask_turn.sh", conversation, q["text"], *q["authorized"]] if q.get("conversation") else ["ask_single.sh", q["text"], *q["authorized"]]
                started = time.time()
                p = real_run.kit(candidate, run, *argv_, check=False)
                try:
                    rec = json.loads(p.stdout)
                except ValueError:
                    rec = {"unparsed_stdout": p.stdout[:3000]}
                rec.update(stderr=p.stderr[-1500:], rc=p.returncode)
                conversation = rec.get("conversation_id") or conversation
                (run / "raw" / f"{qid}.json").write_text(json.dumps({"meta": {"id": qid, "tier": tier, "category": q["category"]}, "out": rec}, indent=1, ensure_ascii=False))
                row = {"id": qid, "tier": tier, "status": rec.get("status"), "answer": rec.get("answer"), "citations": rec.get("citations"),
                       "generations": rec.get("generations"), "wall_s": rec.get("wall_s") or round(time.time() - started, 3), "ledger_after": rec.get("ledger_after")}
                with open(run / "results.jsonl", "a") as out:
                    out.write(json.dumps(row, ensure_ascii=False) + "\n")
                print(qid, row["status"], row["wall_s"], row["generations"], row["ledger_after"], flush=True)
    print("all blocks done", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
