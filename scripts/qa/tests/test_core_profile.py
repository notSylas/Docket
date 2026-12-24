"""DOCKET_PROFILE=core, checked on the packaged launchers and on the real service they start.

The launcher checks need only bash. The service check needs a built docketd (DOCKET_QA_DOCKETD, else target/debug); without
it that check is skipped, and with DOCKET_QA_REQUIRE=1 (CI) it fails instead. No model is called."""
import http.client, json, os, pathlib, shutil, signal, socket, subprocess, sys, tempfile, time, unittest

ROOT = pathlib.Path(__file__).resolve().parents[3]
LAUNCHERS = ROOT / "packaging/launcher"
DOCKETD = pathlib.Path(os.environ.get("DOCKET_QA_DOCKETD") or ROOT / "target/debug/docketd")
# Everything that would switch an optional capability on, as an inherited environment could.
HOSTILE = {"DOCKET_VOICE_BIN": "/bin/true", "DOCKET_VOICE_LAUNCH": "/bin/true", "DOCKET_KERNEL_WEB": "/bin/false",
           "DOCKET_KERNEL_BROWSER": "/bin/false", "DOCKET_KERNEL_VISION": "image", "DOCKET_KERNEL_DESK": "/bin/false",
           "DOCKET_KERNEL_PAGEREAD": "on", "DOCKET_KERNEL_PAGEREAD_OBSCURA": "/bin/false",
           "DOCKET_KERNEL_COMPUTER": "fixture", "DOCKET_KERNEL_ACTIONS": "on"}


class Installed(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="qa-core-")
        self.addCleanup(tmp.cleanup)
        self.base = pathlib.Path(tmp.name)
        self.prefix = self.base / "prefix"
        for name in ("bin", "lib", "share", "venv/bin"):
            (self.prefix / name).mkdir(parents=True)
        for name in ("docket-daemon", "docket-voice", "docket-desktop"):
            shutil.copy(LAUNCHERS / name, self.prefix / "bin" / name)
        shutil.copy(LAUNCHERS / "docket-env.sh", self.prefix / "lib/docket-env.sh")
        shutil.copy(ROOT / "config/kernel-settings.json", self.prefix / "share/kernel-settings.json")
        os.symlink(sys.executable, self.prefix / "venv/bin/python")
        self.env = {"PATH": "/usr/bin:/bin", "HOME": str(self.base), "XDG_CONFIG_HOME": str(self.base / "config"),
                    "XDG_STATE_HOME": str(self.base / "state"), "DOCKET_DATA_DIR": str(self.base / "library"),
                    "DOCKET_SOCKET": str(self.base / "d.sock"), "DOCKET_SKIP_DOCTOR": "1"}

    def effective(self, **env):
        """The DOCKET_ environment a launcher hands to the service."""
        script = f'. "{self.prefix}/lib/docket-env.sh"; docket_kernel_env; env -0'
        done = subprocess.run(["bash", "-c", script], env=dict(self.env, **env), capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return dict(p.split("=", 1) for p in done.stdout.split("\0") if "=" in p)


class Launchers(Installed):
    def test_full_profile_passes_the_switches_through(self):
        got = self.effective(**HOSTILE)  # the control: without the profile these do arrive
        self.assertEqual({k: got.get(k) for k in HOSTILE}, HOSTILE)

    def test_core_profile_removes_every_switch(self):
        got = self.effective(**HOSTILE, DOCKET_PROFILE="core")
        off = {"DOCKET_KERNEL_PAGEREAD": "off", "DOCKET_KERNEL_COMPUTER": "off", "DOCKET_KERNEL_ACTIONS": "on"}
        self.assertEqual({k: got.get(k) for k in HOSTILE if got.get(k) is not None}, off)

    def test_core_profile_saved_in_provider_env(self):
        (self.base / "config/docket").mkdir(parents=True)
        (self.base / "config/docket/provider.env").write_text("DOCKET_PROFILE=core\nDOCKET_KERNEL_PAGEREAD=on\n")
        got = self.effective()
        self.assertEqual((got["DOCKET_PROFILE"], got["DOCKET_KERNEL_PAGEREAD"]), ("core", "off"))

    def test_an_unknown_profile_stops_the_launcher(self):
        done = subprocess.run(["bash", str(self.prefix / "bin/docket-daemon")], env=dict(self.env, DOCKET_PROFILE="Core"),
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 2)
        self.assertIn("unknown DOCKET_PROFILE", done.stderr)

    def test_voice_launcher_refuses(self):
        done = subprocess.run(["bash", str(self.prefix / "bin/docket-voice")], env=dict(self.env, DOCKET_PROFILE="core"),
                              capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, "voice is disabled" in done.stderr), (1, True), done.stderr)

    def test_development_launcher_refuses_voice_and_browser(self):
        for args in (["voice"], ["voices"], ["start", "--web"], ["start", "--vision", "ocr"]):
            done = subprocess.run(["bash", str(ROOT / "tooling/launch/kernel.sh"), *args, "--data", str(self.base / "dev")],
                                  env=dict(self.env, DOCKET_PROFILE="core"), capture_output=True, text=True, timeout=60)
            self.assertEqual((done.returncode, "disabled by DOCKET_PROFILE=core" in done.stderr), (1, True), args)


class Unix(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("docket", timeout=10)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(10)
        self.sock.connect(self.path)


class Service(Installed):
    """What the running daemon offers, not what the environment says."""

    def setUp(self):
        if not DOCKETD.is_file():
            if os.environ.get("DOCKET_QA_REQUIRE") == "1":
                self.fail(f"no docketd at {DOCKETD}")
            self.skipTest(f"no docketd at {DOCKETD}: the running service was NOT checked")
        super().setUp()

    def capabilities(self, **extra):
        worker = f"{sys.executable} {ROOT}/crates/docketd/tests/fixtures/fake_worker.py"
        env = dict(self.env, DOCKETD_BIN=str(DOCKETD), DOCKET_WORKER_CMD=worker, DOCKET_KERNEL_MODEL_ADDR="127.0.0.1:9",
                   DOCKET_KERNEL_EMBED_ADDR="127.0.0.1:9", OLLAMA_HOST="http://127.0.0.1:9", **HOSTILE, **extra)
        log = self.base / "docketd.log"
        with open(log, "wb") as out:
            proc = subprocess.Popen(["bash", str(self.prefix / "bin/docket-daemon")], env=env, stdout=out, stderr=out,
                                    start_new_session=True)

        def call(method, path, body=None):
            connection = Unix(env["DOCKET_SOCKET"])
            connection.request(method, path, json.dumps(body) if body else None, {"Content-Type": "application/json"})
            reply = connection.getresponse()
            data = reply.read()
            connection.close()
            return reply.status, data.decode()
        try:
            end = time.monotonic() + 60
            while True:
                try:
                    status, about = call("GET", "/v1/kernel/about")
                    if status == 200:
                        break
                except OSError:
                    pass
                self.assertTrue(proc.poll() is None and time.monotonic() < end, log.read_text(errors="replace")[-2000:])
                time.sleep(0.1)
            state = {c["name"]: c["state"] for c in json.loads(about)["capabilities"]}
            computer = json.loads(call("GET", "/v1/kernel/computer")[1])["enabled"]
            select = call("POST", "/v1/kernel/computer/window", {"app_id": "a", "window_id": "w"})[0]
            tools = [t["id"] for t in json.loads(call("GET", "/v1/kernel/tools")[1])["tools"]]
            return state, computer, select, tools
        finally:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(20)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)

    def test_full_profile_control_really_enables_them(self):
        state, computer, _, tools = self.capabilities()
        self.assertEqual((state["Browser"], computer), ("simulated", True))
        self.assertIn("computer.act", tools)
        self.assertTrue([t for t in tools if t.startswith("browser.")], tools)

    def test_core_profile_service_has_none_of_them(self):
        state, computer, select, tools = self.capabilities(DOCKET_PROFILE="core")
        self.assertEqual((state["Browser"], state["Looking at pictures"], state["Test applications on screen"]),
                         ("off", "off", "off"))
        self.assertEqual((computer, select), (False, 404))
        self.assertEqual([t for t in tools if t.startswith(("computer.", "browser.", "web."))], [])


if __name__ == "__main__":
    unittest.main()
