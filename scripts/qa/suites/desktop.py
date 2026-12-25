"""make qa-desktop: the Renaissance window (frontend, docket-kivon) against the real docketd and the real document worker.

Model replies are SCRIPTED (scripts/qa/desktop/model_server.py); document import, embeddings, retrieval, citations, the
service, the launcher and the window are real. Input is XTEST on a private X display; the screen is read through AT-SPI and
pixels. The layout audit uses the `shots` build of the same window (test hook that injects audit.js). The egui fallback is
covered briefly.

Environment: QA_DESKTOP_SKIP_BUILD=1 reuses the binaries; QA_DESKTOP_TARGET sets the cargo target folder.
"""
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import time
import traceback

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent / "desktop")]
if __name__ == "__main__" and (sys.prefix != "/usr" or not sys.executable.startswith("/usr/bin/")):
    os.execv("/usr/bin/python3", ["/usr/bin/python3", *sys.argv])  # gi, Atspi and PIL live in the system Python

import qalib  # noqa: E402
import env as E  # noqa: E402
import model_server  # noqa: E402

APP = "docket-kivon"
SIZES = [(1440, 900), (1200, 800), (1100, 760), (900, 700), (640, 520)]
Q1 = "When are invoices payable to Millstone Flour?"
Q1_FIGURE = "21 days"
FOLLOW = "and the written notice?"
UNANSWERABLE = "What is the monthly zeppelin hangar rent?"
SLOW = "Slowly now: when are invoices payable to Millstone Flour?"
BASELINES = HERE.parent / "desktop" / "baselines"

suite = qalib.Suite("desktop")
SHOTS = suite.dir / "screenshots"
RESULTS = {}


def record(case_id, title, status, detail="", evidence="scripted-model", artifacts=(), started=None):
    RESULTS[case_id] = status
    suite.case(case_id, title, status, evidence, detail[:900], round(time.time() - started, 2) if started else None, artifacts)
    print(f"  {status:7} {case_id}: {detail[:200]}", flush=True)


class Fail(AssertionError):
    pass


def check(condition, message):
    if not condition:
        raise Fail(message)


class Session:
    """One disposable desktop with the product running in it."""

    def __init__(self, tag, window="kivon", extra=None, provider_file=False, documents=True):
        import x11
        import ax
        self.tag = tag
        # Embeddings run on the GPU: wait for it here, not inside a product request that has its own time limit.
        self.gpu = qalib.gpu_lock()
        self.gpu.__enter__()
        self.d = E.Desktop(suite.dir / "logs" / tag)
        try:
            self.d.open_display()
            # Screenshots are compared between runs: no animation (the page follows the system's reduced-motion setting).
            gtk = self.d.root / "config/gtk-3.0"
            gtk.mkdir(parents=True, exist_ok=True)
            (gtk / "settings.ini").write_text("[Settings]\ngtk-enable-animations=false\n")
            self.model = model_server.State(self.d.logs / "model.log")
            self.server = model_server.serve(self.model)
            self.window_kind, self.extra, self.provider_file = window, extra, provider_file
            self.x = x11.Display(self.d.display)
            self.app = ax.App(APP)
            self.boot()
            if documents:
                t = time.time()
                result = self.d.import_documents([E.ROOT / "scripts/alpha/sample-docs"])
                check(result.returncode == 0, f"import failed: {result.stdout[-300:]} {result.stderr[-300:]}")
                self.import_output, self.import_seconds = (result.stdout + result.stderr).strip(), time.time() - t
        except BaseException:
            self.close()
            raise

    def boot(self, size=(1440, 900)):
        extra = dict(self.extra or {})
        if self.provider_file:
            # The endpoint comes only from the saved provider file, as after `docket-provider set-endpoint`.
            conf = self.d.root / "config/docket"
            conf.mkdir(parents=True, exist_ok=True)
            if not (conf / "provider.env").exists():  # a later boot keeps what the window saved
                (conf / "provider.env").write_text(f"OLLAMA_HOST=http://127.0.0.1:{self.server.server_port}\n")
            env = self.d.product_env(self.server.server_port, extra)
            env.pop("OLLAMA_HOST")
            prefix = self.d.prefix(self.window_kind)
            self.d.launcher = self.d._spawn("launcher", [str(prefix / "bin/docket-desktop")], env=env)
        else:
            self.d.start(self.window_kind, self.server.server_port, extra)
        t = time.time()
        self.window = E.wait("the window", 90, lambda: self.x.windows("Docket"))[0][0]
        self.x.place(self.window, *size)
        self.app.wait("connected window", 60, contains="ON-DEVICE")
        self.ready_seconds = time.time() - t

    def close(self):
        if hasattr(self, "server"):
            self.server.shutdown()
        try:
            self.d.close()
        finally:
            if self.gpu:
                self.gpu.__exit__(None, None, None)
                self.gpu = None

    # --- input
    def click(self, node):
        x, y = node.centre
        width, height = self.x.windows("Docket")[0][1:]
        if not (0 <= x < width and 0 <= y < height):  # in a scrolled column: bring it into view, as a wheel would
            import ax
            node.obj.get_component_iface().scroll_to(ax.Atspi.ScrollType.ANYWHERE)
            time.sleep(0.6)
            node = next(n for n in self.app.nodes() if n.role == node.role and n.label == node.label)
        check("SHOWING" in node.states, f"{node.label!r} is not showing")
        self.x.click(*node.centre)

    def button(self, label, seconds=15):
        return self.app.wait(f"button {label!r}", seconds, label=label)

    def press(self, label):
        self.click(self.button(label))
        time.sleep(0.6)

    def entry(self):
        return self.app.wait("composer", 15, role="entry", label="Ask Kivon") if False else \
            self.app.wait("composer", 15, role="entry")

    def type_question(self, text):
        self.click(self.entry())
        self.x.key("a", ("Control_L",))
        self.x.key("BackSpace")
        self.x.type(text)

    def ask(self, text, wait=True):
        before = len(self.articles())
        self.type_question(text)
        self.x.key("Return")
        E.wait("the question on screen", 20, lambda: len(self.articles()) > before or self.find(text))
        if wait:
            return self.finished()

    def finished(self, seconds=600):  # embeddings wait for the shared GPU lock
        time.sleep(0.8)
        E.wait("the turn to finish", seconds, lambda: not self.find("Working on your request."))
        time.sleep(1.2)
        return self.articles()[-1] if self.articles() else ""

    # --- reading
    def find(self, contains):
        return self.app.find(contains=contains)

    def articles(self):
        nodes, out = self.app.nodes(), []
        for i, n in enumerate(nodes):
            if n.role != "article":
                continue
            inside = []
            for m in nodes[i + 1:]:
                if m.depth <= n.depth:
                    break
                if m.label:
                    inside.append(m.label)
            out.append("\n".join(inside))
        return out

    def status_line(self):
        hits = [n.label for n in self.app.nodes() if n.role == "status bar" and n.label]
        return " | ".join(hits)

    def shot(self, name):
        SHOTS.mkdir(parents=True, exist_ok=True)
        time.sleep(0.4)
        size = self.x.windows("Docket")
        image = self.d.shot(None)
        if size:
            image = image.crop((0, 0, size[0][1], size[0][2]))
        path = SHOTS / f"{name}.png"
        image.convert("P", palette=1, colors=256).save(path, optimize=True)
        return path

    def resize(self, width, height):
        self.x.place(self.window, width, height)
        time.sleep(1.2)


def step(session, case_id, title, fn, evidence="scripted-model"):
    t = time.time()
    try:
        detail, artifacts = fn()
        record(case_id, title, "PASS", detail, evidence, artifacts, t)
    except Exception as error:  # a failed step is a result, not the end of the suite
        artifacts = []
        try:
            artifacts = [session.shot(f"FAIL-{case_id}")]
        except Exception:
            pass
        detail = str(error) if isinstance(error, (Fail, TimeoutError)) else traceback.format_exc()[-700:]
        record(case_id, title, "FAIL", detail, evidence, artifacts, t)


def blankness(path):
    from PIL import Image
    image = Image.open(path).convert("RGB")
    colours = image.getcolors(image.width * image.height)
    return max(c for c, _ in colours) / (image.width * image.height), len(colours)


def geometry(session, width, height):
    """Controls of the accessibility tree that lie outside the window or sit on top of each other."""
    problems, controls = [], []
    for n in session.app.nodes():
        if n.role in ("push button", "toggle button", "entry", "combo box") and "SHOWING" in n.states:
            x, y, w, h = n.rect
            if w < 8 or h < 8:
                continue
            controls.append(n)
            if x + w > width + 1 or x < -1:
                # Inside a scrolled drawer a control may be below the fold; sideways it never may.
                problems.append(f"{n.label!r} spans x {x}..{x + w} of {width}")
    return problems, len(controls)


# ---------------------------------------------------------------------------------------------- the Renaissance window
def renaissance():
    s = Session("main")
    try:
        def startup():
            shot = s.shot("home-1440x900")
            share, colours = blankness(shot)
            check(share < 0.98 and colours > 20, f"the window looks blank ({share:.0%} one colour)")
            s.press("Type a request")  # the text box is behind this button, and stays open once opened
            for label in ("New conversation", "Library", "Activity", "Settings", "Show documents", "Send request",
                          "Stop response", "Type a request", "Earlier conversations"):
                check(s.app.find(label=label), f"missing control {label!r}")
            suite.metric("window ready after launcher start", round(s.ready_seconds, 2), "s", "cold")
            return f"window up and connected {s.ready_seconds:.1f}s after it appeared; all primary controls present", [shot]
        step(s, "kivon.startup", "Application start-up through the packaged launcher", startup)

        def imported():
            check("documents: 4" in s.import_output, s.import_output)
            suite.metric("import of 4 sample documents", round(s.import_seconds, 2), "s", "cold")
            s.press("Library")
            s.app.wait_text("Staff-Handbook.pdf", 20)
            text = s.app.text()
            for name in ("Harbor-Menu-Prices.csv", "Harbor-Sales-2026.xlsx", "Supplier-Agreement.docx", "Staff-Handbook.pdf"):
                check(name in text, f"{name} not listed")
            shot = s.shot("library-1440x900")
            return f"imported by the service's client ({s.import_output}) with real parsing and embeddings; Library lists all 4", [shot]
        step(s, "kivon.import", "Document import and library listing (import via the service client, not the window)", imported)

        def navigation():
            shots = []
            for button, marker in (("Activity", "WAITING FOR YOU"), ("Settings", "Connected to the assistant"), ("Library", "Staff-Handbook.pdf")):
                s.press(button)
                s.app.wait_text(marker, 15)
                shots.append(s.shot(f"panel-{button.lower()}-1440x900"))
                s.press("Close panel")
                check(not s.app.find(label="Close panel") or "SHOWING" not in s.app.find(label="Close panel").states
                      or marker not in s.app.text(), f"{button} panel did not close")
            s.press("Earlier conversations")
            s.app.wait_text("Saved on this computer", 15)
            shots.append(s.shot("panel-history-empty-1440x900"))
            s.x.key("Escape")
            time.sleep(0.6)
            check("Saved on this computer" not in s.app.text(), "Escape did not close the history panel")
            s.press("Settings")
            s.app.wait_text("Connected to the assistant", 15)
            s.press("Close panel")
            return "Library, Activity, Settings, history open and close (button and Esc); Settings says Connected to the assistant", shots
        step(s, "kivon.navigation", "Navigation between panels; runtime shows connected", navigation)

        def cited():
            article = s.ask(Q1)
            check(Q1_FIGURE in article, f"answer lacks the retrieved figure: {article!r}")
            check("Supplier-Agreement.docx" in article, f"no citation to the agreement: {article!r}")
            shot = s.shot("answer-cited-1440x900")
            return "question typed with XTEST; real retrieval; answer shows the passage line and a citation button", [shot]
        step(s, "kivon.ask", "Chat input and a cited answer", cited)

        def evidence():
            buttons = [n for n in s.app.nodes() if n.role == "push button" and n.label == "Supplier-Agreement.docx"]
            check(buttons, "no citation button")
            s.click(buttons[-1])
            s.app.wait_text("Back to conversation", 20)
            text = s.app.wait_text("Either party may end", 20)
            check(Q1_FIGURE in text, "cited passage lacks the figure")
            check("##" not in text, "the inspector shows raw Markdown heading markers")
            check("Harbor Lane Bakery: Supplier Agreement" in text, "the heading words were lost")
            shot = s.shot("evidence-1440x900")
            s.x.key("Escape")
            time.sleep(0.8)
            check("Back to conversation" not in s.app.text(), "Escape did not close the inspector")
            s.click([n for n in s.app.nodes() if n.label == "Supplier-Agreement.docx" and n.role == "push button"][-1])
            s.app.wait_text("Back to conversation", 20)
            s.press("Back to conversation")
            s.app.wait_text(Q1, 10)
            return "citation opens the stored passage with its neighbours; Esc closes; Back returns to the conversation", [shot]
        step(s, "kivon.evidence", "Citation navigation and evidence presentation", evidence)

        def followup():
            article = s.ask(FOLLOW)
            check(len(s.articles()) == 2, f"expected two turns on screen, got {len(s.articles())}")
            check("45 days" in article, f"follow-up answer: {article!r}")
            return ("second turn in the same conversation; the standalone wording of the follow-up is the stand-in's, "
                    "so follow-up understanding by a model is not tested"), [s.shot("followup-1440x900")]
        step(s, "kivon.followup", "Follow-up question stays in the conversation", followup)

        def unanswerable():
            article = s.ask(UNANSWERABLE)
            check("Not answered" in article or "Not done" in article, f"no refusal status: {article!r}")
            check(not any(ch.isdigit() for ch in article.replace(UNANSWERABLE, "")), f"a figure appears in a refusal: {article!r}")
            RESULTS["status.first"] = [a.split("\n")[-1] for a in s.articles()]
            return "shows: " + article.split("\n")[-1], [s.shot("insufficient-1440x900")]
        step(s, "kivon.insufficient", "Unanswerable question shows a not-answered status and no figure", unanswerable)

        def cancel():
            s.ask(SLOW, wait=False)
            t = time.time()
            s.app.wait("progress stage", 20, contains="Retrieving passages") if False else None
            E.wait("a progress stage", 20, lambda: any(w in s.app.text() for w in
                   ("Retrieving passages", "Reading documents", "Working out what was asked", "Writing the answer", "Accepted")))
            stages = [w for w in ("Accepted", "Working out what was asked", "Reading documents", "Retrieving passages",
                                  "Writing the answer") if w in s.app.text()]
            RESULTS["stages"] = stages
            working = s.shot("working-1440x900")
            stop = s.button("Stop response")
            check("ENABLED" in stop.states or "SENSITIVE" in stop.states, "Stop is not enabled during work")
            s.click(stop)
            pressed = time.time()
            s.app.wait_text("Cancelled.", 10)
            took = time.time() - pressed
            suite.metric("stop pressed to Cancelled shown", round(took, 2), "s", "warm")
            check(took < 5, f"stop took {took:.1f}s")
            stopped = s.shot("cancelled-1440x900")
            article = s.ask(Q1)
            check(Q1_FIGURE in article, f"input not usable after Stop: {article!r}")
            return f"progress stages seen: {stages}; Stop shows Cancelled in {took:.1f}s; next question answered", [working, stopped]
        step(s, "kivon.cancel", "Progress lines, Stop, and the input usable again", cancel)
        record("kivon.token-streaming", "Partial answer text streaming", "SKIP",
               "The kernel path sends lifecycle stages only, no token stream; there is nothing to observe.", "static")

        def recovery():
            s.model.fail = True
            try:
                article = s.ask("How long is the notice period in the supplier agreement?")
                check("Failed" in article or "Not completed" in article, f"no failure status: {article!r}")
                failed = s.shot("model-failure-1440x900")
            finally:
                s.model.fail = False
            article = s.ask(Q1)
            check(Q1_FIGURE in article, f"did not recover: {article!r}")
            return "a refused model request shows a failure status; the next question is answered", [failed]
        step(s, "kivon.error-recovery", "Model server error and recovery", recovery)

        def conversations():
            first = [a.split("\n")[-1] for a in s.articles()]
            count = len(s.articles())
            s.press("New conversation")
            time.sleep(1)
            check(len(s.articles()) == 0, "new conversation is not empty")
            article = s.ask("What time does the bakery open?")
            check(len(s.articles()) == 1, "new conversation has other turns")
            s.press("Close panel")
            s.press("Earlier conversations")
            s.app.wait_text(f"{count} turns", 15)
            history = s.shot("history-1440x900")
            row = [n for n in s.app.nodes() if n.role == "push button" and Q1[:30] in n.label]
            check(row, "first conversation not listed by its title")
            s.click(row[0])
            E.wait("the first conversation", 20, lambda: len(s.articles()) == count)
            again = [a.split("\n")[-1] for a in s.articles()]
            check(again == first, f"status headings changed on reload: {first} -> {again}")
            return f"new conversation isolated; history lists both; reopening restores {count} turns with the same status lines", [history, s.shot("reloaded-1440x900")]
        step(s, "kivon.conversations", "Conversation switching and reload keeps status headings", conversations)

        def restart_keeps():
            count = len(s.articles())
            s.press("Settings")
            combo = s.app.wait("animation select", 10, role="combo box")
            combo.obj.get_component_iface().grab_focus()
            time.sleep(0.5)
            s.x.type("Reduced")  # type-ahead on the focused, closed select (Return would open its popup)
            E.wait("the choice to apply", 10, lambda: "Reduced motion" in s.app.find(role="combo box").label)
            before = s.shot("settings-reduced-1440x900")
            s.x.close(s.window)
            s.d.launcher.wait(30)
            E.wait("everything to stop", 15, lambda: not s.d.survivors())
            s.boot()
            s.app.wait_text(Q1, 30) if s.find(Q1) else None
            s.press("Settings")
            s.app.wait_text("Connected to the assistant", 15)
            after = s.shot("settings-after-restart-1440x900")
            shown = s.app.wait("animation select", 10, role="combo box").label
            check("Reduced motion" in shown, f"after restart the animation setting shows {shown!r}")
            return "the chosen animation setting survives a restart", [before, after]
        step(s, "kivon.settings-persist", "Settings persist across restart", restart_keeps)

        def history_restart():
            if not s.x.windows("Docket"):
                s.boot()
            s.press("Close panel") if s.app.find(label="Close panel") else None
            s.press("Earlier conversations")
            s.app.wait_text(Q1[:30], 20)
            return "conversations are listed after closing the window and starting again", [s.shot("history-after-restart-1440x900")]
        step(s, "kivon.restart-history", "Conversations survive restart", history_restart)

        sizes(s)
        keyboard(s)
        step(s, "kivon.import-in-window", "Adding a document from the window through the native file chooser",
             lambda: import_in_window(s))
        step(s, "kivon.readiness", "Model readiness from `docket models list --json` shown in Settings",
             lambda: readiness(s), "deterministic")
        step(s, "kivon.voice-indicators", "Listening-mode controls and state indicator (the voice program is a stand-in)",
             lambda: voice_indicators(s), "deterministic")
        step(s, "kivon.shutdown-close", "Closing the window leaves no service, worker or window", lambda: shutdown(s, "close"))
    finally:
        s.close()


def close_panel(s):
    if s.app.find(label="Close panel"):
        s.press("Close panel")


def import_in_window(s):
    folder = s.d.root / "new-documents"
    folder.mkdir(exist_ok=True)
    file = folder / "Delivery-Rota.txt"
    file.write_text("Delivery rota. The flour van arrives on Tuesdays at seven.\n")
    close_panel(s)
    s.press("Library")
    s.press("Add documents")
    E.wait("the file chooser", 20, lambda: s.x.windows("Docket: add documents"))
    chooser = s.x.windows("Docket: add documents")[0][0]
    s.x.place(chooser, 900, 650)
    time.sleep(1)
    s.x.type(str(file))  # "/" opens the chooser's location line
    time.sleep(1)
    s.x.key("Return")
    E.wait("the chooser to close", 20, lambda: not s.x.windows("Docket: add documents"))
    s.x.place(s.window, 1440, 900)
    s.app.wait_text("Added.", 180)
    E.wait("the new document in the list", 30, lambda: s.app.text().count("Delivery-Rota.txt") >= 1)
    status, body = s.d.http("GET", "/v1/documents?limit=200&offset=0")
    check(status == 200 and "Delivery-Rota.txt" in body, f"the service does not list it: {status} {body[:200]}")
    shot = s.shot("import-added-1440x900")
    close_panel(s)
    return "Add documents opened the native chooser; the typed file was imported by the real service and listed", [shot]


def readiness(s):
    close_panel(s)
    s.press("Settings")
    s.app.wait_text("MODELS AND ENGINES", 15)
    s.app.wait_text("Voice conversation", 90)
    text = s.app.text()
    for title in ("Import PDFs that carry their own text", "Import scanned PDFs (OCR)", "Answer questions (model server)"):
        check(title in text, f"feature not shown: {title}")
    check("could not be run" not in text, "the model check failed to run")
    shot = s.shot("readiness-1440x900")
    close_panel(s)
    return "the four features of the real command are listed with their status in this scratch install", [shot]


def voice_indicators(s):
    import threading
    run = pathlib.Path(s.d.base_env()["XDG_RUNTIME_DIR"]) / "docket"
    run.mkdir(parents=True, exist_ok=True)
    state, control = run / "voice-state.json", run / "voice-control"
    check(s.app.find(label="Voice, unavailable"), "without a voice program the microphone button must be unavailable")
    control.write_text("")
    now = {"state": "standby", "mode": "wake"}
    stop = threading.Event()

    def publish():
        while not stop.is_set():
            temporary = state.with_suffix(".tmp")
            temporary.write_text(json.dumps(dict(now, version=1, continuous_remaining_s=90 if now["mode"] == "continuous" else None,
                                                 pid=os.getpid(), updated_ms=int(time.time() * 1000))))
            temporary.rename(state)
            stop.wait(0.3)

    thread = threading.Thread(target=publish, daemon=True)
    thread.start()
    try:
        s.app.wait_text("Voice on · Waiting for the wake phrase", 20)
        s.press("Turn the microphone off")
        E.wait("the mute command", 10, lambda: "mode off" in control.read_text().splitlines())
        s.press("Settings")
        s.app.wait_text("VOICE LISTENING", 15)
        s.press("Continuous (2 minutes)")
        E.wait("the continuous command", 10, lambda: "mode continuous" in control.read_text().splitlines())
        now.update(state="activated", mode="continuous")
        s.app.wait_text("90s left", 15)
        s.app.wait_text("is being taken as a request", 15)
        shot = s.shot("voice-continuous-1440x900")
        close_panel(s)
    finally:
        stop.set()
        thread.join(2)
    s.app.wait_text("Voice not connected · Microphone off", 20)  # a state file that stops being written is stale
    state.unlink(missing_ok=True)
    control.unlink(missing_ok=True)
    return ("unavailable without a voice program; state shown; microphone and mode buttons append the documented commands; "
            "continuous mode is indicated; a stale file reads as off. No voice program, audio or microphone was involved"), [shot]


def open_evidence(s):
    s.press("Close panel") if s.app.find(label="Close panel") else None
    s.press("New conversation")
    s.ask(Q1)
    s.click([n for n in s.app.nodes() if n.label == "Supplier-Agreement.docx" and n.role == "push button"][-1])
    s.app.wait_text("Either party may end", 20)


def sizes(s):
    for width, height in SIZES:
        def one():
            s.resize(*(1440, 900))
            open_evidence(s)
            s.resize(width, height)
            shots = [s.shot(f"evidence-{width}x{height}")]
            share, colours = blankness(shots[0])
            check(share < 0.98 and colours > 20, "blank")
            problems, count = geometry(s, width, height)
            check(not problems, "; ".join(problems))
            panel = s.app.find(role="landmark", label="Contextual workspace")
            close = s.button("Close panel")
            cx, cy = close.centre
            check(0 < cx < width and 0 < cy < height, f"Close panel is off screen at {close.centre}")
            passage = s.app.find(contains="Either party may end")
            px, py, pw, ph = passage.rect
            check(px >= 0 and px + pw <= width + 1 and pw > 150, f"passage not readable: {passage.rect}")
            overlay = panel is not None and panel.rect[2] >= width - 1
            s.click(close)
            time.sleep(0.8)
            check("Either party may end" not in s.app.text(), "inspector did not close")
            shots.append(s.shot(f"home-{width}x{height}"))
            problems, count = geometry(s, width, height)
            check(not problems, "home: " + "; ".join(problems))
            for label, marker in (("Settings", "Connected to the assistant"), ("Library", "Staff-Handbook.pdf")):
                s.press(label)
                s.app.wait_text(marker, 15)
                shots.append(s.shot(f"panel-{label.lower()}-{width}x{height}"))
                more, _ = geometry(s, width, height)
                check(not more, f"{label}: " + "; ".join(more))
                s.press("Close panel")
            panel_w = panel.rect[2] if panel else "?"
            return f"inspector {panel_w}px wide ({'overlay over the page' if overlay else 'beside the page'}), readable, closable; no control outside the window", shots
        step(s, f"kivon.layout.{width}x{height}", f"Layout and inspector at {width}x{height} (accessibility geometry and pixels)", one)
    s.resize(1440, 900)


def keyboard(s):
    def walk():
        s.press("Close panel") if s.app.find(label="Close panel") else None
        s.press("New conversation")
        s.ask(Q1)
        from PIL import ImageChops
        s.click(s.entry())
        time.sleep(0.5)
        base = s.d.shot(None)
        seen, ringless, shots = {}, [], []
        for _ in range(40):
            s.x.key("Tab")
            time.sleep(0.25)
            node = s.app.focused()
            if node is None:
                continue
            key = f"{node.role}:{node.label[:40]}"
            if key in seen:
                continue
            x, y, w, h = node.rect
            box = (max(x - 6, 0), max(y - 6, 0), x + w + 6, y + h + 6)
            now = s.d.shot(None)
            changed = ImageChops.difference(base.crop(box), now.crop(box)).convert("L").point(lambda v: 255 if v > 30 else 0)
            seen[key] = sum(changed.histogram()[255:])
            if node.role != "entry" and seen[key] < 40:
                ringless.append(key)
            if len(shots) < 3 and node.role == "push button":
                shots.append(s.shot(f"focus-{len(shots) + 1}-1440x900"))
        RESULTS["focus"] = sorted(seen)
        wanted = ["New conversation", "Library", "Activity", "Settings", "Type a request", "Show documents", "Ask Kivon",
                  "Earlier conversations", "Close panel", "Supplier-Agreement.docx"]
        missing = [w for w in wanted if not any(w in k for k in seen)]
        check(not missing, f"Tab never reached: {missing}; reached {sorted(seen)}")
        check(not ringless, f"no visible focus change on: {ringless}")
        # Keyboard activation of a citation.
        for _ in range(45):
            node = s.app.focused()
            if node is not None and node.label == "Supplier-Agreement.docx":
                break
            s.x.key("Tab")
            time.sleep(0.2)
        s.x.key("Return")
        s.app.wait_text("Either party may end", 20)
        s.x.key("Escape")
        time.sleep(0.6)
        check("Either party may end" not in s.app.text(), "Escape did not close")
        return f"Tab reached {len(seen)} controls including citations, each with a visible focus change; Enter opens a citation, Esc closes (dark theme only: the window has no light theme)", shots
    step(s, "kivon.keyboard", "Keyboard only: every control reachable with visible focus", walk)
    record("kivon.theme-light", "Light theme in the Renaissance window", "BLOCKED",
           "The window ships one dark theme (color-scheme: dark, no switch); there is no second theme to test.", "static")


def shutdown(s, how):
    pids = s.d.survivors()
    check(any("docketd" in c for _, c in pids), f"service not running before the test: {pids}")
    check(any("-m docket worker" in c for _, c in pids), f"worker not running before the test: {pids}")
    window = [p for p, c in pids if "docket-kivon" in c]
    check(window, "window process not found")
    t = time.time()
    if how == "close":
        s.x.close(s.window)
    elif how == "kill9":
        os.kill(window[0], signal.SIGKILL)
    else:
        s.d.launcher.send_signal(signal.SIGTERM)
    try:
        E.wait("all product processes to end", 15, lambda: not s.d.survivors() and s.d.launcher.poll() is not None)
    except TimeoutError:
        raise Fail(f"still running: {s.d.survivors()} launcher={s.d.launcher.poll()}")
    took = time.time() - t
    check(not os.path.exists(s.d.sock), "socket left behind")
    suite.metric(f"shutdown ({how})", round(took, 2), "s")
    return f"service, worker, window, launcher and guard gone {took:.1f}s later; socket removed", []


def kill_case(how, case, title):
    s = Session(how, documents=False)
    try:
        s.ask("What time does the bakery open?")  # so that the worker exists
        step(s, case, title, lambda: shutdown(s, how))
    finally:
        s.close()


def kill9():
    kill_case("kill9", "kivon.shutdown-kill9", "kill -9 of the window process: service and worker disappear")


def launcher_term():
    kill_case("term", "kivon.shutdown-launcher-term", "SIGTERM to the launcher stops everything")


def endpoint_and_states():
    s = Session("endpoint", provider_file=True)
    try:
        def endpoint():
            article = s.ask(Q1)
            check(s.model.chats > 0 and Q1_FIGURE in article, f"the saved endpoint was not used ({s.model.chats} calls): {article!r}")
            return ("with no OLLAMA_HOST in the environment, the endpoint saved in provider.env (docket-provider's file) "
                    f"received {s.model.chats} model calls through the packaged launcher"), [s.shot("endpoint-provider-file-1440x900")]
        step(s, "kivon.endpoint-provider-file", "Ollama endpoint configuration via the saved provider file", endpoint)

        def control():
            conf = s.d.root / "config/docket/provider.env"
            first = f"127.0.0.1:{s.server.server_port}"
            other = model_server.State(s.d.logs / "model-second.log")
            second_server = model_server.serve(other)
            second = f"127.0.0.1:{second_server.server_port}"

            def settings():
                s.press("Close panel") if s.app.find(label="Close panel") else None
                s.press("Settings")
                s.press("Advanced") if not s.app.find(label="Model endpoint address") else None
                return s.app.wait("endpoint field", 15, role="entry", label="Model endpoint address")

            def value():  # the field's content; its accessible name is the label
                return s.app.wait("endpoint field", 15, role="entry", label="Model endpoint address").text

            def enter(address):
                field = s.app.wait("endpoint field", 15, role="entry", label="Model endpoint address")
                s.click(field)
                s.x.key("a", ("Control_L",))
                s.x.key("BackSpace")
                s.x.type(address)
                time.sleep(0.4)
                s.press("Save address")

            try:
                settings()
                E.wait("the saved address in the field", 10, lambda: value() == first)
                before = conf.read_text()
                enter("10.0.0.5:11434")
                s.app.wait_text("must be on this computer", 10)
                check(conf.read_text() == before, "a refused address changed the saved file")
                refused = s.shot("endpoint-refused-1440x900")
                enter(second)
                s.app.wait_text("keeps its old address, " + first, 10)
                saved = conf.read_text()
                check(f"OLLAMA_HOST=http://{second}" in saved.splitlines(), f"not saved: {saved!r}")
                check("ALLOW_REMOTE" not in saved, "the remote opt-in was written")
                changed = s.shot("endpoint-saved-1440x900")
                calls = s.model.chats
                s.press("Close panel")
                article = s.ask(Q1)
                check(s.model.chats > calls and other.chats == 0 and Q1_FIGURE in article,
                      f"the running service did not keep its address ({s.model.chats - calls} old, {other.chats} new)")
                s.x.close(s.window)
                s.d.launcher.wait(30)
                E.wait("everything to stop", 15, lambda: not s.d.survivors())
                s.boot()
                settings()
                E.wait("the saved address after restart", 10, lambda: value() == second)
                check("keeps its old address" not in s.app.text(), "the restarted service reports an old address")
                restarted = s.shot("endpoint-after-restart-1440x900")
                calls = s.model.chats
                s.press("Close panel")
                s.press("New conversation")
                article = s.ask(Q1)
                check(other.chats > 0 and s.model.chats == calls and Q1_FIGURE in article,
                      f"the saved address was not used after restart ({other.chats} new, {s.model.chats - calls} old)")
                return (f"typed in Settings: a non-loopback address is refused and nothing saved; {second} saved to provider.env; "
                        f"the running service kept {first} and the window said so; after restart through the packaged launcher "
                        f"{other.chats} model calls reached the new address"), [refused, changed, restarted]
            finally:
                second_server.shutdown()
        step(s, "kivon.endpoint-control", "Model endpoint setting in the Renaissance window", control)
    finally:
        s.close()


def unavailable_screen():
    """The window alone, with no service: the recovery screen."""
    import x11
    import ax
    d = E.Desktop(suite.dir / "logs/unavailable")
    try:
        d.open_display()
        x = x11.Display(d.display)
        env = dict(d.base_env(), DOCKET_SOCKET=str(d.run / "absent.sock"))
        prefix = d.prefix("kivon")
        p = d._spawn("window", [str(prefix / "bin/docket-kivon")], env=env)
        window = E.wait("window", 60, lambda: x.windows("Docket"))[0][0]
        x.place(window, 1440, 900)
        app = ax.App(APP)
        text = app.wait_text("not running", 30)
        time.sleep(1.5)
        text = app.text()
        SHOTS.mkdir(parents=True, exist_ok=True)
        path = SHOTS / "unavailable-1440x900.png"
        d.shot(None).crop((0, 0, 1440, 900)).save(path, optimize=True)
        try:
            command = next((line for line in text.splitlines() if "start" in line and "--ui web" in line), "")
            check(command, "no recovery command shown")
            check((E.ROOT / command.split()[0]).exists(), f"the recovery screen names a command that does not exist: {command!r}")
            check("docket-desktop" in text and (E.ROOT / "packaging/launcher/docket-desktop").exists(), "no installed launcher named")
            check("app/docket.sh" not in text, "the stale developer command is still shown")
            blocks = [app.find(contains=c) for c in ("Voice not connected", "Waiting for it", "From a source checkout", command)]
            blocks.append(app.find(role="entry"))
            check(all(blocks), "a part of the screen is missing")
            rects = [b.rect for b in blocks]
            check(all(u[1] + u[3] <= l[1] + 1 for u, l in zip(rects, rects[1:])) and rects[-1][1] + rects[-1][3] <= 900,
                  f"text runs into its neighbour or off the window (caption, message, note, command, composer): {rects}")
            record("kivon.unavailable", "No service: recovery screen names a working command", "PASS", command, "deterministic", [path])
        except Fail as error:
            record("kivon.unavailable", "No service: recovery screen names a working command", "FAIL", str(error), "deterministic", [path])
        p.kill()
    finally:
        d.close()


def layout_audit():
    """The same window built with the test hook, running audit.js on the live page."""
    script = HERE.parent / "desktop/audit.js"
    s = Session("audit", window="kivon-shots", extra={"KIVON_SCRIPT": str(script), "KIVON_SHOTS": str(suite.dir / "logs/audit")})
    try:
        findings, states = [], []

        def audit(state, width, height):
            end = time.time() + 15
            while True:
                node = s.app.find(contains="QA-AUDIT ")
                if node:
                    data = json.loads(node.label.split("QA-AUDIT ", 1)[1])
                    if data["w"] == width:
                        break
                if time.time() > end:
                    raise Fail(f"no audit for width {width}")
                time.sleep(0.4)
            time.sleep(1.0)
            data = json.loads(s.app.find(contains="QA-AUDIT ").label.split("QA-AUDIT ", 1)[1])
            states.append(f"{state}@{width}x{height}")
            findings.extend(f"{state}@{width}x{height} {p}" for p in data["problems"])

        def run():
            for width, height in SIZES:
                s.resize(1440, 900)
                open_evidence(s)
                s.resize(width, height)
                audit("evidence", width, height)
                s.press("Close panel")
                audit("home", width, height)
                for label, marker in (("Settings", "Connected to the assistant"), ("Library", "Staff-Handbook.pdf"), ("Activity", "WAITING FOR YOU")):
                    s.press(label)
                    s.app.wait_text(marker, 15)
                    audit(label.lower(), width, height)
                    s.press("Close panel")
                s.press("Earlier conversations")
                audit("history", width, height)
                s.press("Close panel")
                audit("conversation", width, height)
            (suite.dir / "layout-audit.json").write_text(json.dumps({"states": states, "findings": findings}, indent=1))
            check(not findings, f"{len(findings)} findings: " + " || ".join(findings[:8]))
            return f"{len(states)} screen states at {len(SIZES)} sizes: no page overflow, clipped text, off-screen, covered or overlapping controls", []
        step(s, "kivon.layout-audit", "DOM layout audit in the real web view (overflow, clipping, overlap, covered controls)", run)
    finally:
        s.close()


# ---------------------------------------------------------------------------------------------------- egui fallback
def egui():
    import x11
    s = Session("egui-service", documents=True)
    try:
        env = dict(s.d.base_env(), DOCKET_SOCKET=s.d.sock, DOCKET_KERNEL_CLIENT="1", DOCKET_APP_SETTINGS=str(s.d.root / "app.json"),
                   DOCKET_ALPHA_BANNER="Experimental agent kernel (test data only)", DOCKET_ALPHA_DATA=str(s.d.root / "data"),
                   WINIT_UNIX_BACKEND="x11")
        s.x.close(s.window)  # only the fallback window is wanted now; the service is restarted without a window
        s.d.launcher.wait(30)
        E.wait("stop", 15, lambda: not s.d.survivors())
        s.extra = {"DOCKET_NO_WINDOW": "1"}
        s.d.start("kivon", s.server.server_port, s.extra)
        E.wait("service", 40, lambda: os.path.exists(s.d.sock))
        time.sleep(3)

        def window_up():
            binary = s.d.root / "prefix/bin/docket-app"
            shutil.copy2(E.BINARIES["egui"], binary)
            p = s.d._spawn("egui", [str(binary)], env=env)
            window = None

            def titled():
                for title in ("Docket", "Docket Desktop", "docket-app", "Docket — private document workspace"):
                    found = s.x.windows(title)
                    if found:
                        return found[0]
            window = E.wait("egui window", 40, titled)
            s.x.place(window[0], 1300, 850)
            time.sleep(3)
            shots = []
            SHOTS.mkdir(parents=True, exist_ok=True)

            def grab(name, w, h):
                time.sleep(1.2)
                path = SHOTS / f"egui-{name}-{w}x{h}.png"
                s.d.shot(None).crop((0, 0, w, h)).convert("P", palette=1, colors=256).save(path, optimize=True)
                share, colours = blankness(path)
                check(colours > 20, f"{name} is blank")
                shots.append(path)
                return path

            dark = grab("dark", 1300, 850)
            s.x.key("t", ("Control_L", "Shift_L"))
            light = grab("light", 1300, 850)
            from PIL import Image, ImageStat
            a, b = (ImageStat.Stat(Image.open(f).convert("L")).mean[0] for f in (dark, light))
            check(abs(a - b) > 60, f"theme shortcut did not switch themes (mean brightness {a:.0f} vs {b:.0f})")
            s.x.place(window[0], 900, 700)
            grab("light", 900, 700)
            s.x.close(window[0])
            p.wait(20)
            return "egui fallback starts against the same service, renders, switches between its two themes (Ctrl+Shift+T), resizes and closes", shots
        step(s, "egui.window", "egui fallback: window, both themes, small size, close", window_up)
    finally:
        s.close()

    t = time.time()
    log = suite.dir / "logs/egui-tests.log"
    target = dict(os.environ, HOME=E.REAL_HOME, CARGO_TARGET_DIR=str(E.TARGET), ALPHA_GEN_LOG=str(suite.dir / "logs/test-generations.jsonl"))
    with open(log, "w") as out:
        rc = subprocess.run(["cargo", "test", "--offline", "-p", "docket-app"], cwd=E.ROOT, env=target,
                            stdout=out, stderr=subprocess.STDOUT, timeout=1800).returncode
    summary = [line for line in log.read_text().splitlines() if line.startswith("test result")]
    record("egui.tests", "egui fallback unit, headless UI and real-daemon tests (includes keyboard, focus rings, endpoint setting)",
           "PASS" if rc == 0 else "FAIL", " ; ".join(summary)[:600], "scripted-model", [log], t)


def visual_regression():
    from PIL import Image, ImageChops
    candidates = suite.dir / "unapproved-baselines"
    compared, changed, new = 0, [], 0
    for path in sorted(SHOTS.glob("*.png")):
        if path.name.startswith(("FAIL-", "focus-")):
            continue
        approved = BASELINES / path.name
        if approved.exists():
            compared += 1
            a, b = Image.open(approved).convert("RGB"), Image.open(path).convert("RGB")
            if a.size != b.size or sum(ImageChops.difference(a, b).convert("L").point(lambda v: v > 24 and 255).histogram()[255:]) > a.width * a.height * 0.005:
                changed.append(path.name)
        else:
            candidates.mkdir(exist_ok=True)
            shutil.copy2(path, candidates / path.name)
            new += 1
    status = "FAIL" if changed else ("PASS" if compared and not new else "SKIP")
    record("visual.regression", "Visual regression against approved baselines", status,
           f"{compared} compared, {len(changed)} differ {changed[:6]}, {new} without an approved baseline (stored as unapproved "
           f"candidates; copy reviewed ones to scripts/qa/desktop/baselines/ to approve)", "deterministic")


def checklist():
    def status(cases, partial=False):
        got = [RESULTS.get(c) for c in cases]
        if any(g == "FAIL" for g in got):
            return "AUTOMATED FAIL"
        if not all(g == "PASS" for g in got):
            return "BLOCKED"
        return "PARTIALLY AUTOMATED" if partial else "AUTOMATED PASS"

    layout = [f"kivon.layout.{w}x{h}" for w, h in SIZES if w < 1220]
    for item, cases, partial, note in (
        ("D1", ["kivon.startup", "kivon.navigation", "kivon.shutdown-close"], False,
         "Renaissance wording is 'Connected to the assistant' (not 'Ready'). Window close is WM_DELETE on a display without a window manager."),
        ("D2", ["kivon.ask", "kivon.cancel", "kivon.evidence"], False,
         "Progress lines, citation, inspector and Esc verified; answer wording is scripted."),
        ("D3", layout, False, "Below 1220 px the inspector stays beside the page until 680 px, then overlays; readability is geometric (inside window, width), not human."),
        ("D4", ["kivon.insufficient"], True,
         "Status line and absence of a figure shown; whether a real model invents a figure is not tested. Renaissance wording: 'Not answered: the evidence did not support an answer.'"),
        ("D5", ["kivon.cancel"], False, "Renaissance shows 'Cancelled.' with headline 'Stopped.'"),
        ("D6", ["kivon.endpoint-control"], False,
         "Set in the Renaissance window's Settings, saved to provider.env, applied by the packaged launcher at the next start."),
        ("D7", ["kivon.followup", "kivon.conversations"], False, "Follow-up wording by the stand-in; same conversation and status lines verified."),
        ("D8", ["kivon.keyboard", "egui.tests"], True,
         "Reachability and a visible pixel change on focus verified in the Renaissance window's only (dark) theme; whether rings are clearly visible to a person is not judged; both themes only in egui."),
        ("D9", ["kivon.shutdown-kill9"], False, "kill -9 of the window under the packaged launcher."),
    ):
        suite.checklist(item, status(cases, partial), note, cases)


PARTS = (renaissance, kill9, launcher_term, endpoint_and_states, unavailable_screen, layout_audit, egui)


def run_part(name):
    """One section in its own process: the accessibility library stays bound to the first session bus it meets."""
    try:
        next(p for p in PARTS if p.__name__ == name)()
    except Exception:
        record(f"section.{name}", f"Section {name} could not run", "FAIL", traceback.format_exc()[-800:])
    (suite.dir / f"parts/{name}.json").write_text(json.dumps({"cases": suite.cases, "metrics": suite.metrics, "results": RESULTS}))


def main():
    if "--part" in suite.extra:
        return run_part(suite.extra[suite.extra.index("--part") + 1])
    if not E.XVFB.exists():
        record("environment", "Private X server", "BLOCKED", f"missing {E.XVFB}", "static")
        suite.finish()
    only = os.environ.get("QA_DESKTOP_ONLY")
    for stale in ("screenshots", "unapproved-baselines", "logs", "parts"):
        shutil.rmtree(suite.dir / stale, ignore_errors=True)
    (suite.dir / "logs").mkdir(parents=True)
    (suite.dir / "parts").mkdir()
    t = time.time()
    if not os.environ.get("QA_DESKTOP_SKIP_BUILD"):
        try:
            E.build(suite.dir / "logs/build.log")
            record("build", "Build service, both windows and web bundle", "PASS", "", "static", started=t)
        except RuntimeError as error:
            record("build", "Build service, both windows and web bundle", "FAIL", str(error), "static", started=t)
            suite.finish()
    for part in PARTS:
        name = part.__name__
        if only and name not in only.split(","):
            continue
        result = suite.dir / f"parts/{name}.json"
        try:
            rc = subprocess.run([sys.executable, __file__, "--out", str(suite.dir.parent), "--part", name], timeout=7200).returncode
        except subprocess.TimeoutExpired:
            rc = "timeout"
        if result.exists():
            data = json.loads(result.read_text())
            suite.cases += data["cases"]
            suite.metrics += data["metrics"]
            RESULTS.update(data["results"])
        else:
            record(f"section.{name}", f"Section {name} could not run", "FAIL", f"the section process ended with {rc}")
    visual_regression()
    checklist()
    suite.finish()


if __name__ == "__main__":
    main()
