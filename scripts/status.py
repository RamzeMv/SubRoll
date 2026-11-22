"""Print operational metadata only, never credentials or transcript text."""
import json
from pathlib import Path

from circlebot.config import Config

config = Config.load()
records = list(config.data_dir.glob("*/metadata.json"))
print(f"Saved records: {len(records)}")
for path in records:
    value = json.loads(path.read_text())
    print(f"Cues: {len(value['segments'])}; language: {value['language']}; player buttons: {len(value.get('replies', []))}")
