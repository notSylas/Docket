"""Which model provider Docket talks to, and the policy that keeps documents on this machine by default.

Settings (all `DOCKET_*` variables, read through `docket.core.config.Settings`):

- `inference_provider`: `ollama` (default) or `openai_compatible` (`/v1/chat/completions`, `/v1/embeddings`, `/v1/models`).
- `inference_host`: provider base URL. Empty means `OLLAMA_HOST`, then `http://127.0.0.1:11434`.
- `inference_auth_env`: NAME of an environment variable holding a bearer token. The token itself is never a setting.
- `inference_auth_file`: path of a file holding a bearer token (alternative to the variable; not both).
- `allow_remote_inference`: required before any host that is not this machine is used.
- `DOCKET_ALLOW_INSECURE_REMOTE_INFERENCE` (environment, as in the Rust service): additionally required before a remote
  host is used over plain http. A bearer token is never sent that way.

Local-first: a host that is not loopback is refused (`InferenceConfigError`, no request sent) unless `allow_remote_inference`
is on. A token is read when a request is made, sent only in the `Authorization` header of requests to the configured host,
never logged, never part of any report here, and never follows a redirect (redirects are refused on the model-list probe).
"""

from __future__ import annotations

import ipaddress
import json
import os
import stat
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from docket.core.config import effective_env
from docket.inference.providers.gateway import InferenceConfigError

KINDS = ("ollama", "openai_compatible")
ALLOW_INSECURE_REMOTE = "DOCKET_ALLOW_INSECURE_REMOTE_INFERENCE"
DEFAULT_HOST = "http://127.0.0.1:11434"
LEAVES_MACHINE = "Documents and queries leave this machine: model requests go to {host}."


def is_loopback_host(hostname: str) -> bool:
    name = (hostname or "").strip().strip("[]").lower()
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def normalize_host(raw: str) -> str:
    """`127.0.0.1:11434`, `host`, `http://host:port/` or `https://host/v1` as a base URL without a trailing slash or `/v1`.
    A URL with a user name or password in it is refused: credentials belong in the auth settings, not in an address that is
    logged and printed."""
    text = (raw or "").strip()
    if not text:
        raise InferenceConfigError("The inference host is empty; no request was sent.")
    if "://" not in text:
        text = "http://" + text
    if any(c.isspace() for c in text):
        raise InferenceConfigError("The inference host must not contain whitespace; no request was sent.")
    try:
        parts = urllib.parse.urlsplit(text)
        parts.port  # validate malformed/non-numeric/out-of-range ports before any request
    except ValueError:
        raise InferenceConfigError("The inference host is malformed; no request was sent.") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise InferenceConfigError("The inference host must be an http or https address; no request was sent.")
    if parts.username is not None or parts.password is not None:
        raise InferenceConfigError("The inference host must not contain a user name or password; use inference_auth_env or "
                                   "inference_auth_file for a token. No request was sent.")
    if parts.query or parts.fragment:
        raise InferenceConfigError("The inference host must not contain a query or fragment; no request was sent.")
    path = parts.path.rstrip("/")
    if path.endswith("/v1"):
        path = path[: -len("/v1")]
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, "", ""))


@dataclass(frozen=True)
class ProviderConfig:
    kind: str
    host: str
    loopback: bool
    remote_allowed: bool
    explicit: bool                       # anything beyond the defaults (a host setting, a token, another kind)
    auth_env: str = ""
    auth_file: str = ""
    _environ: Mapping[str, str] = field(default_factory=lambda: os.environ, repr=False, compare=False)

    @property
    def remote(self) -> bool:
        return not self.loopback

    @property
    def has_auth(self) -> bool:
        return bool(self.auth_env or self.auth_file)

    @property
    def is_default(self) -> bool:
        """True when the process-wide Ollama client (which reads OLLAMA_HOST itself) is exactly what is configured."""
        return self.kind == "ollama" and not self.has_auth and not self.explicit

    @property
    def auth_source(self) -> str | None:
        return f"env:{self.auth_env}" if self.auth_env else (f"file:{self.auth_file}" if self.auth_file else None)

    def token(self) -> str | None:
        """The bearer token, or None when no auth is configured. Raises `InferenceConfigError` (never naming the value) when a
        source is configured but gives nothing."""
        if self.auth_env:
            value = (self._environ.get(self.auth_env) or "").strip()
            if not value:
                raise InferenceConfigError(f"inference_auth_env names {self.auth_env!r} but that variable is empty or unset; "
                                           "no request was sent.")
            return value
        if self.auth_file:
            try:
                value = Path(self.auth_file).expanduser().read_text().strip()
            except OSError as exc:
                raise InferenceConfigError(f"inference_auth_file {self.auth_file!r} cannot be read ({type(exc).__name__}); "
                                           "no request was sent.") from exc
            if not value:
                raise InferenceConfigError(f"inference_auth_file {self.auth_file!r} is empty; no request was sent.")
            return value
        return None

    def headers(self) -> dict[str, str]:
        token = self.token()
        return {"Authorization": f"Bearer {token}"} if token else {}

    def auth_file_loose(self) -> bool:
        """True when the token file is readable by group or others."""
        if not self.auth_file:
            return False
        try:
            mode = Path(self.auth_file).expanduser().stat().st_mode
        except OSError:
            return False
        return bool(mode & (stat.S_IRWXG | stat.S_IRWXO))

    def describe(self) -> dict[str, Any]:
        """For reports: never the token, never its value, only where it comes from."""
        return {"kind": self.kind, "host": self.host, "loopback": self.loopback, "remote_allowed": self.remote_allowed,
                "auth": {"configured": self.has_auth, "source": self.auth_source,
                         "cleartext_to_remote": bool(self.has_auth and self.remote and self.host.startswith("http://"))},
                "leaves_machine": self.remote}


def _count_port(host: str) -> None:
    """Tell the generation ledger (when this process has one) which port the provider is on, so a provider configured in code
    or on a default port (80, 443) is counted exactly like a local one."""
    import sys

    ledger = sys.modules.get("ledger")
    if ledger is not None and hasattr(ledger, "add_port"):
        parts = urllib.parse.urlsplit(host)
        ledger.add_port(parts.port or (443 if parts.scheme == "https" else 80))


def resolve(settings: Any, environ: Mapping[str, str] | None = None, *, enforce: bool = True) -> ProviderConfig:
    """The provider the settings and environment name. With `enforce` (the default) a host that is not this machine is refused
    unless `allow_remote_inference` is on, an unknown kind is refused, and both token sources together are refused."""
    base = os.environ if environ is None else environ
    env = effective_env(base)
    kind = (getattr(settings, "inference_provider", "") or "ollama").strip().lower()
    if kind not in KINDS:
        raise InferenceConfigError(f"inference_provider {kind!r} is not one of {', '.join(KINDS)}; no request was sent.")
    configured_host = (getattr(settings, "inference_host", "") or "").strip()
    raw = configured_host or (env.get("OLLAMA_HOST") or "").strip() or DEFAULT_HOST
    host = normalize_host(raw)
    auth_env = (getattr(settings, "inference_auth_env", "") or "").strip()
    auth_file = (getattr(settings, "inference_auth_file", "") or "").strip()
    if auth_env and auth_file:
        raise InferenceConfigError("Set only one of inference_auth_env and inference_auth_file; no request was sent.")
    hostname = urllib.parse.urlsplit(host).hostname or ""
    loopback = is_loopback_host(hostname)
    allowed = bool(getattr(settings, "allow_remote_inference", False))
    if enforce and not loopback and not allowed:
        raise InferenceConfigError(
            f"The inference host {host} is not this machine, and documents and queries would leave it. Docket refuses this unless "
            "DOCKET_ALLOW_REMOTE_INFERENCE=true is set. No request was sent.")
    if enforce and not loopback and host.startswith("http://"):
        if (env.get(ALLOW_INSECURE_REMOTE) or "").strip().lower() not in ("1", "true", "yes", "on", "t", "y"):
            raise InferenceConfigError(
                f"The inference host {host} is remote and not https: document text would cross the network unencrypted. Use "
                f"https, or set {ALLOW_INSECURE_REMOTE}=true. No request was sent.")
        if auth_env or auth_file:
            raise InferenceConfigError("A token is never sent to a remote host over plain http; use https. No request was sent.")
    # An address from the settings file is unknown to the `ollama` package (it reads the process environment), so it is explicit.
    from_file = not configured_host and not base.get("OLLAMA_HOST") and bool(env.get("OLLAMA_HOST"))
    explicit = bool(configured_host) or from_file or kind != "ollama"
    _count_port(host)
    return ProviderConfig(kind=kind, host=host, loopback=loopback, remote_allowed=allowed, explicit=explicit,
                          auth_env=auth_env, auth_file=auth_file, _environ=env)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # a redirect could carry the token elsewhere
        raise urllib.error.URLError("the provider redirected the request; redirects are refused")


def models_url(config: ProviderConfig) -> str:
    return config.host + ("/v1/models" if config.kind == "openai_compatible" else "/api/tags")


def list_models(config: ProviderConfig, timeout: float = 3.0) -> list[str]:
    """Model ids the provider holds (Ollama `/api/tags`, OpenAI-compatible `/v1/models`). Not a generation, not counted.
    Sends the Authorization header when configured. Raises `OSError` (message never contains the token) when the provider
    cannot be reached or rejects the credentials; `InferenceConfigError` when the token source is unusable."""
    headers = config.headers()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    request = urllib.request.Request(models_url(config), method="GET", headers=headers)
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(2 * 1024 * 1024 + 1)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise OSError(f"the provider rejected the credentials (HTTP {exc.code})") from None
        raise OSError(f"the provider answered HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise OSError(str(getattr(exc, "reason", exc))) from None
    if len(raw) > 2 * 1024 * 1024:
        raise OSError("the model list is too large")
    try:
        body = json.loads(raw)
    except ValueError as exc:
        raise OSError("the model list is not JSON") from exc
    if not isinstance(body, dict):
        raise OSError("the model list is not an object")
    if config.kind == "openai_compatible":
        return [str(m.get("id") or "") for m in body.get("data", []) if isinstance(m, dict)]
    return [str(m.get("name") or m.get("model") or "") for m in body.get("models", []) if isinstance(m, dict)]


def chat_ollama_kwargs(settings: Any, environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Extra `ChatOllama` arguments for the agent path: nothing for the default provider, `base_url` and auth headers for a
    configured Ollama host. The OpenAI-compatible kind is not supported on that path."""
    config = resolve(settings, environ)
    if config.kind != "ollama":
        raise InferenceConfigError("The agent path supports inference_provider=ollama only; no request was sent.")
    if config.is_default:
        return {}
    out: dict[str, Any] = {"base_url": config.host}
    headers = config.headers()
    if headers:
        out["client_kwargs"] = {"headers": headers}
    return out
