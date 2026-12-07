"""Engine settings, read from MLAB_* environment variables (see docs/API_CONTRACTS.md)."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MLAB_", extra="ignore")

    session_token: str = Field(min_length=32, repr=False)
    data_dir: Path
    parent_pid: int | None = None
    watch_stdin: bool = False
    log_level: str = "INFO"

    @field_validator("data_dir")
    @classmethod
    def _absolute_data_dir(cls, value: Path) -> Path:
        if not value.is_absolute():
            raise ValueError("MLAB_DATA_DIR must be an absolute path")
        return value.resolve()

    @field_validator("log_level")
    @classmethod
    def _valid_level(cls, value: str) -> str:
        level = value.upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
            raise ValueError("invalid log level")
        return level

    @property
    def db_path(self) -> Path:
        return self.data_dir / "db" / "musicallab.sqlite3"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def projects_dir(self) -> Path:
        return self.data_dir / "projects"

    @property
    def models_dir(self) -> Path:
        return self.data_dir / "models"

    def ensure_dirs(self) -> None:
        for directory in (
            self.data_dir, self.db_path.parent, self.logs_dir, self.projects_dir, self.models_dir
        ):
            directory.mkdir(parents=True, exist_ok=True)
