"""Core logic: ask the backend for one GPS track."""
import requests

from pipeline.core.config import Settings


def fetch_track(cfg: Settings, name: str) -> bytes | None:
    """GPS json bytes, or None if the server has no track for it.
    Network errors and 5xx raise, so they are never mistaken for 'no GPS'."""
    r = requests.get(
        cfg.api_url,
        params={"camera_file_names": f"{name}.insv"},
        headers={"X-Processing-API-Key": cfg.api_key},
        timeout=(10, 60),  # (connect, read) seconds
    )
    if r.status_code >= 500:
        r.raise_for_status()
    return r.content if r.ok and r.content else None
