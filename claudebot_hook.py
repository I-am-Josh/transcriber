"""ClaudeBot's PreToolUse hook: `python claudebot_hook.py` with Claude Code's hook JSON on stdin.

Checks Edit, Write and NotebookEdit calls with claudebot_guard. A Bash command that mentions git
must be only `cd <path>`, `git status/diff/log/show`, `git add` and `git commit`, joined with &&
or ; (anything else is refused), and its adds and commits are checked with claudebot_guard. Prints a deny decision, or nothing to allow. Remembers per
session which repos it has checkpointed and which files it created in
~/.claudebot/<session_id>.json. Fails closed: whatever goes wrong denies the call.
"""
import json
import os
import re
import shlex
import sys
import time
from pathlib import Path

try:
    import claudebot_guard as guard
except Exception as error:  # a hook that exits 1 would let the call through; see the bottom
    guard = None
    GUARD_IMPORT_ERROR = error

GIT_WORD = re.compile(r"\bgit\b")
# Claude's usual commit message: -m "$(cat <<'EOF' … EOF\n)". Its text is never shell syntax here.
COMMIT_MESSAGE = re.compile(r'-m\s+"\$\(cat\s+<<-?\s*\'(\w+)\'\n.*?\n\s*\1\s*\n\s*\)"', re.DOTALL)
MESSAGE = "__claudebot_commit_message__"
REDIRECTS = re.compile(r"\s*(?:2>&1|&>\s*/dev/null|[12]?>\s*/dev/null)(?=\s|;|&&|$)")
READ_ONLY = ("status", "diff", "log", "show")
COMMIT_REFUSED = ("--no-verify", "--amend")


class Unclear(Exception):
    """The command isn't one of the plain git commands the guard understands."""


def _segments(command: str) -> list[str]:
    """Splits on unquoted &&, ; and newlines; refuses every other piece of shell syntax."""
    segments, current, quote, i = [], [], None, 0
    while i < len(command):
        ch = command[i]
        if quote == "'":
            quote = None if ch == "'" else quote
        elif ch in "$`":
            raise Unclear(f"`{ch}` expansion")
        elif ch == "\\":
            raise Unclear("a backslash")
        elif quote == '"':
            quote = None if ch == '"' else quote
        elif ch in "'\"":
            quote = ch
        elif command.startswith("&&", i) or ch in ";\n":
            segments.append("".join(current))
            current = []
            i += 2 if ch == "&" else 1
            continue
        elif ch in "|&()<>{}":
            raise Unclear(f"`{ch}`")
        current.append(ch)
        i += 1
    if quote:
        raise Unclear("an unclosed quote")
    return [s for s in segments + ["".join(current)] if s.strip()]


def _folder(base: Path, raw: str) -> Path:
    return (base / Path(raw).expanduser()).resolve()


def git_calls(command: str, cwd: Path) -> list[tuple[str, Path, list[str]]]:
    """The `git add`/`git commit` calls in a Bash command that mentions git: (subcommand, folder,
    args). Raises Unclear unless every part is `cd <path>`, a read-only git command, a plain
    `git add` or a `git commit`."""
    if not GIT_WORD.search(command):
        return []
    if MESSAGE in command:
        raise Unclear("the guard's own placeholder")
    text = REDIRECTS.sub("", COMMIT_MESSAGE.sub(f"-m {MESSAGE}", command.replace("\\\n", " ")))
    calls, folder = [], cwd
    for segment in _segments(text):
        words = shlex.split(segment)
        if words[0] == "cd":
            if len(words) != 2 or words[1].startswith("-"):
                raise Unclear("a `cd` that isn't `cd <path>`")
            folder = _folder(folder, words[1])
            continue
        if words[0] != "git":
            raise Unclear(f"`{words[0]}` alongside git")
        repo, i = folder, 1
        while i + 1 < len(words) and words[i] == "-C":
            repo, i = _folder(repo, words[i + 1]), i + 2
        sub, args = (words[i] if i < len(words) else ""), words[i + 1:]
        if MESSAGE in words and sub != "commit":
            raise Unclear("a commit message outside `git commit`")
        if sub in READ_ONLY:
            if any(a.startswith("--output") for a in args):
                raise Unclear(f"`git {sub} --output`")
        elif sub == "commit":
            refused = [a for a in args if a in COMMIT_REFUSED or re.match(r"^-[a-zA-Z]*n", a)]
            if refused:
                raise Unclear(f"`git commit {refused[0]}`")
            calls.append((sub, repo, args))
        elif sub == "add":
            calls.append((sub, repo, args))
        else:
            raise Unclear(f"`git {sub}`" if sub else "`git` without a subcommand")
    return calls


def file_target(tool_input: dict, cwd: Path) -> Path | None:
    raw = tool_input.get("file_path") or tool_input.get("notebook_path")
    return (cwd / Path(os.path.expanduser(raw))).resolve() if raw else None


def deny(reason: str) -> str:
    return json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": f"ClaudeBot guard: {reason}",
    }})


def _decide(event: dict, state: dict, now: float, home: Path) -> tuple[bool, str]:
    tool = event.get("tool_name", "")
    tool_input = event.get("tool_input") or {}
    cwd = Path(event.get("cwd") or os.getcwd())
    if tool in guard.FILE_TOOLS:
        path = file_target(tool_input, cwd)
        return guard.check(path, tool, state, now, home) if path else (True, "no file")
    if tool == "Bash":
        try:
            calls = git_calls(tool_input.get("command", ""), cwd)
        except Unclear as error:
            return False, (f"ClaudeBot only runs plain git commands, and this has {error}; use "
                           "`cd <path>`, `git status/diff/log/show`, `git add <files>` and "
                           "`git commit`, joined with && or ;")
        for subcommand, repo, args in calls:
            if subcommand == "commit":
                allowed, reason = guard.check(repo, "Bash", state, now, home)
            else:
                allowed, reason = guard.check_add(repo, args, state, now, home)
            if not allowed:
                return allowed, reason
    return True, "ok"


def main(stdin_text: str, home: Path | None = None, now: float | None = None) -> str:
    """The hook's stdout: a deny decision, or "" to let the call through."""
    try:
        event = json.loads(stdin_text)
        home = home or Path.home()
        state_file = home / ".claudebot" / f"{event.get('session_id', 'unknown')}.json"
        state = json.loads(state_file.read_text()) if state_file.exists() else {}
        allowed, reason = _decide(event, state, time.time() if now is None else now, home)
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps(state))
        return "" if allowed else deny(reason)
    except Exception as error:  # a crashing hook would let the call through
        return deny(f"the check failed ({error!r})")


if __name__ == "__main__":
    # Exit 2 blocks the call; any other non-zero exit would let it through.
    if guard is None:
        print(f"ClaudeBot guard couldn't load: {GUARD_IMPORT_ERROR!r}", file=sys.stderr)
        sys.exit(2)
    try:
        output = main(sys.stdin.read())
    except BaseException as error:
        print(f"ClaudeBot guard failed: {error!r}", file=sys.stderr)
        sys.exit(2)
    if output:
        print(output)
