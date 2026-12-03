"""Core logic: camera file name variants."""
import re


def fallback_name(name: str) -> str:
    """VID_20260808_115202_00_003 -> VID_20260808_000000_00_003"""
    return re.sub(r"^(VID_\d+_)\d+(_)", r"\g<1>000000\2", name)
