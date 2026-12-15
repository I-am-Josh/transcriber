"""ClaudeBot's PreToolUse hook: `python claudebot_hook.py` with Claude Code's hook JSON on stdin.

Checks Edit, Write, NotebookEdit and `git commit` calls with claudebot_guard; prints a deny
decision, or nothing to allow. Remembers per session which repos it has checkpointed in
~/.claudebot/<session_id>.json.
"""
import json
import os
import re
import shlex
import sys
import time
from pathlib import Path

import claudebot_guard as guard

COMMIT = re.compile(r"^\s*(?:cd\s+(?P<dir>\"[^\"]*\"|'[^']*'|\S+)\s*&&\s*)?git\s+commit\b")


def target(tool: str, tool_input: dict, cwd: Path) -> Path | None:
    """The file or repo the call changes, or None when the guard has nothing to check."""
    if tool in guard.FILE_TOOLS:
        raw = tool_input.get("file_path") or tool_input.get("notebook_path")
    elif tool == "Bash":
        match = COMMIT.match(tool_input.get("command", ""))
        if not match:
            return None
        raw = shlex.split(match["dir"])[0] if match["dir"] else str(cwd)
    else:
        return None
    if not raw:
        return None
    return (cwd / Path(os.path.expanduser(raw))).resolve()


def deny(reason: str) -> str:
    return json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": f"ClaudeBot guard: {reason}",
    }})


def main(stdin_text: str, home: Path | None = None, now: float | None = None) -> str:
    """The hook's stdout: a deny decision, or "" to let the call through."""
    try:
        event = json.loads(stdin_text)
        home = home or Path.home()
        tool = event.get("tool_name", "")
        path = target(tool, event.get("tool_input") or {}, Path(event.get("cwd") or os.getcwd()))
        if path is None:
            return ""
        state_file = home / ".claudebot" / f"{event.get('session_id', 'unknown')}.json"
        state = json.loads(state_file.read_text()) if state_file.exists() else {}
        allowed, reason = guard.check(path, tool, state, time.time() if now is None else now, home)
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps(state))
        return "" if allowed else deny(reason)
    except Exception as error:  # a crashing hook would let the call through
        return deny(f"the check failed ({error!r})")


if __name__ == "__main__":
    output = main(sys.stdin.read())
    if output:
        print(output)
