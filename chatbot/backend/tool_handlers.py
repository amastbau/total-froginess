"""Sandboxed implementations of the tools defined in tools.py.

Every path is normalized and asserted to stay inside workspace/. Git commands
run with cwd=workspace/. GitHub commands shell out to `gh` with GH_TOKEN from
env — never log the token.
"""

import os
import subprocess
from pathlib import Path

from .config import settings


class ToolError(Exception):
    pass


def _resolve_in_sandbox(rel: str) -> Path:
    """Resolve a relative path inside workspace/ and refuse if it escapes."""
    workspace = settings.workspace_dir.resolve()
    target = (workspace / rel).resolve()
    try:
        target.relative_to(workspace)
    except ValueError:
        raise ToolError(f"path escapes workspace: {rel}")
    return target


def _run(args: list[str], env_extra: dict | None = None) -> str:
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    result = subprocess.run(
        args,
        cwd=settings.workspace_dir,
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    out = (result.stdout or "") + (result.stderr or "")
    if result.returncode != 0:
        raise ToolError(f"command failed ({result.returncode}): {out.strip()}")
    return out.strip()


# ---------- file tools ----------

def read_file(path: str) -> str:
    target = _resolve_in_sandbox(path)
    if not target.exists():
        raise ToolError(f"no such file: {path}")
    if target.is_dir():
        raise ToolError(f"is a directory: {path}")
    return target.read_text()


def list_files(path: str = ".") -> str:
    target = _resolve_in_sandbox(path)
    if not target.exists():
        return f"(empty — {path} does not exist yet)"
    if target.is_file():
        return path
    workspace = settings.workspace_dir.resolve()
    lines = []
    for p in sorted(target.rglob("*")):
        if any(part.startswith(".") for part in p.relative_to(workspace).parts):
            continue
        rel = p.relative_to(workspace)
        kind = "dir " if p.is_dir() else "file"
        lines.append(f"{kind} {rel}")
    return "\n".join(lines) if lines else "(empty)"


def write_file(path: str, content: str) -> str:
    target = _resolve_in_sandbox(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)
    return f"wrote {path} ({len(content)} bytes)"


# ---------- git tools ----------

def git_init() -> str:
    settings.workspace_dir.mkdir(parents=True, exist_ok=True)
    if (settings.workspace_dir / ".git").exists():
        return "already a git repo"
    out = _run(["git", "init", "-b", "main"])
    _run(["git", "config", "user.email", "questmaster@total-froginess.local"])
    _run(["git", "config", "user.name", "Quest Bot"])
    return out


def git_status() -> str:
    return _run(["git", "status", "--short", "--branch"])


def git_log() -> str:
    return _run(["git", "log", "--oneline", "-n", "10"])


def git_diff() -> str:
    return _run(["git", "diff"]) or "(no unstaged changes)"


def git_add(paths: list[str]) -> str:
    for p in paths:
        if p != "." and not p.startswith("./") and p != "-A":
            _resolve_in_sandbox(p)
    _run(["git", "add", *paths])
    return f"staged: {', '.join(paths)}"


def git_commit(message: str) -> str:
    return _run(["git", "commit", "-m", message])


def git_branch(name: str) -> str:
    return _run(["git", "branch", name]) or f"created branch {name}"


def git_checkout(name: str, create: bool = False) -> str:
    args = ["git", "checkout"]
    if create:
        args.append("-b")
    args.append(name)
    return _run(args) or f"on branch {name}"


# ---------- github tools (network, parent-approved per call) ----------

def _gh_env() -> dict:
    if not settings.github_token:
        raise ToolError("GITHUB_TOKEN not configured")
    return {"GH_TOKEN": settings.github_token}


def git_push(remote: str = "origin", set_upstream: bool = True) -> str:
    if not settings.github_token:
        raise ToolError("GITHUB_TOKEN not configured")
    branch = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"])
    args = ["git", "push"]
    if set_upstream:
        args += ["-u", remote, branch]
    else:
        args += [remote, branch]
    return _run(args, env_extra=_gh_env())


def gh_open_pr(title: str, body: str, base: str = "main") -> str:
    return _run(
        ["gh", "pr", "create", "--title", title, "--body", body, "--base", base],
        env_extra=_gh_env(),
    )


def gh_merge_pr(number: int) -> str:
    return _run(
        ["gh", "pr", "merge", str(number), "--squash", "--delete-branch"],
        env_extra=_gh_env(),
    )


HANDLERS = {
    "read_file": read_file,
    "list_files": list_files,
    "write_file": write_file,
    "git_init": git_init,
    "git_status": git_status,
    "git_log": git_log,
    "git_diff": git_diff,
    "git_add": git_add,
    "git_commit": git_commit,
    "git_branch": git_branch,
    "git_checkout": git_checkout,
    "git_push": git_push,
    "gh_open_pr": gh_open_pr,
    "gh_merge_pr": gh_merge_pr,
}


def call_tool(name: str, tool_input: dict) -> tuple[str, bool]:
    """Execute a tool. Returns (result_text, is_error)."""
    handler = HANDLERS.get(name)
    if handler is None:
        return f"unknown tool: {name}", True
    try:
        return handler(**tool_input), False
    except ToolError as e:
        return str(e), True
    except TypeError as e:
        return f"bad arguments for {name}: {e}", True
    except Exception as e:
        return f"unexpected error in {name}: {e}", True
