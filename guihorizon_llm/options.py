"""Shared model selection for direct prediction, ADB runs and the task server."""

from __future__ import annotations

import argparse
from pathlib import Path

from .local_api import LocalAPIPredictor
from .qwen import QwenPredictor


def add_model_options(parser: argparse.ArgumentParser, *, required: bool = True) -> None:
    source = parser.add_mutually_exclusive_group(required=required)
    source.add_argument("--model", type=Path, help="Local Qwen or LoRA directory")
    source.add_argument("--api-model", metavar="NAME", help="Model served on this computer")
    parser.add_argument("--api-port", type=int, help="Loopback vision server port (default 8000)")
    parser.add_argument("--base-model", type=Path, help="Local base weights for --model")
    parser.add_argument("--compute", default="auto", help="auto, cpu, cuda or cuda:N")
    parser.add_argument(
        "--dtype", choices=["auto", "float32", "float16", "bfloat16"], default="auto"
    )
    parser.add_argument("--max-new-tokens", type=int, default=384)


def validate_model_options(args: argparse.Namespace, *, demo: bool = False) -> None:
    tuning = args.base_model is not None or args.compute != "auto" or args.dtype != "auto"
    if demo:
        if (
            any(v is not None for v in (args.model, args.api_model, args.api_port))
            or tuning
            or args.max_new_tokens != 384
        ):
            raise ValueError("Demo mode does not use a model or a model service.")
        return
    if args.api_model is not None:
        if not args.api_model.strip() or tuning:
            raise ValueError("Provide --api-model NAME without local weight options.")
        if args.api_port is not None and not 1 <= args.api_port <= 65535:
            raise ValueError("Choose an API port between 1 and 65535.")
    elif args.model is None or args.api_port is not None:
        raise ValueError("Choose --model PATH or --api-model NAME [--api-port PORT].")
    if args.max_new_tokens < 1:
        raise ValueError("--max-new-tokens must be positive.")


def load_predictor(args: argparse.Namespace) -> QwenPredictor | LocalAPIPredictor:
    validate_model_options(args)
    if args.api_model is not None:
        return LocalAPIPredictor(
            args.api_model, port=args.api_port or 8000, max_new_tokens=args.max_new_tokens
        )
    return QwenPredictor.from_pretrained(
        args.model,
        base_model=args.base_model,
        device=args.compute,
        dtype=args.dtype,
        max_new_tokens=args.max_new_tokens,
    )
