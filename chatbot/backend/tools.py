"""Tool schemas exposed to Claude.

Three risk tiers:
- read-only: auto-approved
- sandbox write: auto-approved (workspace/ only)
- network/destructive: per-call parent approval required
"""

READ_ONLY = {"read_file", "list_files", "git_status", "git_log", "git_diff"}
SANDBOX_WRITE = {
    "write_file",
    "git_init",
    "git_add",
    "git_commit",
    "git_branch",
    "git_checkout",
}
NEEDS_APPROVAL = {"git_push", "gh_open_pr", "gh_merge_pr"}


def tool_definitions(github_enabled: bool) -> list[dict]:
    """Build the tool list sent to Claude. GitHub network tools are dropped
    when there's no GITHUB_TOKEN — keeps the schema deterministic so prompt
    caching works.
    """
    tools: list[dict] = [
        {
            "name": "read_file",
            "description": (
                "Read a file inside the workspace. In-character: opening a scroll."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path inside workspace/",
                    }
                },
                "required": ["path"],
            },
        },
        {
            "name": "list_files",
            "description": "List files in a workspace directory (recursive).",
            "input_schema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path inside workspace/ (default '.')",
                    }
                },
            },
        },
        {
            "name": "write_file",
            "description": (
                "Create or overwrite a file in the workspace. In-character: "
                "inscribing a new spell."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
        {
            "name": "git_init",
            "description": "Initialize a git repo in the workspace if none exists.",
            "input_schema": {"type": "object", "properties": {}},
        },
        {
            "name": "git_status",
            "description": "Show git status of the workspace.",
            "input_schema": {"type": "object", "properties": {}},
        },
        {
            "name": "git_log",
            "description": "Show recent git commits (last 10).",
            "input_schema": {"type": "object", "properties": {}},
        },
        {
            "name": "git_diff",
            "description": "Show unstaged diff in the workspace.",
            "input_schema": {"type": "object", "properties": {}},
        },
        {
            "name": "git_add",
            "description": "Stage files for commit.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "paths": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Paths to stage. Use ['.'] for everything.",
                    }
                },
                "required": ["paths"],
            },
        },
        {
            "name": "git_commit",
            "description": "Create a commit with the staged changes.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "message": {"type": "string"},
                },
                "required": ["message"],
            },
        },
        {
            "name": "git_branch",
            "description": "Create a new branch (does not switch to it).",
            "input_schema": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
        {
            "name": "git_checkout",
            "description": "Switch to a branch (creating it if needed with -b).",
            "input_schema": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "create": {"type": "boolean", "default": False},
                },
                "required": ["name"],
            },
        },
    ]
    if github_enabled:
        tools.extend(
            [
                {
                    "name": "git_push",
                    "description": (
                        "Push the current branch to origin on GitHub. "
                        "Requires parent approval per call."
                    ),
                    "input_schema": {
                        "type": "object",
                        "properties": {
                            "remote": {"type": "string", "default": "origin"},
                            "set_upstream": {"type": "boolean", "default": True},
                        },
                    },
                },
                {
                    "name": "gh_open_pr",
                    "description": (
                        "Open a pull request on GitHub. Requires parent approval per call."
                    ),
                    "input_schema": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "body": {"type": "string"},
                            "base": {"type": "string", "default": "main"},
                        },
                        "required": ["title", "body"],
                    },
                },
                {
                    "name": "gh_merge_pr",
                    "description": (
                        "Merge an open pull request by number. Requires parent approval."
                    ),
                    "input_schema": {
                        "type": "object",
                        "properties": {"number": {"type": "integer"}},
                        "required": ["number"],
                    },
                },
            ]
        )
    # Cache the tool block (stable per session). Place cache_control on the
    # last tool definition — caches tools + system together.
    tools[-1] = {**tools[-1], "cache_control": {"type": "ephemeral"}}
    return tools


def requires_approval(tool_name: str) -> bool:
    return tool_name in NEEDS_APPROVAL
