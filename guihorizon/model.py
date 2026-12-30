"""Single-screenshot inference for the GUIHorizon Android action model."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from PIL import Image

_PREFIX = (
    "按指令在手机上操作。屏幕左上角为原点，右下角为 (1000,1000)。只输出下一步的 JSON。"
    "点击或长按使用 touch_coord，滑动再加 lift_coord，输入使用 text。\n"
)
_SUFFIX = """
只生成一个动作。action 取值为 CLICK、TYPE、SWIPE、LONG_PRESS、KEY_BACK、KEY_HOME、WAIT 或 STOP。
点击格式 {"action":"CLICK","touch_coord":[x,y]}，输入格式 {"action":"TYPE","text":"要填入的内容"}。
x 和 y 为 0 到 1000 的整数。不得追加下一步操作或解释。"""
_PAD = 151643
_EOS = (151645, 151643)


def _prompt(instruction: str, history: list[dict[str, Any]]) -> str:
    if not isinstance(instruction, str) or not instruction.strip():
        raise ValueError("A non-empty instruction is required.")
    if not isinstance(history, list) or not all(isinstance(a, dict) for a in history):
        raise TypeError("History must be a list of executed action dictionaries.")
    actions = json.dumps(history, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return f"{_PREFIX}任务：{instruction}\n之前的操作：{actions}{_SUFFIX}"


def _prepare_image(screenshot: Path | str | Image.Image) -> Image.Image:
    """Preserve the two JPEG passes used by the Android checkpoint."""
    from PIL import Image

    if isinstance(screenshot, Image.Image):
        image = screenshot.resize((576, 1280)).convert("RGB")
    else:
        with Image.open(screenshot) as source:
            image = source.resize((576, 1280)).convert("RGB")
    for _ in range(2):
        with io.BytesIO() as buffer:
            image.save(buffer, format="JPEG", quality=85)
            buffer.seek(0)
            with Image.open(buffer) as jpeg:
                image = jpeg.convert("RGB")
    return image


def _checkpoint(
    model_path: Path | str, base_model: Path | str | None
) -> tuple[Path, str, str | None, bool]:
    path = Path(model_path).expanduser()
    if not path.is_dir():
        raise FileNotFoundError(f"Expected a local model or adapter directory: {path}")
    config = path / "adapter_config.json"
    if not config.is_file():
        if base_model is not None:
            raise ValueError("base_model is only valid for a LoRA adapter directory.")
        if not (path / "config.json").is_file():
            raise FileNotFoundError(f"No adapter_config.json or config.json in {path}")
        return path, str(path.resolve()), None, False

    if not (path / "adapter_model.safetensors").is_file():
        raise FileNotFoundError(f"Missing adapter_model.safetensors in {path}")
    metadata = json.loads(config.read_text(encoding="utf-8"))
    if not isinstance(metadata, dict) or metadata.get("peft_type") != "LORA":
        raise ValueError("Expected a PEFT LoRA adapter.")
    if base_model is not None:
        base = Path(base_model).expanduser()
        if not (base / "config.json").is_file():
            raise FileNotFoundError(f"Expected a local Qwen3-VL base model in {base}")
        return path, str(base.resolve()), None, True
    identifier = metadata.get("base_model_name_or_path")
    if not isinstance(identifier, str) or not identifier.strip():
        raise ValueError("Set base_model to the local Qwen3-VL base directory.")
    return path, identifier, metadata.get("revision"), True


class QwenPredictor:
    """Greedy next-action prediction. Loading is offline and confined to one device."""

    def __init__(self, model: Any, processor: Any, max_new_tokens: int) -> None:
        self.model = model
        self.processor = processor
        self.max_new_tokens = max_new_tokens

    @classmethod
    def from_pretrained(
        cls,
        model_path: Path | str,
        *,
        base_model: Path | str | None = None,
        device: str = "auto",
        dtype: str = "auto",
        max_new_tokens: int = 384,
    ) -> QwenPredictor:
        """Load local Qwen3-VL weights, optionally with a separate LoRA adapter.

        With an adapter, pass the base directory or cache the base revision
        specified in adapter_config.json before calling this method.
        """
        if type(max_new_tokens) is not int or max_new_tokens < 1:
            raise ValueError("max_new_tokens must be a positive integer.")
        if dtype not in ("auto", "float16", "bfloat16", "float32"):
            raise ValueError("dtype must be auto, float16, bfloat16 or float32.")
        path, base, revision, adapter = _checkpoint(model_path, base_model)
        try:
            import torch
            from transformers import AutoProcessor, Qwen3VLForConditionalGeneration

            if adapter:
                from peft import PeftModel
        except ImportError as exc:
            raise ImportError(
                "From the source checkout, run python -m pip install -r requirements.txt."
            ) from exc

        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else "cpu"
        target = torch.device(device)
        if target.type not in ("cpu", "cuda"):
            raise ValueError("Use auto, cpu, cuda or cuda:<index>.")
        if target.type == "cuda":
            if not torch.cuda.is_available():
                raise RuntimeError(
                    "CUDA is unavailable. Choose cpu or install CUDA-enabled PyTorch."
                )
            if target.index is not None and target.index >= torch.cuda.device_count():
                raise ValueError(f"CUDA device {target.index} is unavailable.")
        if dtype == "auto":
            if target.type == "cuda":
                with torch.cuda.device(target):
                    dtype = "bfloat16" if torch.cuda.is_bf16_supported() else "float16"
            else:
                dtype = "float32"
        options = dict(local_files_only=True, trust_remote_code=False, revision=revision)
        try:
            processor = AutoProcessor.from_pretrained(base, **options)
        except OSError as exc:
            raise OSError(
                "Cannot load the local Qwen3-VL processor. For an adapter, set "
                "base_model to the directory containing the base weights and processor."
            ) from exc
        processor.tokenizer.padding_side = "left"
        model = Qwen3VLForConditionalGeneration.from_pretrained(
            base,
            **options,
            dtype=getattr(torch, dtype),
            device_map={"": target},
            attn_implementation="sdpa",
            use_safetensors=True,
        )
        if adapter:
            model = PeftModel.from_pretrained(
                model, str(path.resolve()), is_trainable=False, local_files_only=True
            )
        model.eval()
        return cls(model, processor, max_new_tokens)

    def predict_raw(
        self,
        screenshot: Path | str | Image.Image,
        instruction: str,
        history: list[dict[str, Any]],
    ) -> str:
        """Return the generated action text. Reject incomplete generations."""
        import torch
        from transformers import GenerationConfig

        content = [{"type": "image"}, {"type": "text", "text": _prompt(instruction, history)}]
        prompt = self.processor.apply_chat_template(
            [{"role": "user", "content": content}], tokenize=False, add_generation_prompt=True
        )
        batch = self.processor(
            text=[prompt], images=[_prepare_image(screenshot)], padding=True, return_tensors="pt"
        ).to(self.model.device)
        batch["pixel_values"] = batch["pixel_values"].to(self.model.dtype)
        config = GenerationConfig(
            max_new_tokens=self.max_new_tokens,
            do_sample=False,
            pad_token_id=_PAD,
            eos_token_id=list(_EOS),
            use_cache=True,
        )
        with torch.inference_mode():
            output = self.model.generate(**batch, generation_config=config)
        tokens = output[0, batch["input_ids"].shape[1] :].tolist()
        if not tokens or tokens[-1] not in _EOS:
            raise ValueError("Incomplete action. Increase max_new_tokens and retry.")
        return self.processor.tokenizer.decode(
            tokens[:-1], skip_special_tokens=False, clean_up_tokenization_spaces=False
        )
