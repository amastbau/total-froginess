# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repository layout

```
total-froginess/
├── chatbot/        Vibe-coding chatbot sub-component (FastAPI + vanilla JS)
├── LICENSE         MIT
├── README.md       Project name only
└── .gitignore      Python (covers chatbot/)
```

Currently the only sub-component is `chatbot/`. The repo is structured to host more later — keep new sub-components in their own top-level directory.

## chatbot/ — overview

A localhost-only web chatbot for a 12-year-old to vibe-code RPG/quest games with Claude Opus 4.7. The parent is the human in the loop: every $5 of spend and every git push/PR/merge requires parent approval entered in the browser. See `chatbot/README.md` for full setup.

### Load-bearing design decisions (worth knowing before editing)

- **Role is injected via a pre-request hook, NOT the system prompt.** `backend/hooks.py::wrap_user_message` wraps every user message with `[ROLE: ...]\n[CONTEXT: ...]\n[SAFETY: ...]\nactual: <text>`. The system prompt (`backend/roles.py::SYSTEM_PROMPT`) only tells Claude to follow those tags. Don't move role content into the system prompt — the user chose this architecture deliberately so role/safety can be swapped per turn without invalidating prompt cache.
- **Tool definitions are cached** via `cache_control: {"type": "ephemeral"}` on the last tool block in `backend/tools.py::tool_definitions`. Render order is `tools` → `system` → `messages`, so this caches both tools and system together. Every turn after the first should show non-zero `cache_read_input_tokens` in `audit/<date>.jsonl`. Adding/removing/reordering tools invalidates this — if you add a tool, that's expected and one-time.
- **Manual tool loop, not the SDK tool runner.** `backend/claude_client.py::stream_turn` does the loop manually because `git_push`, `gh_open_pr`, `gh_merge_pr` need per-call parent approval surfaced mid-stream (UI pops a modal). The runner would auto-execute. Don't switch to it without solving that.
- **Opus 4.7 specifics** (see `shared/model-migration.md` in the `claude-api` skill if available): NO `temperature`/`top_p`/`top_k` (returns 400), NO `budget_tokens` (use `thinking: {"type": "adaptive"}`), thinking text is omitted by default (we don't display it, so we leave the default). Pricing: $5/M input, $25/M output, ~$0.50/M cache read.
- **Budgets persist** in `audit/budget.json` (session + total USD). Session resets when parent enters approval code; total never resets — at $100, approval is refused.
- **Workspace is sandboxed.** `backend/tool_handlers.py::_resolve_in_sandbox` rejects any path that escapes `chatbot/workspace/`. Git commits run with `cwd=workspace/`. The bot must `git_init` on first use; consider doing this in setup if the UX warrants.
- **Safety is three layers.** Pre-request keyword filter (`safety.py::check_input`, fail-closed → canned response), post-response Haiku 4.5 classifier (`safety.py::check_output`, fail-open with the pre-filter as primary), per-turn audit log. Filter patterns are intentionally conservative; tune in `_INPUT_PATTERNS`.

### Commands

All commands run from `chatbot/` with [`uv`](https://docs.astral.sh/uv/).

```bash
uv sync                                              # install deps
uv run uvicorn backend.app:app --reload              # dev server (localhost:8000)
uv run uvicorn backend.app:app --host 127.0.0.1 --port 8000   # production-ish
tail -f audit/$(date +%F).jsonl                       # watch turns live
cat audit/budget.json                                 # current spend state
```

There are no tests yet. The user's verification plan (from the approved plan) is end-to-end: send a message, observe SSE streaming + cache hits in audit log + budget ticking up. To trigger the budget halt for testing, temporarily set `SESSION_BUDGET_USD=0.05` in `.env`.

### When adding a tool

1. Add the schema to `backend/tools.py::tool_definitions` (and the right risk set — `READ_ONLY`, `SANDBOX_WRITE`, or `NEEDS_APPROVAL`).
2. Add the handler to `backend/tool_handlers.py::HANDLERS`.
3. If it touches the filesystem, route paths through `_resolve_in_sandbox`.
4. If it's destructive/network, add to `NEEDS_APPROVAL` — the UI's approval-modal flow handles the rest automatically.

### Files NOT to commit

`audit/*.jsonl`, `audit/budget.json`, `workspace/` (anything except `.gitkeep`), and `.env` are gitignored in `chatbot/.gitignore`. The audit log contains every message the kid sent — keep it local.
