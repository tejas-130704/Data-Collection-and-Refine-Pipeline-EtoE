"""Pre-download ``facebook/sam3`` into the local Hugging Face cache.

Uses the same auth + cache logic as ``hf_auth.py`` / ``engine.py``.
Safe to run before a long batch job so the first frame does not wait on Hub I/O.

Usage::

    python -m sam3_batch.download_sam3
    python -m sam3_batch.download_sam3 --dtype bfloat16
"""

from __future__ import annotations

import argparse

from .config import SAM3Config
from .hf_auth import is_model_cached, prepare_model_load


def build_argparser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Download facebook/sam3 to the HF cache")
    p.add_argument("--model-id", default="facebook/sam3")
    p.add_argument(
        "--dtype",
        default="bfloat16",
        choices=("bfloat16", "float16", "float32"),
        help="dtype used when loading weights (default: bfloat16)",
    )
    p.add_argument(
        "--force",
        action="store_true",
        help="re-download even if cache looks complete",
    )
    return p


def main() -> None:
    args = build_argparser().parse_args()
    model_id = args.model_id

    import torch

    dtype = getattr(torch, args.dtype)

    if is_model_cached(model_id) and not args.force:
        print(f"SAM3 already in local HF cache: {model_id}")
        print("  (~/.cache/huggingface/hub/models--facebook--sam3/)")
        print("  Re-run with --force to download again.")
        return

    source, load_kwargs = prepare_model_load(model_id=model_id)
    if args.force:
        load_kwargs.pop("local_files_only", None)

    print(f"Downloading {model_id} from {source} ...")

    from transformers import Sam3Model, Sam3Processor

    Sam3Processor.from_pretrained(model_id, **load_kwargs)
    Sam3Model.from_pretrained(model_id, dtype=dtype, **load_kwargs)

    cfg = SAM3Config()
    if is_model_cached(model_id):
        print(f"Done — {model_id} cached for offline use (dtype={cfg.dtype}).")
    else:
        print("Download finished (cache check incomplete — verify before offline runs).")


if __name__ == "__main__":
    main()
