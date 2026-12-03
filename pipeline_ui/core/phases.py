"""Phase registry. Forms in the UI are generated from this. Defaults None = 'pipeline default' (not sent)."""
from dataclasses import dataclass, field, asdict
from typing import Any, List, Optional


@dataclass
class Param:
    name: str
    label: str
    type: str                      # text | int | float | bool | select | multiselect
    default: Any = None
    choices: Optional[List[str]] = None
    min: Optional[float] = None
    max: Optional[float] = None
    help: str = ""


@dataclass
class Phase:
    id: int
    key: str
    label: str
    unit: str                      # recording | segment
    params: List[Param] = field(default_factory=list)
    note: str = ""


PHASES = [
    Phase(0, "convert", "Data Conversion", "recording", note="insv -> mp4"),
    Phase(1, "gps", "Data Gathering", "recording", [
        Param("retries", "Retries", "int", 3, min=0, max=10, help="API retries per video")], note="fetch GPS tracks"),
    Phase(2, "clean", "Data Cleaning", "recording", [
        Param("max_speed", "Max speed (m/s)", "float", 20.0, min=0),
        Param("skip_seconds", "Skip seconds", "float", 2.5, min=0),
        Param("leading_points", "Leading points", "int", 0, min=0),
        Param("fps", "Frame fps", "float", None, min=0, help="empty = original video fps"),
        Param("keep_staging", "Keep staging", "bool", False)], note="clean GPS + map frames"),
    Phase(3, "detect", "Detection (SAM3)", "segment", [
        Param("classes", "Classes", "multiselect", None, choices=[], help="empty = all")], note="annotated frames + json"),
    Phase(4, "webp", "WebP Conversion", "segment", [
        Param("lossless", "Lossless", "bool", True),
        Param("keep_old", "Keep old_<name> folder", "bool", False),
        Param("verify_pixels", "Verify pixels equal", "bool", True)], note="jpg/png -> webp in place"),
    Phase(5, "annotate", "Annotation Review", "segment", note="re-correct annotations in Clean_processed"),
]
BY_ID = {p.id: p for p in PHASES}


def detection_classes(settings):
    try:
        import tomllib
        f = settings.root / "config" / "detection.toml"
        d = tomllib.loads(f.read_text(encoding="utf-8"))
        c = d.get("classes", d.get("detection", {}).get("classes"))
        if isinstance(c, dict):
            return sorted(c.keys())
        if isinstance(c, list):
            return [x if isinstance(x, str) else x.get("name") for x in c if x]
    except Exception:
        pass
    return []


def public(settings):
    out = []
    for p in PHASES:
        d = asdict(p)
        if p.id == 3:
            for prm in d["params"]:
                if prm["name"] == "classes":
                    prm["choices"] = detection_classes(settings)
        out.append(d)
    return out


def validate_params(phase_id, values):
    spec = {x.name: x for x in BY_ID[phase_id].params}
    clean = {}
    for k, v in (values or {}).items():
        if k not in spec:
            raise ValueError(f"Unknown parameter '{k}' for phase {phase_id}")
        if v is None or v == "" or v == []:
            continue
        s = spec[k]
        try:
            if s.type == "int":
                v = int(v)
            elif s.type == "float":
                v = float(v)
            elif s.type == "bool":
                v = v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
            elif s.type == "multiselect":
                v = [str(x) for x in v]
            else:
                v = str(v)
        except (TypeError, ValueError):
            raise ValueError(f"'{s.label}' must be {s.type}")
        if s.type in ("int", "float"):
            if (s.min is not None and v < s.min) or (s.max is not None and v > s.max):
                raise ValueError(f"'{s.label}' out of range")
        if s.type == "select" and v not in (s.choices or []):
            raise ValueError(f"'{s.label}' invalid choice")
        clean[k] = v
    return clean
