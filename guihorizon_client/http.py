"""Small standard-library client for the local task receiver."""

from __future__ import annotations

import json
import re
import unicodedata
from contextlib import closing
from http.client import HTTPConnection, HTTPException

DEMO_TASK = "打开显示设置，启用深色主题并返回设置首页"
_MAX_RESPONSE = 8192
_STATUS = ("pending", "running", "completed", "failed", "declined")
_REASONS = (
    None,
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
)
_ERRORS = {
    400: "Task rejected. Check the receiver mode and task text.",
    401: "Pairing code rejected.",
    404: "Task ID not found on this receiver.",
    409: "The receiver already has an active task.",
    429: "Too many pairing attempts. Try again later.",
}


class TaskClientError(Exception):
    """A transport, protocol or receiver error. Never includes raw response data."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class TaskClientTimeout(TaskClientError):
    """A single request exceeded its socket timeout."""


def _object(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate field.")
    return result


def _valid_id(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{32}", value) is not None


def _invalid() -> TaskClientError:
    return TaskClientError("Invalid response from the local task receiver.")


class TaskClient:
    """One in-memory pairing. Requests neither follow redirects nor use a proxy.

    A failed submission can have reached the host. Inspect it before deciding
    whether to submit another task. The client never repeats a POST.
    """

    __slots__ = ("__code", "_port", "_timeout")

    def __init__(self, pairing_code: str, *, port: int = 8765, timeout: float = 5.0) -> None:
        if not isinstance(pairing_code, str) or not re.fullmatch("[0-9A-F]{12}", pairing_code):
            raise ValueError("Expected a 12-character uppercase hexadecimal pairing code.")
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Port must be between 1 and 65535.")
        if type(timeout) not in (int, float) or not 0 < timeout <= 86400:
            raise ValueError("The request timeout must be in (0, 86400] seconds.")
        self.__code = pairing_code
        self._port = port
        self._timeout = timeout

    def _request(self, path: str, body: bytes | None = None) -> dict:
        headers = {"Authorization": "Bearer " + self.__code, "Connection": "close"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        try:
            # A direct connection ignores environment proxy settings. No redirect handler.
            with closing(HTTPConnection("127.0.0.1", self._port, timeout=self._timeout)) as conn:
                conn.set_debuglevel(0)
                conn.request("POST" if body is not None else "GET", path, body, headers)
                with conn.getresponse() as response:
                    if response.status != (202 if body is not None else 200):
                        raise TaskClientError(
                            _ERRORS.get(response.status, "Unexpected HTTP response from receiver."),
                            status_code=response.status,
                        )
                    fields = response.headers
                    lengths = fields.get_all("Content-Length", [])
                    if (
                        fields.defects
                        or fields.get_all("Content-Type") != ["application/json"]
                        or "Content-Encoding" in fields
                        or "Transfer-Encoding" in fields
                        or len(lengths) != 1
                        or not re.fullmatch("[0-9]{1,5}", lengths[0])
                        or not 0 < int(lengths[0]) <= _MAX_RESPONSE
                    ):
                        raise _invalid()
                    data = json.loads(response.read().decode("utf-8"), object_pairs_hook=_object)
        except TimeoutError:
            raise TaskClientTimeout("The receiver did not respond in time.") from None
        except (OSError, HTTPException):
            raise TaskClientError(
                "Could not reach the receiver or read a complete reply."
            ) from None
        except (ValueError, RecursionError):
            raise _invalid() from None
        if type(data) is not dict or data.get("mode") not in ("demo", "device"):
            raise _invalid()
        return data

    def health(self) -> dict:
        """Return the authenticated receiver mode."""
        state = self._request("/v1/health")
        if state.keys() != {"mode"}:
            raise _invalid()
        return state

    def submit(self, task: str) -> dict:
        """Submit once. Device actions still require approval on the host."""
        if not isinstance(task, str) or any(
            unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in task
        ):
            raise ValueError("Expected a single printable task.")
        task = task.strip()
        if not 1 <= len(task) <= 512:
            raise ValueError("Task must contain 1 to 512 characters.")
        body = json.dumps({"task": task}, ensure_ascii=False).encode("utf-8")
        state = self._request("/v1/tasks", body)
        if (
            state.keys() != {"id", "status", "mode"}
            or not _valid_id(state["id"])
            or state["status"] != "pending"
            or (state["mode"] == "demo") != (task == DEMO_TASK)
        ):
            raise _invalid()
        return state

    def status(self, task_id: str) -> dict:
        """Look up control metadata for one task. No screen or task text is returned."""
        if not _valid_id(task_id):
            raise ValueError("Expected a 32-character lowercase hexadecimal task ID.")
        state = self._request("/v1/tasks/" + task_id)
        if (
            state.keys() != {"id", "status", "mode", "steps", "reason"}
            or state["id"] != task_id
            or state["status"] not in _STATUS
            or type(state["steps"]) is not int
            or state["steps"] < 0
            or state["reason"] not in _REASONS
        ):
            raise _invalid()
        return state
