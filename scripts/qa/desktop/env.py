"""A disposable desktop session: private Xvfb + D-Bus + accessibility bus, scratch HOME/XDG, and the product's own
`packaging/launcher/docket-desktop` over an install-like prefix of links, so service start, window start and shutdown are
the product's code."""
import json
import os
import pathlib
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import http.client

ROOT = pathlib.Path(__file__).resolve().parents[3]
TARGET = pathlib.Path(os.environ.get("QA_DESKTOP_TARGET", ROOT.parent / "product-target-qa-desktop"))
# The private display and the Python environment are not in git: a worktree takes them from the main checkout.
MAIN = next((d for d in (ROOT, ROOT.parent / "Docket", ROOT.parents[2] / "Docket")
             if (d / "computer-control/visual/vendor/usr/bin/Xvfb").exists()), ROOT)
XVFB = MAIN / "computer-control/visual/vendor/usr/bin/Xvfb"
VENV = pathlib.Path(os.environ.get("DOCKET_OCR_VENV", MAIN / "agent/python/.venv"))
HF_HOME = os.environ.get("QA_HF_HOME") or os.path.expanduser("~/.cache/huggingface")
# Read before a session replaces HOME: cargo and rustup need the real one.
REAL_HOME = os.environ.get("HOME", "")
BINARIES = {"docketd": TARGET / "release/docketd", "egui": TARGET / "release/docket-app",
            "kivon": TARGET / "tauri/release/docket-kivon", "kivon-shots": TARGET / "tauri-shots/release/docket-kivon"}


def build(log):
    """Build the web bundle, the service, both desktops and the scripted-screenshot variant of the Renaissance window."""
    env = dict(os.environ, CARGO_TARGET_DIR=str(TARGET))
    tauri = ROOT / "desktop/tauri"
    steps = [(["npm", "run", "-s", "build"], ROOT / "frontend", env),
             (["cargo", "build", "--release", "--offline", "-p", "docketd", "-p", "docket-app", "-p", "docket-proto"], ROOT, env),
             (["cargo", "build", "--release", "--offline"], tauri, dict(env, CARGO_TARGET_DIR=str(TARGET / "tauri"))),
             (["cargo", "build", "--release", "--offline", "--features", "shots"], tauri,
              dict(env, CARGO_TARGET_DIR=str(TARGET / "tauri-shots")))]
    with open(log, "w") as out:
        for cmd, cwd, e in steps:
            if subprocess.run(cmd, cwd=cwd, env=e, stdout=out, stderr=subprocess.STDOUT).returncode:
                raise RuntimeError(f"build failed: {' '.join(cmd)} (see {log})")


class Unix(http.client.HTTPConnection):
    def __init__(self, path, timeout=30):
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def processes(marker):
    """Live processes whose environment or command line names this scratch directory, except ourselves."""
    found, me = [], os.getpid()
    for p in pathlib.Path("/proc").iterdir():
        if not p.name.isdigit() or int(p.name) == me:
            continue
        try:
            cmd = (p / "cmdline").read_bytes()
            state = (p / "stat").read_text().rsplit(") ", 1)[1][0]
        except OSError:
            continue
        try:
            environ = (p / "environ").read_bytes()
        except OSError:
            environ = b""  # the service and its window hide theirs; their command lines name the prefix
        if state != "Z" and (marker.encode() in cmd or marker.encode() in environ):
            found.append((int(p.name), cmd.replace(b"\0", b" ").decode(errors="replace")[:200]))
    return found


def wait(what, seconds, probe):
    end = time.time() + seconds
    while True:
        value = probe()
        if value:
            return value
        if time.time() > end:
            raise TimeoutError(f"timed out after {seconds}s waiting for {what}")
        time.sleep(0.2)


class Desktop:
    """Display, buses and scratch tree. `start()` runs the product launcher against it."""

    def __init__(self, logs):
        self.logs = pathlib.Path(logs)
        self.logs.mkdir(parents=True, exist_ok=True)
        base = os.environ.get("QA_SCRATCH") or tempfile.gettempdir()
        self.root = pathlib.Path(tempfile.mkdtemp(prefix="qad-", dir=base))
        # Unix socket paths are limited to 107 bytes, so the runtime directory is a short one of its own.
        self.run = pathlib.Path(tempfile.mkdtemp(prefix="qad", dir="/tmp"))
        self.procs, self.launcher = [], None
        for d in ("home", "data", "config", "state", "cache", "xdgdata", "prefix/bin", "prefix/lib", "prefix/share", "prefix/venv/bin"):
            (self.root / d).mkdir(parents=True)
        self.sock = str(self.run / "d.sock")

    def _spawn(self, name, cmd, env=None, **kw):
        out = open(self.logs / f"{name}.log", "ab")
        p = subprocess.Popen(cmd, env=env, stdout=out, stderr=subprocess.STDOUT, start_new_session=True, **kw)
        self.procs.append(p)
        return p

    def open_display(self):
        # A number far from the host's displays (never :0 or :1), unused by any lock or socket.
        number = next(n for n in range(90, 200) if not os.path.exists(f"/tmp/.X{n}-lock") and not os.path.exists(f"/tmp/.X11-unix/X{n}"))
        self.display = f":{number}"
        xvfb = self._spawn("xvfb", [str(XVFB), self.display, "-screen", "0", "1920x1200x24", "-nolisten", "tcp"])
        wait("Xvfb", 20, lambda: os.path.exists(f"/tmp/.X11-unix/X{number}") or xvfb.poll() is not None)
        if xvfb.poll() is not None:
            raise RuntimeError("Xvfb did not start")
        bus = subprocess.run(["dbus-daemon", "--session", "--fork", "--print-address=1", "--print-pid=1",
                              f"--address=unix:dir={self.run}"], capture_output=True, text=True, check=True,
                             env={"PATH": os.environ["PATH"], "XDG_RUNTIME_DIR": str(self.run)}).stdout.split()
        self.bus, self.bus_pid = bus[0], int(bus[1])
        env = self.base_env()
        self._spawn("atspi", ["/usr/libexec/at-spi-bus-launcher", "--launch-immediately", "--a11y=1"], env=env)
        time.sleep(1.0)
        # The harness itself reads the accessibility tree of this session, never the host's.
        os.environ.update({k: env[k] for k in ("DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "HOME")})
        os.environ.pop("AT_SPI_BUS_ADDRESS", None)

    def base_env(self):
        r = self.root
        return {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(r / "home"), "LANG": "C.UTF-8", "DISPLAY": self.display,
                "DBUS_SESSION_BUS_ADDRESS": self.bus, "XDG_RUNTIME_DIR": str(self.run), "XDG_CONFIG_HOME": str(r / "config"),
                "XDG_DATA_HOME": str(r / "xdgdata"), "XDG_STATE_HOME": str(r / "state"), "XDG_CACHE_HOME": str(r / "cache"),
                "GDK_BACKEND": "x11", "NO_AT_BRIDGE": "0", "GTK_A11Y": "atspi", "LIBGL_ALWAYS_SOFTWARE": "1",
                "WEBKIT_DISABLE_COMPOSITING_MODE": "1",
                # Stand-in model calls never reach the repository's generation ledger.
                "ALPHA_GEN_LOG": str(r / "generations.jsonl")}

    def prefix(self, window):
        """An install-like folder: the packaged launchers and settings, with the freshly built binaries linked in."""
        p = self.root / "prefix"
        links = {"bin/docketd": BINARIES["docketd"], "bin/docket-kivon": BINARIES[window],
                 "bin/docket-desktop": ROOT / "packaging/launcher/docket-desktop",
                 "bin/docket": ROOT / "packaging/launcher/docket",
                 "lib/docket-env.sh": ROOT / "packaging/launcher/docket-env.sh",
                 "lib/docket-reaper.py": ROOT / "packaging/launcher/docket-reaper.py",
                 "share/kernel-settings.json": ROOT / "config/kernel-settings.json"}
        for name, target in links.items():
            (p / name).unlink(missing_ok=True)
            shutil.copy2(target, p / name)  # copies, so /proc command lines name this scratch prefix
        python = p / "venv/bin/python"
        python.unlink(missing_ok=True)
        python.write_text(f'#!/bin/sh\nexec "{VENV}/bin/python" "$@"\n')
        python.chmod(0o755)
        return p

    def product_env(self, model_port, extra=None):
        env = self.base_env()
        env.update({"DOCKET_DATA_DIR": str(self.root / "data"), "DOCKET_SOCKET": self.sock, "DOCKET_SKIP_DOCTOR": "1",
                    "OLLAMA_HOST": f"http://127.0.0.1:{model_port}", "DOCKET_EMBED_TOKENIZER": "heuristic",
                    "PYTHONPATH": f"{ROOT}/agent/python/src:{ROOT}/scripts/alpha", "HF_HUB_OFFLINE": "1",
                    "TRANSFORMERS_OFFLINE": "1", "DOCKET_NO_HISTORY": "1",
                    # Already-downloaded document-analysis models (not bundled with the product), used offline.
                    "HF_HOME": HF_HOME, "DOCKET_KERNEL_DIR": str(self.root / "data/records"),
                    "DOCKET_WORKER_CMD": f"{VENV}/bin/python -m docket worker",
                    "DOCKET_IMPORT_CMD": f"{VENV}/bin/python -m docket import-run"})
        env.update(extra or {})
        return env

    def start(self, window, model_port, extra=None):
        prefix = self.prefix(window)
        self.launcher = self._spawn("launcher", [str(prefix / "bin/docket-desktop")], env=self.product_env(model_port, extra))
        return self.launcher

    def http(self, method, path, body=None):
        c = Unix(self.sock)
        c.request(method, path, json.dumps(body) if body is not None else None, {"Content-Type": "application/json"} if body else {})
        r = c.getresponse()
        return r.status, r.read().decode(errors="replace")

    def survivors(self):
        """Product processes of this scratch tree: service, worker, window, launcher, guard."""
        own = {p.pid for p in self.procs if p is not self.launcher}
        return [(pid, cmd) for pid, cmd in processes(str(self.root))
                if pid not in own and any(k in cmd for k in ("docketd", "docket-kivon", "-m docket", "docket-desktop", "docket-reaper"))]

    def import_documents(self, folders):
        env = dict(self.base_env(), PYTHONPATH=f"{ROOT}/agent/python/src")
        return subprocess.run([str(ROOT / "target/release/docket-cli"), "import", "--socket", self.sock, *map(str, folders)],
                              env=env, capture_output=True, text=True, timeout=600)

    def shot(self, path):
        from PIL import ImageGrab
        image = ImageGrab.grab(xdisplay=self.display)
        return image

    def close(self):
        """Stop only what this object started."""
        if self.launcher and self.launcher.poll() is None:
            self.launcher.send_signal(signal.SIGTERM)
            try:
                self.launcher.wait(15)
            except subprocess.TimeoutExpired:
                pass
        time.sleep(0.5)
        for pid, _ in self.survivors():
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        for p in reversed(self.procs):
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    pass
        try:
            os.kill(self.bus_pid, signal.SIGTERM)
        except (OSError, AttributeError):
            pass
        subprocess.run(["fusermount", "-uz", str(self.run / "doc")], capture_output=True)
        subprocess.run(["fusermount", "-uz", str(self.run / "gvfs")], capture_output=True)
        shutil.rmtree(self.run, ignore_errors=True)
        shutil.rmtree(self.root, ignore_errors=True)
