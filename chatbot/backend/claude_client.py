"""Anthropic SDK wrapper: streams Opus 4.7 responses, runs the manual tool
loop, emits events for the SSE endpoint.

Why a manual loop instead of the tool runner: we need to gate destructive
tools (git_push, gh_open_pr, gh_merge_pr) on parent approval and surface that
to the UI mid-stream — the runner would auto-execute.
"""

from __future__ import annotations

from typing import Any, AsyncGenerator, Callable

import anthropic

from .config import settings
from .roles import SYSTEM_PROMPT
from .tools import requires_approval, tool_definitions
from .tool_handlers import call_tool


SYSTEM_BLOCKS = [{"type": "text", "text": SYSTEM_PROMPT}]


def make_client() -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=settings.anthropic_api_key)


async def stream_turn(
    client: anthropic.Anthropic,
    messages: list[dict[str, Any]],
    approval_check: Callable[[str], bool],
) -> AsyncGenerator[dict[str, Any], None]:
    """Generator yielding event dicts for the SSE endpoint.

    Event kinds:
      {"kind": "delta", "text": str}
      {"kind": "tool_use_start", "id": str, "name": str, "input": dict}
      {"kind": "tool_use_result", "id": str, "name": str, "content": str, "is_error": bool}
      {"kind": "tool_blocked", "id": str, "name": str, "reason": str}
      {"kind": "turn_usage", "input_tokens": int, "output_tokens": int,
                              "cache_read_tokens": int, "cache_write_tokens": int}
      {"kind": "final_messages", "messages": list}
      {"kind": "error", "message": str}
    """
    tools = tool_definitions(github_enabled=bool(settings.github_token))
    work = list(messages)

    # The loop continues while Claude keeps calling tools. Bound at 8
    # iterations — generous for a chat turn, prevents runaway.
    final_messages = list(work)

    for _ in range(8):
        try:
            with client.messages.stream(
                model=settings.model_id,
                max_tokens=settings.max_tokens,
                thinking={"type": "adaptive"},
                system=SYSTEM_BLOCKS,
                tools=tools,
                messages=work,
            ) as stream:
                for event in stream:
                    if event.type == "content_block_delta":
                        delta = event.delta
                        if delta.type == "text_delta":
                            yield {"kind": "delta", "text": delta.text}

                final = stream.get_final_message()
        except anthropic.APIError as e:
            yield {"kind": "error", "message": f"Claude API error: {e}"}
            return

        usage = final.usage
        yield {
            "kind": "turn_usage",
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cache_read_tokens": getattr(usage, "cache_read_input_tokens", 0) or 0,
            "cache_write_tokens": getattr(usage, "cache_creation_input_tokens", 0) or 0,
        }

        # Append assistant turn (with full content — tool_use blocks must be
        # echoed back so the API can match tool_use_id on the next user turn).
        assistant_content = [_block_to_param(b) for b in final.content]
        work.append({"role": "assistant", "content": assistant_content})
        final_messages = list(work)

        if final.stop_reason != "tool_use":
            yield {"kind": "final_messages", "messages": final_messages}
            return

        # Execute tool calls and build the user-turn tool_result message
        tool_results: list[dict] = []
        for block in final.content:
            if block.type != "tool_use":
                continue
            name = block.name
            tool_input = block.input or {}
            yield {
                "kind": "tool_use_start",
                "id": block.id,
                "name": name,
                "input": tool_input,
            }

            if requires_approval(name) and not approval_check(name):
                msg = f"parent approval required for {name}"
                yield {
                    "kind": "tool_blocked",
                    "id": block.id,
                    "name": name,
                    "reason": msg,
                }
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": (
                            f"tool {name} was blocked: parent must approve via "
                            "the UI before this can run. tell the kid what you "
                            "were about to do and ask him to grab his parent."
                        ),
                        "is_error": True,
                    }
                )
                continue

            content, is_error = call_tool(name, tool_input)
            yield {
                "kind": "tool_use_result",
                "id": block.id,
                "name": name,
                "content": content,
                "is_error": is_error,
            }
            tool_results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": content,
                    "is_error": is_error,
                }
            )

        work.append({"role": "user", "content": tool_results})

    yield {"kind": "error", "message": "tool loop hit iteration cap (8)"}
    yield {"kind": "final_messages", "messages": final_messages}


def _block_to_param(block: Any) -> dict:
    """Convert a response ContentBlock back into the param shape needed to
    echo it on the next request. Thinking blocks preserve their signature."""
    if block.type == "text":
        return {"type": "text", "text": block.text}
    if block.type == "thinking":
        return {
            "type": "thinking",
            "thinking": block.thinking,
            "signature": block.signature,
        }
    if block.type == "redacted_thinking":
        return {"type": "redacted_thinking", "data": block.data}
    if block.type == "tool_use":
        return {
            "type": "tool_use",
            "id": block.id,
            "name": block.name,
            "input": block.input,
        }
    # Unknown block type: pass through as best we can
    return block.model_dump() if hasattr(block, "model_dump") else dict(block)
