# chatbot/

A localhost-only web chatbot for vibe-coding RPG/quest games with a 12-year-old. The bot plays a dual persona (questmaster + coding mentor), can edit files and run git/GitHub on a sandbox repo, and streams replies into a browser. Parent is the human in the loop: every $5 of spend requires parent approval, every push/PR/merge requires parent approval.

## Setup

Requires Python 3.11+ and [`uv`](https://docs.astral.sh/uv/).

```bash
cd chatbot
cp .env.example .env
# edit .env — at minimum set ANTHROPIC_API_KEY and PARENT_APPROVAL_CODE
uv sync
uv run uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000` in a browser.

### Environment variables

| Variable | Required | Notes |
|---|---|---|
| `ANTHROPIC_API_KEY` | yes | From `console.anthropic.com`. |
| `PARENT_APPROVAL_CODE` | yes | Any secret string. You'll type this in the browser whenever the bot crosses $5/session or wants to push/PR/merge. |
| `GITHUB_TOKEN` | no | Fine-grained PAT scoped to your son's repo (`contents: write`, `pull_requests: write`). Omit to disable push/PR/merge tools entirely. |
| `SESSION_BUDGET_USD` | no | Default 5.00. |
| `TOTAL_BUDGET_USD` | no | Default 100.00. Hard cap — even approval can't extend past it. |
| `MODEL_ID` | no | Default `claude-opus-4-7`. |
| `MAX_TOKENS` | no | Default 1024 per reply. |

### Workspace + audit

- `workspace/` is the bot's sandbox. All `read_file` / `write_file` / `git_*` calls are scoped to this directory. On first use, ask the bot to `git_init` so commits work. Gitignored.
- `audit/<YYYY-MM-DD>.jsonl` is the audit log — every turn (wrapped user message, full reply, tool calls, cost, safety flags). `tail -f audit/$(date +%F).jsonl` to watch live. Gitignored.
- `audit/budget.json` persists session + total spend across server restarts.

## How it works

- **Role injection via hook, not system prompt.** Every user message is wrapped by `backend/hooks.py` with `[ROLE: ...]\n[CONTEXT: ...]\n[SAFETY: ...]\nactual: <message>` before going to Claude. The system prompt just says "follow the tags". Roles: `questmaster` (default — story + coding), `coding-mentor` (plain teaching), `story-time` (pure roleplay).
- **Streaming.** `POST /api/chat` returns SSE. Events: `delta`, `tool_use_start`, `tool_use_result`, `tool_blocked`, `turn_usage`, `budget_halt`, `safety_block`, `error`, `done`.
- **Budget.** Opus 4.7 pricing math in `backend/budget.py`. After each turn, session $ and total $ tick up. At $5/session, input locks and the parent approval modal appears. At $100 total, hard stop (approval refused).
- **Tools.** Read-only and sandbox-write tools (read_file, write_file, git_status/add/commit/branch/checkout) auto-execute. `git_push`, `gh_open_pr`, `gh_merge_pr` need per-call parent approval — the UI pops an approval modal mid-stream.
- **Safety, three layers.** Pre-request keyword filter (`backend/safety.py`) short-circuits worrying inputs to a "talk to a grown-up" canned reply. Post-response Haiku 4.5 classifier checks the full reply before it's locked in. Every turn is logged for parent review.
- **Prompt caching.** Tool definitions are cached on the last tool block, so each turn after the first reads the prefix at ~10% of input price. Verify via `cache_read_tokens` in the audit log.

## Sending it to your son

1. Run the server on your machine or his (your choice; localhost-only either way).
2. Send him `http://127.0.0.1:8000`.
3. When he hits a $5 wall or wants to push, the UI tells him to grab you. You type the approval code.
4. Periodically read `audit/<date>.jsonl` to see what he's up to.

## Layout

```
chatbot/
├── backend/
│   ├── app.py             FastAPI app, SSE endpoint
│   ├── config.py          pydantic-settings
│   ├── hooks.py           PRE-REQUEST ROLE WRAPPER
│   ├── roles.py           personas + safety baseline + minimal system prompt
│   ├── budget.py          USD accounting, approval gate
│   ├── safety.py          pre-request filter + post-response classifier
│   ├── audit.py           JSONL audit log
│   ├── session.py         in-memory conversation state
│   ├── tools.py           tool JSON schemas
│   ├── tool_handlers.py   sandboxed implementations (file/git/gh)
│   └── claude_client.py   Anthropic streaming + tool loop
├── frontend/
│   ├── index.html         single-page chat UI
│   ├── app.js             SSE client, budget banner, approval modal
│   └── styles.css         questmaster theme
├── workspace/             bot's sandbox (gitignored)
├── audit/                 turn logs + budget state (gitignored)
├── pyproject.toml
└── .env.example
```
