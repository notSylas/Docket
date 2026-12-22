"""`/v1/tasks` for the desktop, answered by the gateway so that typed questions get the same intelligence as spoken ones
(conversation context, calculator, weather, web, chat, composed answers) and can still be stopped.

A task here is one `/v1/ask` of the gateway itself, run on a thread and recorded as task events. Stopping closes that request,
which is how a hung-up client already cancels the router and the daemon's work. Only `ask` tasks are handled; anything else is
relayed to the daemon untouched.
"""
from __future__ import annotations
import json, socket, threading, time, uuid

from .wire import _chunks, _split_response

MAX_TASKS = 50
TERMINAL = ("succeeded", "failed", "cancelled", "timed_out")


class Task:
    def __init__(self, request: dict):
        self.id = f"k-{int(time.time())}-{uuid.uuid4().hex[:6]}"
        self.request, self.events, self.state = request, [], "queued"
        self.cond, self.cancelled = threading.Condition(), threading.Event()
        self.conn: socket.socket | None = None
        self.t0 = time.monotonic()
        self.dropped_after_cancel = 0
        self.daemon_id: str | None = None          # the daemon task behind a document answer; its citation grants live there

    def emit(self, body: dict) -> None:
        with self.cond:
            # A cancelled turn never speaks or shows a late reply: once cancellation is requested only the cancellation's own
            # bookkeeping may follow (cancel_requested, state cancelling/cancelled).
            if self.cancelled.is_set() and body.get("type") in ("delta", "result", "phase") or \
                    self.cancelled.is_set() and body.get("type") == "state" and body.get("state") == "succeeded":
                self.dropped_after_cancel += 1
                return
            self.events.append({"task_id": self.id, "seq": len(self.events) + 1, "at_ms": int((time.monotonic() - self.t0) * 1000)} | body)
            if body.get("type") == "state":
                self.state = body["state"]
            self.cond.notify_all()


class Tasks:
    def __init__(self, gateway_socket: str):
        self.sock, self.tasks, self.lock = gateway_socket, {}, threading.Lock()

    def create(self, request: dict) -> dict | None:
        if request.get("kind") != "ask" or not isinstance(request.get("question"), str):
            return None
        t = Task({k: request[k] for k in ("question", "scope", "history") if k in request} | {"stream": True})
        with self.lock:
            self.tasks[t.id] = t
            while len(self.tasks) > MAX_TASKS:
                old = next((i for i, x in self.tasks.items() if x.state in TERMINAL), None)
                if old is None:
                    break
                del self.tasks[old]
        t.emit({"type": "state", "state": "running"})
        threading.Thread(target=self._run, args=(t,), daemon=True).start()
        return {"task_id": t.id, "state": "running"}

    def get(self, task_id: str) -> Task | None:
        with self.lock:
            return self.tasks.get(task_id)

    def forget_finished(self) -> None:
        """Drop finished tasks and the answers in their events (a document was removed)."""
        with self.lock:
            for i in [i for i, x in self.tasks.items() if x.state in TERMINAL]:
                del self.tasks[i]

    def cancel(self, task_id: str) -> dict | None:
        t = self.get(task_id)
        if t is None:
            return None
        if t.state in TERMINAL:
            return {"task_id": t.id, "state": t.state, "accepted": False}
        t.cancelled.set()
        t.emit({"type": "cancel_requested", "by": "user"})
        t.emit({"type": "state", "state": "cancelling"})
        if t.conn is not None:
            try:
                t.conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        return {"task_id": t.id, "state": "cancelling", "accepted": True}

    def stream(self, task: Task, write) -> None:
        """Calls write(bytes) for every event until the task is over (or write raises because the client left)."""
        i = 0
        while True:
            with task.cond:
                while i >= len(task.events) and task.state not in TERMINAL:
                    task.cond.wait(0.25)
                batch, i = task.events[i:], len(task.events)
                over = task.state in TERMINAL and i >= len(task.events)
            for ev in batch:
                write(f"id: {ev['seq']}\nevent: {ev['type']}\ndata: {json.dumps(ev)}\n\n".encode())
            if over:
                return

    # ---- the work ------------------------------------------------------------------------------------------------
    def _run(self, t: Task) -> None:
        err = None
        try:
            s = socket.socket(socket.AF_UNIX)
            t.conn = s
            s.connect(self.sock)
            body = json.dumps(t.request).encode()
            s.sendall(b"POST /v1/ask HTTP/1.0\r\nHost: k\r\nContent-Type: application/json\r\nAccept: text/event-stream\r\n"
                      b"Content-Length: %d\r\n\r\n" % len(body) + body)
            raw, text, head = b"", b"", None
            while not t.cancelled.is_set():
                chunk = s.recv(65536)
                if not chunk:
                    break
                raw += chunk
                if head is None:
                    parts = _split_response(raw)
                    if parts is None:
                        continue
                    head, raw = parts
                    for line in head.split(b"\r\n"):
                        if line.lower().startswith(b"x-docket-task:"):
                            t.daemon_id = line.split(b":", 1)[1].strip().decode("ascii", "replace")
                    if not head.startswith((b"HTTP/1.0 200", b"HTTP/1.1 200")):
                        err = "the assistant could not take that question"
                        break
                if b"transfer-encoding: chunked" in head.lower():
                    pieces, raw, _ = _chunks(raw)
                    text += b"".join(pieces)
                else:
                    text, raw = text + raw, b""
                while (i := text.find(b"\n\n")) >= 0:
                    self._event(t, text[:i].decode("utf-8", "replace"))
                    text = text[i + 2:]
        except OSError as e:
            err = None if t.cancelled.is_set() else f"cannot reach the assistant: {e}"
        finally:
            if t.conn is not None:
                t.conn.close()
        if t.cancelled.is_set():
            t.emit({"type": "state", "state": "cancelled"})
        elif t.state == "succeeded":
            pass
        else:
            t.emit({"type": "error", "code": "kivon_failed", "message": err or "the answer ended early"})
            t.emit({"type": "state", "state": "failed"})

    def _event(self, t: Task, block: str) -> None:
        name, data = "", ""
        for line in block.split("\n"):
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: "):
                data += line[6:]
        try:
            payload = json.loads(data) if data else {}
        except ValueError:
            return
        if name == "phase" and payload.get("phase"):
            t.emit({"type": "phase", "phase": payload["phase"]})
        elif name == "delta" and "text" in payload:
            t.emit({"type": "delta", "text": payload["text"]})
        elif name == "result":
            t.emit({"type": "result", "result": payload})
            t.emit({"type": "state", "state": "succeeded"})
        elif name == "error":
            e = payload.get("error", {}) if isinstance(payload, dict) else {}
            t.emit({"type": "error", "code": e.get("code", "error"), "message": e.get("message", "the question could not be answered")})
            t.emit({"type": "state", "state": "failed"})
