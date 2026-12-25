"""The source launcher: what it builds (PERF-040, PERF-041) and that it starts without a model server (PERF-009)."""
import os, pathlib, shutil, socket, subprocess, sys, tempfile, unittest

ROOT = pathlib.Path(__file__).resolve().parents[3]
LAUNCH = ROOT / "scripts/launch"


def shell(script: str, **env) -> str:
    base = {k: v for k, v in os.environ.items() if k != "PROTOC"}
    return subprocess.run(["bash", "-uc", f'. "{LAUNCH}/build.sh"; {script}'], env=dict(base, **env),
                          capture_output=True, text=True, check=True).stdout.strip()


class Build(unittest.TestCase):
    def test_the_egui_app_is_built_only_when_it_is_the_window(self):
        self.assertNotIn("docket-app", shell("docket_build_args web ''"))
        self.assertIn("-p docket-app", shell("docket_build_args egui ''"))
        self.assertNotIn("--no-default-features", shell("docket_build_args web ''"))
        self.assertIn("--no-default-features", shell("docket_build_args web /usr/bin/protoc"))

    def test_only_a_new_enough_system_compiler_is_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = pathlib.Path(tmp) / "protoc"
            for version, used in (("libprotoc 27.2", True), ("libprotoc 33.0", True), ("libprotoc 3.21.12", False),
                                  ("something else", False)):
                fake.write_text(f"#!/bin/sh\necho '{version}'\n")
                fake.chmod(0o700)
                self.assertEqual(shell("docket_system_protoc", PROTOC=str(fake)), str(fake) if used else "", version)
            self.assertEqual(shell("docket_system_protoc", PROTOC=str(fake) + "-absent"), "")


class Degraded(unittest.TestCase):
    """The real launcher and service, with the model address pointing at a closed port."""

    def test_the_service_starts_without_a_model_server(self):
        target = pathlib.Path(os.environ.get("CARGO_TARGET_DIR") or ROOT / "target")
        binary = pathlib.Path(os.environ.get("DOCKET_QA_DOCKETD") or target / "debug/docketd")
        client = binary.parent / "docket-cli"
        if not (binary.is_file() and client.is_file() and shutil.which("curl")):
            if os.environ.get("DOCKET_QA_REQUIRE") == "1":
                self.fail("missing: docketd, docket-cli or curl")
            self.skipTest("launcher start NOT checked: docketd, docket-cli or curl missing")
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            closed = probe.getsockname()[1]  # nothing listens here once the probe is closed
        with tempfile.TemporaryDirectory(prefix="dk-l-") as tmp:
            base = pathlib.Path(tmp)
            (base / "t/release").mkdir(parents=True)
            for name, source in (("docketd", binary), ("docket-cli", client), ("docket-app", client)):
                os.symlink(source, base / "t/release" / name)
            env = {k: v for k, v in os.environ.items() if not k.startswith(("DOCKET_", "ALPHA_", "KERNEL_", "XDG_"))}
            env.update(HOME=tmp, XDG_RUNTIME_DIR=tmp, DOCKET_ISOLATED="1", CARGO_TARGET_DIR=str(base / "t"),
                       KERNEL_BUILD="0", DOCKET_WORKER_PYTHON=sys.executable, KERNEL_SEMANTIC="off",
                       OLLAMA_HOST=f"http://127.0.0.1:{closed}")
            run = lambda *a: subprocess.run([str(LAUNCH / "kernel.sh"), *a, "--data", str(base / "d")], env=env,
                                            capture_output=True, text=True, timeout=120)
            try:
                started = run("start")
                self.assertEqual(started.returncode, 0, started.stderr)
                self.assertIn("no model server answers", started.stderr)
                self.assertIn("running", run("status").stdout)
            finally:
                run("stop")  # only the service this test started


if __name__ == "__main__":
    unittest.main()
