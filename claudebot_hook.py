"""ClaudeBot's PreToolUse hook: `python claudebot_hook.py` with Claude Code's hook JSON on stdin.

Checks Edit, Write and NotebookEdit calls, and every `git add` and `git commit` anywhere in a
Bash command, with claudebot_guard. Prints a deny decision, or nothing to allow. Remembers per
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

GIT_ADD_OR_COMMIT = re.compile(r"\bgit\b[\s\S]*\b(add|commit)\b")
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1")
SEPARATOR_CHARS = ";&|()"
GIT_FLAGS = ("--no-pager", "-P", "--no-optional-locks")  # git options that don't change the repo


class Unclear(Exception):
    """The command can't be read confidently enough to say what it stages or commits."""


def _strip_heredocs(command: str) -> str:
    """Drops heredoc bodies (commit messages), whose text isn't shell syntax."""
    lines, kept, i = command.split("\n"), [], 0
    while i < len(lines):
        line = lines[i]
        kept.append(line)
        i += 1
        for match in HEREDOC.finditer(line):
            while i < len(lines) and lines[i].strip() != match[2]:
                i += 1
            if i == len(lines):
                raise Unclear("a heredoc without its end")
            i += 1
    return "\n".join(kept)


def _newlines_to_semicolons(command: str) -> str:
    """Unquoted newlines separate commands; shlex would treat them as spaces."""
    out, quote, escaped = [], None, False
    for ch in command.replace("\\\n", " "):
        if escaped:
            escaped = False
        elif ch == "\\" and quote != "'":
            escaped = True
        elif quote:
            quote = None if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "\n":
            ch = ";"
        out.append(ch)
    return "".join(out)


def _segments(command: str) -> list[list[str]]:
    lexer = shlex.shlex(_newlines_to_semicolons(_strip_heredocs(command)), posix=True,
                        punctuation_chars=SEPARATOR_CHARS)
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError as error:
        raise Unclear(str(error))
    segments, current = [], []
    for token in tokens:
        if all(c in SEPARATOR_CHARS for c in token):
            segments.append(current)
            current = []
        else:
            current.append(token)
    return [s for s in segments + [current] if s]


def _join(base: Path | None, raw: str) -> Path | None:
    if "$" in raw or "`" in raw or raw == "-":
        return None  # a variable or the previous folder: unknown
    path = Path(raw).expanduser()
    if path.is_absolute():
        return path
    return None if base is None else base / path


def git_calls(command: str, cwd: Path) -> list[tuple[str, Path, list[str]]]:
    """Every `git add`/`git commit` in a Bash command: (subcommand, folder it runs in, its args).

    Raises Unclear when it can't say for sure."""
    if not GIT_ADD_OR_COMMIT.search(command):
        return []
    calls, folder = [], cwd
    for words in _segments(command):
        while words and re.match(r"^\w+=", words[0]):  # VAR=value before the command
            words = words[1:]
        for word in words:
            if ("$(" in word or "`" in word) and GIT_ADD_OR_COMMIT.search(word):
                raise Unclear("git inside a command substitution")
        if not words:
            continue
        if words[0] == "cd":
            folder = _join(folder, words[1]) if len(words) > 1 else Path.home()
            continue
        is_git = [i for i, w in enumerate(words) if w == "git" or w.endswith("/git")]
        if not is_git:
            continue
        if is_git[0] != 0:
            if any(w in ("add", "commit") for w in words[is_git[0]:]):
                raise Unclear(f"git run through `{words[0]}`")
            continue
        repo, i = folder, 1
        while i < len(words) and words[i].startswith("-"):
            if words[i] == "-C" and i + 1 < len(words):
                repo = _join(repo, words[i + 1])
                i += 2
            elif words[i] == "-c" and i + 1 < len(words):
                i += 2
            elif words[i] in GIT_FLAGS:
                i += 1
            else:
                raise Unclear(f"git option {words[i]}")
        if i < len(words) and words[i] in ("add", "commit"):
            if repo is None:
                raise Unclear("can't tell which folder git runs in")
            calls.append((words[i], repo.resolve(), words[i + 1:]))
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
            return False, (f"couldn't tell what this command stages or commits ({error}); "
                           "run `git add <files>` and `git commit` as plain commands")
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
