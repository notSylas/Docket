"""The Qwen scripts signal only the process they started. Scratch run folder and owned `sleep` processes; no model."""
import os
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent


def start_time(pid):
    return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]


def llama_stop(run):
    subprocess.run(["bash", str(HERE / "llama.sh"), "stop"], env={**os.environ, "LLAMA_RUN": str(run)}, check=True, timeout=30)


def test_stop_signals_the_recorded_process(tmp_path):
    server = subprocess.Popen(["sleep", "30"])
    (tmp_path / "llama.pid").write_text(f"{server.pid} {start_time(server.pid)}\n")
    llama_stop(tmp_path)
    assert server.wait(5) != 0 and not (tmp_path / "llama.pid").exists()


def test_a_reused_or_unidentified_pid_is_never_signalled(tmp_path):
    other = subprocess.Popen(["sleep", "30"])
    try:
        for record in (f"{other.pid} 1\n", f"{other.pid}\n"):
            (tmp_path / "llama.pid").write_text(record)
            llama_stop(tmp_path)
            assert other.poll() is None and not (tmp_path / "llama.pid").exists()
    finally:
        other.kill()
        other.wait()


def test_stopping_another_library_leaves_the_server_running(tmp_path):
    repo = tmp_path / "repo"
    (repo / "services" / "inference").mkdir(parents=True)
    (repo / "tooling" / "launch").mkdir(parents=True)
    for name in ("qwen4.sh", "llama.sh"):
        target = repo / "services" / "inference" / name
        target.write_bytes((HERE / name).read_bytes())
        target.chmod(0o755)
    kernel = repo / "tooling" / "launch" / "kernel.sh"
    kernel.write_text("#!/bin/sh\nexit 0\n")
    kernel.chmod(0o755)
    run = tmp_path / "runtime" / "docket-qwen4"
    run.mkdir(parents=True)
    server = subprocess.Popen(["sleep", "30"])
    (run / "llama.pid").write_text(f"{server.pid} {start_time(server.pid)}\n")
    (run / "owner").write_text(f"{tmp_path / 'library-a'}\n")
    env = {**os.environ, "XDG_RUNTIME_DIR": str(tmp_path / "runtime")}
    env.pop("LLAMA_RUN", None)

    def stop(library):
        subprocess.run([str(repo / "services" / "inference" / "qwen4.sh"), "stop", "--data", str(tmp_path / library)],
                       env=env, check=True, timeout=30)

    try:
        stop("library-b")
        assert server.poll() is None
        stop("library-a")
        assert server.wait(5) != 0
    finally:
        server.kill()
        server.wait()
