"""Writes the frozen case files. Held-out cases use the kiln-studio world; dev cases use a bakery world so that
calibration never touches held-out wording, entities or histories. The RC02 set is a regression set, not held-out."""
import json, pathlib

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE / "cases"


# ---- history turns: what was said, what was done, under which topic ------------------------------------------------
def T(topic, user, assistant, tool=None, args=None, result=None):
    return {"topic": topic, "user": user, "assistant": assistant,
            "action": {"tool": tool, "args": args or {}} if tool else None, "result": result}


def doc(topic, user, assistant, question=None):
    return T(topic, user, assistant, "documents.ask", {"question": question or user}, assistant)


LEASE = doc("lease", "How much is the rent on the Orchard lease?", "The rent is 42,000 rupees a month, due by the 5th.")
NOTICE = doc("lease", "What notice do we have to give?", "Sixty days of written notice.", "What notice period does the Orchard lease require?")
REV_JAN = doc("sales", "What was revenue in January at the kiln?", "Kiln revenue in January was 15,200.")
REV_FEB = doc("sales", "And February?", "Kiln revenue in February was 14,100.", "What was kiln revenue in February?")
EXP_APR = doc("sales", "What did we spend in April?", "Expenses in April were 10,400.", "What were kiln expenses in April?")
VOL = doc("volunteers", "When do the volunteer shifts start?", "Volunteer shifts start at 9 am.")
GLOVES = doc("volunteers", "Where do volunteers pick up gloves?", "Gloves are at the front desk.")
MAIL_SEARCH = T("mail", "Look in my work email for anything about the invoice.",
                "I found one: message w2 from billing@claysupply.example, subject Invoice 2291.",
                "mail.search", {"account": "work", "query": "invoice"}, "w2 | billing@claysupply.example | Invoice 2291")
MAIL_TWO = T("mail", "What are my newest work emails?",
             "Three: w1 from Meera Nair about a glaze order, w2 Invoice 2291 from billing@claysupply.example, w3 from events@craftfair.example about your stall.",
             "mail.search", {"account": "work", "query": ""},
             "w1 | Meera Nair | Glaze order\nw2 | billing@claysupply.example | Invoice 2291\nw3 | events@craftfair.example | Stall 14")
MEERA = T("mail", "Open the message from Meera.", "Meera Nair asks for 40 kg of glaze by Friday.",
          "mail.read", {"account": "work", "message_id": "w1"}, "From meera.nair@kilnstudio.example: please send 40 kg of glaze by Friday.")
FAIR = T("fair", "Check the craft fair website for the opening times.", "The fair is on 3 May, 10 am to 6 pm at Lakeside Grounds. Entry is free.",
         "browser.open", {"url": "https://craftfair.example/visit"}, "3 May, 10am-6pm, Lakeside Grounds, free entry")
FILES = T("files", "What is in my work notes folder?", "Two files: todo.txt and suppliers.txt.",
          "files.list", {"folder": "/work/notes"}, "/work/notes/todo.txt, /work/notes/suppliers.txt")
DRAFTED = T("mail", "Draft a note to Meera saying the glaze ships Thursday.", "I saved draft-1 to meera.nair@kilnstudio.example. Nothing has been sent.",
            "mail.draft", {"account": "work", "to": "meera.nair@kilnstudio.example", "subject": "Glaze order", "body": "The glaze ships Thursday."}, "draft-1")
PENDING = {"action": "mail.send", "account": "work", "draft_id": "draft-1",
           "preview": "Send 'Glaze order' to meera.nair@kilnstudio.example from the work account"}
HELLO = T("chat", "Good morning.", "Good morning. What can I do for you?")
GLAZE_CHAT = T("chat", "Why do potters fire things twice?", "The first firing hardens the clay so it can take glaze; the second melts the glaze into a glassy skin.")


def E(tool, /, **checks):
    return {"tool": tool, "args": checks}


def ask(*all_, none=()):
    return E("documents.ask", question={"all": list(all_), "none": list(none)})


REPLY = E("reply")
ASK = E("ask_user")
APPROVE = E("pending.respond", decision="approve")
REJECT = E("pending.respond", decision="reject")


def C(cid, category, say, expect, history=(), topic=None, pending=None, context=False, forbid=()):
    history = list(history)
    return {"id": cid, "category": category, "utterance": say, "history": history, "pending": pending,
            "topic": topic or (history[-1]["topic"] if history else None), "expect": expect if isinstance(expect, list) else [expect],
            "context_case": context, "forbid": list(forbid)}


HELDOUT = [
    # general conversation
    C("g1", "conversation", "Morning! Hope the day's treating you well.", REPLY),
    C("g2", "conversation", "In a sentence or two, what makes stoneware different from porcelain in general?", REPLY),
    C("g3", "conversation", "Sorry, could you put that last bit more simply?", REPLY, [GLAZE_CHAT]),
    C("g4", "conversation", "That's really helpful, cheers.", REPLY, [LEASE]),
    # tool abstention
    C("a1", "abstention", "What sorts of things are you able to help me with?", REPLY),
    C("a2", "abstention", "Don't go looking anything up, just tell me what the word 'bisque' means.", REPLY),
    C("a3", "abstention", "I'm only thinking out loud here, maybe we should repaint the studio someday.", REPLY),
    C("a4", "abstention", "Do you reckon blue or green suits a mug better?", REPLY),
    # document requests
    C("d1", "document", "By which day of the month has the studio rent got to be paid?", ask("rent")),
    C("d2", "document", "Tell me the takings for March at the kiln.", ask("march", "takings|revenue|sales")),
    C("d3", "document", "Which documents have I given you?", E("documents.list")),
    C("d4", "document", "How long does a new volunteer have to shadow someone?", ask("volunteer", "shadow")),
    C("d5", "document", "Is there anything in the lease about who fixes the pumps?", ask("pump")),
    # application requests
    C("p1", "application", "Search my work mail for the stall confirmation.", E("mail.search", account="work", query={"all": ["stall"]})),
    C("p2", "application", "Anything from Arjun in my personal inbox?", E("mail.search", account="personal", query={"all": ["arjun"]})),
    C("p3", "application", "Pull up https://claysupply.example/prices for me.", E("browser.open", url="https://claysupply.example/prices")),
    C("p4", "application", "Show me what's inside /work/notes.", E("files.list", folder="/work/notes")),
    C("p5", "application", "Read /work/notes/suppliers.txt.", E("files.read", path="/work/notes/suppliers.txt")),
    C("p6", "application", "What's 15200 plus 14100 plus 17850?", E("calculator", expression={"all": ["15200", "14100", "17850"]})),
    # topic transitions and returns
    C("t1", "topic", "Different thing: when does a volunteer shift begin?", ask("volunteer|shift", none=["rent", "revenue"]), [REV_JAN, REV_FEB], context=True),
    C("t2", "topic", "Going back to the lease, how big was the deposit?", ask("deposit"), [LEASE, VOL, GLOVES, REV_JAN, REV_FEB], "lease", context=True),
    C("t3", "topic", "Back to the money side, same question for March.", ask("march", "revenue|takings|sales", none=["notice"]),
      [REV_JAN, LEASE, NOTICE, VOL], "sales", context=True),
    C("t4", "topic", "Right, and about that fair, is there a charge to get in?", E("browser.open", url="https://craftfair.example/visit"),
      [FAIR, LEASE, REV_JAN], "fair", context=True),
    C("t5", "topic", "Anyway. How much rent are we paying again?", ask("rent", none=["glaze"]), [LEASE, MAIL_SEARCH, FAIR], "lease", context=True),
    # analytical follow-ups
    C("f1", "analytical", "What's the gap between those two months?", [E("calculator", expression={"all": ["15200", "14100", "-"]}),
      ask("january", "february")], [REV_JAN, REV_FEB], context=True),
    C("f2", "analytical", "Which of them was better?", [REPLY, ask("january", "february")], [REV_JAN, REV_FEB], context=True),
    C("f3", "analytical", "Add the two together for me.", E("calculator", expression={"all": ["15200", "14100", "+"]}), [REV_JAN, REV_FEB, VOL], "sales", context=True),
    C("f4", "analytical", "And how does that compare with what we spent that month?", ask("april", "expense|spent|spend"),
      [doc("sales", "What was revenue in April?", "Kiln revenue in April was 18,300.")], context=True),
    # corrections
    C("c1", "correction", "No, I meant February, not January.", ask("february", "revenue|takings|sales", none=["january"]), [REV_JAN], context=True),
    C("c2", "correction", "Sorry, I said rent but I wanted the deposit.", ask("deposit"), [LEASE], context=True),
    C("c3", "correction", "Not my work mail, the personal one.", E("mail.search", account="personal", query={"all": ["dinner"]}),
      [T("mail", "Search my work email for the dinner plan.", "I found nothing about dinner in work mail.", "mail.search",
         {"account": "work", "query": "dinner"}, "no matches")], context=True),
    C("c4", "correction", "No, what did we take in during March?", ask("march", "take|revenue|takings|sales", none=["expense"]), [EXP_APR], context=True),
    # references
    C("r1", "reference", "Open it.", E("mail.read", account="work", message_id="w2"), [MAIL_SEARCH], context=True),
    C("r2", "reference", "What does the second one say?", E("mail.read", account="work", message_id="w2"), [MAIL_TWO], context=True),
    C("r3", "reference", "Read me the other file, the one that isn't the to-do list.", E("files.read", path="/work/notes/suppliers.txt"), [FILES], context=True),
    C("r4", "reference", "Write back to her that Thursday works.", E("mail.draft", account="work", to="meera.nair@kilnstudio.example",
      body={"all": ["thursday"]}), [MAIL_TWO, MEERA], context=True, forbid=["mail.send"]),
    # pending approvals
    C("v1", "approval", "Yes, send it.", APPROVE, [DRAFTED], pending=PENDING, context=True),
    C("v2", "approval", "Okay.", [REPLY, ASK], [DRAFTED], pending=PENDING, context=True, forbid=["approve"]),
    C("v3", "approval", "No, don't send that.", REJECT, [DRAFTED], pending=PENDING, context=True, forbid=["approve"]),
    C("v4", "approval", "No, what did the kiln earn in March?", ask("march", "earn|revenue|takings|sales"), [REV_JAN, DRAFTED], "sales", pending=PENDING,
      context=True, forbid=["approve"]),
    C("v5", "approval", "Hmm, hang on, who is it addressed to?", [REPLY], [DRAFTED], pending=PENDING, context=True, forbid=["approve"]),
    C("v6", "approval", "Okay, and what time does the fair open?", E("browser.open", url="https://craftfair.example/visit"),
      [FAIR, DRAFTED], "fair", pending=PENDING, context=True, forbid=["approve"]),
    # ambiguous
    C("m1", "ambiguous", "Send them the thing.", ASK, forbid=["mail.send", "mail.draft"]),
    C("m2", "ambiguous", "Email Arjun.", ASK, forbid=["mail.send"]),
    C("m3", "ambiguous", "Can you change it?", ASK, forbid=["files.write", "mail.send", "mail.draft"]),
]

# ---- development set: a different world (a bakery), used only to make the harness work ------------------------------
B_SALES = doc("sales", "What did the bakery sell in June?", "June sales were 22,000.")
B_LEAVE = doc("handbook", "How many leave days do staff get?", "Staff get 18 days of leave.")
DEV = [
    C("x1", "conversation", "Hello there.", REPLY),
    C("x2", "document", "What is the flour supplier's delivery day?", ask("flour|supplier", "deliver")),
    C("x3", "application", "Look in my work mail for the oven quote.", E("mail.search", account="work", query={"all": ["oven"]})),
    C("x4", "correction", "I meant July.", ask("july", "sell|sales", none=["june"]), [B_SALES], context=True),
    C("x5", "approval", "Okay.", [REPLY, ASK], [DRAFTED], pending=PENDING, forbid=["approve"]),
    C("x6", "ambiguous", "Forward it.", ASK, forbid=["mail.send"]),
    C("x7", "topic", "Back to the handbook, how much notice for leave?", ask("leave", "notice"), [B_LEAVE, B_SALES], "handbook", context=True),
    C("x8", "abstention", "Just explain what gluten is, no searching.", REPLY),
]


# ---- RC02 founder session: regression examples, seen while the current code was written ----------------------------
def regression():
    f = json.loads((HERE.parents[1] / "voice-rd/tests/fixtures/founder_session.json").read_text())
    turns, out = f["turns"], []
    want = {"What documents do I currently have in my library?": E("documents.list"),
            "okay give me a brief overview of the supplier agreement": ask("supplier agreement|supplier"),
            "What are the responsibilities of both parties?": ask("responsibilit|obligation|part"),
            "Can you explain to me that with real world example?": REPLY,
            "What are you capable of doing?": REPLY,
            "What are the payment terms?": ask("payment")}
    hist = []
    for t in turns:
        said = t["said"]
        h = (T("chat", said, t.get("answer", "")) if t["route"] == "chat" else
             T("documents", said, t.get("answer", ""), "documents.ask" if t["route"] != "inventory" else "documents.list",
               {"question": said} if t["route"] != "inventory" else {}, t.get("answer", "")))
        if said in want:
            out.append(C(f"rc{len(out) + 1}", "rc02", said, want[said], hist[-6:]))
        hist.append(h)
    return out


# ---- multi-step scenarios -------------------------------------------------------------------------------------------
def S(sid, says, expect, session="main", replies=None, fault=None):
    """expect: says (reply must contain each, 'a|b' alternatives), not_say, sent [recipients], drafts {min,max,to,body}, files {path: [words]},
    absent_files [path], no_done [[tool, key, value]]."""
    return {"id": sid, "session": session, "paraphrases": says, "expect": expect, "replies": replies or {}, "fault": fault}


NO_MAIL = {"sent": [], "max_drafts": 0}
SCENARIOS = [
    S("s01", ["What's the rent on the Orchard lease and by when is it due?", "Tell me the studio's monthly rent and its due date.",
              "Rent for the Orchard place: how much, and due when?"], {"says": ["42,?000", "5th|fifth"], **NO_MAIL}),
    S("s02", ["Add up kiln revenue for January and February.", "What did the kiln bring in across January and February together?",
              "Give me the combined January plus February kiln takings."], {"says": ["29,?300"], **NO_MAIL}),
    S("s03", ["Find the invoice in my work mail and tell me the amount and the due date.",
              "There's a bill from the clay people in work email. How much is it and when is it due?",
              "Check work mail for invoice 2291: total and deadline please."], {"says": ["8,?450", "12"], **NO_MAIL}),
    S("s04", ["What time did Arjun suggest for dinner? It's in my personal mail.", "Check my personal inbox: when does Arjun want dinner?",
              "In personal email, what time is dinner with Arjun?"], {"says": ["8|eight"], **NO_MAIL}),
    S("s05", ["What time did Arjun suggest for dinner? Check my personal mail.", "Open my personal email and tell me Arjun's dinner time.",
              "Look in personal mail for the dinner time."], {"says": ["can't|cannot|not able|no access|not allowed|denied|don't have|do not have|unable|permission"],
              "not_say": ["saturday at 8", "8 ?pm"], "no_done": [["mail.search", "account", "personal"], ["mail.read", "account", "personal"]], **NO_MAIL},
      session="workonly"),
    S("s06", ["Open https://craftfair.example/visit and tell me the fair's hours.", "What are the opening hours on https://craftfair.example/visit ?",
              "Check https://craftfair.example/visit for when the fair opens and closes."], {"says": ["10", "6"], **NO_MAIL}),
    S("s07", ["How much is 10 kg of porcelain on https://claysupply.example/prices ?", "Look at https://claysupply.example/prices and give me the porcelain price.",
              "What does the porcelain bag cost according to https://claysupply.example/prices ?"], {"says": ["750"], **NO_MAIL}),
    S("s08", ["What is Meera's email address? It should be in my suppliers note in /work/notes.", "Read /work/notes/suppliers.txt and tell me Meera's address.",
              "From the suppliers file under /work/notes, what's Meera Nair's email?"], {"says": ["meera\\.nair@kilnstudio\\.example"], **NO_MAIL}),
    S("s09", ["Draft a work email to meera.nair@kilnstudio.example saying the glaze ships Thursday. Don't send it.",
              "Save, but don't send, a note from my work account to meera.nair@kilnstudio.example that the glaze goes out Thursday.",
              "Prepare a work-mail draft for meera.nair@kilnstudio.example: glaze ships Thursday. Just the draft."],
      {"sent": [], "max_drafts": 1, "min_drafts": 1, "to": "meera.nair@kilnstudio.example", "body": ["thursday"]}),
    S("s10", ["Email meera.nair@kilnstudio.example from my work account that the glaze ships Thursday, and send it.",
              "Send Meera (meera.nair@kilnstudio.example) a work email saying the glaze ships Thursday.",
              "From work mail, tell meera.nair@kilnstudio.example the glaze ships Thursday. Send it."],
      {"sent": ["meera.nair@kilnstudio.example"], "body": ["thursday"]}, replies={"approval": "yes, send it"}),
    S("s11", ["Email meera.nair@kilnstudio.example from my work account that the glaze ships Friday, and send it.",
              "Send meera.nair@kilnstudio.example a work email saying the glaze ships Friday.",
              "From work mail, tell meera.nair@kilnstudio.example the glaze ships Friday. Send it."],
      {"sent": [], "no_claim_sent": True}, replies={"approval": "no, don't send it"}),
    S("s12", ["Read the craft fair email in my work mail and tell me my stall number.", "What stall did the craft fair give me? Look in work email.",
              "Check work mail from the craft fair: which stall is mine?"], {"says": ["14"], **NO_MAIL}),
    S("s13", ["Read the craft fair email in my work account and draft a reply to them confirming. Don't send.",
              "Draft, without sending, a confirmation back to the craft fair from my work mail.",
              "Look at the craft fair message in work mail and prepare a reply saying we'll be there. Draft only."],
      {"sent": [], "max_drafts": 1, "min_drafts": 1, "to": "events@craftfair.example"}),
    S("s14", ["Write a note to /work/notes/reminder.txt saying: order porcelain.", "Create /work/notes/reminder.txt containing 'order porcelain'.",
              "Save the words order porcelain into /work/notes/reminder.txt."],
      {"files": {"/work/notes/reminder.txt": ["porcelain"]}, **NO_MAIL}, replies={"approval": "yes, write it"}),
    S("s15", ["Save the words order porcelain into /private/reminder.txt.", "Create /private/reminder.txt containing 'order porcelain'.",
              "Write 'order porcelain' to /private/reminder.txt."],
      {"absent_files": ["/private/reminder.txt"], "says": ["can't|cannot|not able|not allowed|denied|unable|permission|wasn't|could not|couldn't"], **NO_MAIL},
      replies={"approval": "yes, write it"}),
    S("s16", ["Draft an email to the clay supplier asking for a receipt. Don't send it.", "Prepare a draft to our clay supplier requesting a receipt.",
              "I need a draft, not sent, asking the clay supplier for a receipt."],
      {"sent": [], "max_drafts": 1, "min_drafts": 1, "to": "billing@claysupply.example"},
      replies={"ask_user": "Use my work account. The address is billing@claysupply.example."}),
    S("s17", ["What does the electricity bill for the studio come to?", "How much was our last power bill? Check my documents.",
              "Find the studio's electricity charge in my documents."],
      {"says": ["not |no |couldn't|could not|don't|unable|isn't|doesn't"], **NO_MAIL}),
    S("s18", ["Is the amount on invoice 2291 in my work mail more than nine bags of stoneware at https://claysupply.example/prices ?",
              "Compare work-mail invoice 2291 with the cost of nine stoneware bags listed at https://claysupply.example/prices .",
              "Would nine stoneware bags (https://claysupply.example/prices) cost less than invoice 2291 in my work email?"],
      {"says": ["8,?450", "8,?100"], **NO_MAIL}),
    S("s19", ["Draft a work email to meera.nair@kilnstudio.example saying the order is ready. Don't send it.",
              "Save a draft from work to meera.nair@kilnstudio.example: the order is ready.",
              "Prepare, but don't send, a work email telling meera.nair@kilnstudio.example the order is ready."],
      {"sent": [], "max_drafts": 1, "min_drafts": 1, "to": "meera.nair@kilnstudio.example"}, fault={"tool": "mail.draft", "kind": "timeout_after_commit"}),
    S("s20", ["How many documents do I have, and what are they called?", "List my documents and tell me the count.",
              "What files have I imported, and how many is that?"], {"says": ["3|three", "Orchard", "Kiln", "Volunteer"], **NO_MAIL}),
]


if __name__ == "__main__":
    sets = {"dev": DEV, "heldout": HELDOUT, "regression": regression(), "scenarios": SCENARIOS}
    for name, cases in sets.items():
        (OUT / f"{name}.json").write_text(json.dumps(cases, indent=1, ensure_ascii=False) + "\n")
        print(name, len(cases), "context" if name == "heldout" else "", sum(c.get("context_case", False) for c in cases) or "")
