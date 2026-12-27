"""Configuration is resolved once on application startup, never on package import."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Settings:
    directory: Path

    @property
    def warehouse(self) -> Path:
        return self.directory / "warehouse.sqlite3"

    @property
    def state(self) -> Path:
        return self.directory / "state.sqlite3"

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv(ROOT / ".env", override=False)
        return cls((ROOT / (os.getenv("DATAOPS_DATA_DIR") or "var")).resolve())
