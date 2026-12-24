#!/usr/bin/env python3
"""qa-doctor: can every suite run here? Each missing prerequisite says what to do about it. Read only: it installs,
downloads, records and generates nothing."""
import glob, json, os, pathlib, shutil, subprocess, sys, urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from qalib import ROOT, Suite  # noqa: E402

suite = Suite("doctor")
MAIN = pathlib.Path(os.environ.get("DOCKET_QA_RESOURCE_ROOT") or "/home/pc/Desktop/Rajdeep_Dev/Local_Agent/Docket")
VENV = pathlib.Path(os.environ.get("DOCKET_OCR_VENV") or MAIN / "services/document-worker/.venv")


def check(area, key, title, ok, fix, required=True, note=""):
    detail = note if ok else fix
    suite.case(f"{area}.{key}", f"[{area}] {title}", "PASS" if ok else ("FAIL" if required else "SKIP"), "static",
               detail if ok or required else f"optional, missing: {fix}")


def runs(command, timeout=60, **kw):
    try:
        return subprocess.run([str(c) for c in command], capture_output=True, timeout=timeout, **kw).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def tool(area, name, fix, required=True):
    check(area, name, f"`{name}` on PATH", shutil.which(name), fix, required)


def path(area, key, title, p, fix, required=True):
    p = pathlib.Path(p)
    check(area, key, title, p.exists(), f"{p} is missing: {fix}", required, str(p))


def modules(area, key, python, names, fix, env=None, required=True):
    code = "import " + ",".join(names)
    check(area, key, f"Python modules {', '.join(names)}", runs([python, "-c", code], env=env),
          f"`{python} -c '{code}'` fails: {fix}", required)


worker_env = dict(os.environ, PYTHONPATH=f"{ROOT}/services/document-worker/src:{ROOT}/tooling/alpha")
modules("engineering", "worker-venv", VENV / "bin/python", ["docket", "docling", "lancedb", "pytest"],
        "create it with tooling/launch/make-venv.sh or set DOCKET_OCR_VENV", worker_env)
tool("engineering", "cargo", "install a Rust toolchain (rustup)")
check("engineering", "cargo-offline", "Cargo dependencies available offline",
      runs(["cargo", "metadata", "--offline", "--locked", "--format-version", "1"], cwd=ROOT),
      "run `cargo fetch --locked` once with network access")
tool("engineering", "node", "install Node.js (the web window tests need it)")
path("engineering", "node-modules", "Web window dependencies", ROOT / "apps/desktop/node_modules",
     "run `npm ci` in apps/desktop (or link an existing copy)")

xvfb = MAIN / "services/visual-worker/vendor/usr/bin/Xvfb"
path("desktop", "xvfb", "Private X display (vendored Xvfb)", os.environ.get("DOCKET_QA_XVFB") or xvfb,
     "see ../Research/research/m91-spectra-completion/DISPLAY_FEASIBILITY.md or set DOCKET_QA_XVFB")
for name in ("dbus-daemon", "dbus-run-session", "xwininfo"):
    tool("desktop", name, "install it (dbus / x11-utils); needs a person with system access")
modules("desktop", "gi-atspi", "/usr/bin/python3", ["gi"], "install python3-gi and gir1.2-atspi-2.0")
check("desktop", "atspi", "Accessibility bindings (Atspi, Gtk 3)",
      runs(["/usr/bin/python3", "-c", "import gi; gi.require_version('Atspi','2.0'); gi.require_version('Gtk','3.0'); "
            "from gi.repository import Atspi, Gtk"]), "install gir1.2-atspi-2.0 and gir1.2-gtk-3.0")
check("desktop", "webkit2gtk", "WebKitGTK development files (to build the window)",
      runs(["pkg-config", "--exists", "webkit2gtk-4.1"]), "install libwebkit2gtk-4.1-dev")
tool("desktop", "WebKitWebDriver", "Tauri WebDriver is not usable without it (webkit2gtk-driver); the suite has to use "
     "another automation route", required=False)
tool("desktop", "tauri-driver", "`cargo install tauri-driver` (not installed; the suite has to use another route)", required=False)

for name in ("pactl", "pw-cli", "pw-loopback", "ffmpeg"):
    tool("voice", name, "install pipewire / pulseaudio-utils / ffmpeg")
check("voice", "sound-server", "PipeWire/Pulse server reachable", runs(["pactl", "info"], 10),
      "start the user sound server (systemctl --user start pipewire pipewire-pulse)")
for name, title in ((".venv-kivon", "voice tools environment"), (".venv-supertonic", "speech synthesis environment")):
    path("voice", name.strip("."), title, ROOT / "services/voice" / name, "link it with tooling/link-resources.sh --apply")
path("voice", "models", "Local speech models", ROOT / "services/voice/models", "link or fetch per services/voice/README.md")
path("voice", "build", "Voice runtime development files", ROOT / "services/voice/build", "see services/voice/README.md")

tool("computer", "bwrap", "install bubblewrap", required=False)
path("computer", "crate", "Computer-control crate", ROOT / "services/computer-control/Cargo.toml", "wrong checkout?")

browser_py = next((p for p in (ROOT / "services/browser-worker/.venv/bin/python", MAIN / "services/browser-worker/.venv/bin/python")
                   if p.exists()), ROOT / "services/browser-worker/.venv/bin/python")
path("browser", "venv", "Browser worker environment", browser_py, "see services/browser-worker/README.md")
tool("browser", "bwrap", "install bubblewrap (the browser runs without network in it)")
check("browser", "chrome", "A Chromium engine", shutil.which("google-chrome") or shutil.which("chromium")
      or glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium*")),
      "install Chrome/Chromium or the Playwright browser", required=False)
tool("browser", "obscura", "optional page reader; see packaging/obscura", required=False)

check("security", "cargo-audit", "cargo-audit (advisory scan)", shutil.which("cargo-audit"),
      "not installed: no dependency advisory scan is possible offline", required=False)
modules("security", "pytest", VENV / "bin/python", ["pytest"], "create the worker environment")

try:
    with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=4) as r:
        models = [m["name"] for m in json.load(r)["models"]]
except Exception:  # noqa: BLE001
    models = None
check("intelligence", "ollama", "Ollama answers on 127.0.0.1:11434", models is not None, "start Ollama (`ollama serve`)")
for model in ("qwen3:14b", "qwen3-embedding:0.6b"):
    area = "performance" if "embed" in model else "intelligence"
    check(area, model.replace(":", "-"), f"model {model} present", model in (models or []), f"`ollama pull {model}`",
          required=area == "intelligence")
ledger = MAIN / "research/ledgers/docket-generations.jsonl"
path("intelligence", "ledger", "Generation ledger", ledger, "restore it; model calls must be counted")
hf = pathlib.Path(os.environ.get("HF_HOME") or "~/.cache/huggingface").expanduser() / "hub"
check("performance", "hf-cache", "Document layout and tokenizer models cached", glob.glob(str(hf / "models--*docling*"))
      or glob.glob(str(hf / "models--ds4sd*")), f"no Docling models under {hf}: the first import would need the network")
check("performance", "vram-sysfs", "GPU memory counters", glob.glob("/sys/class/drm/card*/device/mem_info_vram_used"),
      "no amdgpu sysfs counters: VRAM cannot be measured", required=False)

tool("package", "tar", "install tar")
tool("package", "soffice", "install LibreOffice for legacy Office import checks", required=False)
path("package", "builder", "Package build script", ROOT / "packaging/build-dev-preview.sh", "wrong checkout?")
free = shutil.disk_usage(ROOT).free / 2**30
check("package", "disk", "At least 20 GB free for builds and packages", free >= 20, f"only {free:.0f} GB free", note=f"{free:.0f} GB free")
for name in ("intelligence", "security", "desktop", "voice", "computer", "browser", "performance", "package", "engineering"):
    check("harness", name, f"suite {name} is present", (ROOT / f"tooling/qa/suites/{name}.py").is_file(),
          "the suite script does not exist yet")

for c in suite.cases:
    if c["status"] != "PASS":
        print(f"  {'MISSING ' if c['status'] == 'FAIL' else 'optional'} {c['title']}: {c['detail']}")
suite.finish()
