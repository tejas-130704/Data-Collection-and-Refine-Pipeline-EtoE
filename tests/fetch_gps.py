#!/usr/bin/env python3
"""Fetch the GPS json for one video from the backend.

Usage:
    python fetch_gps.py VID_20261016_110758_00_044
    python fetch_gps.py VID_20261016_110758_00_044.mp4 --out data/gps_tracks/survey7

Config (first found wins): environment variables, then a .env file
    API_URL=...  PROCESSING_API_KEY=...
Needs only the Python standard library.
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


def load_env(path: Path) -> dict:
    """Read KEY=VALUE lines from a .env file (if it exists)."""
    env = {}
    if path.is_file():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                env[key.strip()] = value.strip().strip("'\"")
    return env


def request(api_url: str, api_key: str, name: str) -> bytes | None:
    """GPS json bytes, or None if the server has no track for this name (4xx).
    Server/network errors raise."""
    url = f"{api_url}?{urllib.parse.urlencode({'camera_file_names': name + '.insv'})}"
    req = urllib.request.Request(url, headers={"X-Processing-API-Key": api_key})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read() or None
    except urllib.error.HTTPError as e:
        if e.code < 500:
            return None
        raise


def main() -> int:
    p = argparse.ArgumentParser(description="Fetch the GPS json for one video.")
    p.add_argument("video", help="video name, e.g. VID_20261016_110758_00_044 (.mp4/.insv is ignored)")
    p.add_argument("--out", type=Path, default=Path("."), help="output folder (default: current folder)")
    p.add_argument("--env", type=Path, default=Path(".env"), help="path to .env (default: ./.env)")
    args = p.parse_args()

    env = {**load_env(args.env), **os.environ}
    try:
        api_url, api_key = env["API_URL"], env["PROCESSING_API_KEY"]
    except KeyError as e:
        print(f"ERROR: {e} is not set (environment or {args.env})", file=sys.stderr)
        return 2

    name = Path(args.video).stem if Path(args.video).suffix.lower() in (".mp4", ".insv", ".json") else args.video
    fallback = re.sub(r"^(VID_\d+_)\d+(_)", r"\g<1>000000\2", name)  # ..._115202_... -> ..._000000_...

    try:
        data = request(api_url, api_key, name)
        used = name
        if not data and fallback != name:
            print(f"Not found as {name}, trying {fallback}")
            data, used = request(api_url, api_key, fallback), fallback
    except (urllib.error.URLError, TimeoutError) as e:
        print(f"ERROR: request failed (network/server): {e}", file=sys.stderr)
        return 2

    if not data:
        print(f"NO GPS: server has no track for {name}", file=sys.stderr)
        return 1

    args.out.mkdir(parents=True, exist_ok=True)
    out = args.out / f"{name}.json"
    out.write_bytes(data)

    try:  # friendly summary; harmless if the format differs
        rec = json.loads(data)[0]
        points = len(json.loads(rec["gpsTrackJson"]))
        print(f"OK: {out} ({len(data)} bytes, {points} track points, matched as {used})")
    except Exception:
        print(f"OK: {out} ({len(data)} bytes, matched as {used})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
