"""Typed vs spoken questions against the real daemon on the scratch library (public synthetic dev questions only).

  prepare: ../document-worker/.venv/bin/python tools/docket_parity.py cases        -> data/parity/cases.json from gold-extended.yaml
           .venv-pocket/bin/python tools/docket_parity.py speak          -> one WAV per question (synthetic speech!)
  run:     runtime batch (see run-parity.sh)
  analyse: .venv/bin/python tools/docket_parity.py report
"""
import json, pathlib, re, subprocess, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
OUT = ROOT / "data/parity"
GOLD = ROOT / "../../evals/suites/gold-extended.yaml"


def cases():
    import yaml
    qs = [q for q in yaml.safe_load(GOLD.read_text())["questions"] if q.get("split") == "dev"]
    keep = ("id", "type", "question", "answerable", "must_contain", "must_not_contain", "source_documents", "history")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "cases.json").write_text(json.dumps([{k: q.get(k) for k in keep} for q in qs], indent=1))
    print(len(qs), "dev questions")


def speak():
    import numpy as np, soundfile as sf
    from pocket_tts import TTSModel
    from norm_worker import handle
    model = TTSModel.load_model(language="english_2026-10")
    voices = {v: model.get_state_for_audio_prompt(v) for v in ("jane", "george", "charles", "anna")}
    (OUT / "questions").mkdir(exist_ok=True)
    for i, c in enumerate(json.loads((OUT / "cases.json").read_text())):
        said = handle({"op": "tts", "text": c["question"]})["spoken"] or c["question"]
        audio = model.generate_audio(voices[list(voices)[i % 4]], said).numpy().astype(np.float32)
        sf.write(OUT / "questions" / f"{c['id']}.wav", audio, model.sample_rate, subtype="PCM_16")


def graded(case, res):
    """The suite's own patterns: every must_contain, no must_not_contain; unanswerable means abstain."""
    if res is None:
        return False
    if not case["answerable"]:
        return bool(res["abstained"])
    text = re.sub(r"\[[^\]]*#chk_[0-9a-f]+\]", "", res["answer"])
    flat = re.sub(r"(?<=\d),(?=\d)", "", text)
    hit = lambda p: bool(re.search(p[3:] if p.startswith("re:") else re.escape(p), flat, re.I))
    return not res["abstained"] and all(map(hit, case["must_contain"] or [])) and not any(map(hit, case["must_not_contain"] or []))


def report():
    from tts_fidelity import same_values, values, NEG
    case = {c["id"]: c for c in json.loads((OUT / "cases.json").read_text())}
    rows = {(r["id"], r["mode"]): r["turn"] for r in map(json.loads, open(OUT / "batch.jsonl"))}
    whisper = ROOT / "build/whisper.cpp/build/bin/whisper-cli"
    table, counts = [], dict(n=0, typed_pass=0, spoken_pass=0, same_outcome=0, stt_material=0, engine=0, only_spoken_fail=0,
                             abstain_agree=0, cite_agree=0, withheld=0, tts_checked=0, tts_values_differ=0, errors=0, would_confirm=0)
    for cid, c in case.items():
        t, s = rows.get((cid, "typed")), rows.get((cid, "spoken"))
        if t is None or s is None:
            continue
        counts["n"] += 1
        counts["errors"] += ("error" in t) + ("error" in s)
        tr, sr = (t.get("answerer") or {}).get("result"), (s.get("answerer") or {}).get("result")
        tp, sp = graded(c, tr), graded(c, sr)
        heard = s.get("question", "")
        strip = lambda x: re.sub(r"[^a-z0-9 ]", "", x.lower())
        stt_bad = not same_values(c["question"], heard) or len(NEG.findall(c["question"])) != len(NEG.findall(heard))
        words_differ = strip(heard) != strip(c["question"])
        cites = lambda r: sorted({x["source_display_name"] for x in r["citations"]}) if r else None
        counts["typed_pass"] += tp
        counts["spoken_pass"] += sp
        counts["same_outcome"] += tp == sp
        counts["stt_material"] += stt_bad
        counts["engine"] += not tp
        counts["only_spoken_fail"] += tp and not sp
        counts["abstain_agree"] += bool(tr and sr and tr["abstained"] == sr["abstained"])
        counts["cite_agree"] += cites(tr) == cites(sr)
        counts["withheld"] += bool(s.get("sentences_withheld"))
        counts["would_confirm"] += bool(s.get("risks"))
        # Does the synthesized answer audio carry the figures that were meant to be said?
        wav = ROOT / "data/parity/answers" / f"{cid}_spoken.wav"
        tts_bad = None
        if wav.exists():
            said = " ".join(s.get("spoken", []))
            heard_back = subprocess.run([str(whisper), "-m", str(ROOT / "models/whisper/ggml-small.en.bin"), "-f", str(wav),
                                         "-nt", "-np", "-t", "8"], capture_output=True, text=True, check=True).stdout
            counts["tts_checked"] += 1
            tts_bad = not same_values(said, " ".join(heard_back.split()))
            counts["tts_values_differ"] += tts_bad
        table.append(dict(id=cid, type=c["type"], typed_pass=tp, spoken_pass=sp, stt_material=stt_bad, stt_words_differ=words_differ,
                          asked=c["question"], heard=heard, typed=tr and tr["answer"], spoken_answer=sr and sr["answer"],
                          said=s.get("spoken"), withheld=s.get("sentences_withheld"), tts_values_differ=tts_bad,
                          error=[t.get("error"), s.get("error")]))
    (ROOT / "results/docket_parity.json").write_text(json.dumps({"counts": counts, "rows": table}, indent=1))
    print(json.dumps(counts, indent=1))
    for r in table:
        if not r["typed_pass"] or not r["spoken_pass"] or r["stt_material"]:
            print(f"{r['id']} [{r['type']}] typed={r['typed_pass']} spoken={r['spoken_pass']} stt_material={r['stt_material']}")


if __name__ == "__main__":
    {"cases": cases, "speak": speak, "report": report}[sys.argv[1]]()
