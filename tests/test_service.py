"""Exercise pairing and task intake on a real, ephemeral loopback socket."""

import io
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stderr
from dataclasses import FrozenInstanceError
from http.client import HTTPConnection
from unittest.mock import patch

from guihorizon_server.service import DEMO_TASK, TaskInbox, serve


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.inbox = TaskInbox("device")
        context = serve(self.inbox, port=0)
        self.server = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)

    def request(self, method="GET", path="/v1/health", raw=None, headers=None, extra=()):
        fields = {
            "Host": f"127.0.0.1:{self.server.server_port}",
            "Authorization": f"Bearer {self.inbox.code}",
        }
        if raw is not None:
            fields.update({"Content-Length": str(len(raw)), "Content-Type": "application/json"})
        fields.update(headers or {})
        with closing(HTTPConnection(*self.server.server_address, timeout=4)) as client:
            client.putrequest(method, path, skip_host=True)
            for name, value in [*fields.items(), *extra]:
                if value is not None:
                    client.putheader(name, value)
            client.endheaders(raw)
            result = client.getresponse()
            self.assertIsNone(result.getheader("Access-Control-Allow-Origin"))
            self.assertEqual(result.getheader("Cache-Control"), "no-store")
            return result.status, json.loads(result.read())

    def post(self, task, **kwargs):
        return self.request("POST", "/v1/tasks", json.dumps({"task": task}).encode(), **kwargs)

    def test_authentication_and_loopback(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.assertRegex(self.inbox.code, r"^[0-9A-F]{12}$")
        self.assertEqual(self.request(), (200, {"mode": "device"}))
        for value in (None, "wrong", "Bearer \xff"):
            self.assertEqual(self.request(headers={"Authorization": value})[0], 401)
        self.assertEqual(self.request(extra=[("Authorization", "Bearer other")])[0], 401)
        for headers in (
            {"Host": None},
            {"Host": "localhost.attacker.invalid"},
            {"Host": "127.0.0.1@host"},
            {"Origin": "null"},
            {"Origin": "http://localhost.attacker.invalid"},
        ):
            self.assertEqual(self.request(headers=headers)[0], 403)
        self.assertEqual(self.request(extra=[("Host", "localhost")])[0], 403)
        self.assertEqual(self.request(headers={"Origin": "http://localhost:8765"})[0], 200)

    def test_bad_codes_enter_temporary_cooldown(self):
        with patch("guihorizon_server.service.monotonic", return_value=15) as clock:
            for _ in range(5):
                self.assertEqual(self.post("private", headers={"Authorization": "bad"})[0], 401)
            self.assertEqual(self.request()[0], 429)
            clock.return_value += 11
            self.assertEqual(self.request()[0], 200)
        self.assertIsNone(self.inbox.take(0))

    def test_claim_and_finish_without_echoing_input_or_error(self):
        with redirect_stderr(io.StringIO()) as err:
            code, job = self.post("  private task  ")
            self.assertEqual(code, 202)
            self.assertRegex(job["id"], r"^[a-f0-9]{32}$")
            self.assertEqual(job, {"id": job["id"], "mode": "device", "status": "pending"})
            path = "/v1/tasks/" + job["id"]
            self.assertEqual(self.request(path=path, headers={"Authorization": None})[0], 401)
            self.assertEqual(self.request(path=path), (200, dict(job, steps=0, reason=None)))
            item = self.inbox.take(0)
            self.assertEqual((item.id, item.task), (job["id"], "private task"))
            self.assertNotIn(item.task, repr(item))
            with self.assertRaises(FrozenInstanceError):
                item.task = "other"
            self.assertIsNone(self.inbox.take(0))
            self.assertEqual(self.post("other")[0], 409)
            self.inbox.update(item.id, status="running", steps=2)
            self.assertEqual(self.post("other")[0], 409)
            self.assertEqual(self.request(path=path)[1]["steps"], 2)
            self.inbox.update(item.id, status="failed", steps=2, reason="private details")
            self.assertEqual(
                self.request(path=path),
                (200, dict(job, status="failed", steps=2, reason="internal_error")),
            )
            with self.assertRaises(ValueError):
                self.inbox.update(item.id, status="running")
            self.assertEqual(self.post("next task")[0], 202)
        self.assertEqual(err.getvalue(), "")

    def test_single_active_slot_under_concurrent_submissions(self):
        with ThreadPoolExecutor(max_workers=6) as pool:
            statuses = list(pool.map(lambda i: self.post(f"request {i}")[0], range(6)))
        self.assertCountEqual(statuses, [202] + [409] * 5)

    def test_modes_are_disjoint_and_status_history_is_bounded(self):
        self.assertEqual(self.post("  " + DEMO_TASK)[0], 400)
        inbox = TaskInbox("demo")
        with serve(inbox, port=0) as server:
            self.inbox, self.server = inbox, server
            self.assertEqual(self.post("ordinary task")[0], 400)
            code, job = self.post(DEMO_TASK)
            self.assertEqual(code, 202)
            self.assertEqual(inbox.take(0).task, DEMO_TASK)
            inbox.update(job["id"], status="completed", steps=3, reason="verified")
            for _ in range(32):
                inbox.submit(DEMO_TASK)
                inbox.update(inbox.take(0).id, status="declined", reason="declined")
            self.assertEqual(self.request(path="/v1/tasks/" + job["id"])[0], 404)

    def test_only_printable_bounded_tasks(self):
        for task in (
            None,
            [],
            True,
            123,
            "",
            "   ",
            "A" * 513,
            "a\x1b[2J",
            "\rhello",
            "x\n",
            "a\x00",
            "b\u009b",
            "a\u202e",
            "x\u2028",
            "a\ud800",
        ):
            self.assertEqual(self.post(task)[0], 400)
        self.assertEqual(self.post("读" * 512)[0], 202)

    def test_no_extra_fields_or_duplicate_keys(self):
        for raw in (
            b'{"task":"a","task":"b"}',
            b'{"task":"a","approve":true}',
            b'{"device":"a","task":"b"}',
            b'{"task":"a","action":"back"}',
            b'{"task":{"task":"a"}}',
            b'{"task":"\xff"}',
            b"{}",
            b"[]",
            b"not json",
        ):
            self.assertEqual(self.request("POST", "/v1/tasks", raw)[0], 400)
        self.assertIsNone(self.inbox.take(0))

    def test_strict_framing_and_content_type(self):
        self.assertEqual(self.request("POST", "/v1/tasks", b"x" * 8193)[0], 413)
        for fields, expected in (
            ({"Content-Length": None}, 411),
            ({"Content-Length": "-1"}, 400),
            ({"Content-Type": "text/plain"}, 415),
            ({"Content-Encoding": "gzip"}, 415),
            ({"Transfer-Encoding": "chunked"}, 400),
        ):
            self.assertEqual(self.post("a", headers=fields)[0], expected)
        for name in ("Content-Length", "Content-Type"):
            self.assertNotEqual(self.post("a", extra=[(name, "1")])[0], 202)
        self.assertEqual(
            self.post("a", headers={"Content-Type": "application/json; charset=UTF-8"})[0], 202
        )

    def test_no_browser_preflight_or_path_aliases(self):
        for path in ("/", "/v1/tasks", "/v1/tasks/abc", "/v1/health?x", "//v1/health"):
            self.assertGreaterEqual(self.request(path=path)[0], 400)
        self.assertEqual(self.request("OPTIONS", "/v1/tasks")[0], 405)
        self.assertEqual(self.request("POST", "/v1/tasks/", b"{}")[0], 404)
        self.assertEqual(self.request("DELETE", "/secret")[0], 405)
