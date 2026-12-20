import json,glob,statistics as st
def pct(v,p):
    v=sorted(v);k=(len(v)-1)*p/100;f=int(k);c=min(f+1,len(v)-1);return v[f]+(v[c]-v[f])*(k-f)
print("| rust variant | cold CLI wall s p50 | server start s | warm first-PCM ms p50 | p95 | RTF p50 | RTF p95 | cores avg | server peak RSS MB | next-request first-PCM after abort ms | skipped |\n|---|---|---|---|---|---|---|---|---|---|---|")
for f in sorted(glob.glob("results/tts_rust_*.jsonl")):
    ev=[json.loads(l) for l in open(f) if l.startswith("{")]
    u=[e for e in ev if e["event"]=="utt" and e["warm"]]; cold=[e["wall_s"] for e in ev if e["event"]=="cold_cli"]
    sr=next(e for e in ev if e["event"]=="server_ready"); sm=next((e for e in ev if e["event"]=="summary"),{})
    ab=[e["next_first_audio_s"]*1000 for e in ev if e["event"]=="abort_then_next"]
    sk=len({e["id"] for e in ev if e["event"]=="skipped_unverified"})
    print(f'| {f.split("tts_rust_")[1][:-14]} | {st.median(cold):.2f} | {sr["startup_s"]} | {st.median(e["first_audio_s"]*1000 for e in u):.0f} | {pct([e["first_audio_s"]*1000 for e in u],95):.0f} | {st.median(e["rtf"] for e in u):.3f} | {pct([e["rtf"] for e in u],95):.3f} | {st.mean(e["cpu_s"]/e["wall_s"] for e in u):.2f} | {sm.get("server_peak_rss_mb")} | {st.median(ab):.0f} | {sk} |')
