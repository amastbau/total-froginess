import json
import threading
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path

from .config import settings


# Opus 4.7 pricing per shared/models.md: $5.00/M input, $25.00/M output.
# Cache reads bill at ~10% of input price.
PRICE_INPUT_PER_M = 5.00
PRICE_OUTPUT_PER_M = 25.00
PRICE_CACHE_READ_PER_M = 0.50
PRICE_CACHE_WRITE_PER_M = 6.25  # 5-min TTL = 1.25x input


@dataclass
class BudgetState:
    session_usd: float = 0.0
    total_usd: float = 0.0
    session_started_at: str = ""
    awaiting_approval: bool = False
    hard_capped: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def cost_for_turn(
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> float:
    return (
        input_tokens * PRICE_INPUT_PER_M / 1_000_000
        + output_tokens * PRICE_OUTPUT_PER_M / 1_000_000
        + cache_read_tokens * PRICE_CACHE_READ_PER_M / 1_000_000
        + cache_write_tokens * PRICE_CACHE_WRITE_PER_M / 1_000_000
    )


class BudgetTracker:
    """Persists session and total USD spend to audit/budget.json.

    Thread-safe (FastAPI may serve concurrent requests; SSE streams in particular
    may overlap with status polls from the frontend).
    """

    def __init__(self) -> None:
        self._path: Path = settings.audit_dir / "budget.json"
        self._lock = threading.Lock()
        self._state = self._load()

    def _load(self) -> BudgetState:
        if not self._path.exists():
            return BudgetState(session_started_at=_now())
        try:
            data = json.loads(self._path.read_text())
            return BudgetState(**data)
        except (json.JSONDecodeError, TypeError):
            return BudgetState(session_started_at=_now())

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(self._state.to_dict(), indent=2))

    @property
    def state(self) -> BudgetState:
        with self._lock:
            return BudgetState(**self._state.to_dict())

    def can_spend(self) -> tuple[bool, str]:
        """Returns (allowed, reason). Reason is empty when allowed."""
        with self._lock:
            if self._state.hard_capped:
                return False, "total budget exhausted ($100). ask the parent to top up."
            if self._state.awaiting_approval:
                return False, "session budget exceeded. parent approval required."
            return True, ""

    def record_turn(
        self,
        input_tokens: int,
        output_tokens: int,
        cache_read_tokens: int = 0,
        cache_write_tokens: int = 0,
    ) -> tuple[float, BudgetState]:
        """Bill a turn; flips awaiting_approval / hard_capped if thresholds crossed."""
        cost = cost_for_turn(
            input_tokens, output_tokens, cache_read_tokens, cache_write_tokens
        )
        with self._lock:
            self._state.session_usd += cost
            self._state.total_usd += cost
            if self._state.total_usd >= settings.total_budget_usd:
                self._state.hard_capped = True
                self._state.awaiting_approval = True
            elif self._state.session_usd >= settings.session_budget_usd:
                self._state.awaiting_approval = True
            self._save()
            return cost, BudgetState(**self._state.to_dict())

    def approve_next_chunk(self, code: str) -> tuple[bool, str]:
        """Reset session counter on valid approval code. Refuses if hard-capped."""
        with self._lock:
            if self._state.hard_capped:
                return False, "total $100 budget reached. cannot unlock more sessions."
            if code != settings.parent_approval_code:
                return False, "invalid approval code."
            self._state.session_usd = 0.0
            self._state.session_started_at = _now()
            self._state.awaiting_approval = False
            self._save()
            return True, "approved. next $5 chunk unlocked."


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
