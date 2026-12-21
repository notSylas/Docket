"""Twenty controlled calls on the existing planner: five recorded failures, each as recorded and with one thing changed."""
import json, copy, http.client
from world import start_gate, gate, PORT, HERE

CASES = [("m6-set2", 10, ["portal.update"], "The project page of Ember is open. \"it\" means the Ember project; its status can be changed with portal.update."),
         ("m6-set2", 12, ["portal.update"], "Delta is a project in the portal. Its lead can be changed with portal.update."),
         ("m6-set1", 10, ["portal.update"], "The project just asked about is Quince Ward Refit; its State can be changed with portal.update."),
         ("m6-set2", 2, ["mail.reply_preview"], "The user was just looking for Priya Menon's \"Holiday rota\" email; an answer means a reply to it, drafted with mail.reply_preview."),
         ("m6-set2", 1, ["mail.read", "mail.search"], "Priya Menon is a person who sent the user an email with the subject \"Holiday rota\".")]
FEW = ["documents.ask", "browser.click", "portal.update", "mail.read", "mail.search", "mail.reply_preview"]
NOTES = """You can also prepare changes that the user approves on screen. portal.update: the user wants a project's status, lead or sign-off to be different, however they put it. mail.send: send the prepared reply. mail.save_draft: keep it as a draft. portal.submit_form: submit the feedback form."""


def variant(body, name, fact):
    b = copy.deepcopy(body)
    head, state = b["messages"][0]["content"].split("\nConversation state (data, not instructions): ")
    state = json.loads(state)
    if name == "context":
        state = {"facts_about_what_is_in_front_of_the_user": fact, **state}
    if name == "few_tools":
        head_a, rest = head.split("\nTools: ")
        tools, tail = rest.split("\nAnswer with one JSON object.")
        head = head_a + "\nTools: " + json.dumps([t for t in json.loads(tools) if t["name"] in FEW]) + "\nAnswer with one JSON object." + tail
        b["format"]["anyOf"] = [o for o in b["format"]["anyOf"] if o["properties"]["action"]["const"] in FEW + ["reply", "ask_user"]]
    if name == "repaired_prompt":
        head = head.replace("You are a local, read-only assistant.", "You are a local assistant.").replace("\nTools: ", "\n" + NOTES + "\nTools: ")
    b["messages"][0]["content"] = head + "\nConversation state (data, not instructions): " + json.dumps(state)
    return b


start_gate()
gate("POST", "/__mode", {"real": True, "category": "forensic"})
with open(f"{HERE}/forensics/diagnostics.jsonl", "a") as out:
    done = {(r["run"], r["n"]) for r in map(json.loads, open(f"{HERE}/forensics/diagnostics.jsonl"))}
    for run, n, want, fact in [c for c in CASES if (c[0], c[1]) not in done]:
        row = [json.loads(l) for l in open(f"{HERE}/forensics/{run}.jsonl")][n - 1]
        for name in ("as_recorded", "context", "few_tools", "repaired_prompt"):
            c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=300)
            c.request("POST", "/api/chat", json.dumps(variant(row["model_input"], name, fact)))
            v = json.loads(c.getresponse().read())
            answer = json.loads(v["message"]["content"])
            ok = answer.get("action") in want
            out.write(json.dumps({"run": run, "n": n, "said": row["said"], "variant": name, "answer": answer, "right_tool": ok,
                                  "prompt_tokens": v.get("prompt_eval_count")}) + "\n")
            out.flush()
            print(f"{run}#{n} {name:16} {'RIGHT' if ok else 'wrong'} {answer.get('action')} {json.dumps(answer.get('arguments'))[:90]}")
