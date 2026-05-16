from .roles import CONTEXT, SAFETY, role_label


def wrap_user_message(text: str, role_key: str = "questmaster") -> str:
    """Pre-request hook: wrap every user message with role/context/safety tags.

    Role is injected here, not in the system prompt, per the user's design.
    """
    return (
        f"[ROLE: {role_label(role_key)}]\n"
        f"[CONTEXT: {CONTEXT}]\n"
        f"[SAFETY: {SAFETY}]\n"
        f"actual: {text}"
    )
