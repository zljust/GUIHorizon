"""Single-action inference with a trusted, loopback-only Chat Completions server."""

from __future__ import annotations

import base64
import io
import json
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from threading import TIMEOUT_MAX
from typing import TYPE_CHECKING, Any

from .qwen import _prepare_image, _prompt

if TYPE_CHECKING:
    from PIL import Image

_MAX_RESPONSE = 1024 * 1024


def _unique(fields: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(fields)
    if len(fields) != len(obj):
        raise ValueError("Duplicate response field.")
    return obj


def _completion(raw: bytes) -> str:
    """Validate the response envelope. The agent validates the action itself."""
    try:
        choices = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)["choices"]
        if not isinstance(choices, list) or len(choices) != 1:
            raise ValueError
        choice = choices[0]
        message = choice["message"]
        text = message["content"]
        if choice["finish_reason"] != "stop" or message.get("role", "assistant") != "assistant":
            raise ValueError
        if not isinstance(text, str) or not text.strip():
            raise ValueError
        return text
    except (KeyError, TypeError, ValueError, RecursionError):
        raise ValueError("Expected one complete text response from the local model.") from None


class LocalAPIPredictor:
    """Send a screenshot, the task and executed actions to a local vision server.

    Use a port owned by a trusted process. Each prediction makes a single direct
    request to 127.0.0.1, without proxy discovery, credentials or redirects.
    """

    def __init__(
        self, model: str, *, port: int = 8000, timeout: float = 60, max_new_tokens: int = 384
    ) -> None:
        if not isinstance(model, str) or not model.strip():
            raise ValueError("A local model identifier is required.")
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("port must be an integer between 1 and 65535.")
        if type(timeout) not in (int, float) or not 0 < timeout <= TIMEOUT_MAX:
            raise ValueError("timeout must be a positive, finite socket timeout.")
        if type(max_new_tokens) is not int or max_new_tokens < 1:
            raise ValueError("max_new_tokens must be a positive integer.")
        self.model = model
        self.port = port
        self.timeout = timeout
        self.max_new_tokens = max_new_tokens

    def predict_raw(
        self,
        screenshot: Path | str | Image.Image,
        instruction: str,
        history: list[dict[str, Any]],
    ) -> str:
        """Preserve the checkpoint preprocessing and transmit its pixels losslessly."""
        prompt = _prompt(instruction, history)
        with io.BytesIO() as buffer:
            _prepare_image(screenshot).save(buffer, format="PNG")
            image = base64.b64encode(buffer.getvalue()).decode("ascii")
        content = [
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image}"}},
            {"type": "text", "text": prompt},
        ]
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": content}],
            "temperature": 0,
            "max_tokens": self.max_new_tokens,
            "stream": False,
        }
        client = HTTPConnection("127.0.0.1", self.port, timeout=self.timeout)
        try:
            client.request(
                "POST",
                "/v1/chat/completions",
                body=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with client.getresponse() as response:
                if response.status != 200:
                    raise RuntimeError(f"Local model returned HTTP {response.status}.")
                raw = response.read(_MAX_RESPONSE + 1)
                if len(raw) > _MAX_RESPONSE or response.length:
                    raise ValueError("Local model response was oversized or truncated.")
        except (HTTPException, OSError):
            raise RuntimeError("Could not complete the local model request.") from None
        finally:
            client.close()
        return _completion(raw)
