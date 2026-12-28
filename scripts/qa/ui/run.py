#!/usr/bin/env python3
"""Automated UI test of the Kivon window. One line to run it, from the repository:

    python3 scripts/qa/ui/run.py [--out DIR] [--no-build]

It builds the web page, the service (with the test-only `ui-test` feature) and two windows, then runs the real window
against the real service inside a sandbox with no network, its own X display, an empty home and made-up data. The model
and Google are stand-ins (standin.py). Settings: CARGO_TARGET_DIR (default cargo-target-ui-test beside the worktrees),
DOCKET_WORKER_PYTHON, DOCKET_PDFIUM_LIB, DOCKET_QA_XVFB, QA_SCRATCH, QA_KEEP=1."""
import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
# The Python environments and the private display are not in git: a worktree takes them from the main checkout.
MAIN = next((d for d in (REPO, *(p / "Docket" for p in REPO.parents)) if (d / "computer-control/visual/vendor/usr/bin/Xvfb").exists()), REPO)
TARGET = pathlib.Path(os.environ.get("CARGO_TARGET_DIR", REPO.parent.parent / "cargo-target-ui-test")).resolve()
# Not resolved: a venv's python is a link to the system one, and must be run by its own path.
PYTHON = pathlib.Path(os.environ.get("DOCKET_WORKER_PYTHON", MAIN / "agent/python/.venv/bin/python"))
PDFIUM = pathlib.Path(os.environ.get("DOCKET_PDFIUM_LIB",
                                     MAIN / "agent/python/.venv/lib/python3.12/site-packages/pypdfium2_raw/libpdfium.so"))
XVFB = pathlib.Path(os.environ.get("DOCKET_QA_XVFB", MAIN / "computer-control/visual/vendor/usr/bin/Xvfb"))
BINARIES = {"docketd": TARGET / "release/docketd-ui-test", "kivon": TARGET / "tauri/release/docket-kivon",
            "kivon-shots": TARGET / "tauri-shots/release/docket-kivon", "docketd-shipped": TARGET / "shipped/release/docketd"}
MARKERS = {"service": [b"DOCKET_GMAIL_TEST_BASE"], "window": [b"KIVON_SCRIPT", b"KIVON_CONFIRM"]}


def run(cmd, cwd, env, log):
    print("  " + " ".join(map(str, cmd)), flush=True)
    with open(log, "a") as out:
        if subprocess.run(["nice", *map(str, cmd)], cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT).returncode:
            sys.exit(f"build failed (see {log})")


def build(log):
    env = dict(os.environ, CARGO_TARGET_DIR=str(TARGET))
    tauri = REPO / "desktop/tauri"
    modules = REPO / "frontend/node_modules"
    borrowed = not modules.exists() and (MAIN / "frontend/node_modules").is_dir()
    if borrowed:  # a fresh worktree: use the main folder's packages for this build only
        modules.symlink_to(MAIN / "frontend/node_modules")
    try:
        run(["npm", "run", "-s", "build"], REPO / "frontend", env, log)
    finally:
        if borrowed:
            modules.unlink()
    run(["cargo", "build", "--release", "--offline", "-p", "docketd", "--features", "docketd/ui-test"], REPO, env, log)
    shutil.copy2(TARGET / "release/docketd", BINARIES["docketd"])
    # The service exactly as it ships, to show the test-only switch is not in it.
    run(["cargo", "build", "--release", "--offline", "-p", "docketd"], REPO, dict(env, CARGO_TARGET_DIR=str(TARGET / "shipped")), log)
    run(["cargo", "build", "--release", "--offline"], tauri, dict(env, CARGO_TARGET_DIR=str(TARGET / "tauri")), log)
    run(["cargo", "build", "--release", "--offline", "--features", "shots"], tauri,
        dict(env, CARGO_TARGET_DIR=str(TARGET / "tauri-shots")), log)


def shipped_check():
    """The test-only switches are compiled out of what ships, and present in the test builds (so the check can fail)."""
    lines, ok = [], True
    for kind, shipped_bin, test_bin in (("service", "docketd-shipped", "docketd"), ("window", "kivon", "kivon-shots")):
        shipped_bytes, test_bytes = BINARIES[shipped_bin].read_bytes(), BINARIES[test_bin].read_bytes()
        for marker in MARKERS[kind]:
            shipped, test = marker in shipped_bytes, marker in test_bytes
            ok &= not shipped and test
            lines.append(f"{marker.decode()}: shipped {kind} {'CONTAINS' if shipped else 'lacks'} it, test {kind} {'contains' if test else 'LACKS'} it")
    return ok, lines


# The two layout models PDF import needs, if this computer has them: only those folders, never the rest of the cache.
HF_HOME = pathlib.Path(os.environ.get("HF_HOME", pathlib.Path.home() / ".cache/huggingface"))
PDF_MODELS = [p for p in (HF_HOME / "hub" / f"models--docling-project--{n}" for n in ("docling-layout-heron", "docling-models")) if p.is_dir()]
# A model folder may link to single files in the cache's shared store: those files too, by name.
PDF_MODELS += sorted({f.resolve() for d in PDF_MODELS for f in d.glob("snapshots/**/*") if f.is_symlink() and not f.resolve().is_relative_to(d)})


def sandbox(work):
    """No network, no home, no way to the person's display or keyring. Only the work folder can be written."""
    cmd = ["bwrap", "--die-with-parent", "--new-session", "--unshare-all", "--clearenv",
           "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "HOME", "/tmp/home", "--setenv", "LANG", "C.UTF-8",
           "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
           "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
           "--symlink", "usr/bin", "/bin", "--symlink", "usr/sbin", "/sbin", "--ro-bind", "/etc", "/etc", "--ro-bind", "/sys", "/sys",
           "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--dir", "/tmp/home"]
    for path in (REPO, PYTHON.parents[1], PDFIUM.parent, XVFB, TARGET, *PDF_MODELS):
        cmd += ["--ro-bind", str(path), str(path)]
    return cmd + ["--bind", str(work), str(work), "--ro-bind", str(HERE / "xdg-open"), "/usr/bin/xdg-open", "--chdir", str(work)]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=pathlib.Path, default=REPO.parent.parent / "reports/ui-test")
    parser.add_argument("--no-build", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    for needed in (XVFB, PYTHON, PDFIUM):
        if not needed.exists():
            sys.exit(f"missing {needed}")
    if not args.no_build:
        (out / "build.log").write_text("")
        build(out / "build.log")
    ok, lines = shipped_check()
    print("\n".join(lines), flush=True)
    work = pathlib.Path(tempfile.mkdtemp(prefix="kivon-ui-", dir=os.environ.get("QA_SCRATCH")))
    for d in ("logs", "shots"):
        (work / d).mkdir()
    paths = {k: str(v) for k, v in BINARIES.items()}
    paths.update(repo=str(REPO), python=str(PYTHON), pdfium=str(PDFIUM), xvfb=str(XVFB), hf_home=str(HF_HOME), shipped={"ok": ok, "lines": lines})
    (work / "paths.json").write_text(json.dumps(paths))
    try:
        rc = subprocess.run(sandbox(work) + ["/usr/bin/python3", str(HERE / "driver.py"), str(work)], timeout=1500).returncode
    except subprocess.TimeoutExpired:
        rc = 2
    for d in ("logs", "shots"):
        shutil.rmtree(out / d, ignore_errors=True)
        shutil.copytree(work / d, out / d)
    for name in ("results.json", "results.md"):
        if (work / name).exists():
            shutil.copy2(work / name, out / name)
    if not os.environ.get("QA_KEEP"):
        shutil.rmtree(work, ignore_errors=True)
    else:
        print("kept", work)
    print(f"results in {out}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
