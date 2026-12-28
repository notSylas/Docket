"""One run of the product inside the sandbox: a private X display, buses, the real docketd and the real window it starts.

Input is XTEST on that display; the window is read as assistive technology sees it (AT-SPI)."""
import http.client
import json
import os
import pathlib
import shutil
import signal
import socket
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "desktop"))

APP = "docket-kivon"
WINDOW = "Kivon"
PORT = 18999
W, H = 1440, 900


class Unix(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=20)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(20)
        self.sock.connect(self.path)


class Fail(AssertionError):
    pass


def check(condition, message):
    if not condition:
        raise Fail(message)


def wait(what, seconds, probe):
    end = time.time() + seconds
    while True:
        value = probe()
        if value:
            return value
        if time.time() > end:
            raise TimeoutError(f"timed out after {seconds}s waiting for {what}")
        time.sleep(0.2)


class Desk:
    """The display, the buses and the accessibility service, once per sandbox."""

    def __init__(self, work, xvfb):
        self.work = pathlib.Path(work)
        self.procs = []
        self.run_dir = pathlib.Path("/tmp/qa-run")
        self.run_dir.mkdir(mode=0o700, exist_ok=True)
        self.spawn("xvfb", [xvfb, ":77", "-screen", "0", "1600x1000x24", "-nolisten", "tcp"])
        wait("Xvfb", 20, lambda: os.path.exists("/tmp/.X11-unix/X77"))
        bus = subprocess.run(["dbus-daemon", "--session", "--fork", "--print-address=1", "--print-pid=1",
                              f"--address=unix:dir={self.run_dir}"], capture_output=True, text=True, check=True).stdout.split()
        self.bus, self.bus_pid = bus[0], int(bus[1])
        os.environ.update(DISPLAY=":77", DBUS_SESSION_BUS_ADDRESS=self.bus, XDG_RUNTIME_DIR=str(self.run_dir))
        self.spawn("atspi", ["/usr/libexec/at-spi-bus-launcher", "--launch-immediately", "--a11y=1"])
        time.sleep(1.0)
        import ax
        import x11
        self.x = x11.Display(":77")
        self.app = ax.App(APP)
        self.ax = ax

    def spawn(self, name, cmd, env=None):
        out = open(self.work / "logs" / f"{name}.log", "ab")
        p = subprocess.Popen(cmd, env=env, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        self.procs.append(p)
        return p

    def shot(self, path):
        from PIL import ImageGrab
        time.sleep(0.4)
        image = ImageGrab.grab(xdisplay=":77")
        found = self.x.windows(WINDOW)
        width, height = found[0][1:] if found else (W, H)
        image.crop((0, 0, width, height)).convert("P", palette=1, colors=256).save(path, optimize=True)

    def pixels(self):
        from PIL import ImageGrab
        return ImageGrab.grab(xdisplay=":77").convert("RGB")

    def close(self):
        for p in reversed(self.procs):
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    pass
        try:
            os.kill(self.bus_pid, signal.SIGTERM)
        except OSError:
            pass


class Product:
    """A scratch installation: the service, started as the launcher starts it, and the window the service opens."""

    def __init__(self, desk, name, paths, window="kivon", extra=None):
        self.desk, self.paths, self.name = desk, paths, name
        self.root = desk.work / name
        for d in ("home", "data", "config", "state", "cache", "xdgdata", "prefix/bin", "prefix/lib", "prefix/share", "prefix/venv/bin"):
            (self.root / d).mkdir(parents=True, exist_ok=True)
        repo, prefix = pathlib.Path(paths["repo"]), self.root / "prefix"
        self.window_binary = prefix / "bin/docket-kivon"
        for target, source in {"bin/docketd": paths["docketd"], "bin/docket-kivon": paths[window],
                               "lib/docket-env.sh": repo / "packaging/launcher/docket-env.sh",
                               "share/kernel-settings.json": repo / "config/kernel-settings.json"}.items():
            shutil.copy2(source, prefix / target)
        python = prefix / "venv/bin/python"
        python.write_text(f'#!/bin/sh\nexec "{paths["python"]}" "$@"\n')
        python.chmod(0o755)
        (self.root / "client.json").write_text(json.dumps({"installed": {"client_id": "qa-client", "client_secret": "qa-secret"}}))
        self.sock = str(desk.run_dir / f"{name[:8]}.sock")
        self.env = {
            "PATH": "/usr/bin:/bin", "HOME": str(self.root / "home"), "LANG": "C.UTF-8", "DISPLAY": ":77",
            "DBUS_SESSION_BUS_ADDRESS": desk.bus, "XDG_RUNTIME_DIR": str(desk.run_dir),
            "XDG_CONFIG_HOME": str(self.root / "config"), "XDG_DATA_HOME": str(self.root / "xdgdata"),
            "XDG_STATE_HOME": str(self.root / "state"), "XDG_CACHE_HOME": str(self.root / "cache"),
            "GDK_BACKEND": "x11", "NO_AT_BRIDGE": "0", "GTK_A11Y": "atspi", "LIBGL_ALWAYS_SOFTWARE": "1",
            "WEBKIT_DISABLE_COMPOSITING_MODE": "1", "WEBKIT_DISABLE_DMABUF_RENDERER": "1",
            "DOCKET_ISOLATED": "1", "DOCKET_DATA_DIR": str(self.root / "data"), "DOCKET_SOCKET": self.sock,
            "OLLAMA_HOST": f"http://127.0.0.1:{PORT}", "DOCKET_EMBED_TOKENIZER": "heuristic",
            "PYTHONPATH": f"{repo}/agent/python/src:{repo}/scripts/alpha", "PYTHONDONTWRITEBYTECODE": "1",
            "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "DOCKET_NO_HISTORY": "1",
            "ALPHA_GEN_LOG": str(self.root / "generations.jsonl"),
            "DOCKET_WORKER_CMD": f"{paths['python']} -m docket worker",
            "DOCKET_IMPORT_CMD": f"{paths['python']} -m docket import-run",
            "DOCKET_PDFIUM_LIB": paths["pdfium"], "HF_HOME": paths["hf_home"],
            "DOCKET_GMAIL_CLIENT": str(self.root / "client.json"), "DOCKET_GMAIL_TEST_BASE": f"http://127.0.0.1:{PORT}",
        }
        self.env.update(extra or {})
        self.daemon = None
        self.window = None

    def start(self, window=True, width=W, height=H):
        prefix = self.root / "prefix"
        script = f'PREFIX="{prefix}"; . "{prefix}/lib/docket-env.sh"; docket_kernel_env; exec "{prefix}/bin/docketd"'
        self.daemon = self.desk.spawn(f"{self.name}-docketd", ["/bin/bash", "-c", script], self.env)
        wait("the service", 60, lambda: self.daemon.poll() is not None or self.http("GET", "/v1/kernel/about")[0] == 200)
        check(self.daemon.poll() is None, f"the service stopped: see logs/{self.name}-docketd.log")
        if window:
            self.open_window(width, height)

    def open_window(self, width=W, height=H):
        status, body = self.http("POST", "/v1/kernel/approver")
        check(status == 200, f"the service did not open the window: {status} {body}")
        self.window = wait("the window", 60, lambda: self.desk.x.windows(WINDOW))[0][0]
        self.resize(width, height)

    def resize(self, width, height):
        self.desk.x.place(self.window, width, height)
        time.sleep(1.2)

    def http(self, method, path, body=None):
        try:
            c = Unix(self.sock)
            c.request(method, path, json.dumps(body) if body is not None else None,
                      {"Content-Type": "application/json"} if body is not None else {})
            r = c.getresponse()
            return r.status, r.read().decode(errors="replace")
        except OSError as error:
            return 0, str(error)

    def window_pids(self):
        out = []
        for p in pathlib.Path("/proc").iterdir():
            if not p.name.isdigit():
                continue
            try:
                cmd = (p / "cmdline").read_bytes().split(b"\0")[0]
            except OSError:
                continue
            if cmd == str(self.window_binary).encode():
                out.append(int(p.name))
        return out

    def stop_window(self):
        for pid in self.window_pids():
            os.kill(pid, signal.SIGKILL)
        wait("the window to close", 20, lambda: not self.desk.x.windows(WINDOW))
        time.sleep(1.0)

    def stop_daemon(self):
        if self.daemon and self.daemon.poll() is None:
            self.daemon.send_signal(signal.SIGTERM)
            try:
                self.daemon.wait(15)
            except subprocess.TimeoutExpired:
                os.killpg(self.daemon.pid, signal.SIGKILL)

    def stop(self):
        try:
            self.stop_window()
        except (TimeoutError, OSError):
            pass
        self.stop_daemon()


class Ui:
    """What a person does with the window: look, click, type."""

    def __init__(self, desk):
        self.desk, self.x, self.app = desk, desk.x, desk.app

    def size(self):
        return self.x.windows(WINDOW)[0][1:]

    def nodes(self):
        return self.app.nodes()

    def text(self):
        return "\n".join(w for n in self.nodes() for w in dict.fromkeys((n.name, n.text)) if w)

    def find(self, label=None, role=None, contains=None, showing=True):
        for n in self.nodes():
            if role and n.role != role:
                continue
            if label is not None and n.label != label and n.name != label:
                continue
            if contains is not None and contains not in n.label:
                continue
            if showing and "SHOWING" not in n.states:
                continue
            return n
        return None

    def get(self, label=None, role=None, contains=None, seconds=20, showing=True):
        what = f"{role or 'element'} {label or contains!r}"
        return wait(what + " on screen", seconds, lambda: self.find(label, role, contains, showing))

    def has(self, words):
        return words in self.text()

    def see(self, words, seconds=20):
        wait(f"the words {words!r}", seconds, lambda: words in self.text())

    def gone(self, words, seconds=20):
        wait(f"{words!r} to go", seconds, lambda: words not in self.text())

    def click(self, label=None, role=None, contains=None, seconds=20):
        node = self.get(label, role, contains, seconds, showing=False)
        width, height = self.size()
        x, y = node.centre
        if not (0 <= x < width and 0 <= y < height) or "SHOWING" not in node.states:
            node.obj.get_component_iface().scroll_to(self.desk.ax.Atspi.ScrollType.ANYWHERE)
            time.sleep(0.8)
            node = self.get(label, role, contains, 5)
            x, y = node.centre
        check(0 <= x < width and 0 <= y < height, f"{node.label!r} is off the window at {x},{y} of {width}x{height}")
        self.x.click(x, y)
        time.sleep(0.6)

    def nav(self, page):
        """A tab of the top bar (the label of Activity carries its count)."""
        node = wait(f"the {page} tab", 20, lambda: next((n for n in self.nodes() if n.role in ("push button", "toggle button")
                    and (n.label == page or n.label.startswith(page + ",") or n.label.startswith(page + " "))
                    and n.rect[1] < 90), None))
        self.x.click(*node.centre)
        time.sleep(0.8)

    def type(self, text):
        self.x.type(text)
        time.sleep(0.2)

    def key(self, name, *mods):
        self.x.key(name, mods)
        time.sleep(0.3)

    def write(self, text):
        self.click("Ask Kivon", role="entry")
        self.key("a", "Control_L")
        self.key("BackSpace")
        self.type(text)

    def working(self):
        return self.find("Stop the answer") is not None

    def ask(self, text, seconds=90):
        self.write(text)
        self.key("Return")
        wait("the question on screen", 20, lambda: self.answer().find(text) >= 0)
        time.sleep(0.8)
        wait("the answer to finish", seconds, lambda: not self.working())
        time.sleep(1.5)
        return self.answer()

    def answer(self):
        """The words of the question-and-answer column."""
        nodes, out = self.nodes(), []
        for i, n in enumerate(nodes):
            if n.role == "article":
                for m in nodes[i + 1:]:
                    if m.depth <= n.depth:
                        break
                    # A paragraph with a tooltip is named by the tooltip: its words are its text.
                    out.extend(dict.fromkeys(w for w in (m.name, m.text) if w))
                break
        return "\n".join(out)

    def focused(self):
        return self.app.focused()

    def dump(self):
        return "\n".join(f"{'  ' * n.depth}{n.role} [{n.label[:90]}] {n.rect} {'S' if 'SHOWING' in n.states else ''}" for n in self.nodes())
