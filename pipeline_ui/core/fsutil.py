import json
import os
import tempfile


def write_json(path, data):
    path = str(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def tail(path, offset=0, limit=262144):
    """Return (text, new_offset). Reads only new bytes."""
    try:
        size = os.path.getsize(path)
        if offset > size:
            offset = 0
        with open(path, "rb") as f:
            if offset == 0 and size > limit:
                f.seek(size - limit)
            else:
                f.seek(offset)
            data = f.read(limit)
            return data.decode("utf-8", "replace"), f.tell()
    except OSError:
        return "", 0
