"""Read-only fetch of public web pages. Every hop is resolved, checked to be a public address and then connected to by
that address, so a name cannot be swapped for a private one between the check and the connection."""
import gzip, http.client, io, ipaddress, socket, ssl, time, urllib.parse, zlib

from .common import audit, check

MAX_BYTES = 1_500_000
TYPES = ("text/html", "application/xhtml+xml", "text/plain", "application/json")
UA = "kivon-experimental/0.1 (local research assistant)"


class Blocked(Exception):
    pass


def public_addresses(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as e:
        raise Blocked(f"cannot resolve {host}") from e
    ips = [ipaddress.ip_address(i[4][0].split("%")[0]) for i in infos]
    for ip in ips:
        mapped = getattr(ip, "ipv4_mapped", None) or getattr(ip, "sixtofour", None)
        for x in (ip, mapped):
            if x is not None and (not x.is_global or x.is_multicast or x.is_reserved):
                raise Blocked(f"{host} resolves to a non-public address")
    if not ips:
        raise Blocked(f"cannot resolve {host}")
    return [str(i) for i in ips]


def validate(url: str) -> tuple[str, str, int, str]:
    u = urllib.parse.urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password:
        raise Blocked("only plain http/https addresses are fetched")
    port = u.port or (443 if u.scheme == "https" else 80)
    if port not in (80, 443):
        raise Blocked("only the standard web ports are fetched")
    if any(ord(c) < 33 for c in url):
        raise Blocked("control characters in address")
    return u.scheme, u.hostname, port, urllib.parse.urlunsplit(("", "", u.path or "/", u.query, ""))


class _Pinned(http.client.HTTPConnection):
    def __init__(self, host, port, ip, tls, timeout):
        super().__init__(host, port, timeout=timeout)
        self._ip, self._tls = ip, tls

    def connect(self):
        s = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = ssl.create_default_context().wrap_socket(s, server_hostname=self.host) if self._tls else s


def fetch(url: str, purpose: str, cancel=None, timeout: float = 8.0, redirects: int = 3) -> tuple[str, str, bytes]:
    """-> (final url, content type, body). No cookies, credentials or referrer are ever sent."""
    deadline = time.monotonic() + timeout
    for _ in range(redirects + 1):
        check(cancel)
        scheme, host, port, path = validate(url)
        ip = public_addresses(host, port)[0]
        audit(purpose, host, url)
        c = _Pinned(host, port, ip, scheme == "https", max(0.5, deadline - time.monotonic()))
        try:
            c.request("GET", path, headers={"User-Agent": UA, "Accept": ", ".join(TYPES), "Accept-Encoding": "gzip"})
            r = c.getresponse()
            if r.status in (301, 302, 303, 307, 308):
                url = urllib.parse.urljoin(url, r.getheader("Location", ""))
                continue
            if r.status != 200:
                raise Blocked(f"{host} answered {r.status}")
            kind = r.getheader("Content-Type", "").split(";")[0].strip().lower()
            if kind not in TYPES:
                raise Blocked(f"unsupported content type {kind or 'unknown'}")
            raw = bytearray()
            while chunk := r.read1(65536):
                check(cancel)
                raw += chunk
                if len(raw) > MAX_BYTES or time.monotonic() > deadline:
                    raise Blocked("page too large or too slow")
            data = bytes(raw)
            enc = r.getheader("Content-Encoding", "").lower()
            if enc == "gzip":
                data = gzip.GzipFile(fileobj=io.BytesIO(data)).read(MAX_BYTES * 4)
            elif enc not in ("", "identity"):
                raise Blocked("unsupported encoding")
            return url, kind, data
        except (OSError, http.client.HTTPException, zlib.error, EOFError) as e:
            raise Blocked(f"{host}: {type(e).__name__}") from e
        finally:
            c.close()
    raise Blocked("too many redirects")
