"""Python client contract on real ephemeral loopback sockets, without Android or a model."""

import io
import json
import os
import unittest
import warnings
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from getpass import GetPassWarning
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from unittest.mock import patch

from guihorizon_client import DEMO_TASK, TaskClient, TaskClientError
from guihorizon_client.__main__ import main
from guihorizon_server.service import DEMO_TASK as SERVER_DEMO
from guihorizon_server.service import TaskInbox, serve


@contextmanager
def responder(status, body, headers=()):
    """Serve a controlled reply, including cases the real receiver never emits."""
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def respond(self):
            requests.append((self.command, self.path))
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.send_response_only(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            for name, value in headers:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = respond

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield TaskClient("123456ABCDEF", port=server.server_port), requests
        finally:
            server.shutdown()
            thread.join()


class TaskClientTests(unittest.TestCase):
    def test_pair_submit_claim_and_read(self):
        inbox = TaskInbox("device")
        with (
            serve(inbox, 0) as server,
            patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:1"}),
        ):
            client = TaskClient(inbox.code, port=server.server_port)
            self.assertNotIn(inbox.code, repr(client))
            self.assertEqual(client.health(), {"mode": "device"})
            job = client.submit("  打开显示设置  ")
            item = inbox.take(0)
            self.assertEqual(item.task, "打开显示设置")
            self.assertEqual(job, {"id": item.id, "mode": "device", "status": "pending"})
            self.assertEqual(client.status(item.id), dict(job, steps=0, reason=None))
            with self.assertRaises(TaskClientError) as busy:
                client.submit("second")
            self.assertEqual(busy.exception.status_code, 409)
            inbox.update(item.id, status="running", steps=1)
            self.assertEqual(client.status(item.id)["steps"], 1)
            inbox.update(item.id, status="completed", steps=3, reason="model_stop")
            self.assertEqual(
                client.status(item.id), dict(job, status="completed", steps=3, reason="model_stop")
            )

    def test_authentication_and_missing_job(self):
        inbox = TaskInbox("demo")
        with serve(inbox, 0) as server:
            wrong = ("B" if inbox.code[0] == "A" else "A") + inbox.code[1:]
            with self.assertRaises(TaskClientError) as rejected:
                TaskClient(wrong, port=server.server_port).health()
            self.assertEqual(rejected.exception.status_code, 401)
            self.assertNotIn(wrong, str(rejected.exception))
            with self.assertRaises(TaskClientError) as missing:
                TaskClient(inbox.code, port=server.server_port).status("a" * 32)
            self.assertEqual(missing.exception.status_code, 404)

    def test_invalid_inputs_make_no_connection(self):
        with patch("guihorizon_client.http.HTTPConnection") as connection:
            for code in ("abcdefabcdef", "A" * 13, "a\n", None):
                with self.assertRaises(ValueError):
                    TaskClient(code)
            for port in (0, 65536, True, "8765"):
                with self.assertRaises(ValueError):
                    TaskClient("0" * 12, port=port)
            for timeout in (0, -1, True, float("nan"), float("inf")):
                with self.assertRaises(ValueError):
                    TaskClient("0" * 12, timeout=timeout)
            client = TaskClient("0" * 12)
            for text in ("", " ", "x" * 513, "x\n", "x\u202e", "\ud800", None):
                with self.assertRaises(ValueError):
                    client.submit(text)
            for task_id in ("../health", "A" * 32, "0" * 32 + "?x", 42):
                with self.assertRaises(ValueError):
                    client.status(task_id)
            connection.assert_not_called()

    def test_no_redirect_or_retry_on_ambiguous_submission(self):
        for status in (307, 202):
            with responder(status, b'{"private":"do not show"}', [("Location", "/other")]) as (
                client,
                requests,
            ):
                with self.assertRaises(TaskClientError) as caught:
                    client.submit("task")
                self.assertNotIn("do not show", str(caught.exception))
                self.assertEqual(requests, [("POST", "/v1/tasks")])

    def test_strict_reply_validation(self):
        for body in (
            b"[]",
            b"\xff",
            b" " * 8193,
            b'{"mode":"demo","mode":"device"}',
            b'{"mode":"invalid"}',
        ):
            with responder(200, body) as (client, _), self.assertRaises(TaskClientError):
                client.health()
        task_id = "a" * 32
        state = dict(id=task_id, status="running", mode="device", steps=1, reason=None)
        for change in (
            dict(steps=False),
            dict(id="b" * 32),
            dict(status="other"),
            dict(reason="private"),
            dict(extra="x"),
        ):
            with responder(200, json.dumps({**state, **change}).encode()) as (client, _):
                with self.assertRaises(TaskClientError):
                    client.status(task_id)

    def test_cli_demo_is_one_post_and_no_code_is_echoed(self):
        self.assertEqual(DEMO_TASK, SERVER_DEMO)
        inbox = TaskInbox("demo")
        output = io.StringIO()
        with serve(inbox, 0) as server, ThreadPoolExecutor(max_workers=1) as executor:
            with (
                redirect_stdout(output),
                redirect_stderr(output),
                patch("guihorizon_client.__main__.getpass", return_value=inbox.code) as prompt,
            ):
                result = executor.submit(
                    main, ["--demo", "--port", str(server.server_port), "--timeout", "3"]
                )
                job = inbox.take(1)
                self.assertEqual(job.task, SERVER_DEMO)
                inbox.update(job.id, status="completed", steps=3, reason="verified")
                self.assertEqual(result.result(4), 0)
                prompt.assert_called_once()
        self.assertIn("completed | 3 steps | verified", output.getvalue())
        self.assertNotIn(inbox.code, output.getvalue())
        self.assertIsNone(inbox.take(0))

    def test_cli_timeout_leaves_one_pending_request_and_hides_task(self):
        inbox = TaskInbox("device")
        output = io.StringIO()
        with (
            serve(inbox, 0) as server,
            redirect_stdout(output),
            redirect_stderr(output),
            patch("guihorizon_client.__main__.getpass", return_value=inbox.code),
        ):
            args = ["--port", str(server.server_port), "--timeout", "0.25"]
            self.assertEqual(main([*args, "--demo"]), 1)
            self.assertIsNone(inbox.take(0))
            self.assertEqual(main([*args, "--task", "private task"]), 124)
            self.assertEqual(inbox.take(0).task, "private task")
            self.assertIsNone(inbox.take(0))
        self.assertNotIn("private task", output.getvalue())
        self.assertNotIn(inbox.code, output.getvalue())

    def test_cli_transport_timeout_does_not_retry(self):
        output = io.StringIO()
        with (
            patch("guihorizon_client.__main__.getpass", return_value="A" * 12),
            patch(
                "guihorizon_client.http.HTTPConnection.request", side_effect=TimeoutError
            ) as send,
            redirect_stderr(output),
        ):
            self.assertEqual(main(["--demo"]), 124)
            send.assert_called_once()
        self.assertIn("Timed out", output.getvalue())

    def test_cli_refuses_echoing_prompt_and_conflicting_modes(self):
        def echoing(*args):
            warnings.warn("Cannot disable echo", GetPassWarning, stacklevel=2)
            return "A" * 12

        with redirect_stderr(io.StringIO()), patch("guihorizon_client.__main__.getpass", echoing):
            with patch("guihorizon_client.http.HTTPConnection") as connection:
                self.assertEqual(main(["--demo"]), 1)
                connection.assert_not_called()
            for args in ([], ["--demo", "--task", "x"], ["--task", DEMO_TASK]):
                with self.assertRaises(SystemExit) as error:
                    main(args)
                self.assertEqual(error.exception.code, 2)
