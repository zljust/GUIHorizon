"""Offline checks for the input protocol and model path validation."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from guihorizon_llm.qwen import QwenPredictor, _checkpoint, _prepare_image, _prompt


class ModelInputTests(unittest.TestCase):
    def test_prompt_matches_checkpoint_format(self) -> None:
        history = [
            {"action": "CLICK", "touch_coord": [640, 380]},
            {"action": "TYPE", "text": "天气"},
        ]
        expected = [
            ([], "5a762ba2aba310d0b286f1c5f5e1e9955911bc86483cefd247bc780a4cd028eb"),
            (history, "b4e4494781c8eafffaf9bf83ddc7a4d4c8edd07540058e51f24af736731cf7f7"),
        ]
        for actions, digest in expected:
            with self.subTest(history=actions):
                text = _prompt("搜索明天的天气", actions)
                self.assertEqual(hashlib.sha256(text.encode()).hexdigest(), digest)

    def test_invalid_input(self) -> None:
        with self.assertRaises(ValueError):
            _prompt("  ", [])
        with self.assertRaises(ValueError):
            _prompt("test", [{"action": "CLICK", "touch_coord": [float("nan"), 10]}])
        with self.assertRaises(TypeError):
            _prompt("test", ["CLICK"])

    def test_path_and_pil_match_without_mutating_input(self) -> None:
        screen = Image.new("RGBA", (90, 160), (12, 34, 56, 210))
        screen.paste((255, 255, 255, 255), (5, 11, 81, 28))
        before = screen.tobytes()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.png"
            screen.save(path)
            result = _prepare_image(screen)
            self.assertEqual(result.mode, "RGB")
            self.assertEqual(result.size, (576, 1280))
            self.assertEqual(result.tobytes(), _prepare_image(path).tobytes())
            self.assertEqual(result.tobytes(), _prepare_image(str(path)).tobytes())
        self.assertEqual(screen.tobytes(), before)


class CheckpointTests(unittest.TestCase):
    def test_invalid_options_fail_before_loading_weights(self) -> None:
        for limit in (True, 0, -3):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                QwenPredictor.from_pretrained(".", max_new_tokens=limit)
        with self.assertRaises(ValueError):
            QwenPredictor.from_pretrained(".", dtype="int8")

    def test_local_paths_and_cached_revision(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = root / "adapter"
            base = root / "base"
            base.mkdir()
            adapter.mkdir()
            with self.assertRaises(FileNotFoundError):
                _checkpoint(adapter, None)
            (base / "config.json").write_text("{}", encoding="utf-8")
            self.assertEqual(_checkpoint(base, None), (base, str(base.resolve()), None, False))
            with self.assertRaises(ValueError):
                _checkpoint(base, adapter)
            config = {
                "peft_type": "LORA",
                "base_model_name_or_path": "Qwen/Qwen3-VL-4B-Instruct",
                "revision": "test-revision",
            }
            (adapter / "adapter_config.json").write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaises(FileNotFoundError):
                _checkpoint(adapter, None)
            (adapter / "adapter_model.safetensors").touch()
            self.assertEqual(
                _checkpoint(adapter, None),
                (adapter, config["base_model_name_or_path"], config["revision"], True),
            )
            self.assertEqual(_checkpoint(adapter, base), (adapter, str(base.resolve()), None, True))
            with self.assertRaises(FileNotFoundError):
                _checkpoint(adapter, root / "unavailable")


if __name__ == "__main__":
    unittest.main()
