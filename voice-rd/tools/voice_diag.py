"""What the voice companion actually did, read from its own event log (no audio is stored or read).

  python voice_diag.py voice.jsonl          one line per turn, then medians, levels and every reason it asked you to confirm

Times are milliseconds from the end of your speech. Background level and speech level are shown separately: the room's idle
reading says nothing about whether your voice is loud enough."""
from __future__ import annotations
import json, statistics, sys


def load(path: str) -> list[dict]:
    out = []
    for line in open(path, errors="replace"):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def med(xs: list[float]) -> str:
    return f"{statistics.median(xs):.0f} ms" if xs else "-"


def report(events: list[dict]) -> str:
    lines: list[str] = []
    start = next((e for e in events if e["event"] == "session_start"), None)
    if start:
        d = start["data"]
        lines.append(f"engines: speech recognition {d.get('stt')}   voice {d.get('tts')}   output {d.get('output_rate')} Hz")
    levels = [e["data"] for e in events if e["event"] == "utterance_audio"]
    if levels:
        loud = [l["loudest_dbfs"] for l in levels]
        score = [l["best_speech_score"] for l in levels]
        clip = sum(l.get("clipped_samples", 0) for l in levels)
        quiet = [l for l in levels if l["best_speech_score"] < 0.5]
        lines.append(f"utterances heard: {len(levels)}   speech level (loudest, dBFS): median {statistics.median(loud):.0f}, range {min(loud):.0f} to {max(loud):.0f}"
                     f"   speech score median {statistics.median(score):.2f}   clipped samples {clip}")
        if quiet:
            lines.append(f"  {len(quiet)} of them scored below 0.5: that is room noise, not speech")
        if clip:
            lines.append("  clipping: lower the microphone input volume")
    wakes = [e for e in events if e["event"] == "wake"]
    sleeps = [e for e in events if e["event"] == "standby"]
    lines.append(f"wake phrase detected {len(wakes)} time(s); went back to standby {len(sleeps)} time(s)")
    partial = [e["data"] for e in events if e["event"] == "partial"]
    if partial:
        lines.append(f"provisional previews: {len(partial)}, median decode {med([p['decode_ms'] for p in partial])} (shown while speaking; never acted on)")
    lines.append("")
    lines.append(f"{'turn':>4} {'heard':>7} {'transcript':>10} {'ack':>6} {'answer':>7} {'1st audio':>9}   what you said")
    transcripts = {e["turn"]: e["data"] for e in events if e["event"] == "transcript"}
    rows = []
    for e in events:
        if e["event"] != "turn_end":
            continue
        d, n = e["data"], e["turn"]
        said = (transcripts.get(n) or {}).get("text", "")
        rows.append((d, n))
        f = lambda k: f"{d[k]:.0f}" if isinstance(d.get(k), (int, float)) else "-"
        lines.append(f"{n:>4} {d.get('utterance_s', 0) or 0:>6.1f}s {f('transcript'):>10} {f('announcement_first_chunk'):>6} {f('result'):>7} {f('first_audible'):>9}   {said[:60]}"
                     + ("  [interrupted]" if d.get("interrupted") else ""))
    if rows:
        lines.append("")
        g = lambda k: [d[k] for d, _ in rows if isinstance(d.get(k), (int, float))]
        lines.append(f"median: final transcript {med(g('transcript'))}   acknowledgment {med(g('announcement_first_chunk'))}   "
                     f"answer ready {med(g('result'))}   first audio {med(g('first_audible'))}")
    for e in events:
        if e["event"] == "needs_confirmation":
            d = e["data"]
            lines.append(f"asked to confirm: heard {d.get('original')!r}, proposed {d.get('proposed')!r}, because {', '.join(d.get('risks', [])) or 'not recorded'}")
        if e["event"] == "transcript_discarded":
            lines.append(f"discarded a transcript the audio could not hold: {e['data'].get('raw_transcript')!r}")
        if e["event"] == "confirmation_limit":
            lines.append("stopped asking after two confirmation rounds and sent nothing")
    comp = [e for e in events if e["event"] == "composed"]
    if comp:
        lines.append(f"spoken wording composed from the answer for {len(comp)} turn(s)")
    return "\n".join(lines)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    print(report(load(sys.argv[1])))
