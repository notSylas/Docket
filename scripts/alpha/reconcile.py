"""What Ollama served against what the ledgers recorded.

    python3 scripts/alpha/reconcile.py --since "2026-12-19 14:00:00" LEDGER [LEDGER ...]

Reads the Ollama service log. Every successful /api/generate or /api/chat request is matched by start time to a ledger line;
what is left over was not counted. Tokens are the server's own figures for the window, whoever asked."""
import argparse, json, re, subprocess, sys, time

ap = argparse.ArgumentParser()
ap.add_argument("--since", required=True)
ap.add_argument("ledgers", nargs="+")
a = ap.parse_args()
floor = time.mktime(time.strptime(a.since, "%Y-%m-%d %H:%M:%S"))
ledger = [json.loads(l) for f in a.ledgers for l in open(f) if l.strip()]
starts = [x["t"] for x in ledger if x["t"] >= floor]
log = subprocess.run(["journalctl", "-u", "ollama", "--since", a.since, "--no-pager", "-o", "short-unix"], capture_output=True, text=True, check=True).stdout
used, loose, served, failed, prompt, output = set(), [], 0, 0, 0, 0
for line in log.splitlines():
    for label, count in re.findall(r"(prompt eval time|\beval time) =.*?/\s*(\d+) tokens", line):
        prompt, output = prompt + int(count) * (label == "prompt eval time"), output + int(count) * (label != "prompt eval time")
    m = re.search(r'\|\s+(\d{3}) \|\s+(?:(\d+)m)?([0-9.]+)(ms|µs|s) \|.*POST\s+"(/api/(?:generate|chat)|/v1/[a-z/]+completions)"', line)
    if not m:
        continue
    if m[1] != "200":
        failed += 1
        continue
    served += 1
    seconds = int(m[2] or 0) * 60 + float(m[3]) / {"s": 1, "ms": 1e3, "µs": 1e6}[m[4]]
    start = float(line.split()[0]) - seconds
    near = [i for i, t in enumerate(starts) if i not in used and abs(t - start) < 2]
    if near:
        used.add(min(near, key=lambda i: abs(starts[i] - start)))
    else:
        loose.append({"at": time.strftime("%H:%M:%S", time.localtime(start)), "path": m[5], "seconds": round(seconds, 2)})
print(json.dumps({"served": served, "ledger": len(starts), "matched": len(used), "uncounted": loose,
                  "attempts_not_served": len(starts) - len(used), "non_200": failed, "prompt_tokens": prompt, "output_tokens": output}, indent=1))
sys.exit(1 if loose else 0)
