"""HTTP/1.1 chunked framing, as the daemon streams it."""


def _chunks(buf: bytes):
    """Decode HTTP/1.1 chunked framing from a buffer: (payload pieces, bytes left unparsed, finished)."""
    out, i = [], 0
    while True:
        j = buf.find(b"\r\n", i)
        if j < 0:
            return out, buf[i:], False
        try:
            size = int(buf[i:j].split(b";")[0], 16)
        except ValueError:
            return out, buf[i:], True
        if size == 0:
            return out, b"", True
        if len(buf) < j + 2 + size + 2:
            return out, buf[i:], False
        out.append(buf[j + 2:j + 2 + size])
        i = j + 2 + size + 2


def _split_response(raw: bytes) -> tuple[bytes, bytes] | None:
    end = raw.find(b"\r\n\r\n")
    return None if end < 0 else (raw[:end], raw[end + 4:])


def _payload(raw: bytes) -> bytes:
    """The body of a complete daemon response, whether it was sent chunked or with a length."""
    parts = _split_response(raw)
    if parts is None:
        return raw
    head, body = parts
    return b"".join(_chunks(body)[0]) if b"chunked" in head.lower() else body
