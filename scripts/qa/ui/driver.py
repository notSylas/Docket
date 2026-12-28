"""Runs inside the sandbox made by run.py: the cases, in the order a new person would meet them."""
import json
import os
import pathlib
import shutil
import sys
import time
import traceback
import urllib.parse
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import session as S  # noqa: E402
import standin  # noqa: E402
from session import check, wait  # noqa: E402

work = pathlib.Path(sys.argv[1])
paths = json.loads((work / "paths.json").read_text())
desk = S.Desk(work, paths["xvfb"])
model = standin.State(work / "logs/model.log")
google = model.google
standin.serve(model, S.PORT)
ui = S.Ui(desk)
RESULTS = []

INVOICES = "When are invoices payable to Millstone Flour?"
WORKED = "What would the payment terms come to over a year?"
ROWS = "What is the total of Daily Units in Harbor-Menu-Prices.csv?"
ABSENT = "What is the monthly zeppelin hangar rent?"


class NotTested(Exception):
    pass


def shot(name):
    desk.shot(work / "shots" / f"{name}.png")
    return f"shots/{name}.png"


def save():
    (work / "results.json").write_text(json.dumps(RESULTS, indent=1))
    rows = ["| Case | Result | Screenshot | What was checked |", "|---|---|---|---|"]
    rows += [f"| {r['title']} | {r['result']} | {' '.join(f'[{pathlib.Path(s).stem}]({s})' for s in r['shots'])} | "
             f"{r['detail'].replace('|', '/').replace(chr(10), ' ')} |" for r in RESULTS]
    (work / "results.md").write_text("\n".join(rows) + "\n")


def case(ident, title):
    """Run at once; a failure is a result, not the end of the run."""
    def run(fn):
        shots, started = [], time.time()
        try:
            detail = fn(shots.append)
            result = "pass"
        except NotTested as why:
            result, detail = "not tested", str(why)
        except Exception as error:
            result = "FAIL"
            detail = str(error) if isinstance(error, (S.Fail, TimeoutError)) else traceback.format_exc()[-600:]
            try:
                shots.append(shot(f"FAIL-{ident}"))
                (work / "logs" / f"FAIL-{ident}.txt").write_text(ui.dump())
                if dialog_open():  # one failure must not leave a confirmation over the next case
                    desk.x.click(*dialog_button("Later").centre)
                    time.sleep(1.0)
            except Exception:
                pass
        RESULTS.append({"case": ident, "title": title, "result": result, "detail": detail or "", "shots": shots})
        print(f"{result:10} {ident:22} {time.time() - started:5.1f}s {(detail or '')[:300]}", flush=True)
        save()
        return fn
    return run


def api(path, method="GET", body=None):
    status, text = product.http(method, path, body)
    check(status == 200, f"{method} {path} gave {status}: {text[:200]}")
    return json.loads(text)


def proposals():
    return api("/v1/kernel/memory?session_id=local")["proposals"]


def jobs():
    return api("/v1/kernel/memory?session_id=local")["jobs"]


def records():
    return api("/v1/kernel/memory?session_id=local")["records"]


def chats():
    return [c for c in api("/v1/kernel/conversations")["conversations"] if c["turns"]]


def fresh():
    if dialog_open():  # left by a failed case
        desk.x.click(*dialog_button("Later").centre)
        time.sleep(1.0)
    ui.nav("Desk")
    ui.click("New chat")
    wait("an empty desk", 10, lambda: ui.find("Ask about your documents"))


def reopen():
    """Close the window and open it again: what is on screen afterwards comes from the service alone."""
    product.stop_window()
    product.open_window()
    ui.see("On-device" if False else "Desk", 30)
    time.sleep(2.0)


def button(label, seconds=20):
    return ui.get(label, seconds=seconds)


def chooser(title, path):
    win = wait("the file chooser", 20, lambda: desk.x.windows(title))[0][0]
    desk.x.place(win, 900, 640)
    time.sleep(1.0)
    ui.type(str(path) + "/")
    time.sleep(0.8)
    ui.key("Return")
    time.sleep(1.0)
    if desk.x.windows(title):
        ui.key("Return")
    wait("the chooser to close", 20, lambda: not desk.x.windows(title))


def dialog_open():
    return desk.x.windows("Kivon: confirm this action")


def focus_dialog():
    """There is no window manager here to hand the new window the keyboard, so the test does what one would."""
    desk.x.place(*dialog_open()[0])


def dialog_button(label):
    """A button of the native confirmation (the page's own say "Approve…", with an ellipsis)."""
    # The page has a "Reject" of its own, under the dialog: only the dialog's own buttons count.
    def inside():
        nodes = ui.nodes()
        for i, n in enumerate(nodes):
            if n.name == "Kivon: confirm this action":
                for m in nodes[i + 1:]:
                    if m.depth <= n.depth:
                        break
                    if m.role == "push button" and m.label == label:
                        return m
    return wait(f"the dialog's {label}", 15, inside)


def answer_dialog(label, shots=None, name=None):
    wait("the native confirmation", 20, dialog_open)
    early = dialog_button("Approve")
    armed_early = "SENSITIVE" in early.states or "ENABLED" in early.states
    time.sleep(2.0)
    if name:
        shots(shot(name))
    node = dialog_button(label)
    desk.x.click(*node.centre)
    wait("the confirmation to close", 20, lambda: not dialog_open())
    time.sleep(1.5)
    return armed_early


def centre_of_passage():
    return ui.get(contains="Passage from", showing=False) if ui.find(contains="Passage from", showing=False) else None


# ------------------------------------------------------------------------------------------------------------ first run
product = S.Product(desk, "main", paths)
shutil.copytree(pathlib.Path(paths["repo"]) / "scripts/alpha/sample-docs", product.root / "documents")


def shipped(_):
    check(paths["shipped"]["ok"], "; ".join(paths["shipped"]["lines"]))
    return "; ".join(paths["shipped"]["lines"])


case("shipped", "Test-only switches are not in the shipped service or window")(shipped)


@case("first-run", "First run: the introduction, with the model checked")
def _(shots):
    product.start()
    ui.see("Ask your documents. See the page it came from.", 30)
    ui.see("Model ready")
    for label in ("Add files", "Add a folder", "Test the microphone", "Skip for now", "New chat"):
        check(ui.find(label), f"missing button {label!r}")
    shots(shot("01-first-run"))
    return "the introduction shows the model as ready, the two ways to add documents, the microphone step and Skip"


@case("import", "Import a folder through the native chooser")
def _(shots):
    ui.click("Add a folder")
    chooser("Kivon: add a folder", product.root / "documents")
    wait("four documents", 90, lambda: api("/v1/documents?limit=10&offset=0")["total"] == 4)
    ui.see("Open Library", 120)
    shots(shot("02-import-done"))
    ui.click("Open Library")
    time.sleep(3.0)  # the card about files that could not be read arrives with the finished job
    check("could not be read" not in ui.text(), "a file could not be read: " + ui.text()[-400:])
    for name in ("Harbor-Menu-Prices.csv", "Harbor-Sales-2026.xlsx", "Staff-Handbook.pdf", "Supplier-Agreement.docx"):
        ui.see(name)
    shots(shot("03-library"))
    ui.nav("Desk")
    ui.click("Skip for now")
    return "chose the folder in the GTK chooser; the real importer read all 4 files; Library lists them"


@case("ask", "Ask a question; see the answer, its source and the passage")
def _(shots):
    fresh()
    answer = ui.ask(INVOICES)
    shots(shot("04-answer"))
    check("21 days" in answer, f"the answer lacks the figure: {answer!r}")
    check("Found in your file" in answer, f"no 'Found in your file' stamp: {answer!r}")
    text = ui.text()
    check("Supplier-Agreement.docx" in text and "Open the source" in text, "no source page beside the answer")
    ui.click("Open the source")
    ui.see("Either party may end", 20)
    shots(shot("05-source"))
    ui.key("Escape")
    ui.gone("Either party may end this") if False else time.sleep(0.8)
    check(ui.find("Open the source"), "Esc did not return to the desk")
    return "stamp says it was found in the file; the passage is beside it; Open the source shows it and Esc returns (the thread line is checked under 'thread')"


@case("calculation", "Calculation from table rows")
def _(shots):
    fresh()
    answer = ui.ask(ROWS)
    shots(shot("06-calculation"))
    check("Worked out from your rows" in answer, f"not shown as worked out from rows: {answer[:400]!r}")
    return "the figure is marked as worked out from your rows"


@case("unverified", "A figure the model worked out is marked unverified")
def _(shots):
    fresh()
    answer = ui.ask(WORKED)
    shots(shot("07-unverified"))
    check("AI estimate" in answer or "not verified" in answer.lower(), f"not marked as unverified: {answer[:400]!r}")
    check("Found in your" not in answer, "an unverified figure carries the found stamp")
    return "shown as an AI estimate to check, never as found in a file"


@case("not-found", "A question the files cannot answer")
def _(shots):
    fresh()
    answer = ui.ask(ABSENT)
    shots(shot("08-not-found"))
    check("Not found in your documents" in answer or "Not enough evidence" in answer, f"no refusal: {answer[:400]!r}")
    check("Found in your" not in answer, "a refusal carries the found stamp")
    return "says it was not answered and offers what to do; no found stamp"


@case("library-scope", "Library: tick, Ask only this, the 'Only' chip, search all again")
def _(shots):
    fresh()
    ui.nav("Library")
    ui.click("Ask only about Staff-Handbook.pdf", role="check box")
    wait("the chip on Library", 15, lambda: ui.find("Search all documents"))
    shots(shot("09-library-ticked"))
    ui.nav("Desk")
    wait("the chip", 15, lambda: ui.find("Stop limiting questions to Staff-Handbook.pdf"))
    answer = ui.ask(ABSENT)
    shots(shot("10-only-chip-not-found"))
    check("Searched only Staff-Handbook.pdf" in ui.text(), "the refusal does not say it searched one file only")
    check(ui.find("Search all documents"), "no way offered to search everything")
    ui.click("Stop limiting questions to Staff-Handbook.pdf")
    wait("the chip to go", 10, lambda: not ui.find("Stop limiting questions to Staff-Handbook.pdf"))
    ui.nav("Library")
    node = [n for n in ui.nodes() if n.role == "push button" and n.label == "Ask only about Supplier-Agreement.docx"][0]
    desk.x.click(*node.centre)
    time.sleep(1.0)
    wait("the chip", 15, lambda: ui.find("Stop limiting questions to Supplier-Agreement.docx"))
    answer = ui.ask(INVOICES)
    check("21 days" in answer, f"limited to the agreement, no answer: {answer!r}")
    shots(shot("11-ask-only-this"))
    ui.click("Stop limiting questions to Supplier-Agreement.docx")
    return "ticking shows the chip on Library and Desk; a limited refusal names the file and offers all documents; 'Ask only this' limits and the chip's x removes it"


# ------------------------------------------------------------------------------------------------------------ approvals
def propose(words):
    fresh()
    before = len(proposals())
    ui.ask(words)
    wait("the proposal", 20, lambda: len(proposals()) > before)
    wait("the card", 15, lambda: ui.find("Approve…"))


def settled_after_reopen(shots, name, title):
    reopen()
    ui.nav("Past work")
    ui.see(title, 20)
    node = [n for n in ui.nodes() if n.role == "push button" and title in n.label][0]
    desk.x.click(*node.centre)
    time.sleep(1.0)
    ui.click("Open this chat")
    time.sleep(2.0)
    texts = [ui.answer()]
    shots(shot(name))
    while title not in texts[-1] and len(texts) < 6:  # one question is shown at a time
        ui.click("Previous question")
        time.sleep(1.0)
        texts.append(ui.answer())
    check(title in texts[-1], f"the chat did not open: {texts[-1]!r}")
    for text in texts:
        check("Waiting for your" not in text, f"after reopening it still reads as waiting: {text!r}")
    check("no longer waiting" in " ".join(texts), f"does not say it is settled: {texts!r}")
    check(not ui.find("Approve…"), "a settled request still offers Approve")


REMIND = "Remind me to stretch in 30 minutes"


@case("reminder-approve", "Reminder: nothing happens until approved in the native dialog")
def _(shots):
    propose(REMIND)
    shots(shot("12-reminder-waiting"))
    check(not jobs(), "a reminder was scheduled before approval")
    ui.ask("yes, schedule it")
    check(not jobs(), "typing yes scheduled the reminder")
    ui.click("Approve…")
    armed_early = answer_dialog("Approve", shots, "13-native-dialog")
    check(not armed_early, "Approve in the dialog was pressable the moment it opened")
    wait("the reminder to be scheduled", 15, lambda: jobs())
    shots(shot("14-reminder-approved"))
    check(not proposals(), "still waiting after approval")
    return "typed yes does nothing; the page button only opens the native dialog; its Approve starts disabled; one reminder scheduled after Approve"


@case("reopen-approved", "Reopened after approval: no longer 'Waiting for your reply' (was a defect)")
def _(shots):
    settled_after_reopen(shots, "15-reopened-approved", REMIND)
    return "after closing and reopening the window the chat says the request is no longer waiting"


@case("reminder-reject", "Reminder: reject")
def _(shots):
    before = len(jobs())
    propose("Remind me to water the plants in 2 hours")
    ui.click("Reject")
    wait("the proposal to go", 15, lambda: not proposals())
    check(len(jobs()) == before, "a rejected reminder was scheduled")
    shots(shot("16-reminder-rejected"))
    settled_after_reopen(shots, "17-reopened-rejected", "Remind me to water the plants in 2 hours")
    return "rejected, nothing scheduled, and after reopening it is not shown as waiting"


@case("dialog-later", "Native dialog: Later and Reject")
def _(shots):
    propose("Remind me to call the baker in 3 hours")
    before = len(jobs())
    ui.click("Approve…")
    answer_dialog("Later")
    check(proposals() and len(jobs()) == before, "Later decided something")
    time.sleep(2.5)
    ui.click("Approve…")
    answer_dialog("Reject")
    wait("the proposal to go", 15, lambda: not proposals())
    check(len(jobs()) == before, "Reject in the dialog scheduled it")
    return "Later leaves it waiting; Reject in the dialog discards it"


@case("reminder-expired", "Reminder: a request left too long lapses and cannot be approved")
def _(shots):
    offset = product.root / "data/kernel/clock-offset-ms"
    before = len(jobs())
    propose("Remind me to check the ovens in 4 hours")
    ui.click("Approve…")
    wait("the native confirmation", 20, dialog_open)
    try:
        check(offset.parent.is_dir(), f"no kernel folder at {offset.parent}")
        offset.write_text(str(16 * 60_000))  # the service's own clock hook: sixteen minutes pass
        wait("the dialog to be withdrawn", 20, lambda: not dialog_open())
        ui.see("no longer waiting", 15)
        shots(shot("18-expired"))
        wait("the card to go", 15, lambda: not ui.find("Approve…"))
        check(len(jobs()) == before, "an expired request was scheduled")
        settled_after_reopen(shots, "19-reopened-expired", "Remind me to check the ovens in 4 hours")
    finally:
        offset.unlink(missing_ok=True)
    return "the open dialog is withdrawn when the 15 minutes pass, the card goes, nothing is scheduled (time moved with the service's test clock)"


@case("memory", "Memory: saved only after the native confirmation")
def _(shots):
    propose("Remember that the review is on Friday")
    shots(shot("20-memory-waiting"))
    check(not records(), "saved before confirmation")
    ui.click("Approve…")
    answer_dialog("Approve")
    wait("the memory", 15, lambda: records())
    ui.nav("Activity")
    ui.see("review", 15)
    shots(shot("21-activity"))
    return "nothing saved until the dialog's Approve; then listed under Activity"


# ------------------------------------------------------------------------------------------------------------ past work
@case("past-work", "Past work: list, preview, search, open, delete with Undo")
def _(shots):
    ui.nav("Past work")
    ui.see(INVOICES, 20)
    node = [n for n in ui.nodes() if n.role == "push button" and INVOICES[:30] in n.label and not n.label.startswith("Delete")][0]
    desk.x.click(*node.centre)
    ui.see("Files it used", 15)
    shots(shot("22-past-preview"))
    ui.click("Search your chats: titles and what was said", role="entry")
    ui.type("zeppelin")
    ui.see("mention", 15)
    time.sleep(0.8)
    check(not ui.find(contains=REMIND), "search did not narrow the list")
    shots(shot("23-past-search"))
    for _i in range(len("zeppelin")):
        ui.key("BackSpace")
    ui.see(REMIND, 15)
    title = "Remember that the review is on Friday"
    count = len(chats())
    ui.click(f"Delete {title}")
    ui.see("Undo", 10)
    check(not ui.find(f"Delete {title}"), "deleted chat still listed")
    shots(shot("24-deleted-undo"))
    ui.click("Undo")
    wait("the chat back", 10, lambda: ui.find(f"Delete {title}", showing=False))
    check(len(chats()) == count, "undo did not keep it")
    ui.click(f"Delete {title}")
    wait("the delete to be carried out", 25, lambda: len(chats()) == count - 1)
    node = [n for n in ui.nodes() if n.role == "push button" and INVOICES[:30] in n.label and not n.label.startswith("Delete")][0]
    desk.x.click(*node.centre)
    time.sleep(1.0)
    ui.click("Open this chat")
    wait("the chat", 15, lambda: INVOICES in ui.answer())
    return "preview shows questions, stamps and files; search narrows; Undo restores; without Undo the chat is really deleted; Open shows it"


@case("library-remove", "Library: remove a document")
def _(shots):
    ui.nav("Library")
    ui.see("Harbor-Sales-2026.xlsx")
    ui.click("Remove Harbor-Sales-2026.xlsx")
    wait("a native confirmation", 20, lambda: len([1 for n in ui.nodes() if n.role in ("dialog", "alert") and "SHOWING" in n.states]))
    time.sleep(1.5)
    shots(shot("25-remove-confirm"))
    buttons = [n for n in ui.nodes() if n.role == "push button" and n.label in ("Remove", "Remove document", "Delete") and "SHOWING" in n.states]
    check(buttons, "no confirm button: " + ", ".join(n.label for n in ui.nodes() if n.role == "push button")[-300:])
    desk.x.click(*buttons[-1].centre)
    wait("three documents", 30, lambda: api("/v1/documents?limit=10&offset=0")["total"] == 3)
    wait("it to leave the list", 15, lambda: not ui.find(contains="Harbor-Sales-2026.xlsx"))
    shots(shot("26-removed"))
    return "asks first in a native dialog; after confirming, three documents remain"


# ------------------------------------------------------------------------------------------------------------ Gmail
def opened():
    path = product.root / "state/opened"
    lines = path.read_text().split() if path.exists() else []
    return lines[-1] if lines else None


def consent():
    """What the person's browser and Google would do with the address the window opened."""
    url = wait("the sign-in address", 20, opened)
    (product.root / "state/opened").unlink()
    check(url.startswith("https://accounts.google.com/"), f"the window opened {url[:80]}")
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    check(q["scope"].endswith("gmail.readonly") and q["code_challenge_method"] == "S256", f"unexpected sign-in request {q}")
    google["challenge"] = q["code_challenge"]
    return f"{q['redirect_uri']}/?code=good-code&state={q['state']}"


def mail_state():
    return api("/v1/kernel/mail")


@case("gmail-cancel", "Plugins: Gmail connect, then cancel")
def _(shots):
    ui.nav("Plugins")
    ui.see("Read only")
    shots(shot("27-plugins"))
    ui.click("Connect Gmail")
    ui.see("Finish signing in in your browser", 20)
    shots(shot("28-gmail-waiting"))
    back = consent()
    ui.click("Cancel sign-in")
    ui.see("Google’s sign-in page opens", 15)
    time.sleep(1.0)
    try:
        urllib.request.urlopen(back, timeout=5)
    except OSError:
        pass
    time.sleep(2.0)
    check(google["issued"] == 0 and "me@test.example" not in ui.text(), "a cancelled sign-in still connected")
    return "only Google's sign-in address is opened (read-only scope, PKCE); Cancel returns to not connected and a late reply connects nothing"


@case("gmail-connect", "Gmail connected (stand-in Google)")
def _(shots):
    ui.click("Connect Gmail")
    urllib.request.urlopen(consent(), timeout=10).read()
    ui.see("me@test.example", 30)
    ui.see("Read only")
    shots(shot("29-gmail-connected"))
    return "connected account and 'Read only' shown"


@case("gmail-ask", "A question tagged Gmail")
def _(shots):
    fresh()
    ui.click("Add or choose")
    ui.click("Ask Gmail")
    wait("the Gmail tag", 10, lambda: ui.find("Remove Gmail"))
    shots(shot("30-gmail-tag"))
    searched = len(google["searched"])
    answer = ui.ask("Which invoice is due?")
    shots(shot("31-gmail-answer"))
    check(len(google["searched"]) > searched, "Gmail was not searched")
    check("NW-4417" in answer and "From your mail" in answer, f"not answered from mail: {answer[:400]!r}")
    return "tag shown in the box; the question went to mail; answer stamped 'From your mail'"


@case("lock", "What leaves this computer (lock popover)")
def _(shots):
    fresh()
    ui.click(contains="What leaves this computer", role="push button")
    for words in ("Your documents", "Stay here.", "Gmail, connected", "Internet lookup, off"):
        ui.see(words, 10)
    shots(shot("32-lock"))
    ui.key("Escape")
    ui.gone("Internet lookup, off", 10)
    return "lists documents, questions, Gmail and internet lookup; Esc closes"


@case("gmail-disconnect", "Gmail: disconnect asks first and erases mail answers")
def _(shots):
    ui.nav("Plugins")
    if not ui.find("Disconnect…"):
        ui.click("Gmail details")
    ui.click("Disconnect…")
    ui.see("Answers drawn from its mail are erased", 10)
    shots(shot("33-gmail-disconnect-confirm"))
    ui.click("Disconnect")
    wait("disconnected", 30, lambda: google["revoked"])
    ui.see("Google’s sign-in page opens", 20)
    ui.nav("Past work")
    ui.see("Which invoice is due?", 15)
    node = [n for n in ui.nodes() if n.role == "push button" and "Which invoice" in n.label and not n.label.startswith("Delete")][0]
    desk.x.click(*node.centre)
    time.sleep(1.0)
    ui.click("Open this chat")
    time.sleep(2.0)
    shots(shot("34-gmail-answer-erased"))
    check("NW-4417" not in ui.answer(), "the mail answer is still on screen after disconnecting")
    return "names the consequence, revokes at the stand-in, and the earlier mail answer is gone"


@case("settings", "Settings pages")
def _(shots):
    ui.nav("Settings")
    for i, (section, words) in enumerate((("General", "Text size"), ("Voice & audio", "Listening"), ("Privacy & data", "What leaves this computer"),
                                          ("Model", "Advanced"), ("About", "Geist"))):
        ui.click(section)
        ui.see(words, 30)
        time.sleep(1.0)
        shots(shot(f"35-settings-{i}"))
    return "General, Voice & audio, Privacy & data, Model and About each open with their content"


@case("mic", "Microphone-on indicator (a stand-in voice program writes its state; no audio)")
def _(shots):
    run = desk.run_dir / "docket"
    run.mkdir(exist_ok=True)
    state, control = run / "voice-state.json", run / "voice-control"
    control.write_text("")
    import threading
    now = {"state": "activated", "mode": "continuous"}
    stop = threading.Event()

    def publish():
        while not stop.is_set():
            temp = state.with_suffix(".tmp")
            temp.write_text(json.dumps(dict(now, version=1, continuous_remaining_s=90, capture=True, pid=os.getpid(), updated_ms=int(time.time() * 1000))))
            temp.rename(state)
            stop.wait(0.3)
    thread = threading.Thread(target=publish, daemon=True)
    thread.start()
    try:
        ui.nav("Desk")
        ui.see("Mic on", 20)
        shots(shot("36-mic-on"))
        for page in ("Past work", "Library", "Plugins", "Settings"):
            ui.nav(page)
            check(ui.find(contains="Mic on"), f"no 'Mic on' on {page}")
        chip = wait("the chip", 10, lambda: next((n for n in ui.nodes() if n.role in ("push button", "toggle button") and "Mic on" in n.label and n.rect[1] < 90), None))
        desk.x.click(*chip.centre)
        wait("the mute command", 10, lambda: "m" in control.read_text().splitlines())
    finally:
        stop.set()
        thread.join(2)
    ui.nav("Desk")
    wait("the indicator to go", 20, lambda: not ui.find(contains="Mic on"))
    state.unlink(missing_ok=True)
    control.unlink(missing_ok=True)
    return "'Mic on' is in the top bar on every page and one press sends mute; it goes when the voice program stops reporting. Real microphone not tested"


# ------------------------------------------------------------------------------------------------------------ keyboard
def tab_to(predicate, what, limit=60, back=False):
    seen = []
    for _i in range(limit):
        ui.key("Tab", *(("Shift_L",) if back else ()))
        node = ui.focused()
        if node is None:
            continue
        seen.append(node.label[:30])
        if predicate(node):
            return node
    raise S.Fail(f"Tab never reached {what}; visited {seen[-25:]}")


def ring_visible(node, before):
    from PIL import ImageChops
    x, y, w, h = node.rect
    box = (max(x - 8, 0), max(y - 8, 0), x + w + 8, y + h + 8)
    changed = ImageChops.difference(before.crop(box), desk.pixels().crop(box)).convert("L").point(lambda v: 255 if v > 30 else 0)
    return sum(changed.histogram()[255:]) >= 40


@case("keyboard", "Keyboard only: ask, open the source, past work, new chat, remind and approve, settings")
def _(shots):
    fresh()
    time.sleep(1.0)
    check(ui.focused() is not None and ui.focused().role == "entry", "a new chat does not leave the keyboard in the ask box")
    ui.type(INVOICES)
    ui.key("Return")
    wait("the answer", 60, lambda: "Found in your file" in ui.answer())
    time.sleep(1.5)
    base = desk.pixels()
    node = tab_to(lambda n: n.label == "Open the source", "Open the source")
    check(ring_visible(node, base), "no visible focus on Open the source")
    shots(shot("37-keyboard-focus"))
    ui.key("Return")
    ui.see("Either party may end", 20)
    ui.key("Escape")
    time.sleep(1.0)
    ui.key("k", "Control_L")
    wait("past work", 15, lambda: ui.find("Search your chats: titles and what was said"))
    node = tab_to(lambda n: n.label.startswith("Delete "), "a delete button")
    ui.key("n", "Control_L")
    wait("a new chat", 15, lambda: ui.find("Ask about your documents") and ui.find("Ask Kivon", role="entry"))
    time.sleep(1.0)
    ui.type("Remind me to lock the door in 5 hours")
    ui.key("Return")
    wait("the card", 30, lambda: ui.find("Approve…"))
    time.sleep(1.5)
    base = desk.pixels()
    node = tab_to(lambda n: n.label == "Approve…", "Approve…")
    check(ring_visible(node, base), "no visible focus on Approve…")
    before = len(jobs())
    ui.key("Return")
    wait("the native confirmation", 20, dialog_open)
    focus_dialog()
    time.sleep(2.0)
    ui.key("Return")
    time.sleep(1.5)
    check(len(jobs()) == before, "Return straight away approved it: the dialog's default must not be Approve")
    if not dialog_open():
        time.sleep(2.5)
        tab_to(lambda n: n.label == "Approve…", "Approve… again")
        ui.key("Return")
        wait("the native confirmation", 20, dialog_open)
        focus_dialog()
        time.sleep(2.0)
    tab_to(lambda n: n.label == "Approve", "the dialog's Approve", 10)
    ui.key("space")
    wait("the reminder", 15, lambda: len(jobs()) > before)
    time.sleep(1.0)
    ui.key("comma", "Control_L")
    ui.see("Text size", 15)
    base = desk.pixels()
    node = tab_to(lambda n: n.label == "About", "the About section")
    check(ring_visible(node, base), "no visible focus on a settings section")
    ui.key("Return")
    ui.see("Geist", 10)
    ui.key("Escape")
    wait("the desk", 10, lambda: ui.find("Ask Kivon", role="entry"))
    return "all done with keys only; focus visibly changes; Return on the freshly opened confirmation does not approve"


# ------------------------------------------------------------------------------------------------- 800x600, not ready, down
@case("small", "800x600: every page opens and its main control can be reached")
def _(shots):
    product.resize(800, 600)
    try:
        width, height = ui.size()
        check((width, height) == (800, 600), f"the window is {width}x{height}")
        for page, control in (("Desk", "Ask Kivon"), ("Past work", "Search your chats: titles and what was said"), ("Library", "Add files"),
                              ("Plugins", "Connect Gmail"), ("Activity", None), ("Settings", "Sounds")):
            ui.nav(page)
            time.sleep(0.8)
            shots(shot(f"38-small-{page.split()[0].lower()}"))
            if control:
                node = ui.get(control, seconds=10)
                x, y = node.centre
                check(0 < x < 800 and 0 < y < 600, f"{control!r} on {page} is off screen at {x},{y}")
        for tab in ("Desk", "Past work", "Library", "Plugins", "Settings"):
            node = ui.get(tab, seconds=5)
            check(node.rect[0] + node.rect[2] <= 800, f"tab {tab} is cut off")
    finally:
        product.resize(S.W, S.H)
    return "all tabs visible and each page's main control on screen (clipping and sideways scrolling are measured under 'measure-800')"


@case("model-not-ready", "Model not ready")
def _(shots):
    model.installed = [standin.EMBED_MODEL]
    try:
        reopen()
        ui.see("is not installed", 40)
        shots(shot("39-model-not-ready"))
        check(ui.find("Check again"), "no way to check again")
    finally:
        model.installed = [standin.GEN_MODEL, standin.EMBED_MODEL]
    ui.click("Check again")
    ui.gone("is not installed", 30)
    return "says which model is missing and how to get it; Check again clears it once installed"


@case("service-down", "Service stopped while the window is open")
def _(shots):
    product.stop_daemon()
    if not desk.x.windows(S.WINDOW):
        desk.spawn("window-alone", [str(product.window_binary)], product.env)
        product.window = wait("the window", 30, lambda: desk.x.windows(S.WINDOW))[0][0]
        product.resize(S.W, S.H)
    ui.see("Kivon is not running", 60)
    time.sleep(1.0)
    shots(shot("40-service-down"))
    return "the window says Kivon is not running and how to start it"


product.stop()

# ------------------------------------------------------------------------------------------------------------ measured
MEASURED = {}


def measure():
    node = wait("the probe", 15, lambda: next((n for n in ui.nodes() if (n.text or n.name).startswith("QA-PROBE ")), None))
    time.sleep(1.2)
    node = next(n for n in ui.nodes() if (n.text or n.name).startswith("QA-PROBE "))
    return json.loads((node.text if node.text.startswith("QA-PROBE ") else node.name)[9:])


product = S.Product(desk, "main", paths, window="kivon-shots", extra={"KIVON_SCRIPT": str(HERE / "probe.js")})


def pages(label):
    """Visit every page and measure it."""
    def at(name):
        MEASURED[f"{name}@{label}"] = measure()

    def open_chat(question):
        ui.nav("Past work")
        ui.click("Search your chats: titles and what was said", role="entry")
        ui.key("a", "Control_L")
        ui.key("BackSpace")
        ui.type(question[:25])  # the list is long: searching brings the chat into view
        time.sleep(1.5)
        # Another chat may have started with the same words and gone on: the one wanted holds this question alone.
        node = wait("the chat's row", 15, lambda: next((n for n in ui.nodes() if n.role == "push button" and question[:25] in n.label
                                                         and " 1 question " in n.label and not n.label.startswith("Delete")), None))
        desk.x.click(*node.centre)
        time.sleep(1.0)
        if ui.find("Open this chat"):
            ui.click("Open this chat")
        time.sleep(2.0)
        check(question in ui.answer(), f"the chat did not open: {ui.answer()[:200]!r}")

    for name, question in (("answer", INVOICES), ("unverified", WORKED), ("calculation", ROWS), ("not-found", ABSENT)):
        try:
            product.resize(S.W, S.H)
            open_chat(question)
            if label == "800x600":
                product.resize(800, 600)
                time.sleep(1.5)
            at(name)
            shot(f"41-{name}-{label}")
        except Exception as error:
            MEASURED[f"{name}@{label}"] = {"error": str(error)[:200]}
    if label == "800x600":
        product.resize(800, 600)
    fresh()
    at("home")
    for page in ("Past work", "Library", "Plugins", "Activity", "Settings"):
        ui.nav(page)
        at(page)
    ui.click("Privacy & data")
    at("privacy")
    ui.click("Model")
    time.sleep(3)
    at("model")
    ui.nav("Plugins")
    ui.click("Gmail details")
    at("gmail")
    ui.click("Plugins") if False else None


def problems(key, width):
    found = [f"{name}: {x}" for name, m in MEASURED.items() if name.endswith(width) for x in (m.get(key) or [])]
    found += [f"{name}: {m['error']}" for name, m in MEASURED.items() if name.endswith(width) and "error" in m]
    return found


@case("measure", "Every page measured at 1440x900 and 800x600")
def _(shots):
    product.start()
    ui.see("Ask", 30)
    pages("1440x900")
    product.resize(800, 600)
    pages("800x600")
    product.resize(S.W, S.H)
    (work / "logs/measured.json").write_text(json.dumps(MEASURED, indent=1))
    ok = sum("error" not in m for m in MEASURED.values())
    check(ok == len(MEASURED), f"only {ok} of {len(MEASURED)} states measured: " + "; ".join(problems("none", ""))[:400])
    return f"{ok} page states measured (details in logs/measured.json)"


@case("contrast", "Text contrast (4.5:1, large text 3:1), computed from the page's own colours")
def _(shots):
    check(MEASURED, "nothing was measured")
    low = problems("low", "")
    count = sum(m.get("checked", 0) for m in MEASURED.values())
    worst = min(m.get("worst", 99) for m in MEASURED.values())
    check(not low, f"{len(low)} below the limit: " + "; ".join(sorted(set(x.split(': ', 1)[1] for x in low)))[:600])
    return f"{count} pieces of text checked across the pages; lowest ratio {worst}:1. Disabled text exempt; pictures and the source page image not measured"


@case("measure-800", "800x600: nothing unreachable, no sideways scrolling")
def _(shots):
    check(MEASURED, "nothing was measured")
    found = problems("reach", "800x600")
    shots("shots/41-answer-800x600.png")
    check(not found, "; ".join(found)[:700])
    return "on every measured page all controls are inside the window or in a scrolling area"


@case("thread", "Evidence thread: drawn for a found answer only")
def _(shots):
    a = MEASURED.get("answer@1440x900") or {}
    check(a.get("thread", 0) >= 1 and a.get("marks", 0) >= 1, f"found answer: thread {a.get('thread')}, highlights {a.get('marks')}")
    for name in ("unverified", "not-found", "calculation"):
        m = MEASURED.get(f"{name}@1440x900") or {}
        check("error" not in m and m.get("thread") == 0, f"{name}: thread {m.get('thread')} {m.get('error', '')}")
    shots("shots/41-answer-1440x900.png")
    return "one highlighted sentence and a thread for the found answer; no thread for unverified, not found or calculated"


def measure_now():
    node = next((n for n in ui.nodes() if (n.text or n.name).startswith("QA-PROBE ")), None)
    if not node:
        return None
    return json.loads((node.text if node.text.startswith("QA-PROBE ") else node.name)[9:])["focus"]


@case("focus", "Focus ring contrast (3:1) while tabbing")
def _(shots):
    seen, weak = {}, []
    fresh()
    for page in ("Desk", "Past work", "Library", "Plugins", "Settings"):
        ui.nav(page)
        for _i in range(14):
            ui.key("Tab")
            time.sleep(0.6)
            f = measure_now()
            if f and f["name"] not in seen:
                seen[f["name"]] = f
                if not f["ring"] or f["ratio"] < 3:
                    weak.append(f"{f['name']!r} on {page}: {f['ring']} {f['ratio']}")
    (work / "logs/focus.json").write_text(json.dumps(seen, indent=1))
    check(len(seen) > 20, f"only {len(seen)} controls were focused")
    check(not weak, f"{len(weak)} of {len(seen)}: " + "; ".join(weak)[:600])
    return f"{len(seen)} controls focused by Tab, every ring at least {min(f['ratio'] for f in seen.values())}:1 against what is behind it"


@case("reduced-motion", "Reduced motion follows the computer's setting")
def _(shots):
    product.stop_window()
    conf = product.root / "config/gtk-3.0"
    conf.mkdir(parents=True, exist_ok=True)
    (conf / "settings.ini").write_text("[Settings]\ngtk-enable-animations=false\n")
    product.open_window()
    ui.see("Desk", 30)
    time.sleep(2)
    fresh()
    m = measure()
    check(m["reduced"] and m["moving"] == 0, f"reduced={m['reduced']}, running animations={m['moving']}")
    ui.write("Slowly now: when are invoices payable to Millstone Flour?")
    ui.key("Return")
    time.sleep(1.5)
    m = measure()
    shots(shot("42-reduced-motion"))
    check(m["moving"] == 0, f"{m['moving']} animations running while answering")
    ui.nav("Settings")
    ui.see("Your computer asks for less motion", 10)
    return "with animations off in the desktop settings the window runs none, idle or answering, and Settings says why"


@case("screen-reader", "Screen reader")
def _(shots):
    raise NotTested("the accessibility tree is what drives these tests, but no screen reader was run and nobody listened")


@case("real", "Real model, real Google account, real microphone, real people")
def _(shots):
    raise NotTested("outside this test by design")


product.stop()
desk.close()
sys.exit(1 if any(r["result"] == "FAIL" for r in RESULTS) else 0)
