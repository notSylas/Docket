"""Screenshots of the real desktop window on a private virtual display, over the product started by docket.sh with
entries made by rule. No model generation; nothing appears on the person's screen."""
import os, subprocess, sys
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
os.environ["MODE"] = "scripted"
w = run.Product("shots", "contingency")
try:
    for said in ["remember that the Atlas testing deadline is January 15", "save it", "I prefer metric units", "save it", "remind me to check the gauges tomorrow at 9", "schedule it",
                 "prepare a weekly report on Atlas every Friday", "schedule it", "remember that the Orion review is on Friday"]:
        w.say("shots", said)
    for theme in ("obsidian", "porcelain"):
        script = m91.SCRATCH / "shots.txt"
        script.write_text(f"ready\nhome\nwait 3\nshot {SHOTS}/home-{theme}.ppm\nwait 1\nmemory\nwait 2\nshot {SHOTS}/memory-{theme}.ppm\nwait 1\ntasks\nwait 2\nshot {SHOTS}/tasks-{theme}.ppm\nwait 1\nquit\n")
        env = dict(w.env, DISPLAY=f":{number}", WINIT_UNIX_BACKEND="x11", LIBGL_ALWAYS_SOFTWARE="1", DOCKET_APP_SCRIPT=str(script), DOCKET_APP_THEME=theme,
                   DOCKET_APP_BIN=str(REPO / "app/target/debug/docket-app"), DOCKET_UI_PREFS=str(m91.SCRATCH / "ui-prefs"))
        for name in ("WAYLAND_DISPLAY", "XAUTHORITY", "WAYLAND_SOCKET"):
            env.pop(name, None)
        p = subprocess.run([str(REPO / "app/kernel.sh"), "app", "--data", str(w.data)], env=env, capture_output=True, text=True, timeout=90)
        print(theme, p.returncode, "\n".join(l for l in p.stderr.splitlines() if "script" in l)[-400:])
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
