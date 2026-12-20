"""Screenshots of the real desktop window (debug build, driven by its script hook) on a private virtual display, over a
scratch daemon filled by rule with synthetic entries. No model generation; nothing appears on the person's screen."""
import os, pathlib, subprocess
import run
from run import m91

HERE, REPO = run.HERE, m91.REPO
SHOTS = HERE / "screens"
SHOTS.mkdir(exist_ok=True)
read, write = os.pipe()
server = subprocess.Popen([str(REPO / "app/visual/vendor/usr/bin/Xvfb"), "-displayfd", str(write), "-screen", "0", "1280x900x24", "-nolisten", "tcp"],
                          pass_fds=[write], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
os.close(write)
with os.fdopen(read) as f:
    number = f.readline().strip()
w = m91.World("m10-shots", "contingency")
try:
    w.mode({"real": False, "category": None})
    for said in ["remember that the Atlas testing deadline is January 15", "save it", "the Atlas testing deadline is January 20 now, not January 15", "yes",
                 "remember that call me Captain", "yes", "remind me about the Atlas testing deadline", "schedule it", "remind me to check the gauges in 1 minute", "schedule it",
                 "remember that the Orion review is on Friday"]:
        w.say("shots", said)
    offset = w.data / ".kernel/records/clock-offset-ms"
    offset.write_text("120000")
    script = m91.SCRATCH / "shots.txt"
    script.write_text(f"ready\nmemory\nwait 2\nshot {SHOTS}/memory.ppm\nwait 1\ntasks\nwait 2\nshot {SHOTS}/tasks.ppm\nwait 1\nquit\n")
    env = dict(w.env, DISPLAY=f":{number}", WINIT_UNIX_BACKEND="x11", LIBGL_ALWAYS_SOFTWARE="1", DOCKET_APP_SCRIPT=str(script), DOCKET_APP_BIN=str(REPO / "app/target/debug/docket-app"))
    for name in ("WAYLAND_DISPLAY", "XAUTHORITY", "WAYLAND_SOCKET"):
        env.pop(name, None)
    p = subprocess.run([w.sh, "app", *w.args], env=env, capture_output=True, text=True, timeout=90)
    print(p.returncode, "\n".join(l for l in p.stderr.splitlines() if "script" in l)[-600:])
finally:
    w.stop()
    server.terminate()
    server.wait()
subprocess.run(["/usr/bin/python3", "-c", """
import sys, pathlib, gi
gi.require_version('GdkPixbuf', '2.0')
from gi.repository import GdkPixbuf
for p in pathlib.Path(sys.argv[1]).glob('*.ppm'):
    GdkPixbuf.Pixbuf.new_from_file(str(p)).savev(str(p.with_suffix('.png')), 'png', [], [])
    p.unlink()
""", str(SHOTS)], check=True)
print(sorted(x.name for x in SHOTS.iterdir()))
