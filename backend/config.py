"""Application configuration for ReelVault."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

VALID_THINKING_LEVELS: tuple[str, ...] = ("low", "medium", "high", "xhigh")
DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen"
DEFAULT_THINKING_LEVEL = "high"


def normalize_thinking_level(raw: str | None, *, default: str = DEFAULT_THINKING_LEVEL) -> str:
    """Validate and normalize Gemini 4 Hydrogen thinking_level (low, medium, high, xhigh)."""
    val = (raw or "").strip().lower()
    if not val:
        return default
    if val not in VALID_THINKING_LEVELS:
        raise ValueError(
            f"Unsupported thinking_level '{raw}'. Supported levels for Gemini 4 Hydrogen: {', '.join(VALID_THINKING_LEVELS)}."
        )
    return val


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    project_root: Path = PROJECT_ROOT
    data_dir: Path = Path(os.getenv("REELVAULT_DATA_DIR", str(PROJECT_ROOT / "data")))
    frontend_dir: Path = PROJECT_ROOT / "frontend"
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_model: str = os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
    gemini_thinking_level: str = DEFAULT_THINKING_LEVEL
    gemini_embed_model: str = os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001").strip()
    embed_dimensions: int = int(os.getenv("REELVAULT_EMBED_DIM", "768"))
    vault_access_token: str = os.getenv("VAULT_ACCESS_TOKEN", "").strip()
    keep_video_files: bool = _env_bool("KEEP_VIDEO_FILES", False)
    auto_seed_demo: bool = _env_bool("AUTO_SEED_DEMO", True)
    cookies_file: str = os.getenv("INSTAGRAM_COOKIES_FILE", "").strip()
    max_concurrent_jobs: int = max(1, int(os.getenv("MAX_CONCURRENT_JOBS", "2")))
    host: str = os.getenv("REELVAULT_HOST", "0.0.0.0")
    port: int = int(os.getenv("REELVAULT_PORT", "8000"))

    def __post_init__(self) -> None:
        normalized = normalize_thinking_level(self.gemini_thinking_level)
        object.__setattr__(self, "gemini_thinking_level", normalized)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "reelvault.db"

    @property
    def thumbs_dir(self) -> Path:
        return self.data_dir / "thumbs"

    @property
    def videos_dir(self) -> Path:
        return self.data_dir / "videos"

    @property
    def resolved_cookies_path(self) -> Path | None:
        if self.cookies_file:
            p = Path(self.cookies_file)
            if p.exists():
                return p
        default_cookies = self.data_dir / "cookies.txt"
        return default_cookies if default_cookies.exists() else None

    @property
    def has_gemini(self) -> bool:
        return bool(self.gemini_api_key)

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.thumbs_dir.mkdir(parents=True, exist_ok=True)
        self.videos_dir.mkdir(parents=True, exist_ok=True)


def get_settings() -> Settings:
    """Build settings reflecting current environment variables."""
    return Settings(
        data_dir=Path(os.getenv("REELVAULT_DATA_DIR", str(PROJECT_ROOT / "data"))),
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL,
        gemini_thinking_level=normalize_thinking_level(os.getenv("GEMINI_THINKING_LEVEL", DEFAULT_THINKING_LEVEL)),
        gemini_embed_model=os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001").strip(),
        embed_dimensions=int(os.getenv("REELVAULT_EMBED_DIM", "768")),
        vault_access_token=os.getenv("VAULT_ACCESS_TOKEN", "").strip(),
        keep_video_files=_env_bool("KEEP_VIDEO_FILES", False),
        auto_seed_demo=_env_bool("AUTO_SEED_DEMO", True),
        cookies_file=os.getenv("INSTAGRAM_COOKIES_FILE", "").strip(),
        max_concurrent_jobs=max(1, int(os.getenv("MAX_CONCURRENT_JOBS", "2"))),
        host=os.getenv("REELVAULT_HOST", "0.0.0.0"),
        port=int(os.getenv("REELVAULT_PORT", "8000")),
    )
