"""A PRIVATE PipeWire + WirePlumber + pipewire-pulse instance with a virtual microphone and a virtual loudspeaker.

Own XDG_RUNTIME_DIR and D-Bus session; every hardware monitor (ALSA, V4L2, libcamera, Bluetooth) is left out of the session
manager, so no real device exists in this graph and the user's audio session is never touched.
"""
import atexit, os, pathlib, re, shutil, signal, subprocess, tempfile, time

SINK, MIC_FEED, MIC = "qa_speaker", "qa_mic_feed", "qa_mic"
MIC_DESC, SINK_DESC = "QA Virtual Microphone", "QA Virtual Speaker"


def described(kind, text):
    """A module argument naming the device; the value has spaces, so both layers of quotes are needed."""
    return f"{kind}_properties='device.description=\"{text}\"'"


class AudioStack:
    def __init__(self, logdir):
        self.logdir = pathlib.Path(logdir)
        self.logdir.mkdir(parents=True, exist_ok=True)
        self.run = pathlib.Path(tempfile.mkdtemp(prefix="qav-"))
        self.procs, self.mic_modules = {}, []
        wp = self.run / "wp"
        shutil.copytree("/usr/share/wireplumber", wp)
        enable = wp / "main.lua.d/90-enable-all.lua"
        text = re.sub(r"^(alsa|v4l2|libcamera)_monitor\.enable\(\)", r"-- \1 disabled for QA", enable.read_text(), flags=re.M)
        enable.write_text(text)
        assert not re.search(r"^(alsa|v4l2|libcamera)_monitor\.enable", text, re.M)
        for d in ("config", "state"):
            (self.run / d).mkdir()
        keep = {k: v for k, v in os.environ.items() if not k.startswith(("PIPEWIRE", "PULSE", "WIREPLUMBER", "DBUS"))
                and k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        self.env = dict(keep, XDG_RUNTIME_DIR=str(self.run), XDG_CONFIG_HOME=str(self.run / "config"),
                        XDG_STATE_HOME=str(self.run / "state"), PULSE_SERVER=f"unix:{self.run}/pulse/native",
                        PULSE_COOKIE=str(self.run / "cookie"), WIREPLUMBER_DATA_DIR=str(wp), WIREPLUMBER_CONFIG_DIR=str(wp))

    def _spawn(self, name, cmd):
        log = open(self.logdir / f"{name}.log", "w")
        self.procs[name] = subprocess.Popen(cmd, env=self.env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)

    def start(self):
        atexit.register(self.stop)  # nothing of this stack outlives the suite, however a check ends
        bus, conf = self.run / "bus", self.run / "dbus.conf"
        # no service directories: nothing (file-system helpers, portals) is started on demand on this private bus
        conf.write_text(f'<busconfig><type>session</type><listen>unix:path={bus}</listen><policy context="default">'
                        '<allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>')
        self._spawn("dbus", ["dbus-daemon", f"--config-file={conf}", "--nofork"])
        self.env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={bus}"
        self._wait(bus.exists, "dbus")
        self.start_servers()
        return self

    def start_servers(self):
        self._spawn("pipewire", ["pipewire"])
        self._wait((self.run / "pipewire-0").exists, "pipewire")
        self._spawn("wireplumber", ["wireplumber"])
        self._spawn("pipewire-pulse", ["pipewire-pulse"])
        self._wait(lambda: self.pactl("info", check=False).returncode == 0, "pipewire-pulse")
        self.pactl("load-module", "module-null-sink", f"sink_name={SINK}", described("sink", SINK_DESC))
        self.pactl("set-default-sink", SINK)
        self.add_mic()
        real = [l for k in ("sinks", "sources") for l in self.pactl("list", "short", k).stdout.splitlines() if "qa_" not in l]
        if real:
            raise RuntimeError(f"private audio graph holds unexpected devices: {real}")

    def add_mic(self):
        a = self.pactl("load-module", "module-null-sink", f"sink_name={MIC_FEED}", "channel_map=mono").stdout.strip()
        b = self.pactl("load-module", "module-remap-source", f"source_name={MIC}", f"master={MIC_FEED}.monitor",
                       "channel_map=mono", described("source", MIC_DESC)).stdout.strip()
        self.mic_modules = [b, a]
        self.pactl("set-default-source", MIC)

    def remove_mic(self):
        """The microphone 'is unplugged': the source and what feeds it disappear from the graph."""
        for m in self.mic_modules:
            self.pactl("unload-module", m, check=False)
        self.mic_modules = []

    def echo(self, gain, delay_ms=40):
        """What the speaker plays also reaches the microphone, `gain` times as loud (a linear path inside the sound server).
        Returns the module to unload."""
        module = self.pactl("load-module", "module-loopback", f"source={SINK}.monitor", f"sink={MIC_FEED}", f"latency_msec={delay_ms}",
                            "source_dont_move=true", "sink_dont_move=true").stdout.strip()
        for _ in range(50):
            blocks = self.pactl("list", "sink-inputs").stdout.split("Sink Input #")[1:]
            ids = [b.split()[0] for b in blocks if f"Owner Module: {module}\n" in b]
            if ids:
                self.pactl("set-sink-input-volume", ids[0], f"{gain:.2f}")
                return module
            time.sleep(0.1)
        self.pactl("unload-module", module, check=False)
        raise RuntimeError("the echo path did not appear")

    def pactl(self, *args, check=True):
        return subprocess.run(["pactl", *args], env=self.env, capture_output=True, text=True, timeout=10, check=check)

    def _wait(self, ready, name, seconds=10):
        end = time.time() + seconds
        while time.time() < end:
            if ready():
                return
            time.sleep(0.1)
        raise RuntimeError(f"{name} did not start; see {self.logdir}")

    def stop_servers(self):
        for name in ("pipewire-pulse", "wireplumber", "pipewire"):
            self._kill(self.procs.pop(name, None))
        for f in ("pipewire-0", "pipewire-0.lock", "pipewire-0-manager", "pipewire-0-manager.lock", "pulse/native", "pulse/pid"):
            (self.run / f).unlink(missing_ok=True)

    @staticmethod
    def _kill(p):
        if p and p.poll() is None:
            p.send_signal(signal.SIGTERM)
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()

    def stop(self):
        self.stop_servers()
        self._kill(self.procs.pop("dbus", None))
        shutil.rmtree(self.run, ignore_errors=True)
