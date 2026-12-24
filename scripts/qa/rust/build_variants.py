#!/usr/bin/env python3
"""Clean builds of `docketd` under different Cargo profile settings: binary size (as built and stripped), build wall time and the
peak memory of the whole build. Settings are passed as `CARGO_PROFILE_*` variables; no manifest is edited.

    python3 scripts/qa/rust/build_variants.py --out DIR [--only NAME ...]

Every variant is built from nothing in its own target folder under DIR, which is removed afterwards (the binary is kept).
"""
import argparse, json, os, pathlib, shutil, subprocess, sys, time

ROOT = pathlib.Path(__file__).resolve().parents[3]

VARIANTS = {
    "release": ("release", {}),
    "cgu1": ("release", {"CODEGEN_UNITS": "1"}),
    "thin-lto": ("release", {"LTO": "thin"}),
    "thin-lto-cgu1": ("release", {"LTO": "thin", "CODEGEN_UNITS": "1"}),
    "fat-lto-cgu1": ("release", {"LTO": "fat", "CODEGEN_UNITS": "1"}),
    "fat-lto-cgu1-abort": ("release", {"LTO": "fat", "CODEGEN_UNITS": "1", "PANIC": "abort"}),
    "opt-s-thin-lto": ("release", {"LTO": "thin", "OPT_LEVEL": "s"}),
    "debug": ("dev", {}),
    "debug-line-tables": ("dev", {"DEBUG": "line-tables-only"}),
}


def tree_rss_kib(root: int) -> tuple[int, int]:
    """(sum, largest single process) of resident memory over the build's process tree."""
    parents, rss = {}, {}
    for entry in pathlib.Path("/proc").glob("[0-9]*"):
        try:
            parents[int(entry.name)] = int((entry / "stat").read_text().rsplit(")", 1)[1].split()[1])
            rss[int(entry.name)] = int((entry / "status").read_text().split("VmRSS:")[1].split()[0])
        except (OSError, ValueError, IndexError):
            continue
    found, frontier = [root], {root}
    while frontier:
        frontier = {pid for pid, parent in parents.items() if parent in frontier}
        found += frontier
    sizes = [rss.get(pid, 0) for pid in found]
    return sum(sizes), max(sizes)


def build(name: str, out: pathlib.Path) -> dict:
    profile, settings = VARIANTS[name]
    target = out / f"target-{name}"
    env = dict(os.environ, CARGO_TARGET_DIR=str(target))
    env.setdefault("CARGO_BUILD_JOBS", "6")
    env.update({f"CARGO_PROFILE_{profile.upper()}_{key}": value for key, value in settings.items()})
    command = ["cargo", "build", "--locked", "--offline", "-p", "docketd", "--profile", profile, "--timings"]
    load = os.getloadavg()[0]
    began, total, single = time.monotonic(), 0, 0
    with open(out / f"{name}.log", "w") as log:
        process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
        while process.poll() is None:
            now_total, now_single = tree_rss_kib(process.pid)
            total, single = max(total, now_total), max(single, now_single)
            time.sleep(0.25)
    seconds = time.monotonic() - began
    if process.returncode:
        return {"variant": name, "failed": process.returncode}
    built = target / ("debug" if profile == "dev" else profile) / "docketd"
    kept = out / f"docketd-{name}"
    shutil.copy2(built, kept)
    stripped = out / f"docketd-{name}.stripped"
    subprocess.run(["strip", "-o", str(stripped), str(kept)], check=True)
    for report in (target / "cargo-timings").glob("cargo-timing.html"):
        shutil.copy2(report, out / f"{name}.timings.html")
    shutil.rmtree(target)
    return {"variant": name, "settings": settings, "mib": round(kept.stat().st_size / 2**20, 1),
            "stripped_mib": round(stripped.stat().st_size / 2**20, 1), "build_s": round(seconds),
            "peak_build_gib": round(total / 2**20, 2), "peak_process_gib": round(single / 2**20, 2),
            "load_at_start": round(load, 1)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, help="folder for binaries, logs and results.jsonl (keep it outside the repository)")
    parser.add_argument("--only", nargs="*", choices=list(VARIANTS))
    args = parser.parse_args()
    out = pathlib.Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    for name in args.only or VARIANTS:
        row = build(name, out)
        print(json.dumps(row), flush=True)
        with open(out / "results.jsonl", "a") as results:
            results.write(json.dumps(row) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
