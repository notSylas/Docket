import json, glob, statistics as st, pathlib, os
def pct(v,p):
    v=sorted(v);k=(len(v)-1)*p/100;f=int(k);c=min(f+1,len(v)-1);return v[f]+(v[c]-v[f])*(k-f)
base=json.load(open("results/llm_con_baseline.json"))
print(f'LLM alone: {base["llm_tok_s_median"]:.1f} tok/s, VRAM used {base["vram_min_mb"]:.0f}-{base["vram_max_mb"]:.0f} MB\n')
print("| workload (with qwen3:14b generating) | LLM tok/s p50 | LLM change | VRAM max MB | first-audio ms p50 | p95 | RTF p50 | RTF p95 | n |\n|---|---|---|---|---|---|---|---|---|")
for f in sorted(glob.glob("results/llm_con_*.json")):
    tag=os.path.basename(f)[8:-5]
    if tag=="baseline": continue
    l=json.load(open(f)); tf=f"results/tts_con_{tag}.jsonl"
    ev=[json.loads(x) for x in open(tf) if x.startswith("{")] if os.path.exists(tf) else []
    u=[e for e in ev if e.get("event")=="utt" and e.get("warm")]
    chg=(l["llm_tok_s_median"]/base["llm_tok_s_median"]-1)*100 if l["llm_tok_s_median"] else None
    if u:
        fa=[e["first_audio_s"]*1000 for e in u]; r=[e["rtf"] for e in u if e.get("rtf")]
        row=(f'{st.median(fa):.0f} | {pct(fa,95):.0f} | {st.median(r):.3f} | {pct(r,95):.3f} | {len(u)}')
    elif ev and "final_p50_s" in ev[-1]:
        e=ev[-1]; row=f'whisper final p50 {e["final_p50_s"]*1000:.0f} (p95 {e["final_p95_s"]*1000:.0f}) | - | RT {e["rt_p50"]} | - | {e["n"]}'
    else: row="- | - | - | - | 0"
    print(f'| {tag} | {l["llm_tok_s_median"]:.1f} | {chg:+.1f}% | {l["vram_max_mb"]:.0f} | {row} |')
