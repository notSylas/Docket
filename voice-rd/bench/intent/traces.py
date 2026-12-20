"""Multi-turn traces through the real gateway code with the real model and live public services (no document engine).
   traces.py > results/intent_traces.txt"""
import pathlib, sys, threading, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from kivon import gateway

TALKS = {
    "founder session, as the recognizer wrote it (development case)": [
        "So, what is the current temperature in Talangana?", "What do you mean it is the city in Hyderabad?",
        "So why couldn't you tell me the temperature in Telangana or to be precise tell me the current temperature in Miapur Hyderabad Telangana",
        "So, what is the prediction whether it is going to rain tomorrow or not?", "Why do you say that?"],
    "new phrasing, weather and corrections": [
        "I'm heading to Ooty on Saturday, will it be chilly", "sorry, I meant Coorg", "and the next day?", "thanks"],
    "sums, then a private question": ["what's 18 percent of 45000", "double that", "what did we spend on packaging in August"],
    "model thinks it is public, the words do not say so": ["who runs the Linux kernel project", "no"],
}

for title, turns in TALKS.items():
    a = gateway.Assistant("/nonexistent", "connected", understanding="model")
    print(f"\n## {title}")
    for q in turns:
        t, cancel, req = time.perf_counter(), threading.Event(), {"question": q}
        r = a.decide(req, cancel)
        note = ""
        if "intent" in r.args:
            i = r.args["intent"]
            note = f"{i.turn_type} loc={i.location!r} day={i.day!r} period={i.period!r} network={r.args['decision']}"
        took = time.perf_counter() - t
        if r.name == "documents":
            out = "(relayed to the document engine unchanged)"
        else:
            res = a.answer(r, req, cancel)
            out = res["answer"]
            if r.name in ("chat", "weather", "calc", "web"):
                a.general_turns.append((q, out[:600]))
        print(f"you:   {q}\n       -> {r.name} [{r.by}, {took:.1f}s] {note}\nkivon: {out[:400]}")
