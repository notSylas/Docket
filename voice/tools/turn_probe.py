"""Smart Turn v3.2 probe on SYNTHETIC speech (Kokoro): whole sentence + 500 ms quiet vs the same sentence truncated at a word
boundary (45/65/80 %) + 500 ms quiet, and a threshold sweep. Says nothing about a person pausing. Run with .venv.
  .venv/bin/python -I tools/turn_probe.py synth CLIPS.npz      (Kokoro, needs .venv)
  .venv-kitten/bin/python -I tools/turn_probe.py probe CLIPS.npz OUT.json   (Smart Turn, needs .venv-kitten)"""
import json, pathlib, sys, time
import numpy as np
sys.path.insert(0, str(pathlib.Path(__file__).parent))

S = ["What does the handbook say about the morning routine?", "How much revenue did we make in March?", "What is the notice period in the supplier agreement?",
     "Please send the report to the finance team before Friday.", "What was the total revenue for April to September?", "Open the kiln sales file and show me the first sheet.",
     "Tell me what the lease says about the deposit.", "What is eighteen percent of forty five thousand?", "Which of my files talks about the data import?",
     "Rename the Delta progress file as Delta week fifty one.", "What are the opening hours on Saturday and Sunday?", "Remind me to call the supplier tomorrow morning.",
     "Why is pottery glazed before it is fired a second time?", "Compare the revenue in March with the revenue in April.", "What does the staff handbook say about annual leave?",
     "I would like to know how many documents I have in total.", "Can you summarise the board memo for me in two sentences?", "What is the price of a masala chai at the cafe?",
     "Read me the full preview of the message you prepared.", "Is there anything in the contract about early termination fees?"]
def synth(out):
    import interrupt_eval as ie
    say, c = ie.voice(), {}
    for i, s in enumerate(S):
        w = s.split(); c[f"w{i}"] = say(s)
        for frac in (45, 65, 80):
            c[f"p{frac}_{i}"] = say(" ".join(w[:max(1, int(len(w) * frac / 100))]))
    np.savez(out, **c)


def probe(clips, outp):
    from turn_server import load, complete_probability
    z, m, quiet, rows = np.load(clips), load(), np.zeros(8000, np.float32), []
    for i, s in enumerate(S):
        x, words = z[f"w{i}"], s.split()
        r = {"s": s, "whole": complete_probability(m, np.concatenate([x, quiet]))}
        for frac in (45, 65, 80):
            r[f"resynth{frac}"] = complete_probability(m, np.concatenate([z[f"p{frac}_{i}"], quiet]))   # clean TTS ending: optimistic for "finished"
            n = max(1, int(len(words) * frac / 100)); keep = int(len(x) * len(" ".join(words[:n])) / len(s))
            r[f"trunc{frac}"] = complete_probability(m, np.concatenate([x[:keep], quiet]))   # abrupt acoustic cut: closer to a stop mid-sentence
        rows.append(r)
    t = np.array([r["whole"] for r in rows]); out = {"n": len(rows), "sweep": {}}
    for thr in (0.3, 0.5, 0.7, 0.85, 0.95):
        out["sweep"][str(thr)] = {"whole_called_complete": int((t > thr).sum())} | {k: int((np.array([r[k] for r in rows]) <= thr).sum()) for k in rows[0] if k not in ("s", "whole")}
    out["rows"] = rows
    pathlib.Path(outp).write_text(json.dumps(out, indent=1)); print(json.dumps(out["sweep"], indent=1))


if __name__ == "__main__":
    synth(sys.argv[2]) if sys.argv[1] == "synth" else probe(sys.argv[2], sys.argv[3])
