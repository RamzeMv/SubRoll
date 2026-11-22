import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    token: str
    public_url: str
    data_dir: Path
    retention_hours: float
    model: str
    language: str | None
    threads: int
    allowed_users: frozenset[int]
    host: str = "127.0.0.1"
    port: int = 8080
    dev_tunnel: bool = False
    output_mode: str = "video_note"

    @classmethod
    def load(cls):
        load_dotenv()
        token = os.environ.get("BOT_TOKEN", "")
        if not token or ":" not in token:
            raise ValueError("Укажите BOT_TOKEN в .env")
        url = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
        parsed = urlparse(url)
        if url and (parsed.scheme != "https" or not parsed.netloc or parsed.query or parsed.fragment or parsed.path or parsed.username):
            raise ValueError("PUBLIC_BASE_URL должен быть HTTPS origin без пути")
        retention = float(os.environ.get("RETENTION_HOURS", "24"))
        if retention <= 0:
            raise ValueError("RETENTION_HOURS должен быть положительным")
        output_mode = os.environ.get("OUTPUT_MODE", "video_note")
        if output_mode not in {"video_note", "mini_app"}:
            raise ValueError("OUTPUT_MODE: video_note или mini_app")
        return cls(
            token, url, Path(os.environ.get("DATA_DIR", "data")), retention,
            os.environ.get("WHISPER_MODEL", "small"),
            None if os.environ.get("WHISPER_LANGUAGE", "auto") == "auto" else os.environ["WHISPER_LANGUAGE"],
            int(os.environ.get("WHISPER_THREADS", "4")),
            frozenset(int(v.strip()) for v in os.environ.get("ALLOWED_USER_IDS", "").split(",") if v.strip()),
            os.environ.get("HOST", "127.0.0.1"), int(os.environ.get("PORT", "8080")),
            os.environ.get("DEV_TUNNEL", "").lower() == "localhost.run",
            output_mode,
        )
