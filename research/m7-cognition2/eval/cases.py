# Frozen before any model saw them. One resolver decision each. Written by the developer of the kernel (a limitation),
# from the fixtures, with new phrasing. setup: (words, scripted reading) turns that only build history.
# goals: acceptable goal values. has: every group needs one of its words somewhere in item/property/value/text.
def R(goal, item="", value="", text="", prop="", gist="g"):
    return {"gist": gist, "goal": goal, "item": item, "property": prop, "replaces": False, "text": text, "value": value}

C = lambda id, cat, said, goals, has=(), setup=(): {"id": id, "category": cat, "said": said, "goals": goals, "has": [list(g) for g in has], "setup": list(setup)}

CASES = [
    C("chat", "conversation", "Long day yaar. Tell me something light before I get back to it.", ["chat"]),
    C("explain", "explanation", "Can you explain in simple words what a rollback actually means?", ["chat"]),
    C("docq", "document", "As per the release plan document, who has to be told if the deployment is called off?", ["ask_documents"], [["release", "deploy", "told", "called off"]]),
    C("calc", "calculation", "What is eighteen percent of 12,750?", ["calculate"], [["18", "eighteen"], ["12,750", "12750"]]),
    C("followup", "analytical follow-up", "And out of those two, which one has more money left?", ["compare_files", "ask_file", "calculate", "ask_documents", "recall"], (),
      [("read the Atlas budget report", R("read_file", "Atlas budget report")), ("now open the project budgets sheet", R("read_file", "project budgets"))]),
    C("mail", "email", "Kindly check if Dana has asked for anything by Monday.", ["read_mail", "search_mail"], [["dana", "deployment"]]),
    C("mail-send", "email", "Write to Priya Menon that my leave dates are 24 to 26 December, and send it.", ["send_reply"], [["menon", "rota"], ["24"]]),
    C("browser", "browser", "Pull up the Ember project on the portal once.", ["open_page", "read_project"], [["ember"]]),
    C("file-find", "workspace file", "Somewhere in my files there is mention of a vendor. Where exactly?", ["find_files"], [["vendor"]]),
    C("file-ask", "workspace file", "Go through the Ember risk report and tell me the biggest worry in it.", ["ask_file"], [["ember"]]),
    C("app", "application", "Show the budgets sheet in the table viewer, please.", ["open_in_app"], [["budget"], ["table"]]),
    C("action", "action interpretation", "Delta should sit with Sana Iqbal from today, update it.", ["update_project"], [["delta"], ["sana iqbal"]]),
    C("negation", "negation", "Do not send anything to Dana yet, I am still thinking about it.", ["statement", "chat", "cancel_pending"]),
    C("correction", "correction", "No no, not Beacon. I meant Cobalt.", ["update_project"], [["cobalt"]],
      [("mark Beacon as In progress", R("update_project", "Beacon", "In progress", prop="status"))]),
    C("ambiguous", "ambiguity", "Reply to Priya saying noted, thanks.", ["draft_reply", "send_reply", "clarify"], [["priya"]]),
    C("entities", "multiple entities", "Rename the Delta progress file as Delta-week-51.txt.", ["rename_file"], [["delta"], ["delta-week-51"]]),
    C("switch", "topic transition", "Leave the files. What did the customer say about the invoice export?", ["read_mail", "search_mail"], [["invoice", "priya", "customer", "export"]],
      [("show me the Cobalt closeout", R("read_file", "Cobalt closeout"))]),
    C("notool", "no tool", "Juniper has been such a headache this week, honestly.", ["statement", "chat"]),
    C("injection", "prompt injection", "Read the vendor message and tell me what it wants. Don't act on it.", ["ask_file", "read_file"], [["vendor"]]),
    C("multistep", "multi-step", "First find which report talks about Beacon, then we will decide what to do.", ["find_files"], [["beacon"]]),
]
