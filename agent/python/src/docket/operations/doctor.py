"""Read-only operational checks. The only HTTP operation is local GET /api/tags."""
from contextlib import closing
from dataclasses import dataclass
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import urllib.parse
import urllib.request

from alembic.config import Config
from alembic.script import ScriptDirectory
from docket.core.writer_lock import LOCK_FILENAME
from docket.knowledge.index.manifest import SCHEMA_VERSION, read_manifest
from docket.inference.providers.health import _installed_names, _normalize


@dataclass(frozen=True)
class Check:
    name: str
    status: str  # OK, WARN or BLOCK
    detail: str
    fix: str = ""


def local_tags_url(host: str) -> str:
    parsed = urllib.parse.urlsplit(host if "://" in host else "http://" + host)
    name = parsed.hostname or ""
    try:
        local = name.lower() == "localhost" or ipaddress.ip_address(name).is_loopback
    except ValueError:
        local = name.lower() == "localhost"
    if (not local or parsed.scheme != "http" or parsed.username or parsed.password
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
        raise ValueError("Doctor only contacts a local Ollama server over HTTP.")
    port = parsed.port or 11434
    authority = f"[{name}]:{port}" if ":" in name else f"{name}:{port}"
    return f"http://{authority}/api/tags"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Ollama redirected the model listing. Check OLLAMA_HOST.")


def fetch_tags(url: str):
    # Ignore HTTP proxy environment settings and refuse redirects off localhost.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    with opener.open(urllib.request.Request(url, method="GET"), timeout=1.5) as response:
        raw = response.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError("Model listing is too large.")
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("models"), list):
        raise ValueError("Invalid model listing.")
    return data


def migration_head() -> str:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "core/db/migrations"))
    return ScriptDirectory.from_config(config).get_current_head()


def lock_check(root: Path) -> Check:
    path = root / LOCK_FILENAME
    if not path.exists():
        return Check("Writer lock", "OK", "No library writer is active.")
    fd = None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            try:
                owner = json.loads(os.read(fd, 4096))
                pid = int(owner["pid"])
                started = str(owner.get("started_at", "unknown")).splitlines()[0][:80]
                operation = str(owner.get("operation", "updating the library")).splitlines()[0][:120]
                detail = f"Process {pid}, started {started}, is {operation}."
            except (ValueError, KeyError, IndexError, TypeError):
                detail = "Another Docket process is updating the library."
            return Check("Writer lock", "WARN", detail, "Wait for that update to finish; reading documents is still available.")
        fcntl.flock(fd, fcntl.LOCK_UN)
        return Check("Writer lock", "OK", "No library writer is active; stale owner text is harmless.")
    except OSError:
        return Check("Writer lock", "BLOCK", "The library lock cannot be inspected.", "Check data-folder ownership and lock-file permissions.")
    finally:
        if fd is not None:
            os.close(fd)


def tier_check(settings) -> Check:
    """Read-only one-liner: how many files are fully indexed vs keyword-only,
    queue backlog and ETA (tiered indexing)."""
    db_path = settings.sqlite_path
    try:
        if not db_path.exists():
            return Check("Indexing progress", "OK", "Nothing indexed yet.")
        from docket.documents.ingestion.tiered import payload_from_dbapi, status_line

        with closing(sqlite3.connect(db_path.absolute().as_uri() + "?mode=ro", uri=True, timeout=.2)) as db:
            payload = payload_from_dbapi(db)
        dead = payload["queue"]["tier1"]["dead"] + payload["queue"]["tier2"]["dead"]
        return Check("Indexing progress", "WARN" if dead else "OK", status_line(payload),
                     "Run: docket ingest --all --deepen --retry-dead" if dead else "")
    except Exception:  # noqa: BLE001 -- older schema or unreadable: not a blocker
        return Check("Indexing progress", "OK", "Not available (database not at the current schema yet).")


def structure_check(settings) -> Check:
    """Read-only: stored document structures built before the current builder keep their old table reading."""
    try:
        from docket.knowledge.evidence.store import ContentAddressedStore
        from docket.documents.structure.build import BUILDER_VERSION, stale_version_ids

        root = Path(settings.evidence_store_path)
        if not root.exists():
            return Check("Document structure", "OK", "No stored structure yet.")
        stale = stale_version_ids(ContentAddressedStore(root))
        if not stale:
            return Check("Document structure", "OK", f"Stored document structures are current (builder {BUILDER_VERSION}).")
        return Check("Document structure", "WARN",
                     f"{len(stale)} stored document structure(s) were built before builder {BUILDER_VERSION} and keep their "
                     "old table headers and unit reading.", "Run: docket structure-rebuild")
    except Exception:  # noqa: BLE001 -- not a blocker
        return Check("Document structure", "OK", "Not available.")


def _provider_checks(settings, env, tags_fetcher) -> list[Check]:
    """The model provider: local Ollama by default; a configured host, token or OpenAI-compatible kind is checked through
    `inference/providers/provider.py`, and a host that is not this machine is a loud finding."""
    from docket.inference.providers import provider
    from docket.inference.providers.gateway import InferenceConfigError

    out: list[Check] = []
    try:
        config = provider.resolve(settings, env)
    except InferenceConfigError as exc:
        return [Check("Ollama", "BLOCK", str(exc),
                      "Use a local host, or set DOCKET_ALLOW_REMOTE_INFERENCE=true knowing documents and queries leave this machine."),
                Check("Required models", "WARN", "Not checked while the provider is refused.", "Fix the provider setting and rerun docket doctor.")]
    if config.remote:
        out.append(Check("Remote inference", "WARN", provider.LEAVES_MACHINE.format(host=config.host)
                         + " Documents, retrieved passages and questions are sent there."
                         + (" The token is sent in clear text over http." if config.has_auth and config.host.startswith("http://") else ""),
                         "Unset DOCKET_ALLOW_REMOTE_INFERENCE and use a local provider to keep everything on this machine."))
    if config.auth_file_loose():
        out.append(Check("Inference token file", "WARN", "The token file is readable by group or others.", "chmod 600 the file."))
    try:
        if config.is_default or (config.kind == "ollama" and not config.has_auth):
            url = local_tags_url(config.host) if config.loopback else config.host + "/api/tags"
            installed = _installed_names((tags_fetcher or fetch_tags)(url))
        else:
            names = provider.list_models(config, timeout=1.5)
            installed = {_normalize(n) for n in names}
        out.append(Check("Ollama" if config.kind == "ollama" else "Inference provider", "OK",
                         "Model listing is reachable; no model was loaded."))
        missing = [name for name in dict.fromkeys((settings.gen_model, settings.embed_model)) if _normalize(name) not in installed]
        out.append(Check("Required models", "BLOCK" if missing else "OK",
                         "Missing: " + ", ".join(missing) if missing else "Generation and embedding models are installed.",
                         ("Run: " + "; ".join(f"ollama pull {name}" for name in missing) if config.kind == "ollama"
                          else "Load the models on the provider.") if missing else ""))
    except InferenceConfigError as exc:
        out.append(Check("Inference provider", "BLOCK", str(exc), "Fix the token setting."))
        out.append(Check("Required models", "WARN", "Not checked.", "Rerun docket doctor after fixing the provider."))
    except Exception:  # noqa: BLE001
        out.append(Check("Ollama" if config.kind == "ollama" else "Inference provider", "BLOCK",
                         "The model listing is unavailable, or it rejected the credentials, or the address is not local.",
                         f"Check {config.host} (OLLAMA_HOST or DOCKET_INFERENCE_HOST) and start the provider."))
        out.append(Check("Required models", "WARN", "Not checked while the provider is unavailable.", "Restore access and rerun docket doctor."))
    return out


def _portability_checks() -> list[Check]:
    """Ways the running Python environment reaches outside this checkout (a linked environment, an editable install or a
    start-up hook pointing at another checkout). Findings, not blockers: the launchers work around them."""
    from docket.core import portability

    try:
        findings = portability.couplings()
    except Exception:  # noqa: BLE001 -- never a blocker
        return []
    return [Check("Portability: " + f["code"], "WARN", f"{f['message']} {f['evidence']}", f["fix"])
            for f in findings if f["level"] == "warning"]


# Recommended, not measured minimums: the two default models are about 10 GB and are held in memory while answering.
RECOMMENDED_RAM_GIB = 16


def memory_check(meminfo: str = "/proc/meminfo") -> Check | None:
    try:
        total = next(int(line.split()[1]) for line in Path(meminfo).read_text().splitlines() if line.startswith("MemTotal:"))
    except (OSError, StopIteration, ValueError, IndexError):
        return None
    gib = total / 1024**2
    low = gib < RECOMMENDED_RAM_GIB - 1  # the kernel keeps some of the fitted memory to itself
    return Check("Memory", "WARN" if low else "OK", f"{gib:.0f} GiB of memory.",
                 f"Answers will be slow or fail with the default models: {RECOMMENDED_RAM_GIB} GB or more, or a graphics card "
                 "with 12 GB, is recommended. A smaller model can be chosen." if low else "")


def sandbox_check(run=subprocess.run) -> Check | None:
    """Whether the sandbox tool can be used. Ubuntu 24.04 restricts it unless an AppArmor profile allows it."""
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return Check("Sandbox", "WARN", "bubblewrap is not installed, so sandboxed features are refused.",
                     "Install the bubblewrap package.")
    try:
        works = run([bwrap, "--unshare-user", "--ro-bind", "/", "/", "true"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        works = False
    return Check("Sandbox", "OK" if works else "WARN",
                 "bubblewrap can start a sandbox." if works else "This system does not let bubblewrap start a sandbox, so sandboxed features are refused.",
                 "" if works else "Add an AppArmor profile that allows /usr/bin/bwrap to create user namespaces; do not turn the system protection off.")


def checks(settings, *, tags_fetcher=None, environment=None, terminal=None) -> list[Check]:
    """Never constructs AppContext, a database writer, or an inference gateway."""
    env = os.environ if environment is None else environment
    root = Path(settings.data_dir).expanduser().absolute()
    nearest = root
    while not nearest.exists() and nearest != nearest.parent:
        nearest = nearest.parent
    out = []
    writable = nearest.is_dir() and os.access(nearest, os.W_OK | os.X_OK)
    out.append(Check("Data folder", "OK" if writable else "BLOCK",
                     "Permission check allows writing (no probe file created)." if writable else "The data folder is not writable.",
                     "Choose a writable DOCKET_DATA_DIR or fix its ownership." if not writable else ""))
    try:
        free = shutil.disk_usage(nearest).free
        status = "BLOCK" if free < 256 * 1024**2 else "WARN" if free < 2 * 1024**3 else "OK"
        out.append(Check("Disk space", status, f"{free / 1024**3:.2f} GiB available.",
                         "Free disk space before indexing or backing up." if status != "OK" else ""))
    except OSError:
        out.append(Check("Disk space", "BLOCK", "Free space could not be checked.", "Check the data drive is mounted and accessible."))
    out.extend(_provider_checks(settings, env, tags_fetcher))
    out.extend(_portability_checks())
    out.extend(c for c in (memory_check(), sandbox_check()) if c is not None)
    try:
        manifest = read_manifest(settings.index_manifest_path)
        if manifest is None:
            legacy = settings.lancedb_path.exists() and any(settings.lancedb_path.iterdir())
            out.append(Check("Index manifest", "WARN" if legacy else "OK",
                             "Legacy index has no manifest; compatibility is unknown." if legacy else "No index yet; its manifest will be created on first indexing.",
                             "Run docket reindex to record the embedding space." if legacy else ""))
        else:
            compatible = (manifest.schema_version == SCHEMA_VERSION and manifest.embed_model == settings.embed_model
                          and isinstance(manifest.embed_dimension, int) and manifest.embed_dimension > 0
                          and manifest.embed_instruction is None)
            out.append(Check("Index manifest", "OK" if compatible else "BLOCK",
                             "Manifest matches configured embedding model; live model dimensions were not probed." if compatible else "Manifest is incompatible with the configured embedding space.",
                             "Back up the library, then run docket reindex with the intended embedding model." if not compatible else ""))
    except Exception:
        # Do not print JSON contents or paths from a damaged manifest.
        out.append(Check("Index manifest", "BLOCK", "The index manifest cannot be read.", "Back up the library, repair its manifest, then run docket reindex."))
    out.append(ann_index_check(settings))
    out.append(tier_check(settings))
    db_path = settings.sqlite_path
    try:
        if not db_path.exists():
            out.append(Check("Migration revision", "OK", "No database yet; first launch initializes it."))
        else:
            with closing(sqlite3.connect(db_path.absolute().as_uri() + "?mode=ro", uri=True, timeout=.2)) as db:
                revision = db.execute("SELECT version_num FROM alembic_version").fetchone()[0]
            current = revision == migration_head()
            out.append(Check("Migration revision", "OK" if current else "BLOCK", f"Database revision: {revision}.",
                             "Back up the library and restart Docket to apply pending migrations." if not current else ""))
    except (sqlite3.Error, TypeError, IndexError):
        out.append(Check("Migration revision", "BLOCK", "The database revision could not be read.", "Check database permissions or restore a verified backup."))
    tty = sys.stdout.isatty() if terminal is None else terminal
    term = env.get("TERM", "")
    size = shutil.get_terminal_size(fallback=(80, 24))
    good_terminal = tty and term not in ("", "dumb") and size.columns >= 60 and size.lines >= 16
    out.append(Check("Terminal", "OK" if good_terminal else "WARN",
                     "Interactive terminal is available." if good_terminal else "Full-screen terminal capabilities are limited or unavailable.",
                     "Use a larger terminal, or docket query QUESTION for one-shot output." if not good_terminal else ""))
    display = bool(env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"))
    out.append(Check("Display", "OK" if display else "WARN", "Display environment is present (not actively probed)." if display else "No graphical display is advertised.",
                     "Enter folder paths in the terminal; the graphical folder picker is optional." if not display else ""))
    out.append(lock_check(root))
    out.append(connector_check(db_path))
    out.append(documents_check(db_path))
    out.append(structure_check(settings))
    return out


def ann_index_check(settings) -> Check:
    """Read-only: ANN index state of the chunks vector table."""
    try:
        if not settings.lancedb_path.exists() or not any(settings.lancedb_path.iterdir()):
            return Check("Vector index", "OK", "No vector index yet.")
        import lancedb

        from docket.knowledge.index import tuning
        from docket.knowledge.index.vector_index import vector_index_stats

        table = lancedb.connect(str(settings.lancedb_path)).open_table("chunks")
        rows = table.count_rows()
        stats = vector_index_stats(table)
        floor = tuning.ann_min_rows()
        if stats is None:
            if rows >= floor:
                return Check("Vector index", "WARN", f"{rows:,} chunks searched by exact scan; ANN index not built.",
                             "Run docket reindex (or re-ingest) to build the ANN index.")
            return Check("Vector index", "OK", f"{rows:,} chunks, exact scan (ANN index starts at {floor:,}).")
        return Check("Vector index", "OK" if stats["unindexed_rows"] <= max(1000, rows // 10) else "WARN",
                     f"{rows:,} chunks, {stats['index_type']} ({stats['unindexed_rows']:,} not yet indexed; still searched).",
                     "" if stats["unindexed_rows"] <= max(1000, rows // 10) else "Run docket reindex or finish an ingest to optimize it.")
    except Exception:
        return Check("Vector index", "OK", "Vector index state could not be read (not required).")


def documents_check(db_path: Path) -> Check:
    """Read-only count of document records against READY versions."""
    try:
        if not db_path.exists():
            raise FileNotFoundError
        with closing(sqlite3.connect(db_path.absolute().as_uri() + "?mode=ro", uri=True, timeout=.2)) as db:
            ready = db.execute("SELECT COUNT(*) FROM evidence_versions WHERE status = 'READY'").fetchone()[0]
            docs = db.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            fields = db.execute("SELECT COUNT(*) FROM document_fields").fetchone()[0]
    except (sqlite3.Error, OSError):
        return Check("Document records", "OK", "No document records yet (optional).")
    if docs == 0:
        return Check("Document records", "OK", f"None built ({ready:,} ready files); optional. Build with: docket documents build")
    return Check("Document records", "OK" if docs <= ready else "WARN", f"{docs:,} records for {ready:,} ready files, {fields:,} extracted fields.",
                 "Run: docket documents build" if docs > ready else "")


def connector_check(db_path: Path) -> Check:
    """Network is allowed only for explicitly configured connector hosts, and only while syncing.
    Doctor itself never connects to them."""
    from docket.knowledge.connectors.service import PROVIDERS

    try:
        if not db_path.exists():
            raise FileNotFoundError
        with closing(sqlite3.connect(db_path.absolute().as_uri() + "?mode=ro", uri=True, timeout=.2)) as db:
            providers = [r[0] for r in db.execute("SELECT provider FROM connector_accounts WHERE status = 'active'")]
    except (sqlite3.Error, OSError):
        providers = []
    if not providers:
        return Check("Mail connectors", "OK", "None configured; Docket makes no network connections except local Ollama.")
    hosts = sorted({h for p in providers if p in PROVIDERS for h in PROVIDERS[p]("probe@example.com").allowed_hosts})
    return Check("Mail connectors", "WARN", f"{len(providers)} configured; network only during sync, only to: {', '.join(hosts)}. Not contacted by doctor.",
                 "Remove with: docket connectors remove ID")
