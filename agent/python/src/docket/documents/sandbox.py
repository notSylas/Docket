"""Parsers of untrusted documents run in a `bwrap` child: no network, no home or data directory, a read-only root that
holds only the system libraries, the Python installation and the downloaded models, a private `/tmp`, and limits on
memory, CPU, written bytes and wall time. The file's bytes are sent over a pipe; the parsed result comes back as tagged
JSON and only the parsers' own result types are rebuilt from it, so a taken-over parser cannot run anything here.

It fails closed: without a working sandbox the file is not read. There is no GPU inside, so parsing never competes with
the model for video memory.

What this does not do: there is no seccomp filter; one child serves several files before it is replaced (loading the
models takes seconds), so a taken-over parser could alter what it reports for the files that follow in the same run.
"""

from __future__ import annotations

import atexit
import base64
import dataclasses
import datetime
import decimal
import enum
import importlib
import json
import os
import pickle
import select
import signal
import struct
import subprocess
import sys
import sysconfig
import threading
import time
from pathlib import Path, PurePath

from docket.core import platform as osx

BWRAP = "/usr/bin/bwrap"
_RESULT_PACKAGE = "docket.documents.parsing."
_INSIDE = "/tmp/doc"
MEMORY_LIMIT = 12 << 30
CPU_LIMIT_S = 3600
WRITE_LIMIT = 1 << 30
MAX_REPLY = 1 << 30
DEFAULT_TIMEOUT_S = 600.0

UNAVAILABLE = ("this file cannot be read safely here: the document sandbox (bubblewrap) is not available; install "
               "bubblewrap and allow unprivileged user namespaces")
if not osx.LINUX:
    UNAVAILABLE = ("this file cannot be read safely here: the document sandbox is not available on this system yet; "
                   "the file was not opened")


class SandboxError(RuntimeError):
    """The sandbox could not run, or the parser in it stopped, overran or answered unreadably."""


# -- results ------------------------------------------------------------------------------------------------------------

def _encode(value):
    if value is None or type(value) in (bool, int, float, str):
        return value
    cls = type(value)
    name = f"{cls.__module__}:{cls.__qualname__}"
    if isinstance(value, enum.Enum) and cls.__module__.startswith(_RESULT_PACKAGE):
        return ["enum", name, _encode(value.value)]
    if dataclasses.is_dataclass(value) and cls.__module__.startswith(_RESULT_PACKAGE):
        fields = getattr(value, "__dict__", None) or {f.name: getattr(value, f.name) for f in dataclasses.fields(value)}
        return ["obj", name, {key: _encode(item) for key, item in fields.items()}]
    if isinstance(value, str):
        return str.__str__(value)
    for base in (bool, int, float):
        if isinstance(value, base):
            return base(value)
    if isinstance(value, dict):
        return ["dict", [[_encode(k), _encode(v)] for k, v in value.items()]]
    for tag, base in (("list", list), ("tuple", tuple), ("set", set), ("frozenset", frozenset)):
        if isinstance(value, base):
            return [tag, [_encode(item) for item in value]]
    if isinstance(value, (bytes, bytearray)):
        return ["bytes", base64.b64encode(value).decode("ascii")]
    if isinstance(value, PurePath):
        return ["path", str(value)]
    for tag, base in (("datetime", datetime.datetime), ("date", datetime.date), ("time", datetime.time)):
        if isinstance(value, base):
            return [tag, value.isoformat()]
    if isinstance(value, datetime.timedelta):
        return ["delta", [value.days, value.seconds, value.microseconds]]
    if isinstance(value, decimal.Decimal):
        return ["decimal", str(value)]
    raise SandboxError(f"the parser returned a value of an unexpected kind ({cls.__name__})")


def _result_class(name: str, kind) -> type:
    module, _, qualname = str(name).partition(":")
    if not module.startswith(_RESULT_PACKAGE):
        raise SandboxError("the parser named a type it may not return")
    cls = getattr(importlib.import_module(module), qualname, None)
    if not isinstance(cls, type) or cls.__module__ != module or not kind(cls):
        raise SandboxError("the parser named a type it may not return")
    return cls


def _decode(value):
    if not isinstance(value, list):
        return value
    tag = value[0]
    if tag == "obj":
        cls = _result_class(value[1], dataclasses.is_dataclass)
        made = cls.__new__(cls)
        for key, item in value[2].items():
            if key.startswith("__"):
                raise SandboxError("the parser named a field it may not set")
            object.__setattr__(made, key, _decode(item))
        return made
    if tag == "enum":
        return _result_class(value[1], lambda c: issubclass(c, enum.Enum))(_decode(value[2]))
    body = value[1]
    if tag == "dict":
        return {_decode(k): _decode(v) for k, v in body}
    containers = {"list": list, "tuple": tuple, "set": set, "frozenset": frozenset}
    if tag in containers:
        return containers[tag](_decode(item) for item in body)
    simple = {"bytes": base64.b64decode, "path": Path, "decimal": decimal.Decimal,
              "datetime": datetime.datetime.fromisoformat, "date": datetime.date.fromisoformat,
              "time": datetime.time.fromisoformat, "delta": lambda b: datetime.timedelta(*b)}
    if tag in simple:
        return simple[tag](body)
    raise SandboxError("the parser answered with something unreadable")


# -- errors -------------------------------------------------------------------------------------------------------------

def _describe(error: BaseException, depth: int = 0) -> dict:
    attributes = {}
    for key, item in getattr(error, "__dict__", {}).items():
        if isinstance(item, BaseException):
            if depth < 4:
                attributes[key] = {"error": _describe(item, depth + 1)}
        elif isinstance(item, (str, int, float, bool, PurePath)) or item is None:
            attributes[key] = {"value": _encode(item)}
    return {"type": f"{type(error).__module__}:{type(error).__qualname__}", "message": str(error),
            "attributes": attributes}


def _rebuild(described: dict, back, depth: int = 0) -> BaseException:
    """The parser's own exception type where it is one of ours or a builtin, else a `SandboxError` with its message."""
    module, _, qualname = str(described.get("type")).partition(":")
    cls = None
    if module == "builtins" or module.startswith(_RESULT_PACKAGE):
        cls = getattr(importlib.import_module(module), qualname, None)
    if not (isinstance(cls, type) and issubclass(cls, Exception)):
        cls = SandboxError
    error = cls.__new__(cls)
    Exception.__init__(error, back(str(described.get("message"))))
    for key, item in (described.get("attributes") or {}).items():
        if key.startswith("__") or depth > 4:
            continue
        if "error" in item:
            found = _rebuild(item["error"], back, depth + 1)
        else:
            found = _decode(item["value"])
            if isinstance(found, PurePath):
                found = Path(back(str(found)))
        setattr(error, key, found)
    return error


_SECRET_NAMES = ("token", "key", "secret", "password", "proxy", "url", "host")


def _switches() -> dict:
    """The parent's plain settings, so that a parser reads its switches as it would here. Nothing that could be a
    credential or an address goes in."""
    from docket.core.config import settings

    return {name: value for name, value in settings.model_dump().items()
            if type(value) in (bool, int, float, str) and not any(word in name for word in _SECRET_NAMES)}


# -- the sandbox --------------------------------------------------------------------------------------------------------

def _readable() -> list[str]:
    """What the child may read besides the system: the Python installation, this package and the downloaded models."""
    source = Path(__file__).resolve().parents[2]  # the directory holding the `docket` package
    hub = Path(os.environ.get("HF_HOME") or Path.home() / ".cache" / "huggingface")
    wanted = [sys.prefix, sys.base_prefix, os.path.realpath(sys.executable), sysconfig.get_path("purelib"), source, hub]
    wanted += [p for p in sys.path if p.endswith(("site-packages", "dist-packages"))]
    home = Path.home().resolve()
    found = []
    for item in wanted:
        path = Path(item).absolute()
        if not path.exists() or home.is_relative_to(path.resolve()):
            continue  # never a folder that holds the home directory
        found.append(str(path))
    return sorted(set(found), key=len)


def _command() -> list[str]:
    command = [BWRAP, "--unshare-all", "--die-with-parent", "--new-session", "--clearenv", "--cap-drop", "ALL",
               "--proc", "/proc", "--dev", "/dev", "--size", str(2 << 30), "--tmpfs", "/tmp"]
    for shared in ("/usr", "/etc/ld.so.cache", "/etc/fonts", "/etc/alternatives", "/sys/devices/system/cpu"):
        command += ["--ro-bind-try", shared, shared]
    for top in ("/bin", "/lib", "/lib64"):
        if os.path.islink(top):
            command += ["--symlink", os.readlink(top), top]
        else:
            command += ["--ro-bind-try", top, top]
    for path in _readable():
        command += ["--ro-bind", path, path]
    source = str(Path(__file__).resolve().parents[2])
    environment = {
        "PATH": "/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8", "PYTHONPATH": source,
        "HF_HOME": os.environ.get("HF_HOME") or str(Path.home() / ".cache" / "huggingface"),
        "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "CUDA_VISIBLE_DEVICES": "",
        **{k: v for k, v in os.environ.items() if k.startswith("DOCKET_PARSE_")},
    }
    from docket.documents.parsing.docling_wrapper import parse_threads

    environment["DOCKET_PARSE_THREADS"] = str(parse_threads())
    for name, value in environment.items():
        command += ["--setenv", name, value]
    return command + ["--remount-ro", "/", "--chdir", "/tmp", "--",
                      sys.executable, "-m", "docket.documents.sandbox"]


def _limits() -> None:
    import resource  # Linux only, as is this sandbox

    for kind, value in ((resource.RLIMIT_DATA, MEMORY_LIMIT), (resource.RLIMIT_CPU, CPU_LIMIT_S),
                        (resource.RLIMIT_FSIZE, WRITE_LIMIT), (resource.RLIMIT_NOFILE, 1024),
                        (resource.RLIMIT_CORE, 0)):
        _, hard = resource.getrlimit(kind)
        allowed = value if hard == resource.RLIM_INFINITY else min(value, hard)
        resource.setrlimit(kind, (allowed, allowed))


class _Child:
    """One sandboxed process at a time, reused and replaced after `recycle_after()` files."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.process: subprocess.Popen | None = None
        self.served = 0

    def stop(self) -> None:
        process, self.process = self.process, None
        if process is None:
            return
        osx.kill_tree(process)
        process.wait()
        for pipe in (process.stdin, process.stdout):
            try:
                pipe.close()
            except OSError:
                pass

    def _start(self) -> None:
        # bubblewrap is Linux only: elsewhere these files are not read at all, never in a plain subprocess.
        if not osx.LINUX or not os.access(BWRAP, os.X_OK):
            raise SandboxError(UNAVAILABLE)
        try:
            self.process = subprocess.Popen(_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            start_new_session=True, preexec_fn=_limits)
        except OSError as exc:
            raise SandboxError(UNAVAILABLE) from exc
        self.served = 0
        # The child says it is up before it is given anything: a sandbox that cannot start is told apart from a file
        # that stops the parser.
        if self._read(time.monotonic() + 120, UNAVAILABLE) != b"ready":
            self.stop()
            raise SandboxError(UNAVAILABLE)

    def _read(self, deadline: float, stopped: str) -> bytes:
        def exactly(count: int) -> bytes:
            data = bytearray()
            descriptor = self.process.stdout.fileno()
            while len(data) < count:
                left = deadline - time.monotonic()
                if left <= 0 or not select.select([descriptor], [], [], left)[0]:
                    self.stop()
                    raise SandboxError("reading this file took too long, so it was stopped")
                piece = os.read(descriptor, min(count - len(data), 1 << 20))
                if not piece:
                    self.stop()
                    raise SandboxError(stopped)
                data += piece
            return bytes(data)

        length = struct.unpack("<Q", exactly(8))[0]
        if length > MAX_REPLY:
            self.stop()
            raise SandboxError("the parser's answer was too large")
        return exactly(length)

    def ask(self, request: dict, timeout_s: float) -> bytes:
        from docket.documents.ingestion.parse_pool import recycle_after

        with self.lock:
            limit = recycle_after()
            if self.process is not None and (self.process.poll() is not None or (limit and self.served >= limit)):
                self.stop()
            if self.process is None:
                self._start()
            self.served += 1
            payload = pickle.dumps(request, protocol=pickle.HIGHEST_PROTOCOL)
            stopped = "the parser stopped while reading this file (it may have run out of memory)"
            try:
                self.process.stdin.write(struct.pack("<Q", len(payload)) + payload)
                self.process.stdin.flush()
                return self._read(time.monotonic() + timeout_s, stopped)
            except OSError as exc:
                self.stop()
                raise SandboxError(stopped) from exc
            except BaseException:
                self.stop()  # an interrupted exchange leaves the pipe in an unknown state
                raise


_CHILD = _Child()
atexit.register(_CHILD.stop)


def shutdown() -> None:
    """Stop the sandboxed process and free its models."""
    with _CHILD.lock:
        _CHILD.stop()


def call(target, path: Path, *args, construct: dict | None = None, method: str | None = None, data: bytes | None = None,
         **kwargs):
    """`target(path, ...)`, or `target(**construct).method(..., path, ...)` with `"<path>"` marking the path in `args`,
    run in the sandbox over the bytes of `path` (or `data`)."""
    path = Path(path)
    if data is None:
        data = path.read_bytes()
    inside = f"{_INSIDE}/{path.name}"
    try:
        timeout_s = float(os.environ.get("DOCKET_PARSE_TIMEOUT_S") or DEFAULT_TIMEOUT_S)
    except ValueError:
        timeout_s = DEFAULT_TIMEOUT_S
    reply = _CHILD.ask({"module": target.__module__, "name": target.__qualname__, "construct": construct,
                        "method": method, "args": args, "kwargs": kwargs, "file": path.name, "data": data,
                        "settings": _switches()},
                       timeout_s if timeout_s > 0 else DEFAULT_TIMEOUT_S)

    def back(text: str) -> str:
        return text.replace(inside, str(path))

    try:
        answer = json.loads(reply)
        if "error" in answer:
            error = _rebuild(answer["error"], back)
        else:
            result = _decode(answer["result"])
    except SandboxError:
        raise
    except Exception as exc:
        raise SandboxError("the parser answered with something unreadable") from exc
    if "error" in answer:
        raise error
    if dataclasses.is_dataclass(result) and hasattr(result, "source_path"):
        object.__setattr__(result, "source_path", path)
    return result


class Confined:
    """A document parser whose `parse` runs in the sandbox. It stands for `cls(**options)`."""

    def __init__(self, cls: type, parser_name: str, parser_version: str, **options) -> None:
        self.cls, self.options = cls, options
        self.parser_name, self.parser_version = parser_name, parser_version

    def parse(self, source_id: str, path: Path, **kwargs):
        data = kwargs.pop("snapshot", None)
        return call(self.cls, path, source_id, "<path>", construct=self.options, method="parse", data=data, **kwargs)


def docling(**options) -> Confined:
    """`DoclingParser(**options)`, confined. Nothing of it is loaded in this process."""
    from docket.documents.parsing.docling_wrapper import DoclingParser

    return Confined(DoclingParser, "docling", DoclingParser._detect_version(), **options)


def parse_fast(path: Path, max_pages: int = 0):
    """`fast_text.parse_fast`, confined."""
    from docket.documents.parsing import fast_text

    return call(fast_text.parse_fast, path, max_pages)


def confine(parser):
    """`parser` moved behind the sandbox, when it is one of the document parsers; anything else (a stand-in, a parser
    already confined) is returned as it is."""
    from docket.documents.parsing import mail_family, pptx_wrapper, text_family, xlsx_wrapper

    cls = type(parser)
    if cls is mail_family.MailParser:
        limits = {"max_bytes": parser.max_bytes, "max_messages": parser.max_messages}
        confined = Confined(cls, parser.parser_name, parser.parser_version, **limits)
        confined.snapshot = parser.snapshot  # reads bytes only
        return confined
    if cls not in (xlsx_wrapper.XlsxParser, pptx_wrapper.PptxParser, text_family.TextFamilyParser):
        return parser
    return Confined(cls, parser.parser_name, parser.parser_version)


# -- the child ----------------------------------------------------------------------------------------------------------

def _serve() -> None:
    incoming = sys.stdin.buffer
    outgoing = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)  # parser libraries print; the pipe carries only answers
    sys.stdout = sys.stderr

    def send(body: bytes) -> None:
        outgoing.write(struct.pack("<Q", len(body)) + body)
        outgoing.flush()

    send(b"ready")
    built: dict[str, object] = {}
    while True:
        head = incoming.read(8)
        if len(head) < 8:
            return
        request = pickle.loads(incoming.read(struct.unpack("<Q", head)[0]))  # from the parent, which is trusted
        folder = Path(_INSIDE)
        folder.mkdir(exist_ok=True)
        copy = folder / request["file"]  # the same name: the spreadsheet context reads labels from it
        try:
            copy.write_bytes(request["data"])
            from docket.core.config import settings

            for name, value in request["settings"].items():
                setattr(settings, name, value)
            target = getattr(importlib.import_module(request["module"]), request["name"])
            if request["method"]:
                key = repr((request["module"], request["name"], request["construct"]))
                if key not in built:
                    built[key] = target(**(request["construct"] or {}))
                target = getattr(built[key], request["method"])
                args = [copy if a == "<path>" else a for a in request["args"]]
            else:
                args = [copy, *request["args"]]
            answer = {"result": _encode(target(*args, **request["kwargs"]))}
        except BaseException as exc:  # noqa: BLE001 -- reported to the parent; this process stays usable
            answer = {"error": _describe(exc)}
        finally:
            copy.unlink(missing_ok=True)
        send(json.dumps(answer).encode("utf-8"))


if __name__ == "__main__":
    _serve()
