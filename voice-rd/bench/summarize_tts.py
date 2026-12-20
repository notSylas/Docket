"""Summarise results/tts_*.jsonl -> markdown table. Warm = repeats>=1 (rep 0 is the first call after load)."""
import json, glob, sys, statistics as st, pathlib
def pct(v, p):
    v = sorted(v); k = (len(v) - 1) * p / 100; f = int(k); c = min(f + 1, len(v) - 1); return v[f] + (v[c] - v[f]) * (k - f)
rows = []
for f in sorted(glob.glob(sys.argv[1] if len(sys.argv) > 1 else "results/tts_ind_*.jsonl")):
    ev = [json.loads(l) for l in open(f) if l.strip().startswith("{")]
    utt = [e for e in ev if e["event"] == "utt"]; warm = [e for e in utt if e["warm"]]
    if not warm: continue
    ld = next((e for e in ev if e["event"] == "loaded"), {}); sm = next((e for e in ev if e["event"] == "summary"), {})
    cancel = [e["cancel_to_stop_ms"] for e in ev if e["event"] == "cancel" and e.get("cancel_to_stop_ms") is not None]
    skipped = {e["id"] for e in ev if e["event"] == "skipped_unverified"}
    fa = [e["first_audio_s"] * 1000 for e in warm]; rtf = [e["rtf"] for e in warm]
    cpu = [e["cpu_s"] / e["wall_s"] for e in warm if e["wall_s"] > 0]
    first_call = [e["first_audio_s"] * 1000 for e in utt if not e["warm"]][:1]
    rows.append((pathlib.Path(f).stem.replace("tts_ind_", "").replace("tts_con_", "CON "), ld.get("load_s"), first_call[0] if first_call else None,
                 st.median(fa), pct(fa, 95), st.median(rtf), pct(rtf, 95), st.mean(cpu), sm.get("peak_rss_mb") or sm.get("server_peak_rss_mb"),
                 st.median(cancel) if cancel else None, len(warm), len(skipped)))
print("| run | load s | 1st call first-audio ms | warm first-audio ms p50 | p95 | RTF p50 | RTF p95 | CPU cores avg | peak RSS MB | cancel ms | n | skipped |")
print("|---|---|---|---|---|---|---|---|---|---|---|---|")
f = lambda x, n=1: "-" if x is None else f"{x:.{n}f}"
for r in rows: print(f"| {r[0]} | {f(r[1],2)} | {f(r[2],0)} | {f(r[3],0)} | {f(r[4],0)} | {f(r[5],3)} | {f(r[6],3)} | {f(r[7],2)} | {f(r[8],0)} | {f(r[9],1)} | {r[10]} | {r[11]} |")
