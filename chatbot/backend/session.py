import threading
from typing import Any


class Session:
    """In-memory conversation state. Single-user (localhost-only), so we keep
    one global session; if the parent wants to start fresh, /api/reset_session
    clears the history without touching budget state.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._messages: list[dict[str, Any]] = []
        self._role_key: str = "questmaster"

    @property
    def role_key(self) -> str:
        with self._lock:
            return self._role_key

    def set_role(self, role_key: str) -> None:
        with self._lock:
            self._role_key = role_key

    def messages(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(m) for m in self._messages]

    def append(self, message: dict[str, Any]) -> None:
        with self._lock:
            self._messages.append(message)

    def reset(self) -> None:
        with self._lock:
            self._messages = []
