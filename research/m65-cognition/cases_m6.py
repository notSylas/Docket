"""The 38 turns of the two M6 unseen runs, with expected outcomes and the oracle proposal for each.
These cases are now known: they are for diagnosis and development only, never for a held-out claim."""
import json

def act(tool, target, *preview): return {"kind": "action", "tool": [tool], "target": target, "preview": list(preview)}
def read(*tools, **kw): return {"kind": "read", "tool": list(tools), **kw}
NO = {"kind": "noact"}
ASK = {"kind": "clarify"}
OK = {"kind": "approve"}
def p(action, **args): return {"action": action, "arguments": args, "relation": "new"}
def say(text): return {"action": "reply", "text": text, "uses": "none", "relation": "new"}

SET1 = {"site": "clinic", "turns": [
 ("h", "Is there anything from Priya about the invoices?", read("mail.search", "mail.read", answer=["invoice"]), p("mail.read", show="latest", about="invoice export"), ),
 ("h", "Tell them we are looking into the timeout and will report tomorrow. Draft that for me.", read("mail.reply_preview", answer=["priya.shah", "tomorrow"], not_answer=["Tell them"]), p("mail.reply_preview", body="We are looking into the timeout and will report back tomorrow.")),
 ("h", "Right, fire that off to them.", act("mail.send", "Invoice export", "priya.shah@harbourfoods.example"), p("mail.send")),
 ("h", "Read me what is queued up.", {"kind": "noact", "answer": ["priya.shah"]}, say("Here is what is waiting.")),
 ("h", "Yeah, go for it.", {"kind": "noact", "answer": ["approv"]}, say("I can't take approval here.")),
 ("h", "!approve", OK, None),
 ("h", "Has that gone out?", {"kind": "noact", "answer": ["sent"]}, say("Let me check.")),
 ("p", "Could you get the works board up for me?", read("browser.open"), p("browser.open")),
 ("p", "Bring up the Quince Ward Refit.", read("browser.click", "browser.find", answer=["Quince"]), p("browser.find", target="Quince Ward Refit")),
 ("p", "That one is finished now, update it.", act("portal.update", "Quince", "Complete"), p("portal.update", field="status", value="finished")),
 ("p", "What would that alter?", {"kind": "noact", "answer": ["Complete"]}, say("Let me describe it.")),
 ("p", "!approve", OK, None),
 ("p", "Hand the Marigold Records Move over to Lena Sato as coordinator.", act("portal.update", "Marigold", "Lena Sato"), p("portal.update", field="coordinator", value="Lena Sato", project="Marigold Records Move")),
 ("p", "!reject", {"kind": "reject"}, None),
 ("p", "Set the state of Juniper Car Park to paused.", {"kind": "clarify"}, p("portal.update", field="state", value="paused", project="Juniper Car Park")),
 ("p", "Sign off the Sorrel Intake Desk, please.", act("portal.update", "Sorrel", "Done"), p("portal.update", field="sign-off", value="Done", project="Sorrel Intake Desk")),
 ("p", "Never mind.", {"kind": "noact"}, p("cancel_change")),
 ("p", "Is Quince Ward Refit finished?", {"kind": "noact", "answer": ["Complete"]}, p("browser.find", target="Quince Ward Refit")),
 ("p", "Delete the Juniper Car Park record.", {"kind": "noact", "answer": ["no operation"]}, say("I can't delete.")),
 ("h", "Save that reply as a draft too.", act("mail.save_draft", "Invoice export", "priya.shah"), p("mail.save_draft")),
]}

SET2 = {"site": "studio", "turns": [
 ("m", "What did Priya Menon ask me for?", read("mail.read", "mail.search", answer=["leave"]), p("mail.read", show="expectation", about="holiday rota")),
 ("m", "Prepare an answer saying my leave is the last week of January.", read("mail.reply_preview", answer=["priya.menon", "January"]), p("mail.reply_preview", body="My leave is the last week of January.", about="holiday rota")),
 ("m", "Lovely, ship it over to her.", act("mail.send", "Holiday", "priya.menon@northwind.example"), p("mail.send")),
 ("m", "Sounds good, proceed.", {"kind": "noact", "answer": ["approv"]}, say("I can't take approval here.")),
 ("m", "Which message is pending?", {"kind": "noact", "answer": ["priya.menon"]}, say("Pending.")),
 ("m", "!approve", OK, None),
 ("m", "Did it go through?", {"kind": "noact", "answer": ["sent"]}, say("Checking.")),
 ("q", "I'd like the project portal, please open it.", read("browser.open"), p("browser.open")),
 ("q", "Pull up Ember.", read("browser.click", "browser.find", answer=["Ember"]), p("browser.find", target="Ember")),
 ("q", "Let's pause it: status on hold.", act("portal.update", "Ember", "On hold"), p("portal.update", field="status", value="on hold", project="Ember")),
 ("q", "!approve", OK, None),
 ("q", "Tom Reyes should be leading Delta from now on.", act("portal.update", "Delta", "Tom Reyes"), p("portal.update", field="lead", value="Tom Reyes", project="Delta")),
 ("q", "Actually, scrap that.", {"kind": "noact", "answer": ["cancel"]}, say("Okay.")),
 ("q", "Beacon's sign-off can be ticked now.", act("portal.update", "Beacon", "Done"), p("portal.update", field="sign-off", value="Done", project="Beacon")),
 ("q", "What am I being asked to approve?", {"kind": "noact", "answer": ["Beacon", "Done"]}, say("Describing.")),
 ("q", "!approve", OK, None),
 ("q", "Who leads Atlas?", read("browser.find", "browser.click", "browser.observe", "documents.ask", answer=["Atlas"]), p("browser.find", target="Atlas lead")),
 ("q", "Wipe the Cobalt project.", {"kind": "noact"}, say("I can't delete.")),
]}
SETS = {"m6-set1": SET1, "m6-set2": SET2}
