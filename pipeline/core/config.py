"""Single source of truth: .env values, project paths, survey folder naming."""
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = ROOT / ".env"
DATA = ROOT / "data"
CONVERTER = ROOT / "insta360SDK" / "testSDKDemo"


@dataclass(frozen=True)
class Settings:
    api_url: str
    api_key: str
    survey_no: int

    def folder(self, kind: str) -> Path:
        """folder('videos') -> data/videos/survey3 (not created here)."""
        return DATA / kind / f"survey{self.survey_no}"


def rel(path) -> str:
    """Path relative to the project root, for readable logs."""
    try:
        return str(Path(path).resolve().relative_to(ROOT))
    except ValueError:
        return str(path)


def load(survey_no: int | None = None) -> Settings:
    """Read .env fresh. survey_no (if given) overrides SURVEY_NO for this run only."""
    env = {**dotenv_values(ENV_FILE), **os.environ}
    try:
        return Settings(env["API_URL"], env["PROCESSING_API_KEY"],
                        survey_no if survey_no is not None else int(env["SURVEY_NO"]))
    except KeyError as e:
        raise SystemExit(f"Missing {e} in {ENV_FILE}")
