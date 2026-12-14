"""Runtime configuration, read from environment variables (see .env.example)."""

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    database_url: str
    data_dir: Path
    hf_token: str | None
    courtlistener_token: str | None
    embed_model: str
    cors_origins: list[str]
    llm_base_url: str | None
    llm_api_key: str | None
    llm_model: str
    retention_days: int


def _load_dotenv() -> None:
    """Read backend/.env into the environment; real environment variables win."""
    path = Path(__file__).resolve().parent.parent / ".env"
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf8").splitlines():
        key, sep, value = line.partition("=")
        key = key.strip()
        if sep and key and not key.startswith("#"):
            os.environ.setdefault(key, value.strip().strip("\"'"))


_load_dotenv()


def get_settings() -> Settings:
    return Settings(
        database_url=os.environ.get("DATABASE_URL", "postgresql://legal:legal@localhost:5432/legal_integrity"),
        data_dir=Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parent.parent / "data")),
        hf_token=os.environ.get("HF_TOKEN") or None,
        courtlistener_token=os.environ.get("COURTLISTENER_TOKEN") or None,
        embed_model=os.environ.get("EMBED_MODEL", "BAAI/bge-small-en-v1.5"),
        cors_origins=[o for o in os.environ.get("CORS_ORIGINS", "http://localhost:3000").split(",") if o],
        llm_base_url=(os.environ.get("LLM_BASE_URL") or "").rstrip("/") or None,
        llm_api_key=os.environ.get("LLM_API_KEY") or None,
        llm_model=os.environ.get("LLM_MODEL") or "openai/gpt-oss-120b",
        retention_days=int(os.environ.get("RETENTION_DAYS") or 7),
    )
