"""The real desktop approval window, driven from outside it: a release build of docket-app (it has no debug hooks), shown on
a private virtual display, read from screenshots with OCR and pressed with real pointer events. No debug hook, no test
approval channel, no model generation, and nothing appears on the person's own screen. Automated GUI control, not a human.
Run with /usr/bin/python3 (needs the system GTK bindings)."""
import json, os, pathlib, subprocess, sys, time

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
SHOTS = HERE / "screens"
W, H = 1280, 900

read, write = os.pipe()
server = subprocess.Popen([str(REPO / "app/visual/vendor/usr/bin/Xvfb"), "-displayfd", str(write), "-screen", "0", f"{W}x{H}x24", "-nolisten", "tcp"],
                          pass_fds=[write], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
os.close(write)
with os.fdopen(read) as f:
    number = f.readline().strip()
assert number, "the private display did not start"
for name in ("WAYLAND_DISPLAY", "XAUTHORITY", "WAYLAND_SOCKET"):
    os.environ.pop(name, None)
os.environ.update(DISPLAY=f":{number}", GDK_BACKEND="x11", LIBGL_ALWAYS_SOFTWARE="1", WINIT_UNIX_BACKEND="x11")

sys.path[:0] = [str(HERE), str(REPO / "app/visual")]
import gi  # noqa: E402
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk  # noqa: E402
import desk  # noqa: E402
import run  # noqa: E402

display = Gdk.Display.open(os.environ["DISPLAY"])
x = desk.X(os.environ["DISPLAY"])
checks = []


def check(what, ok, detail=""):
    checks.append({"check": what, "passed": bool(ok), "detail": detail[:400]})
    print(("PASS " if ok else "FAIL ") + what + ("" if ok else f"  [{detail[:600]}]"), flush=True)


def look(name):
    root = display.get_default_screen().get_root_window()
    path = SHOTS / f"{name}.png"
    Gdk.pixbuf_get_from_window(root, 0, 0, W, H).savev(str(path), "png", [], [])
    out = subprocess.run([str(REPO / "app/visual/ocr.sh"), str(path)], capture_output=True, text=True, timeout=60)
    return json.loads(out.stdout)["regions"]


def words(regions):
    return " | ".join(r["text"] for r in regions)


def buttons(regions, label):
    return [r["box"] for r in regions if r["text"].strip() == label]


def press(box):
    px, py = box[0] + box[2] // 2, box[1] + box[3] // 2
    x.t.XTestFakeMotionEvent(x.d, 0, px, py, 0)
    x.x.XFlush(x.d)
    time.sleep(0.25)
    x.t.XTestFakeButtonEvent(x.d, 1, 1, 0)
    x.x.XFlush(x.d)
    time.sleep(0.08)
    x.t.XTestFakeButtonEvent(x.d, 1, 0, 0)
    x.x.XFlush(x.d)
    time.sleep(1.2)


def waiting(w):
    return [a for a in w.actions() if a["state"] == "awaiting_approval"]


def received(w):
    p = w.data / ".kernel/records/portal-state/studio.json"
    return json.loads(p.read_text()).get("requests", []) if p.exists() else []


def reading(goal):
    return json.dumps({"gist": "g", "goal": goal, "item": "", "property": "", "replaces": False, "text": "", "value": ""})


def open_panel(w, name):
    for _ in range(20):
        regions = look(name)
        if buttons(regions, "Approve"):
            return regions
        opener = [r["box"] for r in regions if r["text"].startswith("Actions")]
        if opener and "Simulated applications only" not in words(regions):
            press(opener[0])
        time.sleep(0.5)
    return look(name)


def prepare(w, said="send the request"):
    run.gate("POST", "/__script", {"replies": [reading("submit_form")]})
    return w.say("a1", said)


SHOTS.mkdir(exist_ok=True)
TTL = 30
w = None
try:
    w = run.World("approval", "contingency", site="studio", vision="ocr", visual={}, approval="window", env={"KERNEL_APPROVAL_TTL_S": str(TTL), "MODE": "scripted"},
                  files={"data/visit-notes.md": "Location: Dock 2\nNeeded by: 4 March 2027\n"})
    w.mode({"real": False, "category": None})
    run.gate("POST", "/__script", {"replies": [reading("open_browser")]})
    w.say("a1", "open the browser")
    w.say("a1", "open the site request")
    w.say("a1", "fill in the form from the visit notes")
    r = prepare(w)
    check("a preview is waiting", len(waiting(w)) == 1, r.get("answer", ""))
    first = waiting(w)[0]
    code, v = w.http("POST", f"/v1/kernel/actions/{first['id']}/approve", {"digest": first["digest"]})
    check("the local socket cannot approve: only the window can", code == 403 and waiting(w), f"{code} {v}")
    code, v = w.http("POST", "/v1/kernel/approver")
    check("the service opened its approval window on the private display", code == 200, str(v))
    time.sleep(3)

    seen = open_panel(w, "01-preview")
    text = words(seen)
    check("the window names the form and the application", all(s in text for s in ("Site request", "Project portal (test fixture)", "cannot be withdrawn")), text)
    check("the window shows every field", all(s in text for s in ("Location", "Dock 2", "Needed by", "4 March 2027", "Requester", "Sam Lee")), text)
    check("one Approve and one Reject", len(buttons(seen, "Approve")) == 1 and len(buttons(seen, "Reject")) == 1, text)

    w.say("a1", "change the location to Dock 7")
    time.sleep(3)
    seen = open_panel(w, "02-corrected")
    text = words(seen)
    check("the corrected preview replaces the old one", "Dock 7" in text and len(buttons(seen, "Approve")) == 1 and len(waiting(w)) == 1, text)

    press(buttons(seen, "Reject")[0])
    time.sleep(1)
    seen = look("03-rejected")
    check("Reject in the window sends nothing", not waiting(w) and not received(w), str(w.actions())[:300])
    check("the window says it was not done", not buttons(seen, "Approve"), words(seen))

    prepare(w)
    time.sleep(3)
    seen = open_panel(w, "04-again")
    spot = buttons(seen, "Approve")[0]
    press(spot)
    end = time.time() + 30
    while time.time() < end and not any(a["state"] == "succeeded" for a in w.actions()):
        time.sleep(0.3)
    time.sleep(3)
    seen = look("05-approved")
    got = received(w)
    check("Approve in the window sends exactly the previewed values once", len(got) == 1 and got[0]["fields"]["Location"] == "Dock 7" and got[0]["fields"]["Requester"] == "Sam Lee", str(got))
    check("the outcome is verified and shown", any(a["state"] == "succeeded" for a in w.actions()) and not buttons(seen, "Approve"), words(seen))
    press(spot)
    press(spot)
    check("pressing where Approve was does not send again", len(received(w)) == 1, str(received(w)))

    w.say("a1", "open the site request")
    w.say("a1", "fill in the form from the visit notes")
    r = prepare(w)
    time.sleep(3)
    seen = open_panel(w, "06-before-expiry")
    spots = buttons(seen, "Approve")
    check("a second preview is shown", len(spots) == 1, r.get("answer", "") + words(seen))
    time.sleep(TTL)
    if spots:
        press(spots[0])
    time.sleep(2)
    seen = look("07-expired")
    check("an expired preview cannot be approved", not waiting(w) and len(received(w)) == 1, str([a["state"] for a in w.actions()]))
    check("the window shows that it expired", "expired" in words(seen).lower(), words(seen))
finally:
    if w:
        w.stop()
    subprocess.run(["true"])
    server.kill()
    (HERE / "approval_gui.json").write_text(json.dumps({"display": "private Xvfb, not the desktop", "human": False, "generations": 0, "checks": checks}, indent=1))
    print(f"{sum(c['passed'] for c in checks)}/{len(checks)} checks passed")
