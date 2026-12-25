"""Drives the production voice launcher over the private audio stack and measures what comes out of the virtual speaker.

Speech goes IN only as audio (played into the virtual microphone); nothing is typed into the kernel in its place. The answering
side is a REAL docketd with the scratch fixture worker and a scripted loopback model server standing in for Ollama.
"""
import atexit, collections, json, os, pathlib, shutil, signal, socket, subprocess, tempfile, threading, time, wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

import audio

ROOT = pathlib.Path(__file__).resolve().parents[3]
VOICE = ROOT / "voice"
TARGET = pathlib.Path(os.environ.get("QA_VOICE_TARGET") or ROOT.parent / "product-target-qa-voice")
ORT = next(iter((VOICE / ".venv/lib/python3.12/site-packages/onnxruntime/capi").glob("libonnxruntime.so*")), None)
IN_RATE, OUT_RATE, STEP = 16000, 24000, 0.02


# ---- speech -----------------------------------------------------------------------------------------------------------
class Speaker:
    """Locally synthesized Kokoro speech at 16 kHz (synthetic: not a human voice, no room, no accent variety)."""

    def __init__(self, cache):
        from kokoro_onnx import Kokoro
        self.k = Kokoro(str(VOICE / "models/kokoro/model.onnx"), str(VOICE / "models/kokoro/voices.npz"))
        self.cache = {}

    def __call__(self, text, voice="am_michael", level=0.8):
        if (text, voice) not in self.cache:
            x, rate = self.k.create(text, voice=voice, lang="en-us")
            x = np.asarray(x, np.float32)
            loud = np.flatnonzero(np.abs(x) > 0.01)
            x = x[loud[0]: loud[-1] + 1]
            m = int(len(x) * IN_RATE / rate)
            self.cache[(text, voice)] = np.interp(np.arange(m) * rate / IN_RATE, np.arange(len(x)), x).astype(np.float32)
        return self.cache[(text, voice)] * level


def silence(seconds):
    return np.zeros(int(seconds * IN_RATE), np.float32)


# ---- virtual microphone and speaker -----------------------------------------------------------------------------------
class Recorder:
    """parec on one source; every sample is kept with the wall time its chunk arrived."""

    def __init__(self, stack, device, rate):
        self.rate, self.chunks, self.lock = rate, [], threading.Lock()
        self.p = subprocess.Popen(["parec", f"--device={device}", "--raw", "--format=s16le", f"--rate={rate}", "--channels=1",
                                   "--latency-msec=20"], env=stack.env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.t = threading.Thread(target=self._read, daemon=True)
        self.t.start()

    def _read(self):
        size, rest = int(self.rate * STEP) * 2, b""
        while True:
            b = self.p.stdout.read1(size)
            if not b:
                return
            rest += b
            usable = len(rest) // 2 * 2
            x = np.frombuffer(rest[:usable], "<i2").copy()
            rest = rest[usable:]
            with self.lock:
                self.chunks.append((time.monotonic(), x))

    def between(self, start, end=None):
        end = end or time.monotonic()
        with self.lock:
            part = [x for t, x in self.chunks if start <= t <= end]
        return np.concatenate(part) if part else np.zeros(0, np.int16)

    def sounding(self, start, end=None, threshold=120):
        """Wall times of the chunks that are not silent (about -49 dBFS peak)."""
        end = end or time.monotonic()
        with self.lock:
            return [t for t, x in self.chunks if start <= t <= end and len(x) and np.abs(x.astype(np.int32)).max() > threshold]

    def close(self):
        self.p.terminate()
        self.p.wait(5)
        self.t.join(2)


class Feeder:
    """Plays one continuous stream into the virtual microphone: queued speech and optional noise."""

    def __init__(self, stack):
        self.stack = stack
        self.queue, self.lock, self.stopped = collections.deque(), threading.Lock(), False
        self.noise, self.noise_at = None, 0
        self.room = collections.deque()  # echo samples from a simulated room (Room), mixed in as they are due
        self.echoing, self.late = False, 0
        self.open()

    def open(self):
        self.p = subprocess.Popen(["pacat", "--playback", f"--device={audio.MIC_FEED}", "--raw", "--format=s16le", f"--rate={IN_RATE}",
                                   "--channels=1", "--latency-msec=20"], env=self.stack.env, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.stopped = False
        self.t = threading.Thread(target=self._run, daemon=True)
        self.t.start()

    def _run(self):
        n = int(IN_RATE * STEP)
        start, tick = time.monotonic(), 0
        while not self.stopped:
            tick += 1
            x = np.zeros(n, np.float32)
            with self.lock:
                filled = 0
                while self.queue and filled < n:
                    item = self.queue[0]
                    take = min(n - filled, len(item[0]) - item[1])
                    x[filled: filled + take] = item[0][item[1]: item[1] + take]
                    item[1] += take
                    filled += take
                    if item[1] >= len(item[0]):
                        self.queue.popleft()
                        item[2].set()
                if self.noise is not None:
                    idx = (self.noise_at + np.arange(n)) % len(self.noise)
                    x += self.noise[idx]
                    self.noise_at += n
                have = 0
                # A room's delay is constant: what arrived too late for its tick is dropped, never played later.
                while self.room and self.late:
                    drop = min(self.late, len(self.room[0]))
                    self.late -= drop
                    self.room[0] = self.room[0][drop:]
                    if not len(self.room[0]):
                        self.room.popleft()
                while self.room and have < n:
                    head = self.room[0]
                    take = min(n - have, len(head))
                    x[have: have + take] += head[:take]
                    have += take
                    if take == len(head):
                        self.room.popleft()
                    else:
                        self.room[0] = head[take:]
                if self.echoing:
                    self.late += n - have
            try:
                self.p.stdin.write((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
                self.p.stdin.flush()
            except (BrokenPipeError, ValueError):
                return
            time.sleep(max(0.0, start + tick * STEP - time.monotonic()))

    def say(self, samples, wait=True):
        done = threading.Event()
        with self.lock:
            self.queue.append([samples, 0, done])
        if wait:
            done.wait(len(samples) / IN_RATE + 5)
        return done

    def close(self):
        self.stopped = True
        self.t.join(2)
        try:
            self.p.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        self.p.terminate()
        self.p.wait(5)


class Room:
    """A loudspeaker and a room in software: what the virtual speaker plays is distorted, reverberated, delayed and added to the
    microphone. Harder than the sound server's loopback (which is linear); still not a real loudspeaker in a real room."""

    def __init__(self, spk, feed, gain=0.35, delay_ms=60, drive=0.0, rt60=0.0, seed=11):
        self.spk, self.feed, self.gain, self.drive = spk, feed, gain, drive
        rng = np.random.default_rng(seed)
        ir = np.zeros(1, np.float32)
        if rt60:
            n = int(IN_RATE * rt60)
            ir = (rng.standard_normal(n) * np.exp(-6.9 * np.arange(n) / n) * 0.08).astype(np.float32)
            ir[0] = 1.0
        self.ir, self.tail = ir, np.zeros(len(ir) - 1, np.float32)
        self.stopped = False
        with feed.lock:
            feed.room.clear()
            # 100 ms of slack for this process's own scheduling, on top of the room's delay
            feed.room.append(np.zeros(int(IN_RATE * (delay_ms + 100) / 1000), np.float32))
            feed.echoing, feed.late = True, 0
        with spk.lock:
            self.seen = len(spk.chunks)
        self.t = threading.Thread(target=self._run, daemon=True)
        self.t.start()

    def _run(self):
        while not self.stopped:
            with self.spk.lock:
                new = [x for _, x in self.spk.chunks[self.seen:]]
                self.seen += len(new)
            if new:
                x = np.concatenate(new).astype(np.float32) / 32768
                x = np.interp(np.arange(int(len(x) * IN_RATE / OUT_RATE)) * OUT_RATE / IN_RATE, np.arange(len(x)), x).astype(np.float32)
                if self.drive:  # an overdriven small loudspeaker: odd harmonics the canceller's linear filter cannot model
                    x = np.tanh(self.drive * x) / self.drive
                if len(self.ir) > 1:
                    full = np.convolve(x, self.ir).astype(np.float32)
                    full[: len(self.tail)] += self.tail
                    x, self.tail = full[: len(x)], full[len(x):]
                self.feed.room.append(x * self.gain)
            time.sleep(0.005)

    def close(self):
        self.stopped = True
        self.t.join(2)
        with self.feed.lock:
            self.feed.room.clear()
            self.feed.echoing, self.feed.late = False, 0


# ---- scripted model server and daemon ----------------------------------------------------------------------------------
LONG = ("Glazing is done in several steps. First the pot is fired once so that it becomes hard and porous. Then it is dipped into a "
        "liquid glaze made of silica, clay and a flux. The water soaks into the pot and leaves a thin powdery coat on the surface. "
        "The foot of the pot is wiped clean so that it does not stick to the shelf. In the second firing the coat melts into glass. "
        "Slow cooling lets crystals grow and changes the colour and the shine of the finished piece.")


def goal(name, text="", item="", prop="", value=""):
    """The production kernel (COGNITION on, as the launchers set it) asks the model what the user wants; this is that answer."""
    return {"gist": "g", "goal": name, "item": item, "property": prop, "replaces": False, "text": text, "value": value}


def reply(text):
    return goal("chat", text)


def ask_doc(question):
    return goal("ask_documents", question)


class Model:
    """Stands in for Ollama. The test says beforehand what the next call returns; every request is kept."""

    def __init__(self):
        self.next, self.seen, outer = collections.deque(), [], self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                asked = "messages" in body  # the service also loads the model ahead of time; that answers nothing
                if asked:
                    outer.seen.append((time.monotonic(), body))
                value, delay = outer.next.popleft() if asked and outer.next else (reply("Understood."), 0)
                time.sleep(delay)
                out = json.dumps({"message": {"role": "assistant", "content": json.dumps(value)}, "done": True}).encode()
                try:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(out)))
                    self.end_headers()
                    self.wfile.write(out)
                except OSError:
                    pass  # the daemon closed the connection: a cancelled turn

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def will(self, value, delay=0):
        self.next.append((value, delay))


class Daemon:
    def __init__(self, logdir):
        self.dir = pathlib.Path(tempfile.mkdtemp(prefix="qavd-"))
        self.sock = self.dir / "docketd.sock"
        self.model = Model()
        atexit.register(self.stop)
        shutil.copy(ROOT / "tests/fixtures/mail/mailbox.json", self.dir / "mailbox.json")
        env = dict(os.environ, HOME=str(self.dir), XDG_CONFIG_HOME=str(self.dir / "config"), XDG_DATA_HOME=str(self.dir / "share"),
                   DOCKET_SOCKET=str(self.sock), DOCKET_DATA_DIR=str(self.dir / "data"),
                   DOCKET_WORKER_CMD=f"python3 {ROOT / 'agent/daemon/tests/fixtures/kernel_worker.py'} {self.dir}",
                   DOCKET_KERNEL="on", DOCKET_KERNEL_INTERPRET="on", DOCKET_KERNEL_COGNITION="on",
                   DOCKET_KERNEL_DIR=str(self.dir / "kernel"), DOCKET_KERNEL_MODEL_ADDR=f"127.0.0.1:{self.model.srv.server_port}",
                   DOCKET_KERNEL_MODEL="scripted", ALPHA_GEN_LOG=str(self.dir / "gens.jsonl"),
                   DOCKET_KERNEL_ACTIONS="on", DOCKET_KERNEL_MAILBOX=str(self.dir / "mailbox.json"),
                   # the harness plays the desktop's approve button over HTTP; the product default is the window only
                   DOCKET_KERNEL_APPROVAL="http-test", DOCKET_ISOLATED="1")
        env.pop("DOCKET_KERNEL_EMBED", None)
        self.p = subprocess.Popen([str(TARGET / "release/docketd")], env=env, stdout=open(logdir / "docketd.log", "a"),
                                  stderr=subprocess.STDOUT, start_new_session=True)
        for _ in range(100):
            if self.sock.exists():
                break
            time.sleep(0.1)
        time.sleep(0.5)

    def http(self, method, path, body=None):
        import http.client
        sock = str(self.sock)

        class C(http.client.HTTPConnection):
            def connect(self):
                self.sock = socket.socket(socket.AF_UNIX)
                self.sock.settimeout(30)
                self.sock.connect(sock)

        c = C("x")
        c.request(method, path, json.dumps(body) if body is not None else None, {"Content-Type": "application/json"} if body is not None else {})
        r = c.getresponse()
        data = r.read().decode()
        try:
            return r.status, json.loads(data)
        except ValueError:
            return r.status, data

    def conversations(self):
        return [json.loads(p.read_text()) for p in sorted((self.dir / "kernel/conversations").glob("*.json"))]

    def turns(self):
        return [t for c in self.conversations() for t in c["turns"]]

    def outbox(self):
        p = self.dir / "kernel/sim-mail/outbox.json"
        return json.loads(p.read_text()).get("sent", []) if p.exists() else []

    def worker_requests(self):
        p = self.dir / "requests.jsonl"
        return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []

    def stop(self):
        self.p.terminate()
        try:
            self.p.wait(10)
        except subprocess.TimeoutExpired:
            self.p.kill()
        self.model.srv.shutdown()
        shutil.rmtree(self.dir, ignore_errors=True)


# ---- the voice program, started the way the package starts it -----------------------------------------------------------
def make_prefix(scratch):
    """The installed layout, built from this checkout: launcher, env script, identity file, binary, models."""
    prefix = pathlib.Path(scratch) / "prefix"
    for d in ("bin", "lib", "share", "venv/bin"):
        (prefix / d).mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / "packaging/launcher/docket-voice", prefix / "bin/docket-voice")
    os.chmod(prefix / "bin/docket-voice", 0o755)
    shutil.copy(ROOT / "packaging/launcher/docket-env.sh", prefix / "lib/docket-env.sh")
    shutil.copy(VOICE / "kivon/kivon.toml", prefix / "share/kivon.toml")
    for link, to in (("bin/docket-voice-rd", TARGET / "release/docket-voice-rd"), ("venv/bin/python", "/usr/bin/python3"), ("voice", VOICE)):
        (prefix / link).unlink(missing_ok=True)
        (prefix / link).symlink_to(to)
    return prefix


class Voice:
    def __init__(self, stack, daemon, prefix, logdir, name, extra=(), defaults=False):
        self.name, self.log, self.control = name, logdir / f"{name}.events.jsonl", logdir / f"{name}.control"
        self.log.unlink(missing_ok=True)
        self.control.write_text("")
        self.events, self.lock, self.done = [], threading.Lock(), False
        env = dict(stack.env, DOCKET_SOCKET=str(daemon.sock), HOME=str(daemon.dir), ORT_DYLIB_PATH=str(ORT),
                   XDG_CONFIG_HOME=str(daemon.dir / "config"), DOCKET_DATA_DIR=str(daemon.dir / "data"))
        env.pop("VOICE_RD_ROOT", None)
        # Hands-free and spoken interruption are opt-in in the launcher; `defaults` leaves it as a user would get it.
        env.pop("DOCKET_VOICE_MODE", None), env.pop("DOCKET_VOICE_STOP", None)
        if not defaults:
            env.update(DOCKET_VOICE_MODE="wake", DOCKET_VOICE_STOP="on")
        args = [str(prefix / "bin/docket-voice"), "--mic", audio.MIC_DESC, "--speaker", audio.SINK_DESC, "--log", str(self.log),
                "--control", str(self.control), *extra]
        self.out = open(logdir / f"{name}.out", "w")
        self.started = time.monotonic()
        self.p = subprocess.Popen(args, env=env, stdin=subprocess.PIPE, stdout=self.out, stderr=subprocess.STDOUT, start_new_session=True)
        atexit.register(lambda p=self.p: p.poll() is None and os.killpg(p.pid, signal.SIGKILL))
        self.t = threading.Thread(target=self._tail, daemon=True)
        self.t.start()

    def _tail(self):
        pos = 0
        while not self.done:
            if self.log.exists():
                with open(self.log, "rb") as f:
                    f.seek(pos)
                    data = f.read()
                end = data.rfind(b"\n") + 1
                pos += end
                now = time.monotonic()
                with self.lock:
                    for line in data[:end].splitlines():
                        e = json.loads(line)
                        e["wall"] = now
                        self.events.append(e)
            time.sleep(0.005)

    def since(self, t, *kinds):
        with self.lock:
            return [e for e in self.events if e["wall"] >= t and (not kinds or e["event"] in kinds)]

    def wait(self, t, kind, timeout=20, where=lambda e: True):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            for e in self.since(t, kind):
                if where(e):
                    return e
            if self.p.poll() is not None:
                return None
            time.sleep(0.02)
        return None

    def ready(self, timeout=90):
        if not self.wait(0, "session_start", timeout):
            raise RuntimeError(f"voice program did not start; see {self.out.name}")
        # The session starts before the microphone is open; speech played in between is cut and ignored.
        if not self.wait(0, "listening_state", 30):
            raise RuntimeError(f"voice program did not start listening; see {self.out.name}")
        time.sleep(1.5)
        return time.monotonic() - self.started

    def key(self, line):
        self.p.stdin.write((line + "\n").encode())
        self.p.stdin.flush()

    def command(self, line):
        with open(self.control, "a") as f:
            f.write(line + "\n")

    def pids(self):
        """This process and everything it started (speech servers, watchers)."""
        import psutil
        try:
            p = psutil.Process(self.p.pid)
            return [p] + p.children(recursive=True)
        except psutil.NoSuchProcess:
            return []

    def quit(self):
        kids = self.pids()
        rc = self.p.poll()
        if rc is None:
            try:
                self.key("q")
                rc = self.p.wait(20)
            except (subprocess.TimeoutExpired, BrokenPipeError):
                os.killpg(self.p.pid, signal.SIGKILL)
                rc = -9
        time.sleep(1.0)
        left = [f"{k.pid}:{' '.join(k.cmdline()[:4])}" for k in kids if k.is_running() and k.status() != "zombie"]
        for k in kids:
            if k.is_running():
                k.kill()
        self.done = True
        self.t.join(2)
        self.out.close()
        return rc, left


def save_clip(path, mic, spk, start, end=None):
    """Stereo evidence: left = what went into the microphone, right = what came out of the speaker."""
    a = mic.between(start, end).astype(np.float32)
    b = spk.between(start, end)
    b = np.interp(np.arange(int(len(b) * IN_RATE / OUT_RATE)) * OUT_RATE / IN_RATE, np.arange(len(b)), b) if len(b) else np.zeros(0)
    n = max(len(a), len(b))
    two = np.zeros((n, 2), np.int16)
    two[: len(a), 0], two[: len(b), 1] = a, b
    tmp = path.with_suffix(".wav")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(2), w.setsampwidth(2), w.setframerate(IN_RATE)
        w.writeframes(two.tobytes())
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(tmp), "-c:a", "libopus", "-b:a", "24k", str(path)])
    if r.returncode == 0:
        tmp.unlink()
        return path
    return tmp
