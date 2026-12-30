"""Exercise both sides of the task protocol and the vision API on separate ports."""

import io
import json
import unittest
from contextlib import redirect_stderr
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from unittest.mock import Mock, patch

from PIL import Image

from guihorizon import Action, GUIHorizon
from guihorizon.cli import _parser, main
from guihorizon.model import QwenPredictor
from guihorizon_client import TaskClient
from guihorizon_llm import QwenPredictor as PackagedQwen
from guihorizon_llm.options import load_predictor
from guihorizon_server.host import process_next
from guihorizon_server.service import TaskInbox, serve


class EntrypointTests(unittest.TestCase):
    def test_local_weight_options_reach_the_same_loader(self):
        self.assertIs(QwenPredictor, PackagedQwen)
        args = _parser().parse_args(
            [
                "serve",
                "--device",
                "test",
                "--model",
                "adapter",
                "--base-model",
                "base",
                "--compute",
                "cpu",
                "--dtype",
                "float32",
                "--max-new-tokens",
                "20",
            ]
        )
        with patch.object(QwenPredictor, "from_pretrained") as load:
            self.assertIs(load_predictor(args), load.return_value)
            load.assert_called_once_with(
                args.model,
                base_model=args.base_model,
                device="cpu",
                dtype="float32",
                max_new_tokens=20,
            )

    def test_bad_backends_fail_before_any_device_access(self):
        for opts in (
            ["--demo", "--api-model", "test"],
            ["--demo", "--api-port", "8000"],
            ["--device", "sample", "--api-model", "test", "--model", "local"],
            ["--device", "sample", "--api-model", "test", "--base-model", "base"],
            ["--device", "sample", "--api-model", "test", "--api-port", "8765"],
            ["--device", "sample", "--model", "local", "--api-port", "8000"],
            ["--device", "sample", "--api-model", "test", "--api-port", "0"],
        ):
            with (
                self.subTest(opts=opts),
                patch("sys.stdin.isatty", return_value=True),
                patch("guihorizon_server.host.AndroidDevice") as device,
                redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as error,
            ):
                main(["serve", *opts])
            self.assertEqual(error.exception.code, 2)
            device.assert_not_called()

    def test_client_to_host_to_vision_service(self):
        requests = []

        class Model(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.path, body))
                action = {"action": "KEY_BACK" if len(requests) == 1 else "STOP"}
                choice = {"finish_reason": "stop", "message": {"content": json.dumps(action)}}
                data = json.dumps({"choices": [choice]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        inbox = TaskInbox("device")
        with HTTPServer(("127.0.0.1", 0), Model) as vision, serve(inbox, port=0) as host:
            worker = Thread(target=vision.serve_forever, args=(0.02,), daemon=True)
            worker.start()
            try:
                args = _parser().parse_args(
                    [
                        "serve",
                        "--device",
                        "test",
                        "--api-model",
                        "vision",
                        "--api-port",
                        str(vision.server_port),
                    ]
                )
                device = Mock(serial="test")
                device.screenshot.return_value = Image.new("RGB", (72, 128))
                approve = Mock(return_value=True)
                client = TaskClient(inbox.code, port=host.server_port)
                job = client.submit("Go back")
                with patch("sys.stdin", io.StringIO("START\n")), redirect_stderr(io.StringIO()):
                    process_next(
                        inbox,
                        agent=GUIHorizon(load_predictor(args)),
                        device=device,
                        review=approve,
                        max_steps=3,
                    )
                result = client.status(job["id"])
                self.assertEqual((result["steps"], result["reason"]), (1, "model_stop"))
                approve.assert_called_once()
                device.execute.assert_called_once_with(Action("back"), expected_size=(72, 128))
                self.assertEqual(len(requests), 2)
                self.assertEqual(requests[1][0], "/v1/chat/completions")
                self.assertEqual(requests[1][1]["model"], "vision")
                self.assertIn("KEY_BACK", requests[1][1]["messages"][0]["content"][1]["text"])
            finally:
                vision.shutdown()
                worker.join()
