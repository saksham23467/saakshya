from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[2]
_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"  # backend/.env, whatever the cwd


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SAAKSHYA_", env_file=_ENV_FILE, env_file_encoding="utf-8", extra="ignore",
        populate_by_name=True,
    )

    repo_root: Path = _DEFAULT_REPO_ROOT
    config_dir: Path
    data_dir: Path
    storage_dir: Path
    db_url: str
    tesseract_cmd: str | None = None
    tessdata_dir: Path | None = None
    gemini_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("SAAKSHYA_GEMINI_API_KEY", "GEMINI_API_KEY")
    )
    llm_provider: str = "ollama"
    ollama_model: str = "qwen2.5:7b"
    ollama_host: str = "http://127.0.0.1:11434"
    gemini_model: str = "gemini-2.5-flash"
    bedrock_region: str = "ap-south-1"  # SAAKSHYA_BEDROCK_REGION
    bedrock_model: str = "qwen.qwen3-32b-v1:0"  # SAAKSHYA_BEDROCK_MODEL
    replay_dir: Path
    replay_private_dir: Path  # sensitive recordings; gitignored, never next to replay_dir
    replay_source: str = "ollama"  # provider a "replay" provider impersonates
    replay_mode: Literal["off", "record", "replay"] = "off"
    render_provider: str = "replay"  # the narrative provider of an API regenerate
    jwt_secret: SecretStr | None = None
    dev: bool = False  # SAAKSHYA_DEV=1 allows the dev JWT secret
    jwt_ttl_minutes: int = 480
    borrowings_v2: bool = False  # SAAKSHYA_BORROWINGS_V2=1 turns on the table-bound borrowings reader
    full_rhp_chunk_scan: bool = False  # SAAKSHYA_FULL_RHP_CHUNK_SCAN=1 scans entire RHP in overlapping chunks
    chunk_size: int = 5  # 4..10 pages per RHP chunk
    chunk_overlap: int = 1
    chunk_workers: int = 4  # 3..4 threads, bounded for 2 GB RAM
    chat_provider: str = "bedrock"  # SAAKSHYA_CHAT_PROVIDER: "bedrock" (only paid option) or "fake"
    chat_max_cost_usd: str = "0.02"  # SAAKSHYA_CHAT_MAX_COST_USD: per-question worst-case cap
    chat_max_output_tokens: int = 700  # SAAKSHYA_CHAT_MAX_OUTPUT_TOKENS
    exhaustive_search: bool = False  # SAAKSHYA_EXHAUSTIVE_SEARCH=1 runs full-doc pass 2 + records dispositions

    @field_validator("jwt_secret", mode="before")
    @classmethod
    def _blank_secret_is_unset(cls, v: Any) -> Any:
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        return v

    @model_validator(mode="before")
    @classmethod
    def _derive_paths(cls, values: Any) -> Any:
        if not isinstance(values, dict):
            return values
        values = dict(values)
        root = Path(values.get("repo_root") or _DEFAULT_REPO_ROOT)
        values.setdefault("config_dir", root / "config")
        values.setdefault("data_dir", root / "data")
        values.setdefault("storage_dir", root / "storage")
        values.setdefault("replay_dir", root / "data" / "replay")
        values.setdefault("replay_private_dir", root / "data" / "replay_private")
        if values.get("db_url") is None:
            storage = Path(values["storage_dir"])
            values["db_url"] = f"sqlite:///{(storage / 'saakshya.db').as_posix()}"
        return values

    def storage_rel(self, path: Path) -> str:
        """Path under storage_dir as stored in the DB: relative, posix separators."""
        return path.relative_to(self.storage_dir).as_posix()

    def storage_abs(self, stored: str) -> Path:
        """Resolve a stored path (relative to storage_dir; legacy absolute paths pass through)."""
        return self.storage_dir / stored


@lru_cache
def get_settings() -> Settings:
    return Settings()
