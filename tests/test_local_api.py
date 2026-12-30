"""Exercise the actual HTTP transport against an in-process loopback server."""

import base64
import io
import json
import os
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

from PIL import Image

from guihorizon import Action, GUIHorizon
from guihorizon_llm import LocalAPIPredictor, QwenPredictor
from guihorizon_llm.qwen import _prepare_image, _prompt


def _reply(text, reason="stop"):
    message = {"role": "assistant", "content": text}
    return json.dumps({"choices": [{"message": message, "finish_reason": reason}]}).encode()


@contextmanager
def _server(reply, *, status=200, stall=False):
    seen = []
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            seen.append((self.path, self.headers, json.loads(body)))
            if stall:
                release.wait(2)
                return
            self.send_response(status, "private-server-detail")
            if status == 307:
                self.send_header("Location", "/unexpected")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield server.server_port, seen
        finally:
            release.set()
            server.shutdown()
            thread.join()


class LocalAPITests(unittest.TestCase):
    def setUp(self):
        self.screen = Image.new("RGBA", (120, 200), (20, 40, 60, 160))
        self.screen.paste("white", (10, 24, 89, 86))

    def test_same_input_as_checkpoint_and_direct_request(self):
        history = [{"action": "CLICK", "touch_coord": [18, 47]}]
        action = ' {"action":"TYPE","text":"天气"}\n'
        proxy = "http://127.0.0.1:1"
        env = {"HTTP_PROXY": proxy, "http_proxy": proxy, "NO_PROXY": "", "no_proxy": ""}
        with _server(_reply(action)) as (port, seen), patch.dict(os.environ, env):
            backend = LocalAPIPredictor("local/vision", port=port, max_new_tokens=32)
            self.assertEqual(backend.predict_raw(self.screen, "搜索天气", history), action)
        self.assertTrue(callable(QwenPredictor.from_pretrained))
        self.assertEqual(len(seen), 1)
        path, headers, body = seen[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(headers["Host"], f"127.0.0.1:{port}")
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertNotIn("Authorization", headers)
        self.assertNotIn("Proxy-Authorization", headers)
        self.assertEqual(body["model"], "local/vision")
        self.assertEqual(body["temperature"], 0)
        self.assertFalse(body["stream"])
        self.assertEqual(body["max_tokens"], 32)
        (message,) = body["messages"]
        self.assertEqual(message["role"], "user")
        image, text = message["content"]
        self.assertEqual(text, {"type": "text", "text": _prompt("搜索天气", history)})
        self.assertEqual(image["type"], "image_url")
        prefix, data = image["image_url"]["url"].split(",", 1)
        self.assertEqual(prefix, "data:image/png;base64")
        with Image.open(io.BytesIO(base64.b64decode(data, validate=True))) as sent:
            self.assertEqual((sent.format, sent.mode, sent.size), ("PNG", "RGB", (576, 1280)))
            self.assertEqual(sent.tobytes(), _prepare_image(self.screen).tobytes())

    def test_action_validation_is_left_to_the_caller(self):
        with _server(_reply("unexpected action")) as (port, _):
            backend = LocalAPIPredictor("demo", port=port)
            self.assertEqual(backend.predict_raw(self.screen, "go", []), "unexpected action")
            with self.assertRaises(ValueError):
                GUIHorizon(backend).predict(self.screen, "go")
        with _server(_reply('{"action":"CLICK","touch_coord":[250,750]}')) as (port, _):
            agent = GUIHorizon(LocalAPIPredictor("demo", port=port))
            self.assertEqual(agent.predict(self.screen, "go"), Action("tap", 0.25, 0.75))

    def test_never_redirect_or_retry_and_never_echo_content(self):
        for status in (307, 429, 500):
            with (
                self.subTest(status=status),
                _server(b"private-body", status=status) as (port, seen),
            ):
                backend = LocalAPIPredictor("demo", port=port)
                with self.assertRaises(RuntimeError) as caught:
                    backend.predict_raw(self.screen, "private-task", [])
                self.assertNotIn("private", str(caught.exception))
                self.assertEqual(len(seen), 1)

    def test_invalid_or_incomplete_completions(self):
        for reply in (
            b"private-response",
            b'{"choices":[]}',
            b'{"choices":[{},{}]}',
            b'{"choices":[],"choices":[]}',
            b'{"choices":[{"message":null}]}',
            _reply("private-response", "length"),
            _reply("private-response", None),
            _reply("  "),
            _reply(["private-response"]),
            _reply("private-response" * 70000),
        ):
            with self.subTest(size=len(reply)), _server(reply) as (port, seen):
                backend = LocalAPIPredictor("demo", port=port)
                with self.assertRaises(ValueError) as caught:
                    backend.predict_raw(self.screen, "go", [])
                self.assertNotIn("private", str(caught.exception))
                self.assertEqual(len(seen), 1)

    def test_timeout(self):
        with _server(b"", stall=True) as (port, seen):
            backend = LocalAPIPredictor("demo", port=port, timeout=0.15)
            with self.assertRaises(RuntimeError):
                backend.predict_raw(self.screen, "go", [])
            self.assertEqual(len(seen), 1)

    def test_invalid_configuration(self):
        for field, values in (
            ("model", ["", None, "  "]),
            ("port", [True, 0, -1, 65536, "8000"]),
            ("timeout", [True, "1", 0, -1, float("inf"), float("nan")]),
            ("max_new_tokens", [True, 0, -1, 1.5]),
        ):
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    LocalAPIPredictor(**{"model": "demo", field: value})


if __name__ == "__main__":
    unittest.main()
