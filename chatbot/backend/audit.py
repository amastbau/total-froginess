import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from .config import settings


class AuditLog:
    """Append-only JSONL log of every turn. Parent-readable record of what happened."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        settings.audit_dir.mkdir(parents=True, exist_ok=True)

    def _path_today(self) -> Path:
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        return settings.audit_dir / f"{day}.jsonl"

    def record(self, entry: dict) -> None:
        entry["ts"] = datetime.now(timezone.utc).isoformat()
        line = json.dumps(entry, default=str) + "\n"
        with self._lock:
            with self._path_today().open("a") as f:
                f.write(line)
