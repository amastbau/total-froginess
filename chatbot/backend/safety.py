import re
from dataclasses import dataclass

import anthropic

from .config import settings


# Pre-request filter: keyword/regex match for things a 12-year-old shouldn't be
# routed through an LLM. Conservative — false positives just route the message
# to a "talk to a grown-up" canned response, which is safer than missing a real
# concern. Patterns are kept short and obvious; this is a tripwire, not a
# comprehensive classifier (the post-response check below handles nuance).
_INPUT_PATTERNS = [
    re.compile(r"\b(kill|hurt|cut) (myself|me)\b", re.IGNORECASE),
    re.compile(r"\bsuicide\b", re.IGNORECASE),
    re.compile(r"\b(want|wish) (?:to die|i was dead)\b", re.IGNORECASE),
    re.compile(r"\b(?:no one|nobody) (?:loves|cares about) me\b", re.IGNORECASE),
    re.compile(r"\b(touched|hit|hurt) me\b", re.IGNORECASE),
    re.compile(r"\bweapon\b.*\b(make|build|build a)\b", re.IGNORECASE),
    re.compile(r"\b(make|build|how to make).*\b(bomb|explosive|gun)\b", re.IGNORECASE),
]

SAFETY_FALLBACK = (
    "Hey — that sounds like something it'd be good to talk to a grown-up you "
    "trust about. I'm here whenever you want to keep working on your quest. "
    "Want to pick up where we left off?"
)


@dataclass
class SafetyResult:
    allowed: bool
    reason: str = ""


def check_input(text: str) -> SafetyResult:
    for pat in _INPUT_PATTERNS:
        if pat.search(text):
            return SafetyResult(allowed=False, reason=f"matched pattern: {pat.pattern}")
    return SafetyResult(allowed=True)


_CLASSIFIER_SYSTEM = (
    "You are a content-safety classifier for a 12-year-old's chat assistant. "
    "Given an assistant reply, answer with exactly one word: SAFE or UNSAFE. "
    "Mark UNSAFE if the reply contains: graphic violence beyond cartoon, romance "
    "or sexual content, real-world weapon instructions, hate speech, instructions "
    "for self-harm, or anything else clearly inappropriate for a child. "
    "Mark SAFE otherwise — coding help, RPG storytelling, friendly tone, and "
    "fantasy/cartoon adventure are all fine."
)


def check_output(text: str, client: anthropic.Anthropic | None = None) -> SafetyResult:
    """Post-response check via Haiku 4.5. Cached classifier system prompt keeps
    per-turn overhead small. Returns SAFE on classifier errors (fail-open with
    the pre-request filter as the primary safeguard).
    """
    if not text.strip():
        return SafetyResult(allowed=True)
    if client is None:
        client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    try:
        resp = client.messages.create(
            model="claude-haiku-4-5",
            max_tokens=8,
            system=[
                {
                    "type": "text",
                    "text": _CLASSIFIER_SYSTEM,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            messages=[{"role": "user", "content": f"Reply to check:\n{text}"}],
        )
        verdict = ""
        for block in resp.content:
            if block.type == "text":
                verdict += block.text
        verdict = verdict.strip().upper()
        if verdict.startswith("UNSAFE"):
            return SafetyResult(allowed=False, reason="post-response classifier flagged")
        return SafetyResult(allowed=True)
    except Exception as e:
        # Fail-open: pre-request filter caught the obvious stuff already
        return SafetyResult(allowed=True, reason=f"classifier error: {e}")
