"""Soft delete. Same filesystem as BASE_DIR so moves are atomic renames."""
import os
import shutil
import time
import uuid

from .fsutil import read_json, write_json


def _mv(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        os.rename(src, dst)
    except OSError:
        shutil.move(str(src), str(dst))


def move_many(cfg, paths, label=""):
    paths = [p for p in dict.fromkeys(map(str, paths)) if os.path.lexists(p)]
    if not paths:
        return None
    tid = f"{int(time.time())}-{uuid.uuid4().hex[:6]}"
    root = cfg.trash / tid
    items = []
    for p in paths:
        rel = cfg.rel(p)
        _mv(p, str(root / "data" / rel))
        items.append(str(rel))
    write_json(root / "manifest.json", {"id": tid, "label": label, "ts": time.time(), "items": items})
    return tid


def listing(cfg):
    out = []
    try:
        for n in sorted(os.listdir(cfg.trash), reverse=True):
            m = read_json(cfg.trash / n / "manifest.json")
            if m:
                m["expires"] = m["ts"] + cfg.trash_ttl_days * 86400
                out.append(m)
    except OSError:
        pass
    return out


def restore(cfg, tid):
    root = cfg.trash / tid
    m = read_json(root / "manifest.json")
    if not m:
        raise FileNotFoundError("Trash item not found")
    restored, skipped = [], []
    for rel in m["items"]:
        src, dst = root / "data" / rel, cfg.base / rel
        if os.path.lexists(dst):
            skipped.append(rel)
            continue
        if os.path.lexists(src):
            _mv(str(src), str(dst))
            restored.append(rel)
    if not skipped:
        shutil.rmtree(root, ignore_errors=True)
    return {"restored": restored, "skipped": skipped}


def purge(cfg, tid):
    shutil.rmtree(cfg.trash / tid, ignore_errors=True)


def purge_expired(cfg):
    now = time.time()
    for m in listing(cfg):
        if m["expires"] < now:
            purge(cfg, m["id"])
