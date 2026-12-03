"""Where the TensorRT engines live, and building them without ever leaving a half-built file."""
from __future__ import annotations

import json
import os
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path


class EngineStore:
    """engines/<gpu>_sm<cc>_trt<ver>/{backbone_img1008.engine, enc_dec_img1008_c4.engine, manifest.json}

    The backbone does not depend on the class count, so changing max_classes rebuilds
    only the (small, fast) encoder-decoder engine.
    """

    def __init__(self, engines_root: Path, hw_key: str):
        self.dir = engines_root / hw_key
        self.hw_key = hw_key

    def backbone(self, imgsz: int) -> Path:
        return self.dir / f"backbone_img{imgsz}.engine"

    def enc_dec(self, imgsz: int, max_classes: int) -> Path:
        return self.dir / f"enc_dec_img{imgsz}_c{max_classes}.engine"

    def required(self, cfg) -> dict[str, Path]:
        """The engine files this config needs (empty parts of the pipeline need none)."""
        need = {}
        if cfg.backbone == "trt":
            need["backbone"] = self.backbone(cfg.imgsz)
        if cfg.enc_dec == "trt":
            need["enc_dec"] = self.enc_dec(cfg.imgsz, cfg.max_classes)
        return need

    def missing(self, cfg) -> list[str]:
        return [k for k, p in self.required(cfg).items() if not (p.is_file() and p.stat().st_size)]

    @contextmanager
    def workspace(self):
        """Scratch folder next to the engines; removed afterwards, success or not."""
        import shutil
        tmp = self.dir / f".build_{os.getpid()}"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        try:
            yield tmp
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def publish(self, built: Path, final: Path, info: dict) -> None:
        """Atomic move into place, then record how it was built."""
        os.replace(built, final)
        manifest = self.dir / "manifest.json"
        data = json.loads(manifest.read_text()) if manifest.exists() else {}
        data[final.name] = {**info, "built_at": datetime.now().isoformat(timespec="seconds")}
        manifest.write_text(json.dumps(data, indent=2))
