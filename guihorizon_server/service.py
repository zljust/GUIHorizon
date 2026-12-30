"""Loopback task intake. Only the host thread can claim a task and run or decline it."""

from __future__ import annotations

import json
import re
import secrets
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Condition, Thread
from time import monotonic

DEMO_TASK = "打开显示设置，启用深色主题并返回设置首页"
_BODY_LIMIT = 8192
_HISTORY_LIMIT = 32
_REASONS = {
    "verified",
    "preview",
    "declined",
    "model_stop",
    "unverified_stop",
    "repeated_action",
    "stale",
    "step_limit",
    "invalid_action",
    "internal_error",
    "interrupted",
}


@dataclass(frozen=True, slots=True)
class TaskRequest:
    id: str
    task: str = field(repr=False)


class TaskInbox:
    """One active job, including the time spent waiting for host approval.

    Only the pending request contains text. The bounded status cache contains
    control metadata and is discarded with this object.
    """

    def __init__(self, mode: str) -> None:
        if mode not in ("demo", "device"):
            raise ValueError("Expected demo or device mode.")
        self.mode = mode
        self.code = secrets.token_hex(6).upper()
        self._ready = Condition()
        self._pending: TaskRequest | None = None
        self._active: str | None = None
        self._states: dict[str, dict] = {}

    def submit(self, task: str) -> str | None:
        """Return the new ID, or None if a task is pending or running."""
        if not isinstance(task, str) or any(
            unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in task
        ):
            raise ValueError("Invalid task text.")
        task = task.strip()
        if not 1 <= len(task) <= 512 or (task == DEMO_TASK) != (self.mode == "demo"):
            raise ValueError("Invalid task for this mode.")
        with self._ready:
            if self._active is not None:
                return None
            key = secrets.token_hex(16)
            if len(self._states) == _HISTORY_LIMIT:
                del self._states[next(iter(self._states))]
            self._states[key] = dict(id=key, status="pending", mode=self.mode, steps=0, reason=None)
            self._active = key
            self._pending = TaskRequest(key, task)
            self._ready.notify()
            return key

    def take(self, timeout: float | None = None) -> TaskRequest | None:
        """Claim once. The host may still decline before reporting running."""
        with self._ready:
            if not self._ready.wait_for(lambda: self._pending is not None, timeout):
                return None
            job, self._pending = self._pending, None
            return job

    def update(
        self, job_id: str, *, status: str, steps: int = 0, reason: str | None = None
    ) -> None:
        if status not in ("running", "completed", "failed", "declined"):
            raise ValueError("Unknown task status.")
        if reason is not None and (type(reason) is not str or reason not in _REASONS):
            reason = "internal_error"
        with self._ready:
            if self._active != job_id or self._pending is not None:
                raise ValueError("Expected a claimed active task.")
            state = self._states[job_id]
            if type(steps) is not int or steps < state["steps"]:
                raise ValueError("Expected a nondecreasing step count.")
            state.update(status=status, steps=steps, reason=reason)
            if status != "running":
                self._active = None

    def status(self, job_id: str) -> dict | None:
        with self._ready:
            state = self._states.get(job_id)
            return state.copy() if state else None


def _task_object(pairs: list[tuple[str, object]]) -> dict:
    if len(pairs) != 1 or pairs[0][0] != "task":
        raise ValueError("Expected only a task.")
    return dict(pairs)


class _Server(HTTPServer):
    """Serialize short requests on one thread. The host executes jobs separately."""

    request_queue_size = 16

    def __init__(self, inbox: TaskInbox, port: int) -> None:
        self.inbox = inbox
        self.failures = 0
        self.blocked_until = 0.0
        super().__init__(("127.0.0.1", port), _Handler)

    def authorize(self, values: list[str]) -> int:
        now = monotonic()
        if now < self.blocked_until:
            return 429
        expected = f"Bearer {self.inbox.code}".encode("ascii")
        if len(values) == 1 and secrets.compare_digest(values[0].encode("latin-1"), expected):
            self.failures = 0
            return 200
        self.failures += 1
        if self.failures >= 5:
            self.blocked_until = now + 10
            self.failures = 0
        return 401


class _Handler(BaseHTTPRequestHandler):
    server: _Server
    timeout = 3

    def log_message(self, *args) -> None:
        # No access logs, including malformed paths or headers.
        pass

    def _reply(self, status: int, data: dict | None = None) -> None:
        body = json.dumps(data if data is not None else {"error": status}).encode("utf-8")
        self.close_connection = True
        self.send_response_only(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        if status == 401:
            self.send_header("WWW-Authenticate", "Bearer")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        # The default HTML error page can reflect arbitrary request text.
        self._reply(405 if code == 501 else code)

    def _check(self) -> bool:
        hosts = self.headers.get_all("Host", [])
        origins = self.headers.get_all("Origin", [])
        local = r"(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?"
        if (
            len(hosts) != 1
            or not re.fullmatch(local, hosts[0].lower())
            or len(origins) > 1
            or (origins and not re.fullmatch("https?://" + local, origins[0].lower()))
        ):
            self._reply(403)
            return False
        auth = self.server.authorize(self.headers.get_all("Authorization", []))
        if auth != 200:
            self._reply(auth)
            return False
        # BaseHTTPRequestHandler normalizes leading double slashes. Accept no aliases.
        if (
            self.requestline.split()[1] != self.path
            or "Transfer-Encoding" in self.headers
            or self.headers.defects
            or (
                self.command == "GET"
                and self.headers.get_all("Content-Length", []) not in ([], ["0"])
            )
        ):
            self._reply(400)
            return False
        return True

    def do_GET(self) -> None:
        if not self._check():
            return
        inbox = self.server.inbox
        if self.path == "/v1/health":
            self._reply(200, {"mode": inbox.mode})
            return
        match = re.fullmatch(r"/v1/tasks/([0-9a-f]{32})", self.path)
        state = inbox.status(match[1]) if match else None
        self._reply(200 if state else 404, state)

    def do_POST(self) -> None:
        if not self._check():
            return
        if self.path != "/v1/tasks":
            self._reply(404)
            return
        types = self.headers.get_all("Content-Type", [])
        if (
            len(types) != 1
            or not re.fullmatch(
                r'application/json(?:\s*;\s*charset=(?:utf-8|"utf-8"))?', types[0].lower()
            )
            or "Content-Encoding" in self.headers
        ):
            self._reply(415)
            return
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,10}", lengths[0]):
            self._reply(400 if lengths else 411)
            return
        size = int(lengths[0])
        if size > _BODY_LIMIT:
            self._reply(413)
            return
        raw = self.rfile.read(size)
        inbox = self.server.inbox
        try:
            if len(raw) != size:
                raise ValueError
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=_task_object)
            if not isinstance(data, dict):
                raise ValueError
            key = inbox.submit(data["task"])
        except (ValueError, RecursionError):
            self._reply(400)
            return
        if key is None:
            self._reply(409)
            return
        self._reply(202, {"id": key, "status": "pending", "mode": inbox.mode})


@contextmanager
def serve(inbox: TaskInbox, port: int = 8765) -> Iterator[HTTPServer]:
    """Run a loopback receiver until context exit, including on host interruption."""
    with _Server(inbox, port) as server:
        thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()
