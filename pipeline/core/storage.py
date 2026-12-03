"""File helpers. Folders are created only when a file is really written."""
import shutil
from pathlib import Path


def files_in(path: Path, pattern: str) -> list[Path]:
    """A single file, or every file in a folder matching pattern."""
    return [path] if path.is_file() else sorted(path.glob(pattern))


def move(src: Path, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    return Path(shutil.move(str(src), dest_dir / src.name))


def write_bytes(dest_dir: Path, name: str, data: bytes) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    path = dest_dir / name
    path.write_bytes(data)
    return path
