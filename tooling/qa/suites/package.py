#!/usr/bin/env python3
"""PACKAGE: the built Linux preview archive itself. Installs it into throwaway prefixes with scratch HOME/XDG/data
folders inside a private user+network namespace (loopback only, plus 192.0.2.5 on loopback to play a "remote" model
server), so nothing can reach a real model server, the network or the user's installation. Model servers are scripted
stand-ins: no generation. The window runs on a private Xvfb with its own session bus.

Model dependency checks install from copies already on this machine (nothing is downloaded: the namespace has no network),
and one spoken request goes through the installed voice program on a private virtual microphone and speaker.

DOCKET_QA_PACKAGE   package tar (default: newest under .../Artifacts/packages/docket-preview-2026-12-24/pkg/)
DOCKET_QA_OBSCURA   optional page reader archive (default: the patched 0f93485-docket1 build)
"""
import hashlib, json, os, pathlib, re, shutil, signal, subprocess, sys, tempfile, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import qalib

ROOT = qalib.ROOT
ARTIFACTS = pathlib.Path("/home/pc/Desktop/Rajdeep_Dev/Local_Agent/Artifacts/packages")
RESOURCES = pathlib.Path(os.environ.get("DOCKET_QA_RESOURCE_ROOT") or "/home/pc/Desktop/Rajdeep_Dev/Local_Agent/Docket")
XVFB = os.environ.get("DOCKET_QA_XVFB") or str(RESOURCES / "services/visual-worker/vendor/usr/bin/Xvfb")
VERIFY = ROOT / "packaging/verify"
PACKAGED = ["crates", "apps", "services/document-worker", "services/voice", "packaging", "config", "Cargo.toml", "Cargo.lock"]
REMOTE = "192.0.2.5"
INNER = "DOCKET_QA_PACKAGE_NETNS"


def isolate():
    """Re-exec inside a user+network namespace; capabilities are dropped again before the suite itself starts."""
    if os.environ.get(INNER) or not shutil.which("unshare"):
        return
    script = (f"ip link set lo up && ip addr add {REMOTE}/32 dev lo && "
              'exec setpriv --ambient-caps=-all --inh-caps=-all "$@"')
    command = ["unshare", "-U", "--map-current-user", "-n", "--keep-caps", "sh", "-c", script, "sh",
               sys.executable, __file__, *sys.argv[1:]]
    if subprocess.run(["unshare", "-U", "--map-current-user", "-n", "--keep-caps", "true"], capture_output=True).returncode == 0:
        os.environ[INNER] = "1"
        os.execvp(command[0], command)


def sh(command, env=None, timeout=300, **kw):
    """Run and capture; a timeout is a failed result, not an exception."""
    try:
        r = subprocess.run([str(c) for c in command], env=env, capture_output=True, text=True, timeout=timeout,
                           errors="replace", **kw)
        return r.returncode, r.stdout + r.stderr
    except subprocess.TimeoutExpired as error:
        return 124, f"timed out after {timeout} s: {error.stdout or ''}"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


class Run:
    def __init__(self, suite):
        self.suite = suite
        self.info = {}
        self.started = []  # processes this suite started

    def case(self, case_id, title, ok, detail="", evidence="deterministic", artifacts=()):
        status = ok if isinstance(ok, str) else ("PASS" if ok else "FAIL")
        self.suite.case(case_id, title, status, evidence, str(detail)[-1500:], artifacts=artifacts)
        return status == "PASS"

    def log(self, name, text):
        path = self.suite.dir / name
        path.write_text(text)
        return path

    def spawn(self, command, **kw):
        p = subprocess.Popen([str(c) for c in command], **kw)
        self.started.append(p)
        return p


# ---- the artifact ---------------------------------------------------------------------------------------------------------
def check_artifact(run, tar, work):
    digest = sha256(tar)
    sidecar = pathlib.Path(str(tar) + ".sha256")
    run.case("PKG01", "package archive matches its recorded sha256",
             sidecar.is_file() and sidecar.read_text().split()[0] == digest, f"{digest}  {tar.name}")
    sh(["tar", "-xf", tar, "-C", work], timeout=900)
    tree = next(p for p in work.iterdir() if p.is_dir() and p.name.startswith("docket-"))
    manifest = json.loads((tree / "MANIFEST.json").read_text())
    rc, out = sh(["sha256sum", "--quiet", "-c", "SHA256SUMS"], cwd=tree)
    run.case("PKG02", "every file in the package matches SHA256SUMS", rc == 0, out)
    commit = manifest["commit"]
    rc, stale = sh(["git", "-C", ROOT, "diff", "--name-only", commit, "HEAD", "--", *PACKAGED])
    run.case("PKG03", "package was built from the current source of every packaged path", rc == 0 and not stale.strip(),
             f"built from {commit}" + (f"; changed since: {stale.strip()}" if stale.strip() else ""), "static")
    _, dirty = sh(["git", "-C", ROOT, "status", "--porcelain", "--", *PACKAGED])
    recipe = tree / "share/obscura"
    lock = dict(l.split("=", 1) for l in (recipe / "OBSCURA.lock").read_text().splitlines() if "=" in l and l[0] != "#")
    patch = recipe / lock.get("patch", "missing")
    run.case("PKG04", "shipped Obscura recipe is complete (patch matches the lock, licence present, upstream recorded)",
             patch.is_file() and sha256(patch) == lock.get("patch_sha256") and (recipe / "LICENSE.obscura").is_file()
             and lock.get("repository") == "https://github.com/h4ckf0r0day/obscura",
             f"files: {sorted(str(p.relative_to(recipe)) for p in recipe.rglob('*') if p.is_file())}", "static")
    doc = (tree / "docs/OBSCURA.md").read_text()
    run.case("PKG05", "Obscura document names upstream, commit, licence and Docket's patch",
             all(w in doc for w in ("github.com/h4ckf0r0day/obscura", lock.get("commit", "?"), "Apache-2.0", "modified")),
             "", "static")
    weights = [str(p.relative_to(tree)) for p in tree.rglob("*") if p.suffix in (".gguf", ".onnx", ".safetensors", ".pth", ".pt")]
    unbundled = manifest.get("not_bundled", [])
    run.case("PKG06", "models are not bundled and the manifest says which", not weights
             and all(any(w in u for u in unbundled) for w in ("ollama models", "speech models", "onnxruntime", "docling")),
             f"not_bundled={unbundled}; weight files={weights}", "static")
    run.case("PKG07", "licence inventory is present", all((tree / "licenses" / f).stat().st_size > 500
             for f in ("LICENSE", "THIRD_PARTY_LICENSES.md", "rust-crates.tsv")), "", "static")
    size = tar.stat().st_size
    run.suite.metric("package archive size", round(size / 1e6, 1), "MB")
    run.info.update(package=str(tar), bytes=size, sha256=digest, source_commit=commit,
                    uncommitted_in_packaged_paths_not_included=[l for l in dirty.splitlines()],
                    python_required=manifest.get("python_required"), target=manifest.get("target"),
                    ollama_models_required=manifest.get("ollama_models_required"), not_bundled=unbundled,
                    optional_not_bundled=manifest.get("optional_not_bundled"), cpu_only=manifest.get("cpu_only"))
    return tree, lock


# ---- existing scripted checks -------------------------------------------------------------------------------------------
def scripted_check(run, prefix, title, command, timeout=1200):
    """Run a packaging/verify script and record each of its PASS/FAIL lines as a case."""
    started = time.time()
    rc, out = sh(command, timeout=timeout)
    log = run.log(f"{prefix}.log", out)
    n = 0
    for line in out.splitlines():
        m = re.match(r"(PASS|FAIL) (.*)", line)
        if m:
            n += 1
            run.case(f"{prefix}{n:02d}", f"{title}: {re.sub(r' in [0-9.]+ s|[(]gone after [^)]*[)]|[(][0-9.]+ s[^)]*[)]', '', m[2])[:200]}",
                     m[1], m[2], "scripted-model", [log])
        elif line.startswith("SKIPPED"):
            run.case(f"{prefix}-skip", f"{title}: {line[:200]}", "SKIP", line, artifacts=[log])
    fails = sum(l.startswith("FAIL ") for l in out.splitlines())
    run.case(f"{prefix}-end", f"{title} ran to its end", n > 0 and (rc == 0 or fails > 0),
             f"exit {rc}, {n} checks, {time.time() - started:.0f} s; last lines: {out[-600:]}", artifacts=[log])


# ---- a session of our own ------------------------------------------------------------------------------------------------
class Session:
    """A scratch installation and its environment."""

    def __init__(self, run, base, tree):
        self.run, self.w = run, base
        for d in ("home", "run", "data", "xdg/d", "xdg/c", "xdg/k", "xdg/s", "docs"):
            (base / d).mkdir(parents=True, exist_ok=True)
        os.chmod(base / "run", 0o700)
        self.prefix = base / "prefix with space" / "docket-preview"
        self.env = dict(PATH="/usr/bin:/bin", HOME=str(base / "home"), LANG="C.UTF-8", XDG_RUNTIME_DIR=str(base / "run"),
                        XDG_DATA_HOME=str(base / "xdg/d"), XDG_CONFIG_HOME=str(base / "xdg/c"),
                        XDG_CACHE_HOME=str(base / "xdg/k"), XDG_STATE_HOME=str(base / "xdg/s"),
                        DOCKET_DATA_DIR=str(base / "data"), DOCKET_SOCKET=str(base / "run/docketd.sock"))
        started = time.time()
        rc, out = sh(["bash", tree / "install.sh", "--prefix", self.prefix, "--menu"], env=self.env, timeout=900)
        run.log("install.log", out)
        self.ok = run.case("PKG10", "install into a scratch prefix whose path has a space", rc == 0, out[-1200:])
        run.suite.metric("install time", round(time.time() - started, 1), "s", "cold")
        if self.ok:
            run.suite.metric("installed size", round(sum(p.lstat().st_size for p in self.prefix.rglob("*")) / 1e6), "MB")

    def bin(self, name):
        return self.prefix / "bin" / name

    def cmd(self, name, *args, env=None, timeout=300):
        return sh([self.bin(name), *args], env={**self.env, **(env or {})}, timeout=timeout)

    # Session services that the private bus starts on request. They are the harness's desktop, not Docket's processes.
    HELPERS = re.compile(r"^(\S*/)?dbus-daemon |^/usr/libexec/(xdg-|gvfsd|at-spi|dconf)")

    def processes(self, helpers=False):
        """Every process of this scratch installation, whatever its parentage (helpers=True: the bus services instead)."""
        found = []
        # The harness's own stand-in servers, display and bus are not the installation's processes.
        harness = {os.getpid(), *(p.pid for p in self.run.started)}
        for proc in pathlib.Path("/proc").iterdir():
            if not proc.name.isdigit() or int(proc.name) in harness:
                continue
            try:
                line = (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
            except OSError:
                continue
            try:
                environ = (proc / "environ").read_bytes().split(b"\0")
            except OSError:
                environ = []
            ours = str(self.w) in line or any(str(self.w).encode() in e for e in environ)
            if ours and bool(self.HELPERS.search(line)) == helpers:
                found.append((int(proc.name), line[:160]))
        return found

    def gone(self, seconds=10):
        deadline = time.time() + seconds
        while time.time() < deadline:
            if not self.processes():
                return True
            time.sleep(0.1)
        return False

    def sweep(self):
        for pid, _ in self.processes() + self.processes(helpers=True):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


def stand_in(run, session, host, port):
    log = session.w / f"model-{host}-{port}.log"
    log.touch()
    env = dict(os.environ, STUB_LOG=str(log), STUB_HOST=host, STUB_PORT=str(port))
    run.spawn([sys.executable, VERIFY / "stub_ollama.py"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        if sh(["curl", "-fsS", "-m", "1", f"http://{host}:{port}/api/version"])[0] == 0:
            log.write_text("")
            break
        time.sleep(0.1)
    return log


def check_dependencies(run, session):
    needed, missing = {}, []
    for name in ("docketd", "docket-kivon", "docket-app", "docket-voice-rd"):
        _, out = sh(["ldd", session.bin(name)])
        missing += [f"{name}: {l.strip()}" for l in out.splitlines() if "not found" in l]
        _, dynamic = sh(["readelf", "-d", session.bin(name)])
        needed[name] = re.findall(r"\(NEEDED\).*\[(.+?)\]", dynamic)
    packages = set()
    for lib in sorted({l for libs in needed.values() for l in libs}):
        _, out = sh(["dpkg", "-S", f"*/{lib}"])
        packages.update(l.split(":")[0] for l in out.splitlines()[:1] if ": " in l)
    run.info.update(shared_libraries=needed, system_packages=sorted(packages))
    run.case("PKG11", "every shared library of the four programs resolves on this machine", not missing and needed["docketd"],
             "; ".join(missing) or f"system packages: {sorted(packages)} (checked on the build machine, not a clean system)")
    _, out = sh([session.prefix / "venv/bin/pip", "check"], env=session.env)
    run.case("PKG12", "the installed Python environment has no broken requirement", "No broken requirements" in out, out)


def check_first_launch_and_menu(run, session):
    """First launch the way a user does it: the menu entry, on a private display, with an empty library."""
    entry = pathlib.Path(session.env["XDG_DATA_HOME"]) / "applications/docket.desktop"
    rc, out = sh(["desktop-file-validate", entry]) if shutil.which("desktop-file-validate") else (None, "not installed")
    run.case("PKG13", "menu entry is valid", "SKIP" if rc is None else rc == 0, out or entry.read_text())
    rc, out = sh(["/usr/bin/python3", "-c", "import sys; from gi.repository import Gio; "
                  "a = Gio.DesktopAppInfo.new_from_filename(sys.argv[1]); print(a.get_commandline())", entry], env=session.env)
    run.case("PKG14", "the desktop can load the menu entry (program found despite the space in the path)", rc == 0, out[-400:])
    if not os.access(XVFB, os.X_OK):
        run.case("PKG15", "first launch from the menu opens the window", "BLOCKED", f"no Xvfb at {XVFB}", "virtual-device")
        return
    log = stand_in(run, session, "127.0.0.1", 18555)
    session.cmd("docket-provider", "set-endpoint", "http://127.0.0.1:18555")
    read, write = os.pipe()
    run.spawn([XVFB, "-displayfd", str(write), "-screen", "0", "1440x900x24", "-nolisten", "tcp"], pass_fds=[write],
              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.close(write)
    display = ":" + os.read(read, 16).decode().strip()
    os.close(read)
    bus = run.spawn(["dbus-daemon", "--session", "--nofork", "--print-address=1"], stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, text=True,
                    env={k: v for k, v in session.env.items() if not k.startswith("DOCKET_")})
    env = dict(session.env, DISPLAY=display, DBUS_SESSION_BUS_ADDRESS=bus.stdout.readline().strip(),
               NO_AT_BRIDGE="1", LIBGL_ALWAYS_SOFTWARE="1", WEBKIT_DISABLE_COMPOSITING_MODE="1", GDK_BACKEND="x11")
    helper = [sys.executable, ROOT / "tooling/qa/package/x11.py"]

    def windows():
        _, out = sh([*helper, "windows"], env=env, timeout=20)
        return [l.split("\t") for l in out.splitlines() if l.count("\t") == 3 and "Docket" in l.split("\t")[3]]

    launch_log = session.w / "menu-launch.log"
    started = time.time()
    with open(launch_log, "w") as handle:
        subprocess.run(["gio", "launch", str(entry)], env=env, stdout=handle, stderr=subprocess.STDOUT, timeout=60)
    while not windows() and time.time() - started < 90:
        time.sleep(0.5)
    found = windows()
    run.suite.metric("menu launch to window mapped", round(time.time() - started, 1), "s", "cold")
    time.sleep(6)
    shot = run.suite.dir / "first-launch.png"
    sh(["ffmpeg", "-loglevel", "error", "-y", "-f", "x11grab", "-video_size", "1440x900", "-i", display, "-frames:v", "1", shot],
       env=env, timeout=30)
    text = launch_log.read_text()
    run.log("menu-launch.log", text)
    ok = run.case("PKG15", "first launch from the menu entry opens the Docket window", bool(found),
                  f"windows={found}; launcher said: {text[-600:]}", "virtual-device", [shot] if shot.is_file() else [])
    _, stats = sh(["ffmpeg", "-loglevel", "info", "-i", shot, "-vf", "signalstats,metadata=print", "-f", "null", "-"])
    low, high = (re.search(rf"{k}=(\d+)", stats) for k in ("YMIN", "YMAX"))
    run.case("PKG16", "the first-launch window is not blank (contrast present; look at the screenshot for layout)",
             bool(low and high and int(high[1]) - int(low[1]) > 60), f"luma {low and low[1]}..{high and high[1]}",
             "virtual-device", [shot] if shot.is_file() else [])
    run.case("PKG17", "first-launch diagnostics report the missing optional models",
             "speech models are not in" in text and "PDF layout and table structure models" in text, text[-900:])
    run.case("PKG18", "the launched application used the saved local endpoint", "GET /api/tags" in log.read_text(),
             log.read_text()[-400:], "scripted-model")
    running = session.processes()
    if not ok:
        run.case("PKG19", "closing the window ends the service and worker", "BLOCKED", "no window to close", "virtual-device")
    else:
        sh([*helper, "close", found[0][0]], env=env)
        clean = session.gone(20)
        run.case("PKG19", "closing the window ends the launcher, service and worker (no orphan)",
                 clean and any("docketd" in c for _, c in running),
                 f"before close: {[c[:60] for _, c in running]}; after: {session.processes()}", "virtual-device")
    session.sweep()
    pathlib.Path(session.env["DOCKET_SOCKET"]).unlink(missing_ok=True)
    session.cmd("docket-provider", "reset")


def write_documents(session):
    code = r'''
import sys, pathlib, docx, openpyxl, pptx
d = pathlib.Path(sys.argv[1])
(d/"agreement.txt").write_text("Supply Agreement\n\nThe notice period for termination is 45 days.\n")
(d/"notes.md").write_text("# Meeting notes\n\nThe deposit is 2,500 rupees.\n")
(d/"ledger.csv").write_text("month,revenue\nApril,1200\nMay,1350\n")
x = docx.Document(); x.add_paragraph("Lease summary. The monthly rent is 900 euros."); x.save(d/"lease.docx")
w = openpyxl.Workbook(); w.active.append(["item","cost"]); w.active.append(["pump", 420]); w.save(d/"costs.xlsx")
p = pptx.Presentation(); s = p.slides.add_slide(p.slide_layouts[1]); s.shapes.title.text="Plan"
s.placeholders[1].text="Launch is in March."; p.save(d/"plan.pptx")
objs=[b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
      b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>"]
t=b"BT /F1 12 Tf 72 720 Td (The warranty lasts 24 months.) Tj ET"
objs += [b"<< /Length %d >>\nstream\n%s\nendstream"%(len(t),t), b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
out=b"%PDF-1.4\n"; off=[]
for i,o in enumerate(objs,1): off.append(len(out)); out+=b"%d 0 obj\n%s\nendobj\n"%(i,o)
x0=len(out); out+=b"xref\n0 6\n0000000000 65535 f \n"+b"".join(b"%010d 00000 n \n"%v for v in off)
(d/"warranty.pdf").write_bytes(out+b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"%x0)
'''
    rc, out = sh([session.prefix / "venv/bin/python", "-I", "-c", code, session.w / "docs"], env=session.env)
    return rc == 0, out


def import_run(session, files, env):
    manifest = session.w / "manifest.json"
    manifest.write_text(json.dumps({"paths": [str(f) for f in files]}))
    rc, out = session.cmd("docket", "import-run", "--manifest", str(manifest), env=env, timeout=600)
    events = [json.loads(l) for l in out.splitlines() if l.startswith('{"event"')]
    return rc, out, {e["name"]: e for e in events if e.get("event") == "file" and e.get("phase") == "done"}


def check_documents(run, session):
    log = stand_in(run, session, "127.0.0.1", 18556)
    env = {"OLLAMA_HOST": "http://127.0.0.1:18556"}
    made, why = write_documents(session)
    if not made:
        run.case("PKG20", "document fixtures", "BLOCKED", why)
        return
    started = time.time()
    rc, out, done = import_run(session, sorted((session.w / "docs").iterdir()), env)
    path = run.log("import.log", out)
    run.suite.metric("import of 7 small documents", round(time.time() - started, 1), "s", "cold")
    for n, name in enumerate(("agreement.txt", "notes.md", "ledger.csv", "lease.docx", "costs.xlsx", "plan.pptx"), 20):
        e = done.get(name, {})
        run.case(f"PKG{n}", f"installed worker imports {name.split('.')[-1]}",
                 e.get("status") == "ingested" and e.get("chunks", 0) > 0, e, "scripted-model", [path])
    pdf = done.get("warranty.pdf", {})
    run.case("PKG26", "PDF without the unbundled layout/table models fails for that file only and says why",
             pdf.get("status") == "failed" and "PDF analysis models are not installed" in (pdf.get("message") or "")
             and "README-INSTALL.md" in pdf["message"], pdf, artifacts=[path])
    run.case("PKG27", "PDF import makes no network request of its own (local-first; models are not bundled)",
             not downloads(out), downloads(out), artifacts=[path])
    run.case("PKG28", "embedding requests went to the configured local endpoint", "POST /api/embed" in log.read_text(),
             log.read_text()[-300:], "scripted-model")


def downloads(output):
    """Signs that a library tried to fetch a model."""
    return sorted(set(re.findall(r"Initiating download[^\n]*|modelscope\.cn|MaxRetryError|NameResolutionError", output)))


def hf_hub():
    return pathlib.Path(os.environ.get("DOCKET_QA_HF_HUB") or pathlib.Path.home() / ".cache/huggingface/hub")


RAPIDOCR = RESOURCES / "services/document-worker/.venv/lib/python3.12/site-packages/rapidocr/models"
OCR_FILES = ("PP-OCRv6_det_small.pth", "PP-OCRv6_rec_small.pth", "ch_ptocr_mobile_v2.0_cls_mobile.pth", "ppocrv6_dict.txt")
NO_DEFAULTS = {"DOCKET_MODEL_NO_DEFAULT_SOURCES": "1"}


def models_cmd(session, *args, env=None, timeout=900):
    return session.cmd("docket", "models", *args, env={**NO_DEFAULTS, **(env or {})}, timeout=timeout)


def models_json(session, *args, **kw):
    rc, out = models_cmd(session, *args, "--json", **kw)
    try:
        return rc, json.loads(out[out.index("{"):]), out
    except ValueError:
        return rc, {}, out


def scan_fixture(session):
    code = r'''
import sys, pathlib
from PIL import Image, ImageDraw, ImageFont
d = pathlib.Path(sys.argv[1])
image = Image.new("RGB", (1240, 1754), "white")
ImageDraw.Draw(image).text((100, 150), "The service fee is 750 dollars.", fill="black", font=ImageFont.load_default(size=56))
image.save(d/"scan.pdf", resolution=150)
'''
    return sh([session.prefix / "venv/bin/python", "-I", "-c", code, session.w / "docs"], env=session.env)


def check_model_manager(run, session):
    """`docket models` in the installed program: honest readiness, no download without consent, offline install from
    copies on this machine, checksum verification and repair. Leaves the prefix as it found it."""
    rc, data, out = models_json(session, "list")
    features = {f["id"]: f for f in data.get("features", [])}
    run.case("PKG63", "a fresh installation reports PDF import and voice as not ready, with the command to run",
             rc == 0 and all(not features.get(i, {"ready": True})["ready"] and "docket models install" in features[i]["action"]
                             for i in ("pdf_text", "pdf_scanned", "voice")), out[-900:] if rc else json.dumps(features),
             artifacts=[run.log("models-list-fresh.json", out)])
    run.case("PKG64", "the installer itself says what works now and what needs models",
             "docket models list" in (run.suite.dir / "install.log").read_text()
             and "NOT INSTALLED" in (run.suite.dir / "install.log").read_text(), (run.suite.dir / "install.log").read_text()[-700:],
             artifacts=[run.suite.dir / "install.log"])
    hf = session.prefix / "models/hf"
    before = sorted(str(p) for p in hf.rglob("*"))
    rc, out = models_cmd(session, "install", "--profile", "documents")
    run.case("PKG65", "without consent nothing is downloaded and nothing changes (exit 2, size shown)",
             rc == 2 and "To download:" in out and "Nothing was done" in out and sorted(str(p) for p in hf.rglob("*")) == before,
             out[-900:], artifacts=[run.log("models-no-consent.log", out)])
    if not hf_hub().is_dir() or not all((RAPIDOCR / f).is_file() for f in OCR_FILES):
        for case_id in ("PKG66", "PKG67", "PKG68"):
            run.case(case_id, "offline install of the document models", "SKIP", f"no local copies under {hf_hub()} and {RAPIDOCR}")
        return
    ocr = session.prefix / "venv/lib/python3.12/site-packages/rapidocr/models"
    ocr_before = {p.name for p in ocr.iterdir()} if ocr.is_dir() else set()
    started = time.time()
    rc, out = models_cmd(session, "install", "--profile", "documents", "--optional", "--from", hf_hub(), "--from", RAPIDOCR)
    run.suite.metric("offline install of document models", round(time.time() - started, 1), "s", "cold")
    vrc, verified, vout = models_json(session, "verify", "--profile", "documents")
    run.case("PKG66", "`docket models install --profile documents --from DIR` installs offline and every checksum verifies",
             rc == 0 and vrc == 0 and verified.get("ok") is True, out[-900:] + vout[-300:],
             artifacts=[run.log("models-install-documents.log", out), run.log("models-verify-documents.json", vout)])
    log = stand_in(run, session, "127.0.0.1", 18558)
    made, why = scan_fixture(session)
    env = {"OLLAMA_HOST": "http://127.0.0.1:18558", "DOCKET_DATA_DIR": str(session.w / "data-managed")}
    _, out, done = import_run(session, [session.w / "docs/warranty.pdf", session.w / "docs/scan.pdf"], env)
    _, doctor = session.cmd("docket", "doctor", "--brief", env=env)
    path = run.log("models-pdf-import.log", out + doctor)
    text, scan = done.get("warranty.pdf", {}), done.get("scan.pdf", {})
    run.case("PKG67", "after the managed install a text PDF and a scanned PDF are imported and doctor shows both ready",
             text.get("status") == "ingested" and scan.get("status") == "ingested" and scan.get("chunks", 0) > 0
             and "PDF import" not in doctor and "Document analysis" not in doctor and not downloads(out),
             f"text={text}; scan={scan}; doctor={doctor[-500:]}", "scripted-model", [path])
    weights = next(hf.glob("hub/models--docling-project--docling-layout-heron/snapshots/*/preprocessor_config.json"))
    original = weights.read_bytes()
    weights.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    vrc, verified, vout = models_json(session, "verify", "--profile", "documents")
    status = {c["id"]: c["status"] for c in verified.get("components", [])}
    rc, repaired = models_cmd(session, "install", "--profile", "documents", "--from", hf_hub())
    run.case("PKG68", "verify finds a one-bit corruption and installing again repairs it",
             vrc == 1 and status.get("docling-layout") == "corrupt" and rc == 0 and weights.read_bytes() == original,
             f"verify exit {vrc}, {status}; repair exit {rc}", artifacts=[run.log("models-repair.log", vout + repaired)])
    # back to the state the following checks expect: no models
    shutil.rmtree(hf / "hub", ignore_errors=True)
    for p in (ocr.iterdir() if ocr.is_dir() else ()):
        if p.name not in ocr_before:
            p.unlink()


def check_pdf_models(run, session):
    """The two states a user reaches by installing models as README-INSTALL.md says. The files are copied from this
    machine's caches into the documented folders; nothing is downloaded."""
    hub = pathlib.Path(os.environ.get("DOCKET_QA_HF_HUB") or pathlib.Path.home() / ".cache/huggingface/hub")
    repos = [hub / f"models--docling-project--{n}" for n in ("docling-layout-heron", "docling-models")]
    source = RESOURCES / "services/document-worker/.venv/lib/python3.12/site-packages/rapidocr/models"
    ocr_files = ("PP-OCRv6_det_small.pth", "PP-OCRv6_rec_small.pth", "ch_ptocr_mobile_v2.0_cls_mobile.pth", "ppocrv6_dict.txt")
    if not all(r.is_dir() for r in repos) or not all((source / f).is_file() for f in ocr_files):
        for case_id in ("PKG34", "PKG35", "PKG36", "PKG37"):
            run.case(case_id, "PDF import with locally installed models", "SKIP", f"no local model copies under {hub} and {source}")
        return
    code = r'''
import sys, pathlib
from PIL import Image, ImageDraw, ImageFont
d = pathlib.Path(sys.argv[1])
image = Image.new("RGB", (1240, 1754), "white")
ImageDraw.Draw(image).text((100, 150), "The service fee is 750 dollars.", fill="black", font=ImageFont.load_default(size=56))
image.save(d/"scan.pdf", resolution=150)
'''
    rc, out = sh([session.prefix / "venv/bin/python", "-I", "-c", code, session.w / "docs"], env=session.env)
    files = [session.w / "docs/warranty.pdf", session.w / "docs/scan.pdf"]
    if rc:
        run.case("PKG34", "scanned PDF fixture", "BLOCKED", out)
        return
    for repo in repos:
        shutil.copytree(repo, session.prefix / "models/hf/hub" / repo.name)  # follows links, as README says

    def attempt(name):
        env = {"OLLAMA_HOST": "http://127.0.0.1:18556", "DOCKET_DATA_DIR": str(session.w / f"data-{name}")}
        _, out, done = import_run(session, files, env)
        _, doctor = session.cmd("docket", "doctor", "--brief", env=env)
        return done.get("warranty.pdf", {}), done.get("scan.pdf", {}), doctor, out, run.log(f"{name}.log", out + doctor)

    text, scan, doctor, out, log = attempt("pdf-no-ocr")
    run.case("PKG34", "with layout/table models and no OCR models: a text PDF is read, a scanned one fails and says why",
             text.get("status") == "ingested" and scan.get("status") == "failed"
             and "OCR) models are not installed" in (scan.get("message") or "") and not downloads(out),
             f"text={text}; scan={scan}; downloads={downloads(out)}", "scripted-model", [log])
    run.case("PKG35", "doctor reports the missing OCR models",
             "OCR) models are not in" in doctor, doctor[-700:], artifacts=[log])
    for name in ocr_files:
        shutil.copy(source / name, session.prefix / "venv/lib/python3.12/site-packages/rapidocr/models" / name)
    text, scan, doctor, out, log = attempt("pdf-all-models")
    run.case("PKG36", "with all models in the documented folders: text and scanned PDFs are read",
             text.get("status") == "ingested" and scan.get("status") == "ingested" and scan.get("chunks", 0) > 0
             and not downloads(out), f"text={text}; scan={scan}; downloads={downloads(out)}", "scripted-model", [log])
    run.case("PKG37", "doctor reports no document-model problem once all are installed",
             "Document analysis" not in doctor, doctor[-700:], artifacts=[log])


def check_remote(run, session):
    local, remote = stand_in(run, session, "127.0.0.1", 18557), stand_in(run, session, REMOTE, 11434)
    if not os.environ.get(INNER) or sh(["curl", "-fsS", "-m", "2", f"http://{REMOTE}:11434/api/version"])[0]:
        for n in (30, 31, 32, 33):
            run.case(f"PKG{n}", "remote model server", "BLOCKED", "no private network namespace for a remote stand-in")
        return
    remote.write_text("")
    doc = session.w / "docs/agreement.txt"
    session.cmd("docket-provider", "set-endpoint", f"http://{REMOTE}:11434")
    fresh = {"DOCKET_DATA_DIR": str(session.w / "data-remote")}
    rc, out, done = import_run(session, [doc], fresh)
    log = run.log("remote-refused.log", out)
    run.case("PKG30", "a remote model server is refused without opt-in and receives nothing",
             "DOCKET_ALLOW_REMOTE_INFERENCE" in out and not remote.read_text() and not done.get("agreement.txt", {}).get("chunks"),
             out[-700:] + f" | remote server saw: {remote.read_text()!r}", "scripted-model", [log])
    rc, out = session.cmd("docket", "doctor", "--brief", env=fresh)
    run.case("PKG31", "doctor blocks and names the opt-in for a remote server that is not allowed",
             rc == 1 and "DOCKET_ALLOW_REMOTE_INFERENCE" in out, out[-700:], artifacts=[run.log("doctor-remote-refused.txt", out)])
    session.cmd("docket-provider", "allow-remote", "on")
    rc, out, done = import_run(session, [doc], fresh)
    run.case("PKG32", "after explicit opt-in the worker uses the remote server",
             done.get("agreement.txt", {}).get("status") == "ingested" and "POST /api/embed" in remote.read_text()
             and "POST" not in local.read_text(), out[-600:], "scripted-model", [run.log("remote-allowed.log", out)])
    rc, out = session.cmd("docket", "doctor", "--brief", env=fresh)
    run.case("PKG33", "doctor keeps a standing warning while a remote server is in use",
             bool(re.search(r"WARN.*(remote|leave|not this machine)", out, re.I)), out[-700:],
             artifacts=[run.log("doctor-remote-allowed.txt", out)])
    session.cmd("docket-provider", "reset")


def check_voice(run, session):
    _, doctor = session.cmd("docket", "doctor", "--brief", env={"OLLAMA_HOST": "http://127.0.0.1:18556"})
    run.case("PKG40", "doctor reports that speech models are not shipped", "speech models are not in" in doctor, doctor[-900:])
    rc, out = session.cmd("docket-voice", timeout=30)
    run.case("PKG41", "voice launcher without speech models stops with a plain reason", rc == 1 and "no speech models" in out, out)
    (session.prefix / "voice/models").mkdir(parents=True, exist_ok=True)
    rc, out = session.cmd("docket-voice", timeout=30)
    run.case("PKG42", "voice launcher without a running service says so", rc == 1 and "service is not running" in out, out)
    daemon = run.spawn([session.bin("docket-daemon")], env={**session.env, "OLLAMA_HOST": "http://127.0.0.1:18556"},
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(300):
        if sh(["curl", "-fsS", "--unix-socket", session.env["DOCKET_SOCKET"], "http://localhost/v1/status"])[0] == 0:
            break
        time.sleep(0.1)
    rc, out = session.cmd("docket-voice", timeout=30)
    run.case("PKG43", "voice launcher without ONNX Runtime stops with a plain reason", rc == 1 and "ONNX Runtime" in out, out)
    daemon.send_signal(signal.SIGTERM)
    run.case("PKG44", "headless service ends on SIGTERM and leaves no process", session.gone(15), session.processes())
    session.sweep()
    check_packaged_speech(run, session)


def check_packaged_speech(run, session):
    """Speech models and engines are copied from this machine with the manager, then one spoken request goes through the
    installed docket-voice on a private virtual microphone and speaker."""
    run.info["voice"] = ("program, launcher and helper scripts shipped; speech models and engines are installed by "
                         "`docket models install --profile voice`; system libraries libasound2t64, libspeexdsp1, "
                         "libwebrtc-audio-processing1; verified on virtual devices with synthetic speech only")
    voice = RESOURCES / "services/voice"
    sources = [voice / "models", *sorted(voice.glob(".venv*/lib/python3*/site-packages"))]
    runner = voice / ".venv/bin/python"  # the harness's own environment (synthetic speaker), not the program under test
    missing = [t for t in ("pipewire", "wireplumber", "pactl", "parec", "pacat", "ffmpeg", "dbus-daemon") if not shutil.which(t)]
    if len(sources) < 2 or not runner.exists() or missing:
        for case_id in ("PKG70", "PKG45"):
            run.case(case_id, "speech through the packaged voice program", "BLOCKED",
                     f"local speech models/engines at {voice}: {len(sources)} folders; runner {runner.exists()}; "
                     f"missing tools: {missing}", "virtual-device")
        return
    started = time.time()
    args = [a for d in sources for a in ("--from", d)]
    rc, out = models_cmd(session, "install", "--profile", "voice", *args)
    run.suite.metric("offline install of voice models and engines", round(time.time() - started, 1), "s", "cold")
    vrc, verified, vout = models_json(session, "verify", "--profile", "voice")
    ok = run.case("PKG70", "`docket models install --profile voice --from DIR` installs models and engines and they verify",
                  rc == 0 and vrc == 0 and verified.get("ok") is True, out[-900:] + " | " + vout[-600:],
                  artifacts=[run.log("models-install-voice.log", out), run.log("models-verify-voice.json", vout)])
    title = "a spoken request is heard, sent to the service and answered aloud by the packaged voice program"
    if not ok:
        run.case("PKG45", title, "BLOCKED", "the voice profile did not install (PKG70)", "virtual-device")
        return
    out_dir = run.suite.dir / "packaged-voice"
    out_dir.mkdir(exist_ok=True)
    env = dict(session.env, DOCKET_SOCKET=str(session.w / "run/voice.sock"), DOCKET_DATA_DIR=str(session.w / "data-voice"))
    rc, out = sh([runner, ROOT / "tooling/qa/package/voice_run.py", session.prefix, out_dir], env=env, timeout=420)
    run.log("packaged-voice/run.log", out)
    line = next((l for l in out.splitlines() if l.startswith("RESULT ")), "RESULT {}")
    result = json.loads(line[7:])
    good = (result.get("started") and "warranty" in (result.get("transcript") or "").lower()
            and any("twenty" in (x or "").lower() or "24" in (x or "") for x in result.get("spoken", []))
            and result.get("audible_chunks", 0) > 0 and result.get("exit") == 0)
    if result.get("startup_s"):
        run.suite.metric("packaged voice startup", result["startup_s"], "s", "cold")
    clip = out_dir / "packaged-voice.ogg"
    run.case("PKG45", title, bool(good), json.dumps(result) if result else out[-1500:], "virtual-device",
             [p for p in (clip, out_dir / "run.log", out_dir / "voice.events.jsonl") if p.is_file()])
    left = session.gone(15)
    run.case("PKG71", "the voice program, its speech engines and the service leave no process behind", left,
             session.processes(), "virtual-device")
    session.sweep()


EXPECTED_TEXT = {  # words a correctly rendered window shows; read back with the local OCR model
    "first-launch": ("KIVON", "Library", "Ask"),
    "01-renaissance-window-start": ("KIVON", "Library", "Ask"),
    "02-renaissance-question-through-window": ("KIVON", "What is the notice period", "Conversation"),
    "03-egui-fallback-window": ("Docket", "Library", "Ask"),
}


def check_screenshot_content(run):
    """Automated content checks of the screenshots. They do not replace a person looking at them (ISO-shot-*)."""
    shots = [p for p in [run.suite.dir / "first-launch.png", *sorted((run.suite.dir / "isolated-shots").glob("*.png"))] if p.is_file()]
    python = pathlib.Path(os.environ.get("DOCKET_OCR_VENV") or RESOURCES / "services/document-worker/.venv") / "bin/python"
    rc, out = sh([python, "-I", ROOT / "tooling/qa/package/ocr.py", *shots], timeout=400)
    texts = dict(json.loads(l[4:]) for l in out.splitlines() if l.startswith("OCR "))
    for shot in shots:
        _, stats = sh(["ffmpeg", "-loglevel", "info", "-i", shot, "-vf", "signalstats,metadata=print", "-f", "null", "-"])
        low, high = (re.search(rf"{k}=(\d+)", stats) for k in ("YMIN", "YMAX"))
        run.case(f"PKG80-{shot.stem}", f"screenshot {shot.stem} is not blank", bool(low and high and int(high[1]) - int(low[1]) > 60),
                 f"luma {low and low[1]}..{high and high[1]}", "virtual-device", [shot])
        expected = EXPECTED_TEXT.get(shot.stem)
        if expected is None:
            continue
        text = texts.get(shot.name)
        squeeze = lambda t: re.sub(r"[^a-z0-9]", "", t.lower())
        missing = [w for w in expected if text is None or squeeze(w) not in squeeze(text)]
        run.case(f"PKG81-{shot.stem}", f"screenshot {shot.stem} shows the expected words (OCR)",
                 "BLOCKED" if text is None else not missing, out[-600:] if text is None else f"missing {missing}; read: {text}",
                 "virtual-device", [shot])


def check_obscura(run, session, archive, lock):
    if not archive.is_file():
        run.case("PKG50", "optional page reader", "BLOCKED", f"no archive at {archive}")
        return
    digest = sha256(archive)
    run.info["obscura"] = dict(archive=str(archive), bytes=archive.stat().st_size, sha256=digest, commit=lock.get("commit"),
                               upstream=lock.get("repository"), licence=lock.get("license"), patch_sha256=lock.get("patch_sha256"))
    sidecar = pathlib.Path(str(archive) + ".sha256")
    _, names = sh(["tar", "-tzf", archive])
    _, patch = sh(["sh", "-c", 'tar -xzOf "$1" --wildcards "*/docket.patch" | sha256sum', "sh", archive])
    run.case("PKG50", "page reader archive: checksum, licence, notice and the patch pinned in the package's lock",
             sidecar.is_file() and sidecar.read_text().split()[0] == digest and "/LICENSE" in names and "/NOTICE" in names
             and patch.split()[0] == lock.get("patch_sha256"), f"{digest}; {names.split()}", "static")
    rc, out = session.cmd("docket-obscura", "status")
    run.case("PKG51", "base package works without the page reader and reports it as not installed",
             "not installed" in out, out)
    rc, out = session.cmd("docket-obscura", "install", str(archive))
    binary = session.prefix / "libexec/obscura"
    run.case("PKG52", "page reader installs, is the patched build, and stays off",
             rc == 0 and binary.is_file() and lock.get("patch_marker", "?").encode() in binary.read_bytes()
             and "PAGEREAD" not in (session.w / "xdg/c/docket/provider.env").read_text()
             if (session.w / "xdg/c/docket/provider.env").exists() else rc == 0 and binary.is_file()
             and lock.get("patch_marker", "?").encode() in binary.read_bytes(), out)
    rc, out = sh([sys.executable, "-I", ROOT / "testapps/browser-fixtures/sandbox_check.py", "--obscura", binary], timeout=180)
    path = run.log("obscura-sandbox.log", out)
    run.case("PKG53", "installed reader in the production sandbox reads the loopback fixtures and refuses unsafe cases",
             rc == 0 and not re.search(r"^FAIL", out, re.M), out[-1200:], artifacts=[path])
    out_dir = session.w / "repack"
    rc, out = sh([session.prefix / "share/obscura/package-obscura.sh", "--binary", binary, "--out", out_dir], env=session.env)
    run.case("PKG54", "the installed recipe can package the reader again (licence and patch found)", rc == 0, out)
    session.cmd("docket-obscura", "enable")
    _, on = session.cmd("docket-obscura", "status")
    session.cmd("docket-obscura", "disable")
    _, off = session.cmd("docket-obscura", "status")
    run.case("PKG55", "reading pages is switched on and off explicitly",
             bool(re.search(r"reading\s+on", on)) and bool(re.search(r"reading\s+off", off)), on + off)


def check_uninstall(run, session):
    session.cmd("docket-provider", "set-endpoint", "http://127.0.0.1:18556")
    foreign = session.w / "home/keep-me.txt"
    foreign.write_text("not Docket's\n")
    rc, out = session.cmd("docket-uninstall", "--remove-data")
    run.case("PKG60", "deleting data needs the explicit confirmation; without it nothing is removed",
             rc == 2 and session.prefix.exists() and (session.w / "data").exists(), out[-600:])
    rc, out = session.cmd("docket-uninstall", "--remove-data", "--confirm-delete-my-data")
    left = [str(p) for p in (session.prefix, session.w / "data", session.w / "xdg/c/docket",
                             session.w / "xdg/d/applications/docket.desktop") if p.exists()]
    run.case("PKG61", "confirmed removal deletes program, menu entry, library and settings, and nothing else",
             rc == 0 and not left and foreign.exists(), out[-600:] + f"; left: {left}", artifacts=[run.log("uninstall.log", out)])
    run.case("PKG62", "no process of the installation survives the whole session", session.gone(5), session.processes())


def main():
    isolate()
    suite = qalib.Suite("package")
    run = Run(suite)
    default = sorted((ARTIFACTS / "docket-preview-2026-12-24/pkg").glob("*.tar"), key=lambda p: p.stat().st_mtime)
    tar = pathlib.Path(os.environ.get("DOCKET_QA_PACKAGE") or (default[-1] if default else "/nonexistent")).resolve()
    archive = pathlib.Path(os.environ.get("DOCKET_QA_OBSCURA") or
                           ARTIFACTS / "obscura/0f93485-docket1/docket-obscura-0.1.0-dev-0f93485-linux-x86_64.tar.gz")
    if not tar.is_file():
        run.case("PKG01", "a package to test", "BLOCKED", f"no package at {tar}; build one with tooling/qa/package/build.sh")
        suite.finish()
    work = pathlib.Path(tempfile.mkdtemp(prefix="dqp-", dir="/tmp")).resolve()
    session = None
    try:
        tree, lock = check_artifact(run, tar, work)
        scripted_check(run, "LIFE", "lifecycle", ["bash", VERIFY / "lifecycle-check.sh", tar, "--obscura", archive])
        shots = suite.dir / "isolated-shots"
        xvfb = ["--xvfb", XVFB] if os.access(XVFB, os.X_OK) else []
        scripted_check(run, "ISO", "isolated (bubblewrap, empty /home, no network)",
                       ["bash", VERIFY / "isolated-install-check.sh", tar, *xvfb, "--shots", shots])
        for png in sorted(shots.glob("*.png")):
            run.case(f"ISO-shot-{png.stem}", f"screenshot from the isolated run: {png.stem} (unapproved candidate)", "SKIP",
                     "for a person to look at; not judged", "virtual-device", [png])
        session = Session(run, work / "s", tree)
        if session.ok:
            for check in (check_dependencies, check_first_launch_and_menu, check_documents, check_model_manager, check_pdf_models, check_remote, check_voice):
                try:
                    check(run, session)
                except Exception as error:  # a broken check must not hide the others
                    run.case(f"PKG-{check.__name__}", check.__name__, False, repr(error))
                    session.sweep()
            check_obscura(run, session, archive, lock)
            check_uninstall(run, session)
        try:
            check_screenshot_content(run)
        except Exception as error:
            run.case("PKG80", "automated screenshot checks", False, repr(error))
    finally:
        if session:
            session.sweep()
        for p in run.started:
            p.terminate()
        for p in run.started:
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
        (suite.dir / "info.json").write_text(json.dumps(run.info, indent=2))
        shutil.rmtree(work, ignore_errors=True)
    suite.finish()


if __name__ == "__main__":
    main()
