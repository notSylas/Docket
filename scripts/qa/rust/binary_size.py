#!/usr/bin/env python3
"""What fills a binary that still has its symbols: ELF sections, and code and data by the crate that names each symbol.

    python3 scripts/qa/rust/binary_size.py target/release/docketd [--top 25]

A generic function is counted for the first crate in its name (`core::ptr::drop_in_place<lance::..>` counts as `lance`, the type it
was made for), so the figures say which libraries bring the code in, not who wrote it.
"""
import argparse, collections, re, subprocess, sys

STD = {"core", "alloc", "std", "compiler_builtins"}


def crate(symbol: str) -> str:
    names = [n for n in re.findall(r"(?<![\w:])([a-z_][a-z0-9_]*)(?:\[[0-9a-f]+\])?::", symbol)]
    outside = [n for n in names if n not in STD]
    if outside:
        return outside[0]
    if names:
        return "std"
    return "(C and unnamed)"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--top", type=int, default=25)
    args = parser.parse_args()
    run = lambda *command: subprocess.run(command, check=True, capture_output=True, text=True).stdout  # noqa: E731
    sections = [line.split() for line in run("size", "-A", "-d", args.binary).splitlines()]
    sections = sorted(((int(r[1]), r[0]) for r in sections if len(r) == 3 and r[0].startswith(".")), reverse=True)
    print("sections (MiB)")
    for size, name in sections[:8]:
        print(f"  {size / 2**20:8.1f}  {name}")
    totals: collections.Counter = collections.Counter()
    for line in run("nm", "--print-size", "--demangle", "--radix=d", args.binary).splitlines():
        parts = line.split(" ", 3)
        if len(parts) == 4 and parts[1].isdigit() and parts[2] in "tTrRdDwWvV":
            totals[crate(parts[3])] += int(parts[1])
    everything = sum(totals.values())
    print(f"symbols by crate (MiB), {everything / 2**20:.1f} in all")
    for name, size in totals.most_common(args.top):
        print(f"  {size / 2**20:8.1f}  {100 * size / everything:4.1f}%  {name}")
    groups = {"lance*": "lance", "datafusion*": "datafusion", "arrow*, parquet": ("arrow", "parquet")}
    for label, prefix in groups.items():
        size = sum(v for k, v in totals.items() if k.startswith(prefix))
        print(f"  group {label}: {size / 2**20:.1f} MiB, {100 * size / everything:.1f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
