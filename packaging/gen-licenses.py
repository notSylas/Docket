#!/usr/bin/env python3
"""Writes THIRD_PARTY_LICENSES.md for a package: every Rust crate in the three shipped binaries' dependency graphs (from
`cargo metadata`, offline) and every Python wheel in the wheelhouse (from its METADATA), grouped by licence, plus what is
dynamically linked from the system and what is deliberately not bundled. Usage: gen-licenses.py ROOT WHEELHOUSE OUT.md"""
import collections, json, subprocess, sys, zipfile, email.parser
from pathlib import Path

root, wheelhouse, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
manifests = {"docketd + docket-app (egui)": root / "Cargo.toml",
             "docket-kivon (Tauri window)": root / "apps/desktop/src-tauri/Cargo.toml",
             "docket-voice-rd (voice runtime)": root / "services/voice/runtime/Cargo.toml"}
roots = {"docketd + docket-app (egui)": ("docketd", "docket-app"), "docket-kivon (Tauri window)": ("docket-kivon",), "docket-voice-rd (voice runtime)": ("docket-voice-rd",)}

def crates(manifest, names):
    meta = json.loads(subprocess.run(["cargo", "metadata", "--offline", "--format-version", "1", "--filter-platform", "x86_64-unknown-linux-gnu", "--manifest-path", str(manifest)],
                                     capture_output=True, text=True, check=True).stdout)
    byid = {p["id"]: p for p in meta["packages"]}
    nodes = {n["id"]: n for n in meta["resolve"]["nodes"]}
    start = [i for i, p in byid.items() if p["name"] in names]
    seen, stack = set(), list(start)
    while stack:
        i = stack.pop()
        if i in seen: continue
        seen.add(i)
        for d in nodes[i]["deps"]:
            if any(k["kind"] in (None, "build") for k in d["dep_kinds"]): stack.append(d["pkg"])
    return sorted({(byid[i]["name"], byid[i]["version"], byid[i]["license"] or "UNSPECIFIED") for i in seen if byid[i]["source"]})

lines = ["# Third-party licences in this package", "",
         "Generated from the dependency graphs at build time. Docket itself is Apache-2.0 (`licenses/LICENSE`). Licence texts for the",
         "packages below are in their source distributions and wheels; this file is the inventory, not a legal opinion.", ""]
for title, manifest in manifests.items():
    cs = crates(manifest, roots[title])
    by = collections.defaultdict(list)
    for n, v, l in cs: by[l].append(f"{n} {v}")
    lines += [f"## Rust: {title} ({len(cs)} crates)", ""]
    for l in sorted(by, key=lambda k: -len(by[k])):
        lines.append(f"- **{l}** ({len(by[l])}): " + ", ".join(by[l]) if len(by[l]) <= 12 else f"- **{l}** ({len(by[l])}): see `licenses/rust-crates.tsv`")
    lines.append("")
    with open(out.parent / "rust-crates.tsv", "a") as f:
        for n, v, l in cs: f.write(f"{title}\t{n}\t{v}\t{l}\n")
py = collections.defaultdict(list)
for w in sorted(wheelhouse.glob("*.whl")):
    with zipfile.ZipFile(w) as z:
        meta = next((n for n in z.namelist() if n.endswith(".dist-info/METADATA")), None)
        m = email.parser.Parser().parsestr(z.read(meta).decode("utf-8", "replace")) if meta else {}
    lic = (m.get("License-Expression") or "").strip()
    if not lic:
        lic = (m.get("License") or "").strip().splitlines()[0][:60] if (m.get("License") or "").strip() else ""
    if not lic:
        lic = "; ".join(c.split("::")[-1].strip() for c in (m.get_all("Classifier") or []) if c.startswith("License ::")) or "UNSPECIFIED"
    py[lic if len(lic) < 80 else lic[:77] + "..."].append(w.name.split("-")[0] + " " + w.name.split("-")[1])
lines += [f"## Python wheels ({sum(map(len, py.values()))})", ""]
for l in sorted(py, key=lambda k: -len(py[k])):
    lines.append(f"- **{l}** ({len(py[l])}): " + ", ".join(py[l]))
lines += ["", "## Linked from the system, not bundled", "",
          "- `docket-kivon`: GTK 3 and WebKitGTK 4.1 (LGPL-2.1+), loaded as shared libraries from the distribution (`libgtk-3-0t64`, `libwebkit2gtk-4.1-0`).",
          "- `docket-app`: X11/Wayland/EGL/GL client libraries from the distribution. `docketd`: glibc only.",
          "- `docket-voice-rd`: `libasound2t64` (LGPL-2.1+), `libspeexdsp1` (BSD-3-Clause), `libwebrtc-audio-processing1` (BSD-3-Clause), from the distribution; ONNX Runtime (MIT) is loaded at run time from `ORT_DYLIB_PATH` and is not shipped (the Python environment has no `onnxruntime` wheel).",
          "", "## Deliberately NOT bundled", "",
          "- Language-model and embedding weights (Ollama, `qwen3:14b`, `qwen3-embedding:0.6b`): chosen and downloaded by the user under their own licences.",
          "- Speech models (whisper, parakeet, silero VAD, text-to-speech voices) and the Docling/RapidOCR model caches: not shipped in this package; each carries its own licence, which the user accepts when obtaining it. Some of the voices and models investigated in `services/voice` have restrictive or unchecked licences (see `services/voice/REUSE_AUDIT.md`), which is why none are redistributed here.",
          "- Ollama, LibreOffice.", ""]
out.write_text("\n".join(lines))
