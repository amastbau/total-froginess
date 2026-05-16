"""FastAPI app: SSE chat, approval, status, reset, static frontend.

Per the plan: localhost-only, single user. The frontend hits /api/chat with
the next user message; the response is an SSE stream that ends with `done`
(or `error`). UI state (budget banner, approval modal, tool cards) is driven
entirely off the stream.
"""

from __future__ import annotations

import asyncio
import json
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from .audit import AuditLog
from .budget import BudgetTracker
from .claude_client import make_client, stream_turn
from .config import settings
from .hooks import wrap_user_message
from .roles import ROLES
from .safety import SAFETY_FALLBACK, check_input, check_output
from .session import Session


app = FastAPI(title="Total Froginess Chatbot")


class AccessGate(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        token = settings.access_token
        if not token:
            return await call_next(request)
        path = request.url.path
        if not path.startswith("/api") or path == "/api/login":
            return await call_next(request)
        got = request.cookies.get("access_token") or request.headers.get(
            "authorization", ""
        ).removeprefix("Bearer ").strip()
        if got != token:
            return JSONResponse(status_code=401, content={"detail": "unauthorized"})
        return await call_next(request)


app.add_middleware(AccessGate)

budget = BudgetTracker()
session = Session()
audit = AuditLog()
claude = make_client()

# Per-call approvals: parent enters the code in the UI; the tool runs once,
# then the approval is consumed. We track which tool name(s) are currently
# "armed" for execution.
_armed_tools: set[str] = set()
_armed_lock = asyncio.Lock()


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    role: str = "questmaster"


class ApproveRequest(BaseModel):
    code: str
    purpose: str = Field(description="'budget' | 'tool:<name>'")


@app.post("/api/login")
async def login(request: Request) -> JSONResponse:
    body = await request.json()
    token = body.get("token", "")
    if not settings.access_token or token == settings.access_token:
        resp = JSONResponse({"ok": True})
        resp.set_cookie("access_token", token, httponly=True, samesite="strict")
        return resp
    raise HTTPException(status_code=403, detail="wrong password")


@app.get("/api/status")
def status() -> dict:
    state = budget.state
    return {
        "session_usd": round(state.session_usd, 4),
        "total_usd": round(state.total_usd, 4),
        "session_budget_usd": settings.session_budget_usd,
        "total_budget_usd": settings.total_budget_usd,
        "awaiting_approval": state.awaiting_approval,
        "hard_capped": state.hard_capped,
        "role": session.role_key,
        "available_roles": list(ROLES.keys()),
        "github_enabled": bool(settings.github_token),
        "armed_tools": sorted(_armed_tools),
    }


@app.post("/api/approve")
async def approve(req: ApproveRequest) -> dict:
    if req.purpose == "budget":
        ok, msg = budget.approve_next_chunk(req.code)
        if not ok:
            raise HTTPException(status_code=403, detail=msg)
        audit.record({"event": "budget_approved"})
        return {"ok": True, "message": msg}

    if req.purpose.startswith("tool:"):
        tool_name = req.purpose.split(":", 1)[1]
        if req.code != settings.parent_approval_code:
            raise HTTPException(status_code=403, detail="invalid approval code")
        async with _armed_lock:
            _armed_tools.add(tool_name)
        audit.record({"event": "tool_armed", "tool": tool_name})
        return {"ok": True, "message": f"{tool_name} armed for one use"}

    raise HTTPException(status_code=400, detail="unknown purpose")


@app.post("/api/reset_session")
def reset_session() -> dict:
    session.reset()
    audit.record({"event": "conversation_reset"})
    return {"ok": True}


@app.post("/api/chat")
async def chat(req: ChatRequest, request: Request) -> EventSourceResponse:
    # Pre-flight gates
    can, why = budget.can_spend()
    if not can:
        return EventSourceResponse(_single_error_stream(why), ping=15)

    input_check = check_input(req.message)
    if not input_check.allowed:
        audit.record(
            {
                "event": "safety_block_input",
                "reason": input_check.reason,
                "raw_message": req.message,
            }
        )
        return EventSourceResponse(_safety_block_stream(SAFETY_FALLBACK), ping=15)

    if req.role in ROLES:
        session.set_role(req.role)

    wrapped = wrap_user_message(req.message, session.role_key)
    session.append({"role": "user", "content": wrapped})

    async def event_stream() -> AsyncIterator[dict]:
        accumulated_text: list[str] = []
        tool_calls: list[dict] = []
        final_messages: list[dict] | None = None

        def approval_check(tool_name: str) -> bool:
            # Synchronous check — generator runs inside async, but the set
            # is only mutated under _armed_lock which is short-held.
            if tool_name in _armed_tools:
                _armed_tools.discard(tool_name)
                return True
            return False

        try:
            async for ev in stream_turn(claude, session.messages(), approval_check):
                kind = ev["kind"]
                if kind == "delta":
                    accumulated_text.append(ev["text"])
                    yield {"event": "delta", "data": json.dumps({"text": ev["text"]})}
                elif kind == "tool_use_start":
                    tool_calls.append(
                        {"id": ev["id"], "name": ev["name"], "input": ev["input"]}
                    )
                    yield {
                        "event": "tool_use_start",
                        "data": json.dumps(
                            {
                                "id": ev["id"],
                                "name": ev["name"],
                                "input": ev["input"],
                            }
                        ),
                    }
                elif kind == "tool_use_result":
                    yield {
                        "event": "tool_use_result",
                        "data": json.dumps(
                            {
                                "id": ev["id"],
                                "name": ev["name"],
                                "content": _trim(ev["content"]),
                                "is_error": ev["is_error"],
                            }
                        ),
                    }
                elif kind == "tool_blocked":
                    yield {
                        "event": "tool_blocked",
                        "data": json.dumps(
                            {
                                "id": ev["id"],
                                "name": ev["name"],
                                "reason": ev["reason"],
                            }
                        ),
                    }
                elif kind == "turn_usage":
                    cost, state = budget.record_turn(
                        ev["input_tokens"],
                        ev["output_tokens"],
                        ev["cache_read_tokens"],
                        ev["cache_write_tokens"],
                    )
                    yield {
                        "event": "turn_usage",
                        "data": json.dumps(
                            {
                                "cost_usd": round(cost, 4),
                                "session_usd": round(state.session_usd, 4),
                                "total_usd": round(state.total_usd, 4),
                                **{k: ev[k] for k in (
                                    "input_tokens",
                                    "output_tokens",
                                    "cache_read_tokens",
                                    "cache_write_tokens",
                                )},
                            }
                        ),
                    }
                    if state.awaiting_approval:
                        yield {
                            "event": "budget_halt",
                            "data": json.dumps(
                                {
                                    "hard_capped": state.hard_capped,
                                    "session_usd": round(state.session_usd, 4),
                                    "total_usd": round(state.total_usd, 4),
                                }
                            ),
                        }
                elif kind == "final_messages":
                    final_messages = ev["messages"]
                elif kind == "error":
                    yield {
                        "event": "error",
                        "data": json.dumps({"message": ev["message"]}),
                    }
        except Exception as e:
            yield {"event": "error", "data": json.dumps({"message": str(e)})}
            audit.record({"event": "stream_exception", "error": str(e)})
            return

        full_reply = "".join(accumulated_text)
        output_check = check_output(full_reply, claude)
        if not output_check.allowed:
            audit.record(
                {
                    "event": "safety_block_output",
                    "reason": output_check.reason,
                    "raw_reply": full_reply,
                }
            )
            yield {
                "event": "safety_block",
                "data": json.dumps({"replacement": SAFETY_FALLBACK}),
            }

        if final_messages is not None:
            # Replace session history with the loop's final view so tool_use /
            # tool_result rounds are preserved for the next turn
            session.reset()
            for m in final_messages:
                session.append(m)

        audit.record(
            {
                "event": "turn",
                "role_key": session.role_key,
                "user_message": req.message,
                "wrapped_message": wrapped,
                "reply_text": full_reply,
                "tool_calls": tool_calls,
                "safety_input": input_check.reason,
                "safety_output": output_check.reason if not output_check.allowed else "",
            }
        )

        yield {"event": "done", "data": "{}"}

    return EventSourceResponse(event_stream(), ping=15)


async def _single_error_stream(message: str) -> AsyncIterator[dict]:
    yield {"event": "error", "data": json.dumps({"message": message})}
    yield {"event": "done", "data": "{}"}


async def _safety_block_stream(replacement: str) -> AsyncIterator[dict]:
    yield {"event": "safety_block", "data": json.dumps({"replacement": replacement})}
    yield {"event": "done", "data": "{}"}


def _trim(s: str, limit: int = 800) -> str:
    return s if len(s) <= limit else s[:limit] + f"\n... [+{len(s) - limit} chars]"


# Frontend last so /api routes win
app.mount("/", StaticFiles(directory=str(settings.frontend_dir), html=True), name="frontend")
