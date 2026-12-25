#!/usr/bin/env python3
"""Writes THIRD_PARTY_LICENSES.md for a package: every Rust crate in the three shipped binaries' dependency graphs (from
`cargo metadata`, offline) and every Python wheel in the wheelhouse (from its METADATA), grouped by licence, plus what is
dynamically linked from the system and what is deliberately not bundled. The licence and notice files that the crates and
wheels carry are copied into `texts/` beside the inventory, and packages that carry none are listed in it.
Usage: gen-licenses.py ROOT WHEELHOUSE OUT.md [--with-models]"""
import collections, json, re, subprocess, sys, zipfile, email.parser
from pathlib import Path

root, wheelhouse, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
with_models = "--with-models" in sys.argv[4:]
NOTICE = re.compile(r"(^|/)(licen[cs]e|copying|notice|unlicense|copyright)[^/]*$", re.I)
texts, no_text = out.parent / "texts", []

def keep(package, files):
    """files: (name, bytes). A package with none is listed, so that the gap can be filled before release."""
    if not files:
        no_text.append(package)
    for name, body in files:
        target = texts / package.replace(" ", "-") / name.replace("/", "_")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)

kept = set()
manifests = {"docketd + docket-app (egui)": root / "Cargo.toml",
             "docket-kivon (Tauri window)": root / "desktop/tauri/Cargo.toml",
             "docket-voice-rd (voice runtime)": root / "voice/runtime/Cargo.toml"}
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
    for i in seen:
        p = byid[i]
        if p["source"] and (p["name"], p["version"]) not in kept:
            kept.add((p["name"], p["version"]))
            folder = Path(p["manifest_path"]).parent
            keep(f"{p['name']} {p['version']}", [(f.name, f.read_bytes()) for f in sorted(folder.iterdir()) if f.is_file() and NOTICE.search(f.name)])
    return sorted({(byid[i]["name"], byid[i]["version"], byid[i]["license"] or "UNSPECIFIED") for i in seen if byid[i]["source"]})

lines = ["# Third-party licences in this package", "",
         "Generated from the dependency graphs at build time. Docket itself is Apache-2.0 (`licenses/LICENSE`). The licence texts that",
         "the packages below carry are in `licenses/texts/`; this file is the inventory, not a legal opinion.", ""]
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
        inside = [n for n in z.namelist() if ".dist-info/" in n and NOTICE.search(n.split(".dist-info/", 1)[1])]
        if not w.name.startswith("docket-"):
            keep(" ".join(w.name.split("-")[:2]), [(n.split(".dist-info/", 1)[1], z.read(n)) for n in inside])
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
          "- Language-model and embedding weights (Ollama, `qwen3.5:9b-q4_K_M`, `qwen3-embedding:0.6b`): chosen and downloaded by the user under their own licences.",
          "- Speech models (whisper, parakeet, silero VAD, text-to-speech voices): not shipped in this package; each carries its own licence, which the user accepts when obtaining it. Some of the voices and models investigated in `voice` have restrictive or unchecked licences (see `voice/REUSE_AUDIT.md`), which is why none are redistributed here. The `supertonic` voice is under an OpenRAIL licence, which restricts what it may be used for; the alternative voice requires CC-BY attribution.",
          *([] if with_models else ["- The Docling and RapidOCR model caches: not shipped; each carries its own licence."]),
          "- Ollama, LibreOffice.", ""]
if with_models:
    lines += ["## Model files in this package", "",
              "- Docling layout and table-structure models (`docling-project` on huggingface.co), RapidOCR/PP-OCR models and the Qwen3-Embedding tokenizer files, each under the licence its publisher states. Their texts are not collected here: check them before redistributing.", ""]
if no_text:
    lines += [f"## Packages that carry no licence file ({len(no_text)})", "",
              "Their texts have to be added by hand before the package is redistributed.", "", ", ".join(sorted(no_text)), ""]
out.write_text("\n".join(lines))
