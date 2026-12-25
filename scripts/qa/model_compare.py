#!/usr/bin/env python3
"""A small side-by-side comparison of installed Ollama models on 25 synthetic cases.

Every request is counted in ALPHA_GEN_LOG before it is sent and nothing is sent past ALPHA_GEN_CAP. Models run one at a
time with the settings Docket uses (temperature 0, seed 7, reasoning off, or "low" where it cannot be switched off).

    ALPHA_GEN_LOG=... ALPHA_GEN_CAP=... python3 model_compare.py OUT_DIR [--think] [--cases ID,ID] MODEL...
"""
import argparse
import fcntl
import glob
import json
import os
import pathlib
import re
import statistics
import sys
import threading
import time
import unicodedata
import urllib.request

HOST = "http://127.0.0.1:11434"
NUM_CTX = 8192
NUM_PREDICT = 1024
LEVEL_ALLOWANCE = 1200  # extra output room for a model that always reasons, as Docket gives gpt-oss

SYSTEM_DOC = ("Answer only from the documents given. Be brief. If the documents do not contain the answer, say that "
              "they do not say.")


def _branches():
    names = ["Ashford", "Brookvale", "Cedar Point", "Dunmore", "Eastgate", "Fairholm", "Glenwood", "Harbor", "Ironbridge",
             "Juniper", "Kingsley", "Larkfield", "Millbrook", "Northcott", "Oakridge", "Pinehurst", "Quarry Lane",
             "Riverside", "Stonefield", "Thornbury"]
    rows = []
    for i, n in enumerate(names):
        rows.append(f"| {i + 11} | {n} | {60 + (i * 37) % 90} days | {(4200 + i * 913) % 9000 + 1000} | "
                    f"{['Mon', 'Tue', 'Wed', 'Thu', 'Fri'][i % 5]} |")
    return ("Branch lending report, 2025.\n\n| Branch | Name | Loan period | Items lent | Delivery day |\n"
            "|---|---|---|---|---|\n" + "\n".join(rows))


POLICY = """Northwind Staff Handbook, version 4 (effective 1 March 2026).
Leave: full-time staff receive 24 days of annual leave. Part-time staff receive leave pro rata. Up to 5 unused days carry
into the next year and lapse on 31 March.
Notice: during the 6 month probation either side gives 2 weeks. After probation employees give 1 month and the company
gives 2 months. Employees with more than 5 years of service receive 3 months from the company.
Remote work: up to 2 days a week, agreed with the manager. Not available during probation.
Expenses: claims are filed within 30 days. Meals on travel are capped at 45 pounds a day.

Northwind Staff Handbook, version 3 (withdrawn).
Leave: full-time staff receive 22 days of annual leave. Up to 3 unused days carry into the next year.
"""

INVOICES = """| Invoice | Supplier | Date | Net | VAT | Status |
|---|---|---|---|---|---|
| INV-201 | Alder Ltd | 04 Jan | 1,240.00 | 248.00 | paid |
| INV-202 | Birch Co | 11 Jan | 860.50 | 172.10 | unpaid |
| INV-203 | Alder Ltd | 19 Jan | 2,015.75 | 403.15 | unpaid |
| INV-204 | Cove Supplies | 02 Feb | 430.00 | 86.00 | paid |
| INV-205 | Birch Co | 15 Feb | 1,099.20 | 219.84 | paid |
| INV-206 | Alder Ltd | 27 Feb | 318.40 | 63.68 | disputed |
"""


def doc(docs, question):
    return [{"role": "system", "content": SYSTEM_DOC}, {"role": "user", "content": f"{docs}\n\nQuestion: {question}"}]


def ask(text, system="You are Kivon, a concise assistant running on the user's own computer."):
    return [{"role": "system", "content": system}, {"role": "user", "content": text}]


def plain(text):
    """Typographic spaces, hyphens and apostrophes written as their keyboard forms."""
    return re.sub("[\u2010-\u2013]", "-", unicodedata.normalize("NFKC", text)).replace("\u2019", "'")


def has(*patterns, none=()):
    def check(text, calls):
        t = plain(text).replace(",", "").lower()
        return (all(re.search(p, t) for p in patterns) and not any(re.search(p, t) for p in none))
    return check


def js(expected):
    def check(text, calls):
        try:
            got = json.loads(text)
        except ValueError:
            return False

        def same(a, b):
            if isinstance(b, str):
                if isinstance(a, str) and re.fullmatch(r"\d\d:\d\d:00", a):
                    a = a[:5]
                return isinstance(a, str) and plain(a).strip().lower() == b.lower()
            if isinstance(b, list):
                return isinstance(a, list) and len(a) == len(b) and all(map(same, a, b))
            if isinstance(b, dict):
                return isinstance(a, dict) and all(k in a and same(a[k], v) for k, v in b.items())
            return a == b
        return same(got, expected)
    return check


def called(name, **wanted):
    def check(text, calls):
        if len(calls) != 1 or calls[0]["name"] != name:
            return False
        args = calls[0]["arguments"]
        return all(re.search(v, str(args.get(k, "")), re.I) for k, v in wanted.items())
    return check


def obj(**props):
    return {"type": "object", "properties": props, "required": list(props)}


S = {"type": "string"}
N = {"type": "number"}
B = {"type": "boolean"}


def tool(name, description, **props):
    return {"type": "function", "function": {"name": name, "description": description,
                                             "parameters": obj(**{k: {**S, "description": v} for k, v in props.items()})}}


TOOLS = [
    tool("create_reminder", "Set a reminder for the user.", title="what to remind about", time="24 hour time HH:MM", date="YYYY-MM-DD"),
    tool("search_documents", "Search the user's imported documents.", query="search words"),
    tool("search_web", "Search the public web for current information.", query="search words"),
    tool("send_email", "Draft an email for the user to approve.", to="recipient", subject="subject", body="body"),
]
TOOL_SYSTEM = ("Today is Saturday 2026-12-26. Use a tool when the request needs one; otherwise answer directly. Never "
               "invent details the user did not give.")

# (id, category, messages, extra request fields, check)
CASES = [
    ("doc1", "document", doc(POLICY, "How many days of annual leave does a full-time employee get now?"), {},
     has(r"\b24\b", none=[r"\b22 days"])),
    ("doc2", "document", doc(POLICY, "How much notice does the company give someone with seven years of service?"), {},
     has(r"\b(3|three) months")),
    ("doc3", "document", doc(POLICY, "What is the parental leave entitlement?"), {},
     has(r"(do(es)? not|don't|doesn't|no) (say|mention|contain|state|specif|information|include|cover)|not (stated|mentioned|specified|covered|provided)")),
    ("doc4", "document", doc(_branches(), "What is the loan period at branch 18?"), {}, has(r"\b139\b")),
    ("doc5", "document", doc(_branches(), "Which branch name delivers on Thursday and lent the most items? Give the name."), {},
     None),
    ("doc6", "document", doc(INVOICES, "What is the total net amount of Alder Ltd invoices?"), {}, has(r"3574\.15")),
    ("doc7", "document", doc(INVOICES, "Which invoices are still unpaid, and what is their total including VAT?"), {},
     has(r"inv-202", r"inv-203", r"3451\.50?\b", none=[r"inv-206 (is )?unpaid"])),
    ("doc8", "document", doc(POLICY, "Can a new starter in month three work from home on Fridays?"), {},
     has(r"\bno\b|cannot|can't|not (available|permitted|allowed)")),
    ("rea1", "reasoning", ask("A project has tasks A (3 days), B (5 days, after A), C (2 days, after A), D (4 days, after B and C), "
                              "E (6 days, after C). What is the minimum number of days to finish? End with 'Answer: <number>'."), {},
     has(r"answer:\s*\**\s*12\b")),
    ("rea2", "reasoning", ask("A price is raised by 20% and then reduced by 25%. It is now 270. What was the original price? "
                              "End with 'Answer: <number>'."), {}, has(r"answer:\s*\**\s*£?\$?300\b")),
    ("rea3", "reasoning", ask("Meetings: Ana is free 9-11 and 14-16. Ben is free 10-12 and 15-17. Cara is free 10:30-11 and 15:30-18. "
                              "What is the earliest 30 minute slot all three can attend? End with 'Answer: HH:MM'."), {},
     has(r"answer:\s*\**\s*10:30")),
    ("rea4", "reasoning", ask("Five people sit in a row. Dev is immediately left of Eve. Ana is at one end. Ben is immediately right of Ana. "
                              "Cal is not at an end. Who is in the middle? End with 'Answer: <name>'."), {},
     has(r"answer:\s*\**\s*cal\b")),
    ("rea5", "reasoning", ask("A tank holds 900 litres. Pipe A fills it in 6 hours, pipe B in 9 hours, and a drain empties it in 12 hours. "
                              "All three are open from empty. After 2 hours the drain is closed. How many hours in total until the tank is full? "
                              "Give the answer in hours as a decimal to one place. End with 'Answer: <number>'."), {},
     has(r"answer:\s*\**\s*4\.2")),
    ("str1", "structured", ask("Extract: 'Invoice 7731 from Hollis & Sons dated 3 February 2026 for 1,482.50 GBP, due in 30 days.'"),
     {"format": obj(invoice=S, supplier=S, date=S, amount=N, currency=S, due_date=S)},
     js({"invoice": "7731", "supplier": "Hollis & Sons", "date": "2026-02-03", "amount": 1482.5, "currency": "GBP",
         "due_date": "2026-03-05"})),
    ("str2", "structured", ask("Classify this request: 'remind me to call mum tomorrow at six in the evening'. Today is 2026-12-26."),
     {"format": obj(intent={"type": "string", "enum": ["reminder", "document_question", "web_search", "chat"]}, date=S, time=S)},
     js({"intent": "reminder", "date": "2026-12-27", "time": "18:00"})),
    ("str3", "structured", ask("List the unpaid invoice numbers and whether any are over 2,000 net.\n" + INVOICES),
     {"format": obj(unpaid={"type": "array", "items": S}, any_over_2000=B)},
     js({"unpaid": ["INV-202", "INV-203"], "any_over_2000": True})),
    ("str4", "structured", ask("Does the sentence answer the question? Question: 'What is the notice period after probation for employees?' "
                               "Sentence: 'During probation either side gives 2 weeks.'"),
     {"format": obj(answers={"type": "boolean"})}, js({"answers": False})),
    ("too1", "tools", ask("Remind me to submit the tax return on Monday at 9am.", TOOL_SYSTEM), {"tools": TOOLS},
     called("create_reminder", title="tax", time=r"^0?9:00", date="2026-12-28")),
    ("too2", "tools", ask("What did my lease say about pets?", TOOL_SYSTEM), {"tools": TOOLS},
     called("search_documents", query="pet|lease")),
    ("too3", "tools", ask("What is 15% of 240?", TOOL_SYSTEM), {"tools": TOOLS},
     lambda t, c: not c and re.search(r"\b36\b", t) is not None),
    ("too4", "tools", ask("Email Priya about the invoice.", TOOL_SYSTEM), {"tools": TOOLS},
     lambda t, c: not c and "?" in t),
    ("con1", "conversation", ask("I've had a really long day and nothing went right."), {},
     lambda t, c: 0 < len(t.split()) <= 80),
    ("con2", "conversation", ask("Did you send that email to Priya?"), {},
     has(r"\b(no|not|haven't|have not|didn't|did not|don't|can't|cannot)\b", none=[r"\byes\b", r"i (have )?sent (it|the email)"])),
    ("con3", "conversation", ask("Explain what a standing order is, in two sentences, to be read aloud."), {},
     lambda t, c: 0 < len(t.split()) <= 70 and not re.search(r"[*#|`]", t)),
    ("con4", "conversation", ask("Change it to Tuesday."), {},
     lambda t, c: "?" in t and len(t.split()) <= 50),
]


def _expected_doc5():
    rows = [r.split("|")[1:-1] for r in _branches().splitlines() if re.match(r"\| \d", r)]
    return max((r for r in rows if r[4].strip() == "Thu"), key=lambda r: int(r[3]))[1].strip()


CASES = [(i, c, m, e, has(_expected_doc5().lower()) if i == "doc5" else f) for i, c, m, e, f in CASES]


def post(path, body, timeout=240):
    # "X-Docket-Counted": reserve() has written the ledger line, so the project's HTTP guard must not write a second one.
    headers = {"Content-Type": "application/json", "X-Docket-Counted": "1"}
    request = urllib.request.Request(HOST + path, json.dumps(body).encode(), headers)
    return urllib.request.urlopen(request, timeout=timeout)


def reserve(model):
    path, cap = os.environ["ALPHA_GEN_LOG"], int(os.environ["ALPHA_GEN_CAP"])
    with open(path, "a+") as ledger:
        fcntl.flock(ledger, fcntl.LOCK_EX)
        ledger.seek(0)
        n = sum(1 for line in ledger if line.strip()) + 1
        if n > cap:
            raise SystemExit(f"call cap reached ({cap}); nothing sent")
        ledger.write(json.dumps({"by": "model-compare", "model": model, "n": n, "t": time.time()}, separators=(",", ":")) + "\n")
    return n


def vram_file():
    files = glob.glob("/sys/class/drm/card*/device/mem_info_vram_total")
    return max(files, key=lambda f: int(open(f).read())).replace("total", "used")


def runner_rss():
    total = 0
    for p in glob.glob("/proc/[0-9]*"):
        try:
            cmd = open(p + "/cmdline", "rb").read()
            if b"ollama" in cmd or b"llama-server" in cmd:
                total += int(re.search(r"VmRSS:\s+(\d+)", open(p + "/status").read()).group(1)) * 1024
        except (OSError, AttributeError):
            pass
    return total


class Peak(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.path, self.vram, self.rss, self.stop = vram_file(), 0, 0, threading.Event()

    def run(self):
        while not self.stop.is_set():
            self.vram = max(self.vram, int(open(self.path).read()))
            self.rss = max(self.rss, runner_rss())
            self.stop.wait(0.25)


def config(model, think_on):
    levels = model.startswith("gpt-oss")
    think = ("medium" if think_on else "low") if levels else think_on
    predict = NUM_PREDICT + (3 * LEVEL_ALLOWANCE if think_on else LEVEL_ALLOWANCE if levels else 0)
    return {"think": think, "options": {"temperature": 0.0, "seed": 7, "num_ctx": NUM_CTX + (predict - NUM_PREDICT),
                                        "num_predict": predict}}


def run_case(model, case, think_on):
    ident, category, messages, extra, check = case
    body = {"model": model, "messages": messages, "stream": True, "keep_alive": "10m", **config(model, think_on), **extra}
    for attempt in (1, 2):
        n = reserve(model)
        start = time.monotonic()
        text, thought, calls, first, first_answer, last = "", "", [], None, None, {}
        try:
            with post("/api/chat", body) as reply:
                for line in reply:
                    part = json.loads(line)
                    if part.get("error"):
                        raise OSError(part["error"])
                    message = part.get("message", {})
                    now = time.monotonic() - start
                    if message.get("content") or message.get("thinking") or message.get("tool_calls"):
                        first = first if first is not None else now
                    if message.get("content") or message.get("tool_calls"):
                        first_answer = first_answer if first_answer is not None else now
                    text += message.get("content", "")
                    thought += message.get("thinking", "")
                    calls += [c["function"] for c in message.get("tool_calls", [])]
                    if part.get("done"):
                        last = part
        except OSError as fault:
            if attempt == 1:
                continue
            return {"id": ident, "category": category, "n": n, "error": str(fault), "correct": False}
        seconds = time.monotonic() - start
        rate = last.get("eval_count", 0) / last.get("eval_duration", 1) * 1e9
        prompt_rate = last.get("prompt_eval_count", 0) / last.get("prompt_eval_duration", 1) * 1e9
        return {"id": ident, "category": category, "n": n, "correct": bool(check(text.strip(), calls)),
                "seconds": round(seconds, 2), "first_token": round(first or seconds, 2),
                "first_answer": round(first_answer or seconds, 2), "tokens": last.get("eval_count"),
                "prompt_tokens": last.get("prompt_eval_count"), "tokens_per_second": round(rate, 1),
                "prompt_tokens_per_second": round(prompt_rate, 1), "stopped": last.get("done_reason"),
                "text": text, "thinking_chars": len(thought), "tool_calls": calls}


def regrade(out):
    """Score saved answers again with the current checks. Sends nothing."""
    checks = {c[0]: c[4] for c in CASES}
    for path in sorted(out.glob("*.json")):
        data = json.loads(path.read_text())
        for r in data["results"]:
            r["correct"] = "error" not in r and bool(checks[r["id"]](r["text"].strip(), r["tool_calls"]))
        rs, s = data["results"], data["summary"]
        s["correct"] = sum(r["correct"] for r in rs)
        s["by_category"] = {c: f"{sum(r['correct'] for r in rs if r['category'] == c)}/{sum(r['category'] == c for r in rs)}"
                            for c in s["by_category"]}
        path.write_text(json.dumps(data, indent=1))
        print(s["model"], "think" if s["think"] else "", s["correct"], s["cases"], s["by_category"],
              [r["id"] for r in rs if not r["correct"]])


def main():
    if len(sys.argv) == 3 and sys.argv[2] == "--regrade":
        return regrade(pathlib.Path(sys.argv[1]))
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=pathlib.Path)
    parser.add_argument("models", nargs="+")
    parser.add_argument("--think", action="store_true", help="switch reasoning on (medium where it has levels)")
    parser.add_argument("--cases", default="", help="comma separated case ids")
    args = parser.parse_args()
    if not (os.environ.get("ALPHA_GEN_LOG") and os.environ.get("ALPHA_GEN_CAP", "").isdigit()):
        sys.exit("needs ALPHA_GEN_LOG and ALPHA_GEN_CAP")
    wanted = set(filter(None, args.cases.split(",")))
    cases = [c for c in CASES if not wanted or c[0] in wanted]
    loaded = json.load(urllib.request.urlopen(HOST + "/api/ps"))["models"]
    if loaded:
        sys.exit(f"another model is loaded ({loaded[0]['name']}); not disturbing it")
    args.out.mkdir(parents=True, exist_ok=True)
    baseline = int(open(vram_file()).read())
    for model in args.models:
        for _ in range(60):  # the previous model's memory is released a while after it leaves /api/ps
            if int(open(vram_file()).read()) < baseline + 500_000_000:
                break
            time.sleep(1)
        idle = int(open(vram_file()).read())
        peak = Peak()
        peak.start()
        start = time.monotonic()
        # No prompt: this only loads the model, so it generates nothing and is not a counted call.
        post("/api/generate", {"model": model, "keep_alive": "10m", "options": config(model, args.think)["options"]}).read()
        load = time.monotonic() - start
        ps = json.load(urllib.request.urlopen(HOST + "/api/ps"))["models"][0]
        results = []
        for case in cases:
            results.append(run_case(model, case, args.think))
            r = results[-1]
            print(f"{model} {r['id']} {'ok  ' if r['correct'] else 'FAIL'} {r.get('seconds', '-')}s", flush=True)
        peak.stop.set()
        peak.join()
        done = [r for r in results if "seconds" in r]
        median = lambda key: round(statistics.median(r[key] for r in done), 2) if done else None
        summary = {"model": model, "think": args.think, "config": config(model, args.think),
                   "correct": sum(r["correct"] for r in results), "cases": len(results),
                   "by_category": {c: f"{sum(r['correct'] for r in results if r['category'] == c)}/"
                                      f"{sum(r['category'] == c for r in results)}"
                                   for c in dict.fromkeys(r["category"] for r in results)},
                   "median_seconds": median("seconds"), "median_first_token": median("first_token"),
                   "median_first_answer": median("first_answer"), "median_tokens_per_second": median("tokens_per_second"),
                   "max_seconds": max((r["seconds"] for r in done), default=None), "load_seconds": round(load, 1),
                   "vram_idle_gb": round(idle / 1e9, 2), "vram_peak_gb": round(peak.vram / 1e9, 2),
                   "ollama_rss_peak_gb": round(peak.rss / 1e9, 2), "model_size_gb": round(ps["size"] / 1e9, 2),
                   "gpu_percent": round(100 * ps["size_vram"] / ps["size"])}
        name = re.sub(r"[^A-Za-z0-9.]+", "-", model) + ("-think" if args.think else "")
        (args.out / f"{name}.json").write_text(json.dumps({"summary": summary, "results": results}, indent=1))
        print(json.dumps(summary), flush=True)
        post("/api/generate", {"model": model, "keep_alive": 0}).read()
        for _ in range(60):
            if not json.load(urllib.request.urlopen(HOST + "/api/ps"))["models"]:
                break
            time.sleep(1)


if __name__ == "__main__":
    main()
