#!/usr/bin/env bash
# Builds the Docket Linux package from the COMMITTED state of this checkout (git archive HEAD into a scratch folder), so
# uncommitted or concurrent edits never enter it and the recorded commit is exactly what was built.
#   OUT=/path/to/outdir  PIP=/path/to/pip  WHEEL_SOURCE=<wheelhouse>  LOCK=packaging/requirements-lock-cpu.txt \
#   CARGO_TARGET_DIR=<scratch>  WITH_MODELS=0  [VOICE_SYSROOT=<folder holding usr/ with speexdsp+webrtc dev files>]
#   [OBSCURA_ARCHIVE=<patched docket-obscura-*.tar.gz>]  ./packaging/build-dev-preview.sh
# Builds (offline, release, --locked): docketd + docket-cli + docket-app (egui), docket-kivon (Tauri window; needs node + `npm ci --offline`
# from the npm cache, and libwebkit2gtk-4.1-dev + libgtk-3-dev), docket-voice-rd (needs VOICE_SYSROOT, else the voice runtime is left out).
# Paths of the build machine are removed from the binaries (--remap-path-prefix). FROM_WORKTREE=1 builds the working tree instead
# (refuses if files that enter the package are modified).
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROOT="$REPO"
OUT="${OUT:?set OUT}"; PIP="${PIP:?set PIP}"; HF_SRC="${HF_SRC:-$HOME/.cache/huggingface/hub}"
# WITH_MODELS=0 builds a package without the Docling/OCR model caches (nothing is read from the host; PDF import then needs the
# models installed afterwards, see README-INSTALL.md). Default 1 keeps the earlier behaviour.
WITH_MODELS="${WITH_MODELS:-1}"
if [ "$WITH_MODELS" = 1 ]; then
  RAPIDOCR_MODELS="${RAPIDOCR_MODELS:?set RAPIDOCR_MODELS to a rapidocr/models directory that already holds the OCR models (or WITH_MODELS=0)}"
fi
# The commit is read ONCE, here at the start, and recorded as built (a later concurrent commit cannot change it).
FULL_SHA="$(git -C "$REPO" rev-parse HEAD)"; SHA="${FULL_SHA:0:12}"; export FULL_SHA
# Fail if tracked files in packaged paths differ from HEAD (staged or unstaged), in either mode.
if [ -n "$(git -C "$REPO" status --porcelain --untracked-files=no -- PRIVACY.md agent desktop frontend voice packaging config scripts/keyring_key.py Cargo.toml Cargo.lock)" ]; then echo "error: tracked files that go into the package are modified; commit first." >&2; exit 1; fi
if [ "${FROM_WORKTREE:-0}" = 1 ]; then :
else
  EXPORT="$(mktemp -d "${TMPDIR:-/tmp}/docket-export.XXXXXX")"; trap 'rm -rf "$EXPORT"' EXIT
  git -C "$REPO" archive "$FULL_SHA" | tar -x -C "$EXPORT"; ROOT="$EXPORT"
fi
LOCK="${LOCK:-$ROOT/packaging/requirements-lock.txt}"
EXTRA_WHEELS="${EXTRA_WHEELS:-}"   # optional directory of wheels to add (for example CPU-only torch)
NAME="${NAME_PREFIX:-docket-dev-preview}-0.1.0+$SHA-linux-x86_64"
mkdir -p "$OUT"
STAGE="$OUT/$NAME"
if [ -e "$STAGE" ] || [ -e "$OUT/$NAME.tar" ]; then
  echo "error: candidate already exists: $STAGE; choose a new output directory or name." >&2; exit 1
fi
mkdir "$STAGE"
mkdir -p "$STAGE"/{bin,wheelhouse,models/hf,models/rapidocr,launcher,share/voice/tools,share/voice/kivon,docs,licenses}

TARGET_BASE="${CARGO_TARGET_DIR:-$OUT/target}"; unset CARGO_TARGET_DIR
export RUSTFLAGS="${RUSTFLAGS:-} --remap-path-prefix=$ROOT=/src --remap-path-prefix=$HOME=/build-home --remap-path-prefix=$TARGET_BASE=/build-target"
( cd "$ROOT" && CARGO_TARGET_DIR="$TARGET_BASE/ws" cargo build --release --workspace --locked --offline )
install -m 0755 "$TARGET_BASE/ws/release/docket-app" "$TARGET_BASE/ws/release/docketd" "$TARGET_BASE/ws/release/docket-cli" "$STAGE/bin/"
# The Renaissance window: web page first (embedded into the binary at compile time), then the Tauri shell.
( cd "$ROOT/frontend" && npm ci --offline --no-audit --no-fund >/dev/null && npm run -s build )
( cd "$ROOT/desktop/tauri" && CARGO_TARGET_DIR="$TARGET_BASE/tauri" cargo build --release --locked --offline )
install -m 0755 "$TARGET_BASE/tauri/release/docket-kivon" "$STAGE/bin/"
WITH_VOICE=0
if [ -n "${VOICE_SYSROOT:-}" ]; then
  ( cd "$ROOT/voice/runtime" && DOCKET_VOICE_SYSROOT="$VOICE_SYSROOT" PKG_CONFIG_SYSROOT_DIR="$VOICE_SYSROOT" \
      PKG_CONFIG_LIBDIR="$VOICE_SYSROOT/usr/lib/x86_64-linux-gnu/pkgconfig:$VOICE_SYSROOT/usr/share/pkgconfig" \
      CARGO_TARGET_DIR="$TARGET_BASE/voice" cargo build --release --locked --offline )
  install -m 0755 "$TARGET_BASE/voice/release/docket-voice-rd" "$STAGE/bin/"; WITH_VOICE=1
else
  echo "note: VOICE_SYSROOT not set; the voice runtime is not built into this package." >&2
fi
strip "$STAGE"/bin/* 2>/dev/null || true

"$PIP" wheel --quiet --no-deps -w "$STAGE/wheelhouse" "$ROOT/agent/python"
# Resolve every pinned requirement, including the exact CPU local versions.
# A local wheel source is optional; never copy arbitrary wheels into the bundle.
wheel_args=()
if [ -n "$EXTRA_WHEELS" ]; then wheel_args+=(--find-links "$EXTRA_WHEELS"); fi
if [ -n "${WHEEL_SOURCE:-}" ]; then wheel_args+=(--no-index --find-links "$WHEEL_SOURCE"); fi
"$PIP" wheel --quiet --no-deps "${wheel_args[@]}" -w "$STAGE/wheelhouse" -r "$LOCK"
python3 "$ROOT/packaging/verify-wheelhouse.py" "$LOCK" "$STAGE/wheelhouse"
# Resolve in isolation: an installed development package must never satisfy a dependency.
"$PIP" install --dry-run --ignore-installed --no-index --only-binary=:all: \
  --find-links "$STAGE/wheelhouse" -r "$LOCK" docket > "$STAGE/dependency-resolution.txt"
cp "$LOCK" "$STAGE/requirements-lock.txt"
cp "$ROOT/packaging/install.sh" "$ROOT/packaging/uninstall.sh" "$ROOT/packaging/relocate-venv.py" "$ROOT/packaging/README-INSTALL.md" \
   "$ROOT/packaging/KNOWN-LIMITATIONS.md" "$ROOT/PRIVACY.md" "$STAGE/"
cp -a "$ROOT"/packaging/launcher/. "$STAGE/launcher/"
cp "$ROOT"/packaging/docs/*.md "$STAGE/docs/"
# The whole recipe (lock, scripts, licence, patches): build-obscura.sh and package-obscura.sh read the patch and licence.
mkdir -p "$STAGE/share/obscura" && cp -a "$ROOT"/packaging/obscura/. "$STAGE/share/obscura/"
cp "$ROOT/config/kernel-settings.json" "$STAGE/share/"
cp "$ROOT/voice/kivon/kivon.toml" "$STAGE/share/"
cp "$ROOT/scripts/keyring_key.py" "$STAGE/share/"
# The publisher's own Google OAuth desktop client, so that "Connect Gmail" works as installed. It is never in the repository.
if [ -n "${DOCKET_PUBLISHER_GMAIL_CLIENT:-}" ]; then
  grep -q '"installed"' "$DOCKET_PUBLISHER_GMAIL_CLIENT" || { echo "error: DOCKET_PUBLISHER_GMAIL_CLIENT is not a desktop-app client file" >&2; exit 1; }
  install -m 0644 "$DOCKET_PUBLISHER_GMAIL_CLIENT" "$STAGE/share/gmail-client.json"
fi
cp "$ROOT/agent/python/src/docket/assets/docket.svg" "$STAGE/share/"
# The voice program starts these helper scripts from VOICE_RD_ROOT (speech engines and wording); without them it cannot run.
if [ "$WITH_VOICE" = 1 ]; then
  cp "$ROOT"/voice/tools/*.py "$STAGE/share/voice/tools/"
  cp "$ROOT"/voice/kivon/*.py "$ROOT/voice/kivon/kivon.toml" "$STAGE/share/voice/kivon/"
fi
cp "$ROOT/LICENSE" "$STAGE/licenses/LICENSE"
[ ! -f "$ROOT/computer-control/NOTICE" ] || cp "$ROOT/computer-control/NOTICE" "$STAGE/licenses/NOTICE-computer-control"
[ ! -d "$ROOT/desktop/legacy/THIRD_PARTY_NOTICES" ] || cp -a "$ROOT/desktop/legacy/THIRD_PARTY_NOTICES" "$STAGE/licenses/THIRD_PARTY_NOTICES-desktop-legacy"
python3 "$ROOT/packaging/gen-licenses.py" "$ROOT" "$STAGE/wheelhouse" "$STAGE/licenses/THIRD_PARTY_LICENSES.md" $([ "$WITH_MODELS" = 1 ] && echo --with-models)
cp "$ROOT/frontend/src/theme/fonts/OFL-Geist.txt" "$STAGE/licenses/OFL-Geist.txt"   # the window's font
if grep -q '^torch==.*+cpu$' "$LOCK"; then
  cp "$ROOT/packaging/KNOWN-LIMITATIONS-CPU.md" "$STAGE/KNOWN-LIMITATIONS.md"
fi
# Document-analysis model assets (dereferenced so the cache is relocatable).
# RapidOCR downloads its OCR models on first use unless they are present: ship them.
if [ "$WITH_MODELS" = 1 ]; then
for f in PP-OCRv6_det_small.pth PP-OCRv6_rec_small.pth ch_ptocr_mobile_v2.0_cls_mobile.pth ppocrv6_dict.txt; do
  cp "$RAPIDOCR_MODELS/$f" "$STAGE/models/rapidocr/"
done
for m in models--docling-project--docling-layout-heron models--docling-project--docling-models models--Qwen--Qwen3-Embedding-0.6B; do
  mkdir -p "$STAGE/models/hf/hub"; cp -aL "$HF_SRC/$m" "$STAGE/models/hf/hub/"
done
fi
# Keep each Hugging Face snapshot complete, including TableFormer "fast", which the
# app never loads: Docling requests the whole repository, and offline the snapshot
# check rejects a partial one, so every PDF fails to parse without it.

python3 - "$STAGE" "$SHA" "$ROOT" "$REPO" "$WITH_VOICE" <<'PY'
import hashlib, json, os, subprocess, sys
stage, sha, root, repo, voice = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5] == "1"
def sh(c): return subprocess.run(c, check=True, capture_output=True, text=True).stdout.strip()
files = {}
for d, _, fs in os.walk(stage):
    for f in sorted(fs):
        p = os.path.join(d, f); r = os.path.relpath(p, stage)
        if r in ("MANIFEST.json", "SHA256SUMS"): continue
        h = hashlib.sha256()
        with open(p, "rb") as fh:
            for b in iter(lambda: fh.read(1 << 20), b""): h.update(b)
        files[r] = h.hexdigest()
manifest = {
    "name": "docket-dev-preview", "version": "0.1.0", "commit": os.environ["FULL_SHA"],
    "short_commit": sha, "target": "linux-x86_64 (Ubuntu 24.04)",
    "rustc": sh(["rustc", "--version"]), "cargo": sh(["cargo", "--version"]), "python_required": "3.12",
    "built_with_python": sh(["python3", "--version"]),
    "egui_eframe": "0.37.0", "shadcn_egui": "=0.8.0", "tauri": "2.11.6",
    "ollama_models_required": ["qwen3.5:9b-q4_K_M", "qwen3-embedding:0.6b"],
    "bundled": ["docketd", "docket-kivon (Renaissance window, Tauri)", "docket-app (egui fallback)", "docket-cli (terminal client)"] + (["docket-voice-rd", "voice helper scripts"] if voice else [])
        + ["python wheelhouse (pinned: requirements-lock.txt)", "launchers, doctor, uninstall, docs, licence inventory"]
        + (["docling layout and table-structure models", "RapidOCR OCR models", "Qwen3-Embedding tokenizer files"] if os.listdir(os.path.join(stage, "models", "rapidocr")) else []),
    "optional_not_bundled": ["obscura page reader (separate archive; packaging/obscura)"], "not_bundled": ["ollama", "ollama models", "speech models", "onnxruntime", "python3.12 interpreter", "libreoffice", "GTK/WebKitGTK (system libraries)"]
        + ([] if os.listdir(os.path.join(stage, "models", "rapidocr")) else ["docling and OCR model caches"]),
    "dependency_lock_sha256": files["requirements-lock.txt"],
    "cpu_only": "torch==2.14.0+cpu" in open(os.path.join(stage, "requirements-lock.txt")).read(),
    "debug_hooks": "compiled out (release build; verified by the build qualification)",
    "files": files,
}
json.dump(manifest, open(os.path.join(stage, "MANIFEST.json"), "w"), indent=1, sort_keys=True)
PY
( cd "$STAGE" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS )
( cd "$OUT" && tar -cf "$NAME.tar" "$NAME" && sha256sum "$NAME.tar" > "$NAME.tar.sha256" )
echo "$OUT/$NAME.tar"; cat "$OUT/$NAME.tar.sha256"
# OBSCURA_ARCHIVE=<docket-obscura-*.tar.gz>: place the optional page reader beside the package. Only an archive built with
# the patch recorded in OBSCURA.lock is accepted.
if [ -n "${OBSCURA_ARCHIVE:-}" ]; then
  want="$(sed -n 's/^patch_sha256=//p' "$ROOT/packaging/obscura/OBSCURA.lock")"
  got="$(tar -xzOf "$OBSCURA_ARCHIVE" --wildcards '*/docket.patch' | sha256sum | cut -d' ' -f1)"
  [ "$got" = "$want" ] || { echo "error: $OBSCURA_ARCHIVE does not carry the patch pinned in OBSCURA.lock" >&2; exit 1; }
  cp "$OBSCURA_ARCHIVE" "$OUT/"; ( cd "$OUT" && sha256sum "$(basename "$OBSCURA_ARCHIVE")" > "$(basename "$OBSCURA_ARCHIVE").sha256" )
fi
