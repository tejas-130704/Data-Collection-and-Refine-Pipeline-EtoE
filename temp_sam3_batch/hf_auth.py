"""Hugging Face authentication and offline/local-cache model loading.

When ``facebook/sam3`` is already in the local Hugging Face cache, loads use
``local_files_only=True`` and **no Hub API calls** (no whoami / login / download).
Online validation runs only when the model is not cached yet.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, Optional, Tuple

_AUTHENTICATED = False

# Files that must exist in cache for a fully usable SAM3 snapshot.
_REQUIRED_CACHE_FILES = ("config.json", "model.safetensors", "processor_config.json")


def _project_root() -> Path:
    # final_sam3_pipeline/ (parent of package dir sam3_batch/)
    return Path(__file__).resolve().parent.parent


def _read_token_file(path: Path) -> Optional[str]:
    if not path.is_file():
        return None
    token = path.read_text(encoding="utf-8").strip()
    return token or None


def resolve_hf_token() -> Optional[str]:
    token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    if token:
        return token.strip()

    try:
        from dotenv import load_dotenv
        load_dotenv(_project_root() / ".env", override=False)
    except ImportError:
        pass

    token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    if token:
        return token.strip()

    return _read_token_file(Path.home() / ".cache" / "huggingface" / "token")


def apply_hf_token_to_env() -> Optional[str]:
    """Set HF token env vars without contacting the Hub."""
    token = resolve_hf_token()
    if token:
        os.environ["HF_TOKEN"] = token
        os.environ.setdefault("HUGGING_FACE_HUB_TOKEN", token)
    return token


def is_model_cached(model_id: str) -> bool:
    """True when all required SAM3 files are present in the local HF cache."""
    try:
        from huggingface_hub import try_to_load_from_cache
    except ImportError:
        return False

    for filename in _REQUIRED_CACHE_FILES:
        if try_to_load_from_cache(model_id, filename) is None:
            return False
    return True


def prepare_model_load(*, model_id: str = "facebook/sam3") -> Tuple[str, Dict]:
    """Return (load_source_label, kwargs) for ``from_pretrained``.

    Uses offline local cache when available; otherwise validates online and
    may download from the Hub.
    """
    token = apply_hf_token_to_env()

    if is_model_cached(model_id):
        kwargs: Dict = {"local_files_only": True}
        if token:
            kwargs["token"] = token
        return "local Hugging Face cache (offline)", kwargs

    if not token:
        raise RuntimeError(
            "Model not in local cache and no Hugging Face token found.\n"
            f"  1. Request access: https://huggingface.co/{model_id}\n"
            "  2. Create a read token: https://huggingface.co/settings/tokens\n"
            "  3. Copy .env.example -> .env and set HF_TOKEN=hf_...\n"
            "     or run:  hf auth login"
        )

    user = _ensure_hf_login_online(model_id=model_id, token=token)
    return f"Hugging Face Hub ({user})", {"token": token}


def ensure_hf_login(*, model_id: str = "facebook/sam3") -> str:
    """Prepare HF auth / local cache. Safe to call before engine startup."""
    label, _ = prepare_model_load(model_id=model_id)
    return label


def _ensure_hf_login_online(*, model_id: str, token: str) -> str:
    """Validate token + gated-repo access via the Hub (network required)."""
    global _AUTHENTICATED
    if _AUTHENTICATED:
        from huggingface_hub import whoami
        info = whoami()
        return info.get("name") or "?"

    from huggingface_hub import HfApi, login, whoami

    login(token=token, add_to_git_credential=False)
    _AUTHENTICATED = True

    info = whoami(token=token)
    user = info.get("name") or "?"

    try:
        HfApi(token=token).model_info(model_id)
    except Exception as exc:
        raise RuntimeError(
            f"Authenticated as '{user}', but cannot access '{model_id}'.\n"
            f"  Request / accept access at https://huggingface.co/{model_id}\n"
            f"  Underlying error: {exc}"
        ) from exc

    return user
