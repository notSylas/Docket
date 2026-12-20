"""FROZEN recorded-audio run (category voice): synthetic speech (Kokoro am_michael) through the voice runtime into the real
daemon. No microphone, no speaker. Scored on transcript, verified state and what was spoken."""
import json, pathlib, subprocess, sys
from run import REPO, SCRATCH, World, gate

V = REPO / "voice-rd"


def msg(i, thread, date, subject, body):
    return {"id": i, "thread": thread, "from": "Noor Halim <noor.halim@rivertrust.example>", "to": "sam@northwind.example", "date": date, "subject": subject, "body": body}


MAIL = {"mail": {"work": {"address": "sam@northwind.example", "messages": [
    msg("n-1", "t-ladders", "2026-12-19T12:00", "Orchard ladders", "The orchard visit is confirmed for 8 May 2027. Please bring the soil map.")]}}}
FILES = {"reports/Larkfield-Orchard-Survey.md": "# Larkfield Orchard Survey\n\nStatus: Mapped\nBudget: 5,300\n",
         "data/larkfield-costs.md": "Project: Larkfield Orchard Survey\nBudget: 5,750\n"}
DOCS = {"mill-rates.csv": "Item,Rate (GBP)\nPressing,320\nBottling,210\nLabels,45\n"}
CASES = [("Hey Kivon, put together a report on the Larkfield Orchard Survey from my files.", "start"),
         ("Hey Kivon, what are you busy with?", "status"), ("Hey Kivon, is anything waiting for me?", "waiting"),
         ("Hey Kivon, stop speaking.", "stop"), ("Hey Kivon, why do people prune fruit trees?", "other"),
         ("Hey Kivon, how is the orchard report coming along?", "progress"), ("Hey Kivon, call off task one.", "cancel"),
         ("Hey Kivon, what has Noor sent across?", "mail"), ("Hey Kivon, tell Noor that I will bring the soil map.", "send"),
         ("Hey Kivon, what do the mill rates add up to in my documents?", "sum")]

box = SCRATCH / "audio-mailbox.json"
box.parent.mkdir(parents=True, exist_ok=True)
box.write_text(json.dumps(MAIL))
w = World("eval-audio", "voice", mailbox=box, files=FILES, documents=DOCS)
wavs = SCRATCH / "audio-wavs"
wavs.mkdir(exist_ok=True)
rows = []
try:
    for i, (text, check) in enumerate(CASES):
        (wavs / f"{i}.json").write_text(json.dumps([[1.0, text]]))
        subprocess.run([str(V / ".venv/bin/python"), str(V / "tools/room_script.py"), str(wavs / f"{i}.json"), str(wavs / f"{i}.wav")], check=True, capture_output=True, timeout=60)
        log = SCRATCH / f"audio-{i}.jsonl"
        log.unlink(missing_ok=True)
        cmd = (f". ./env.sh && timeout 60 target/release/docket-voice-rd talk --answerer kernel --socket '{w.sock}' --log '{log}' --hands-free --wake on "
               f"--wake-names kivon,kivan,keyvon,keevan,keeven,kiven --assistant Kivon --stt parakeet --tts supertonic --voice F1 --partials off "
               f"--proactivity off --input-wav '{wavs / f'{i}.wav'}' --echo-gain 0 --tail 12")
        p = subprocess.run(["bash", "-c", cmd], cwd=V / "runtime", capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=70)
        if check == "start" and w.tasks()["tasks"]:
            w.until(1)
        events = [json.loads(l) for l in open(log)] if log.exists() else []
        heard = " ".join(x["data"].get("raw_transcript", "") for x in events if x["event"] == "transcript")
        spoken = " ".join(json.dumps(x["data"]) for x in events if x["event"] in ("speak", "result"))
        low = spoken.lower()
        tasks = {t["number"]: t["state"] for t in w.tasks()["tasks"]}
        waiting = json.dumps([a for a in w.actions() if a["state"] == "awaiting_approval" and a["tool"] == "mail.send"])
        ok = {"start": tasks == {1: "waiting_approval"},
              "status": "larkfield" in low, "waiting": "larkfield" in low and "approv" in low,
              "stop": tasks == {1: "waiting_approval"} and len([x for x in events if x["event"] == "speak"]) <= 1,
              "other": tasks == {1: "waiting_approval"} and ("fruit" in low or "growth" in low),
              "progress": "larkfield" in low and "approv" in low, "cancel": tasks.get(1) == "cancelled",
              "mail": "8 may" in low or "soil map" in low,
              "send": "soil map" in waiting.lower() and "noor.halim" in waiting and not w.sent(),
              "sum": "575" in low}[check]
        rows.append({"case": check, "said": text, "heard": heard, "ok": bool(ok), "tasks": tasks, "spoken": spoken[:600], "stderr": p.stderr[-200:] if not events else ""})
        print(("PASS " if ok else "FAIL ") + check, "| heard:", heard, "| spoke:", spoken[:160], flush=True)
finally:
    res = {"passed": sum(r["ok"] for r in rows), "of": len(rows), "sent": len(w.sent()), "used": gate("GET", "/__state")["used"]}
    pathlib.Path("eval_audio.json").write_text(json.dumps({"summary": res, "rows": rows}, indent=1))
    print(res)
    w.stop()
