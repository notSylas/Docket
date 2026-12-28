"""Model dependency manager (inventory, local reuse, verification, resumable installation, readiness).

Order of preference for every missing piece: a copy already on this computer (verified by SHA-256), then a download the
person confirmed. `--from DIR` means offline: nothing is ever requested from the network. Nothing here loads a model.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import http.client
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
import urllib.error
import urllib.parse
import urllib.request

from docket.inference.models.inventory_data import COMPONENTS

SCHEMA = 1
PROFILES = ("documents", "voice", "core")
CHUNK = 1 << 20
LOCAL_DEFAULTS = ("~/.cache/huggingface/hub", "~/.cache/docket/models")
#: Virtual-environment names the voice program starts its engines from; all are one environment here.
VOICE_VENV_ALIASES = (".venv-pocket", ".venv-kitten", ".venv-kivon", ".venv-supertonic")

FEATURES = (
    # id, title, components that must be installed, profile
    ("pdf_text", "Import PDFs that carry their own text", ("docling-layout", "docling-tables"), "documents"),
    ("pdf_scanned", "Import scanned PDFs (OCR)", ("docling-layout", "docling-tables", "rapidocr"), "documents"),
    ("voice", "Voice conversation", ("voice-vad", "voice-turn", "voice-stt", "voice-tts", "voice-python", "voice-program",
                                     "voice-system"), "voice"),
    ("answering", "Answer questions (model server)", ("ollama-generation", "ollama-embedding"), "core"),
)
SYSTEM_LIBRARIES = {"libasound.so.2": "libasound2t64", "libspeexdsp.so.1": "libspeexdsp1",
                    "libwebrtc_audio_processing.so.1": "libwebrtc-audio-processing1"}
PROGRAM_FILES = ("tools/norm_worker.py", "tools/parakeet_server.py", "tools/turn_server.py")


class ModelError(Exception):
    """An installation step failed; the message says what to do."""


# ---- where things live ----------------------------------------------------------------------------------------------
class Roots:
    def __init__(self, env=None):
        env = os.environ if env is None else env
        self.env = env
        prefix = env.get("DOCKET_PREFIX")
        if not prefix:
            above = Path(sys.prefix).parent
            prefix = str(above) if (above / "MANIFEST.json").is_file() else None
        self.prefix = Path(prefix) if prefix else None
        self.hf = Path(env.get("HF_HOME") or (self.prefix / "models/hf" if self.prefix else Path.home() / ".cache/huggingface"))
        voice = env.get("VOICE_RD_ROOT") or (str(self.prefix / "voice") if self.prefix else None)
        self.voice = Path(voice) if voice else None
        if env.get("DOCKET_OCR_MODEL_DIR"):
            self.ocr = Path(env["DOCKET_OCR_MODEL_DIR"])
        else:
            spec = importlib.util.find_spec("rapidocr")  # found without importing it
            where = list(spec.submodule_search_locations or []) if spec else []
            self.ocr = Path(where[0]) / "models" if where else None

    def base(self, component) -> Path | None:
        return {"hf": self.hf, "ocr": self.ocr, "voice": self.voice}.get(component["root"])

    def as_dict(self):
        return {k: (str(v) if v else None) for k, v in
                (("prefix", self.prefix), ("hf", self.hf), ("ocr", self.ocr), ("voice", self.voice))}


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


# ---- status ---------------------------------------------------------------------------------------------------------
def file_status(base: Path | None, spec, verify=False) -> str:
    if base is None:
        return "missing"
    path = base / spec["path"]
    if not path.is_file():
        return "partial" if Path(str(path) + ".part").is_file() else "missing"
    if path.stat().st_size != spec["size"]:
        return "corrupt"
    if verify and sha256_of(path) != spec["sha256"]:
        return "corrupt"
    return "installed"


def _combine(states) -> str:
    states = list(states)
    if not states or all(s == "installed" for s in states):
        return "installed"
    if "corrupt" in states:
        return "corrupt"
    if all(s == "missing" for s in states):
        return "missing"
    return "partial"


def _normal(name: str) -> str:
    return name.lower().replace("_", "-").replace(".", "-")


def voice_site(roots: Roots) -> Path | None:
    return roots.voice / ".venv/lib" / f"python{sys.version_info[0]}.{sys.version_info[1]}" / "site-packages" if roots.voice else None


def _distributions(paths) -> dict:
    found = {}
    for dist in importlib.metadata.distributions(path=[str(p) for p in paths]):
        name = dist.metadata["Name"]
        if name:
            found.setdefault(_normal(name), dist)
    return found


def installed_packages(roots: Roots) -> dict:
    """What the voice environment can import: its own packages, then Docket's."""
    site = voice_site(roots)
    if not site or not site.is_dir():
        return {}
    main = [roots.prefix / "venv/lib" / site.parent.name / "site-packages"] if roots.prefix else [Path(sysconfig.get_paths()["purelib"])]
    return _distributions([site, *main])


def ollama_host(env) -> tuple[str, str | None]:
    """(base url, reason it may not be contacted). Loopback unless remote inference was explicitly allowed."""
    from docket.inference.providers.provider import is_loopback_host, normalize_host
    from docket.inference.providers.gateway import InferenceConfigError

    from docket.core.config import effective_env

    env = effective_env(env)
    raw = env.get("DOCKET_INFERENCE_HOST") or env.get("OLLAMA_HOST") or "http://127.0.0.1:11434"
    try:
        host = normalize_host(raw)
        name = urllib.parse.urlsplit(host).hostname or ""
    except (InferenceConfigError, ValueError):
        return "", "invalid inference host; no request was sent"
    allowed = str(env.get("DOCKET_ALLOW_REMOTE_INFERENCE", "")).lower() in ("1", "true", "yes", "on")
    if not (is_loopback_host(name) or allowed):
        return host, f"{host} is not this computer and remote inference is not allowed (DOCKET_ALLOW_REMOTE_INFERENCE)"
    return host, None


def ollama_models(env) -> tuple[dict | None, str]:
    host, blocked = ollama_host(env)
    if blocked:
        return None, blocked
    try:
        from docket.inference.providers.provider import _NoRedirect

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        with opener.open(host + "/api/tags", timeout=4) as reply:
            return {m["name"]: m.get("digest", "") for m in json.load(reply).get("models", [])}, ""
    except (OSError, ValueError, KeyError, urllib.error.URLError):
        return None, f"no model server answers at {host}"


def model_name(component, env) -> str:
    """The model an Ollama row stands for: the one configured (environment, then the settings file), else the built-in
    default. No model or revision is fixed here."""
    from docket.core.config import DEFAULT_EMBED_MODEL, DEFAULT_GEN_MODEL, effective_env

    default = {"DOCKET_GEN_MODEL": DEFAULT_GEN_MODEL, "DOCKET_EMBED_MODEL": DEFAULT_EMBED_MODEL}[component["setting"]]
    return (effective_env(env).get(component["setting"]) or "").strip() or default


def component_report(component, roots: Roots, *, verify=False, server=None) -> dict:
    out = {k: component.get(k) for k in ("id", "title", "kind", "profile", "required", "license", "license_source",
                                         "source", "revision", "note")}
    kind = component["kind"]
    if kind == "files":
        base = roots.base(component)
        files = [{**spec, "status": file_status(base, spec, verify)} for spec in component["files"]]
        state = _combine(f["status"] for f in files)
        for ref, rev in component["refs"].items():
            if state == "installed" and not (base / ref).is_file():
                state = "partial"
        out.update(status=state, size_bytes=sum(f["size"] for f in component["files"]), files=files,
                   location=str(base) if base else None,
                   downloadable=all(f["url"] for f in component["files"]))
    elif kind == "python":
        have = installed_packages(roots)
        packages = []
        for spec in component["packages"]:
            dist = have.get(_normal(spec["name"]))
            state = "missing" if dist is None else "installed"
            packages.append({**spec, "status": state, "installed_version": dist.version if dist else None})
        out.update(status=_combine(p["status"] for p in packages), packages=packages,
                   size_bytes=sum(p["installed_size"] for p in component["packages"]),
                   location=str(voice_site(roots)) if roots.voice else None, downloadable=True)
    elif kind == "ollama":
        models, why = server if server is not None else ollama_models(roots.env)
        name = model_name(component, roots.env)
        listed = name if ":" in name.rsplit("/", 1)[-1] else name + ":latest"
        if models is None:
            state, note = "unknown", why
        elif listed not in models:
            state, note = "missing", f"ollama pull {name}"
        else:
            state, note = "installed", ""
        out.update(status=state, size_bytes=None, name=name, note=note, installed_digest=(models or {}).get(listed),
                   downloadable=True, location="Ollama")
    return out


def program_reports(roots: Roots) -> list[dict]:
    """The voice program and its helper scripts (shipped by the package) and the system libraries it loads."""
    missing = []
    binary = roots.env.get("DOCKET_VOICE_BIN") or (str(roots.prefix / "bin/docket-voice-rd") if roots.prefix else None)
    if not binary or not Path(binary).is_file():
        missing.append("docket-voice-rd")
    missing += [p for p in PROGRAM_FILES if not (roots.voice and (roots.voice / p).is_file())]
    program = dict(id="voice-program", title="Voice program and helper scripts (part of the package)", kind="program",
                   profile="voice", required=True, status="missing" if missing else "installed",
                   note=("not present: " + ", ".join(missing) + "; reinstall Docket from a package that includes voice") if missing else "")
    ldconfig = shutil.which("ldconfig") or "/sbin/ldconfig"
    try:
        listing = subprocess.run([ldconfig, "-p"], capture_output=True, text=True, timeout=5, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        listing = ""
    lost = [pkg for lib, pkg in SYSTEM_LIBRARIES.items() if listing and lib not in listing]
    system = dict(id="voice-system", title="System libraries for voice", kind="system", profile="voice", required=True,
                  status="missing" if lost else "installed", note=("sudo apt install " + " ".join(lost)) if lost else "")
    return [program, system]


def report(env=None, *, verify=False, server=True, components=None) -> dict:
    """The whole picture, in the shape documented in docs/MODELS.md."""
    roots = Roots(env)
    components = COMPONENTS if components is None else components
    state = None
    if any(c["kind"] == "ollama" for c in components):
        state = ollama_models(roots.env) if server else (None, "not asked")
    rows = [component_report(c, roots, verify=verify, server=state) for c in components] + program_reports(roots)
    by_id = {r["id"]: r for r in rows}
    features = []
    for fid, title, needs, profile in FEATURES:
        present = [by_id[i] for i in needs if i in by_id]
        missing = [r["id"] for r in present if r["status"] != "installed"]
        unknown = [r for r in present if r["status"] == "unknown"]
        action = None
        if missing:
            action = ("docket models install --profile " + profile) if profile != "core" else \
                "start Ollama, then: docket models install --profile core"
        features.append(dict(id=fid, title=title, ready=not missing,
                             status="ready" if not missing else "unknown" if len(unknown) == len(missing) else "needs_install",
                             missing=missing, action=action))
    return dict(schema=SCHEMA, verified=verify, roots=roots.as_dict(), features=features, components=rows)


# ---- finding copies already on this computer ------------------------------------------------------------------------
class Sources:
    """Folders searched for copies, in any layout: a file matches by name, size and SHA-256."""

    def __init__(self, directories, wanted_names):
        self.files: dict[str, list[Path]] = {}
        self.wheels: list[Path] = []
        self.sites: list[Path] = []
        seen = set()
        for top in directories:
            for folder, subfolders, names in os.walk(Path(top).expanduser(), followlinks=True):
                key = os.path.realpath(folder)
                if key in seen:
                    subfolders.clear()
                    continue
                seen.add(key)
                if os.path.basename(folder) == "site-packages":
                    self.sites.append(Path(folder))
                    # packages are read through their metadata; model files inside them (rapidocr) are still indexed
                for name in names:
                    if name.endswith(".whl"):
                        self.wheels.append(Path(folder) / name)
                    elif name in wanted_names:
                        self.files.setdefault(name, []).append(Path(folder) / name)

    def find(self, spec) -> Path | None:
        for path in self.files.get(Path(spec["path"]).name, []):
            try:
                if path.is_file() and path.stat().st_size == spec["size"] and sha256_of(path) == spec["sha256"]:
                    return path
            except OSError:
                continue
        return None

    def wheel(self, name, version) -> Path | None:
        for path in self.wheels:
            parts = path.name.split("-")
            if len(parts) > 2 and _normal(parts[0]) == _normal(name) and parts[1].split("+")[0] == version:
                return path
        return None

    def distribution(self, name, version):
        for site in self.sites:
            dist = _distributions([site]).get(_normal(name))
            if dist and dist.version == version:
                return dist
        return None


# ---- planning and installing ----------------------------------------------------------------------------------------
def select(profile: str, components=None, optional=False, ids=()) -> list[dict]:
    if profile not in PROFILES:
        raise ModelError(f"unknown profile '{profile}'; choose one of: {', '.join(PROFILES)}")
    components = COMPONENTS if components is None else components
    return [c for c in components if c["profile"] == profile and (c["required"] or optional or c["id"] in ids)]


def plan(chosen, env=None, *, from_dirs=(), server=None) -> dict:
    """What installing would do: per item 'present', 'copy', 'download', 'pull' or 'unavailable'. Changes nothing."""
    roots = Roots(env)
    offline = bool(from_dirs)
    extra = [d for d in roots.env.get("DOCKET_MODEL_SOURCES", "").split(os.pathsep) if d]
    directories = [*from_dirs, *extra, *([] if roots.env.get("DOCKET_MODEL_NO_DEFAULT_SOURCES") else LOCAL_DEFAULTS)]
    for d in from_dirs:
        if not Path(d).expanduser().is_dir():
            raise ModelError(f"--from {d}: no such folder")
    wanted = {Path(f["path"]).name for c in chosen if c["kind"] == "files" for f in c["files"]}
    sources = Sources(directories, wanted)
    items = []
    for component in chosen:
        kind, cid = component["kind"], component["id"]
        if kind == "files":
            base = roots.base(component)
            if base is None:
                raise ModelError(f"{cid}: there is no installation folder for it (set DOCKET_PREFIX or VOICE_RD_ROOT; "
                                 "for OCR models the rapidocr package must be installed)")
            for spec in component["files"]:
                item = dict(component=cid, name=spec["path"], size=spec["size"], sha256=spec["sha256"],
                            destination=str(base / spec["path"]), url=spec["url"], source=None)
                if file_status(base, spec, verify=True) == "installed":
                    item["action"] = "present"
                elif (found := sources.find(spec)) is not None:
                    item.update(action="copy", source=str(found))
                elif spec["url"] and not offline:
                    item["action"] = "download"
                else:
                    item.update(action="unavailable", reason="not in the --from folder" if offline else
                                "no verified download address; obtain it elsewhere and pass --from DIR")
                items.append(item)
        elif kind == "python":
            if roots.voice is None:
                raise ModelError(f"{cid}: there is no installation folder for it (set DOCKET_PREFIX or VOICE_RD_ROOT)")
            have = installed_packages(roots)
            for spec in component["packages"]:
                item = dict(component=cid, name=f"{spec['name']}=={spec['version']}", package=spec["name"],
                            version=spec["version"], size=spec["installed_size"], source=None, url="https://pypi.org/")
                if _normal(spec["name"]) in have and have[_normal(spec["name"])].version == spec["version"]:
                    item["action"] = "present"
                elif (wheel := sources.wheel(spec["name"], spec["version"])) is not None:
                    item.update(action="copy", source=str(wheel))
                elif (dist := sources.distribution(spec["name"], spec["version"])) is not None:
                    item.update(action="copy", source=str(dist.locate_file("")))
                elif not offline:
                    item["action"] = "download"
                else:
                    item.update(action="unavailable", reason="no wheel or installed copy of this version in the --from folder")
                items.append(item)
        elif kind == "ollama":
            state = component_report(component, roots, server=server or ollama_models(roots.env))
            # its size is not known before the server fetches it
            item = dict(component=cid, name=state["name"], size=0, source=None, url=component["source"])
            if state["status"] == "installed":
                item["action"] = "present"
            elif offline or state["status"] == "unknown":
                item.update(action="unavailable", reason=state["note"] if state["status"] == "unknown" else
                            "Ollama models are not installed from a folder; see docs/MODELS.md, section Offline")
            else:
                item["action"] = "pull"
            items.append(item)
    network = [i for i in items if i["action"] in ("download", "pull")]
    return dict(schema=SCHEMA, offline=offline, items=items,
                download_bytes=sum(i["size"] for i in network),
                copy_bytes=sum(i["size"] for i in items if i["action"] == "copy"),
                needs_confirmation=bool(network),
                unavailable=[i for i in items if i["action"] == "unavailable"])


def _finish_part(part: Path, destination: Path, sha: str) -> None:
    actual = sha256_of(part)
    if actual != sha:
        part.unlink(missing_ok=True)
        raise ModelError(f"checksum mismatch for {destination.name} (expected {sha[:12]}, got {actual[:12]}); "
                         "the file was discarded. Run the command again.")
    os.replace(part, destination)


@contextlib.contextmanager
def _install_lock(destination: Path):
    """One owner for resumable state and verified promotion, across processes.

    Keep the lock inode after release: unlinking it would let new installers
    lock a different inode while an existing waiter still owns the old one.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    lock = Path(str(destination) + ".install.lock")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a+b") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _verified_destination(destination: Path, sha: str) -> bool:
    try:
        return destination.is_file() and sha256_of(destination) == sha
    except OSError:
        return False


def copy_verified(source: Path, destination: Path, sha: str) -> None:
    with _install_lock(destination):
        if _verified_destination(destination, sha):
            return
        destination.parent.mkdir(parents=True, exist_ok=True)
        part = Path(str(destination) + ".part")
        part.unlink(missing_ok=True)
        shutil.copyfile(source, part)
        _finish_part(part, destination, sha)


def download_verified(url: str, destination: Path, size: int, sha: str, progress=None, timeout=60) -> None:
    """Resumable: bytes collect in <file>.part; a later run asks only for the rest; the result is checked before use."""
    with _install_lock(destination):
        if _verified_destination(destination, sha):
            return
        destination.parent.mkdir(parents=True, exist_ok=True)
        part = Path(str(destination) + ".part")
        have = part.stat().st_size if part.is_file() else 0
        if have > size:
            part.unlink()
            have = 0
        if have < size:
            request = urllib.request.Request(url, headers={"User-Agent": "docket-models"})
            if have:
                request.add_header("Range", f"bytes={have}-")
            try:
                with urllib.request.urlopen(request, timeout=timeout) as reply:
                    resumed = have and reply.status == 206
                    if not resumed:
                        have = 0  # the server sent the whole file again
                    with open(part, "ab" if resumed else "wb") as out:
                        while block := reply.read(CHUNK):
                            out.write(block)
                            have += len(block)
                            if have > size:
                                raise ModelError(f"{url}: the server sent more than the expected {size} bytes")
                            if progress:
                                progress(have, size)
            except (urllib.error.URLError, http.client.HTTPException, OSError) as error:
                raise ModelError(f"download of {destination.name} stopped ({error}). What arrived is kept; run the same "
                                 "command to resume, or obtain the file elsewhere and pass --from DIR.") from error
            if have < size:
                raise ModelError(f"download of {destination.name} is incomplete ({have} of {size} bytes). Run the same "
                                 "command to resume.")
        _finish_part(part, destination, sha)


    # ---- the voice Python environment ------------------------------------------------------------------------------------
    def voice_environment(roots: Roots) -> Path:
        """voice/.venv: its own packages first, then Docket's (torch, transformers, numpy are not installed twice)."""
        venv = roots.voice / ".venv"
        python = venv / "bin/python"
        if not python.exists():
            roots.voice.mkdir(parents=True, exist_ok=True)
            base = getattr(sys, "_base_executable", None) or sys.executable
            subprocess.run([base, "-m", "venv", str(venv)], check=True, capture_output=True)
        site = voice_site(roots)
        site.mkdir(parents=True, exist_ok=True)
        main = roots.prefix / "venv/lib" / site.parent.name / "site-packages" if roots.prefix else Path(sysconfig.get_paths()["purelib"])
        # relative, so the installed folder can still be moved
        (site / "docket-base.pth").write_text(os.path.relpath(main, site) + "\n")
        for alias in VOICE_VENV_ALIASES:
            link = roots.voice / alias
            if not link.exists() and not link.is_symlink():
                link.symlink_to(".venv")
        return python


def copy_distribution(dist, site: Path) -> None:
    """Copy an installed package file by file, checking each against the hash its own RECORD gives."""
    import base64

    for entry in dist.files or []:
        relative = str(entry)
        if relative.startswith(("..", "/")) or relative.endswith(".pyc"):
            continue
        source = Path(dist.locate_file(entry))
        if not source.is_file():
            continue
        target = site / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        if entry.hash is not None and entry.hash.mode == "sha256":
            actual = base64.urlsafe_b64encode(bytes.fromhex(sha256_of(target))).decode().rstrip("=")
            if actual != entry.hash.value and not relative.endswith("RECORD"):
                target.unlink()
                raise ModelError(f"{dist.metadata['Name']}: {relative} in the local copy does not match its own record")


def install_package(item, roots: Roots) -> None:
    python = voice_environment(roots)
    name, version = item["package"], item["version"]
    if item["action"] == "copy" and not item["source"].endswith(".whl"):
        dist = _distributions([item["source"]]).get(_normal(name))
        copy_distribution(dist, voice_site(roots))
        return
    command = [str(python), "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--no-deps", "--ignore-installed"]
    command += ["--no-index", item["source"]] if item["action"] == "copy" else [f"{name}=={version}"]
    done = subprocess.run(command, capture_output=True, text=True)
    if done.returncode:
        raise ModelError(f"installing {name}=={version} failed: {done.stderr.strip()[-400:]}")


def pull_model(item, env, progress=None) -> None:
    """Ask the local Ollama to fetch a model; it keeps partial layers itself, so running again resumes."""
    host, blocked = ollama_host(env)
    if blocked:
        raise ModelError(blocked)
    body = json.dumps({"name": item["name"], "stream": True}).encode()
    from docket.inference.providers.provider import _NoRedirect

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    last = {}
    try:
        with opener.open(urllib.request.Request(host + "/api/pull", data=body,
                                                headers={"Content-Type": "application/json"}), timeout=600) as reply:
            for line in reply:
                last = json.loads(line)
                if last.get("error"):
                    raise ModelError(f"Ollama could not fetch {item['name']}: {last['error']}")
                if progress and last.get("total"):
                    progress(last.get("completed", 0), last["total"])
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise ModelError(f"Ollama could not fetch {item['name']} ({error}). Run the same command to resume.") from error
    if last.get("status") != "success":
        raise ModelError(f"Ollama did not report success for {item['name']}. Run the same command to resume.")


def install(chosen, the_plan, env=None, emit=lambda event: None) -> dict:
    """Carry out a plan. Every item is attempted; the result lists what failed and why."""
    roots = Roots(env)
    failed = []
    for item in the_plan["items"]:
        if item["action"] == "present":
            continue
        if item["action"] == "unavailable":
            failed.append({**item, "error": item["reason"]})
            continue
        emit(dict(event="start", component=item["component"], name=item["name"], action=item["action"], size=item["size"]))

        def progress(done, total, item=item):
            emit(dict(event="progress", component=item["component"], name=item["name"], done=done, total=total))

        try:
            if "package" in item:
                install_package(item, roots)
            elif item["action"] == "copy":
                copy_verified(Path(item["source"]), Path(item["destination"]), item["sha256"])
            elif item["action"] == "download":
                download_verified(item["url"], Path(item["destination"]), item["size"], item["sha256"], progress)
            else:
                pull_model(item, roots.env, progress)
            emit(dict(event="done", component=item["component"], name=item["name"]))
        except (ModelError, OSError, subprocess.SubprocessError) as error:
            failed.append({**item, "error": str(error)})
            emit(dict(event="error", component=item["component"], name=item["name"], error=str(error)))
    # refs let the offline Hugging Face loader resolve "main" / a tag to the installed snapshot
    for component in chosen:
        if component["kind"] != "files" or not component["refs"]:
            continue
        base = roots.base(component)
        if all(file_status(base, spec) == "installed" for spec in component["files"]):
            for ref, revision in component["refs"].items():
                (base / ref).parent.mkdir(parents=True, exist_ok=True)
                (base / ref).write_text(revision)
    return dict(schema=SCHEMA, ok=not failed, failed=failed)
