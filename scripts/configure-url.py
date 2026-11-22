"""Update only the public HTTPS origin, backing up the private config first."""
import shutil
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

from dotenv import set_key

origin = sys.argv[1].rstrip("/")
parsed = urlparse(origin)
if parsed.scheme != "https" or not parsed.netloc or parsed.path or parsed.query or parsed.fragment or parsed.username:
    raise SystemExit("Expected a public HTTPS origin without path")
config = Path(__file__).resolve().parent.parent / ".env"
shutil.copy2(config, config.with_name(f".env.backup-{time.time_ns()}"))
set_key(config, "PUBLIC_BASE_URL", origin)
print("Public origin updated; private configuration backed up")
