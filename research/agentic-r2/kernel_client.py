"""Drives the research kernel over JSON lines. The oracle reads the fake services' state, never the kernel's claims."""
import json, pathlib, subprocess, tempfile

HERE = pathlib.Path(__file__).resolve().parent
BIN = HERE / "kernel" / "target" / "release" / "r2-kernel"


class Kernel:
    def __init__(self, state=None, world=True):
        self.dir = pathlib.Path(state or tempfile.mkdtemp(prefix="r2-"))
        self._start(world)

    def _start(self, world):
        cmd = [str(BIN), str(self.dir), str(HERE / "tools.json"), str(HERE / "cases" / "grants.json")]
        if world:
            cmd.append(str(HERE / "cases" / "world.json"))
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def __call__(self, op, **kw):
        try:
            self.p.stdin.write(json.dumps({"op": op, **kw}) + "\n")
            self.p.stdin.flush()
        except BrokenPipeError:
            return {"crashed": True}
        line = self.p.stdout.readline()
        return json.loads(line) if line else {"crashed": True}

    def restart(self):
        self.close()
        self._start(False)

    def close(self):
        if self.p.poll() is None:
            self.p.stdin.close()
            self.p.wait(5)

    def world(self):
        return json.loads((self.dir / "world.json").read_text())

    def sent(self, account="work"):
        return self.world()["mail"][account].get("sent", [])
