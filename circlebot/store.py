import json
import shutil
import time
import uuid
from pathlib import Path


class Store:
    def __init__(self, root: Path, retention_hours: float):
        self.root = root
        self.ttl = retention_hours * 3600
        root.mkdir(parents=True, exist_ok=True)

    def directory(self, media_id: str) -> Path:
        if str(uuid.UUID(media_id)) != media_id:
            raise ValueError("Invalid media ID")
        return self.root / media_id

    def create(self) -> tuple[str, Path]:
        media_id = str(uuid.uuid4())
        folder = self.directory(media_id)
        folder.mkdir()
        return media_id, folder

    def save(self, media_id: str, *, owner: int, segments: list[dict], language: str):
        folder = self.directory(media_id)
        value = dict(owner=owner, segments=segments, language=language, created=time.time())
        temp = folder / "metadata.tmp"
        temp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        temp.replace(folder / "metadata.json")

    def get(self, media_id: str) -> dict | None:
        try:
            folder = self.directory(media_id)
            value = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
            if value["created"] + self.ttl < time.time() or not (folder / "video.mp4").is_file():
                return None
            return value
        except (ValueError, OSError, KeyError):
            return None

    def delete(self, media_id: str):
        shutil.rmtree(self.directory(media_id), ignore_errors=True)

    def remember_reply(self, media_id: str, chat_id: int, message_id: int):
        value = self.get(media_id)
        if value is None:
            return
        reply = dict(chat_id=chat_id, message_id=message_id)
        replies = value.setdefault("replies", [])
        if reply not in replies:
            replies.append(reply)
        value["replies"] = replies[-10:]
        folder = self.directory(media_id)
        temp = folder / "metadata.tmp"
        temp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        temp.replace(folder / "metadata.json")

    def cleanup(self):
        for folder in self.root.iterdir():
            if not folder.is_dir():
                continue
            try:
                self.directory(folder.name)
                metadata = folder / "metadata.json"
                # Active/new jobs have a one-hour grace period.
                expired = (time.time() - folder.stat().st_mtime > 3600) if not metadata.exists() else (
                    time.time() - json.loads(metadata.read_text())["created"] > self.ttl
                )
                if expired:
                    self.delete(folder.name)
            except (ValueError, OSError, KeyError):
                continue
