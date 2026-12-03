"""Survey number handling. Run alone: python -m pipeline.core.survey"""
from dotenv import dotenv_values, set_key

from .config import ENV_FILE


def bump() -> int:
    """SURVEY_NO + 1, written back to .env. Returns the new number."""
    new = int(dotenv_values(ENV_FILE)["SURVEY_NO"]) + 1
    set_key(ENV_FILE, "SURVEY_NO", str(new), quote_mode="never")
    return new


if __name__ == "__main__":
    print(f"SURVEY_NO -> {bump()}")
