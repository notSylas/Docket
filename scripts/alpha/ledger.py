"""One count for every generation a project process sends to the local model.

The guard sits on the HTTP layer (http.client, urllib3, httpx), so it does not matter which library makes the call. A line is
appended to $ALPHA_GEN_LOG *before* the request leaves; ALPHA_GEN_CAP refuses further calls. The Rust kernel writes the same
file in the same format. `scripts/alpha/guard.py` installs this in the project's Python environments at interpreter start.

It does not and cannot see other programs: a shell's curl, another user's process, or a Python outside those environments.
`scripts/alpha/reconcile.py` compares the ledger with Ollama's own log to show what was missed.
"""
import json, os, pathlib, sys, time, urllib.parse

ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_LOG = ROOT / "research" / "ledgers" / "docket-generations.jsonl"   # used when a run names none: counted, never silent
HISTORICAL_LOG = ROOT / "research" / "inference-ledger.jsonl"   # earlier accounting (Local_Agent era); kept as it was, never written by new runs
PATHS = ("/api/generate", "/api/chat", "/v1/chat/completions", "/v1/completions")


def _port_of(address: str) -> int | None:
    """The port an OLLAMA_HOST-style or URL address names; the scheme's default (80, 443) when it names none."""
    text = address.strip()
    if not text:
        return None
    parts = urllib.parse.urlsplit(text if "://" in text else "http://" + text)
    try:
        return parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return None


EXTRA_PORTS: set[int] = set()   # registered at run time by the inference provider settings (docket/inference/providers/provider.py)


def add_port(port: int) -> None:
    EXTRA_PORTS.add(int(port))


def ports() -> set[int]:
    """Ports whose generation requests are counted: Ollama's own, OLLAMA_HOST's, and the configured provider's
    (DOCKET_INFERENCE_HOST), so a provider on another port or behind https is counted too."""
    out = {11434}
    host = os.environ.get("OLLAMA_HOST", "")
    if ":" in host:
        tail = host.rstrip("/").rsplit(":", 1)[1]
        if tail.isdigit():
            out.add(int(tail))
    configured = _port_of(os.environ.get("DOCKET_INFERENCE_HOST", ""))
    if configured:
        out.add(configured)
    return out | EXTRA_PORTS


def generates(method: str, port: int | None, path: str, body, headers=None) -> str | None:
    """The model's name if this request asks for a generation. Loading or unloading a model (empty prompt) does not, and
    neither does a request its sender has already counted."""
    if headers and "X-Docket-Counted" in headers:
        return None
    if method.upper() != "POST" or port not in ports() or urllib.parse.urlsplit(path).path not in PATHS:
        return None
    try:
        data = json.loads(body)
    except (TypeError, ValueError):
        return "unknown"                                        # a streamed or unreadable body is counted, not waved through
    if not (data.get("prompt") or data.get("messages")):
        return None
    return str(data.get("model") or "unknown")


def _lock(f) -> None:
    try:
        import fcntl
    except ImportError:  # Windows
        from docket.core.platform import lock
        lock(f.fileno())
    else:
        fcntl.flock(f, fcntl.LOCK_EX)


def reserve(by: str, model: str) -> None:
    log = os.environ.get("ALPHA_GEN_LOG") or str(DEFAULT_LOG)
    cap = os.environ.get("ALPHA_GEN_CAP", "").strip()
    pathlib.Path(log).parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a+") as f:
        _lock(f)  # released when the file is closed
        f.seek(0)
        n = sum(1 for line in f if line.strip())
        if cap and n >= int(cap):
            raise RuntimeError("private-alpha generation cap reached")
        f.write(json.dumps({"n": n + 1, "t": time.time(), "model": model, "by": by}) + "\n")


def _who() -> str:
    return os.environ.get("ALPHA_GEN_BY") or os.path.basename((getattr(sys, "argv", None) or ["python"])[0]) or "python"


def _wrap(owner, name, describe):
    original = getattr(owner, name)
    if getattr(original, "_docket_ledger", False):
        return
    import inspect

    def check(args, kw):
        found = describe(*args, **kw)
        model = found and generates(*found)
        if model:
            reserve(_who(), model)

    if inspect.iscoroutinefunction(original):
        async def counted(*args, **kw):
            check(args, kw)
            return await original(*args, **kw)
    else:
        def counted(*args, **kw):
            check(args, kw)
            return original(*args, **kw)
    counted._docket_ledger = True
    setattr(owner, name, counted)


def _guard_http_client(module) -> None:
    _wrap(module.HTTPConnection, "request", lambda c, method, url, body=None, headers=None, *a, **k: (method, c.port, url, body, headers))


def _guard_httpx(httpx) -> None:
    def of(client, request, *a, **k):
        try:
            body = request.content
        except httpx.RequestNotRead:
            body = None
        port = request.url.port or {"https": 443, "http": 80}.get(request.url.scheme)   # httpx reports no port for a default one
        return request.method, port, request.url.path, body

    _wrap(httpx.Client, "send", of)
    _wrap(httpx.AsyncClient, "send", of)


GUARDS = {"http.client": _guard_http_client, "urllib3.connection": _guard_http_client, "httpx": _guard_httpx}


class _OnImport:
    """Guard a library when a program imports it, so that a Python which talks to nobody starts as fast as before."""

    def find_spec(self, name, path=None, target=None):
        if name not in GUARDS:
            return None
        for finder in sys.meta_path:
            if finder is not self and (spec := getattr(finder, "find_spec", lambda *a: None)(name, path, target)):
                run = spec.loader.exec_module

                def exec_module(module, _run=run, _name=name):
                    _run(module)
                    GUARDS[_name](module)

                spec.loader.exec_module = exec_module
                return spec
        return None


def install() -> None:
    for name, guard in GUARDS.items():
        if name in sys.modules:
            guard(sys.modules[name])
    if not any(isinstance(f, _OnImport) for f in sys.meta_path):
        sys.meta_path.insert(0, _OnImport())


def block_model() -> None:
    """For deterministic tests: no connection to the model's port at all, whatever client is used."""
    import socket

    for name in ("connect", "connect_ex"):
        original = getattr(socket.socket, name)

        def guarded(self, address, _original=original):
            if isinstance(address, tuple) and len(address) >= 2 and address[1] == 11434:
                raise ConnectionRefusedError("deterministic tests may not reach the model (set DOCKET_LIVE_MODEL=1 with a ledger and a cap)")
            return _original(self, address)

        setattr(socket.socket, name, guarded)
