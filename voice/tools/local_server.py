"""What every speech helper on 127.0.0.1 shares: a per-run credential, bounded requests and bounded concurrency, and streamed
audio whose end is explicit.

The runtime puts the credential in DOCKET_VOICE_TOKEN and sends it back as X-Docket-Token; a helper started by hand (benchmarks,
evaluation) has none set and serves anyone on this computer, as before."""
import hmac, os, select, socket, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN_ENV, TOKEN_HEADER = "DOCKET_VOICE_TOKEN", "X-Docket-Token"
READ_SECONDS = 15.0


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = READ_SECONDS                  # a client that stalls is dropped
    max_body = 1 << 20

    def log_message(self, *_):
        pass

    def reply(self, status: int, body: bytes = b"", ctype: str = "application/json"):
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):                       # readiness only; says nothing about any request
        self.reply(200)

    def body(self) -> bytes | None:
        """The request body, or None after having refused it."""
        token = os.environ.get(TOKEN_ENV)
        if token and not hmac.compare_digest(self.headers.get(TOKEN_HEADER, "").encode(), token.encode()):
            self.reply(403)
            return None
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self.reply(411)
            return None
        if not 0 <= length <= self.max_body:
            self.reply(413)
            return None
        data = self.rfile.read(length)
        if len(data) != length:
            self.reply(400)
            return None
        return data

    def client_left(self) -> bool:
        """True once the caller has closed its end: what it asked for is obsolete."""
        try:
            readable = select.select([self.connection], [], [], 0)[0]
            return bool(readable) and self.connection.recv(1, socket.MSG_PEEK) == b""
        except OSError:
            return True

    def stream_audio(self, header: bytes, pieces):
        """Send a WAV header and then each piece, chunked. The closing chunk is written only when every piece was produced and at
        least one had sound in it, so the caller can tell a finished answer from one that failed partway."""
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self.end_headers()

        def chunk(data: bytes):
            if data:
                self.wfile.write(b"%x\r\n" % len(data) + data + b"\r\n")
                self.wfile.flush()

        try:
            chunk(header)
            sound = 0
            for piece in pieces:
                if self.client_left():
                    return
                sound += len(piece)
                chunk(piece)
            if sound:
                self.wfile.write(b"0\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass


class Server(ThreadingHTTPServer):
    """At most `workers` requests being served and `waiting` queued behind them; more are refused at once."""
    daemon_threads = True

    def __init__(self, port: int, handler, workers: int = 1, waiting: int = 4):
        self.room = threading.BoundedSemaphore(workers + waiting)
        self.work = threading.BoundedSemaphore(workers)
        super().__init__(("127.0.0.1", port), handler)

    def process_request(self, request, client_address):
        if not self.room.acquire(blocking=False):
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.room.release()
