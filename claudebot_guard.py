"""Whether ClaudeBot may change a repo, and the checkpoint commit before its first change.

Busy = a Claude Code session (or one of its subagents) wrote its transcript under
~/.claude/projects/<repo folder>/ in the last two minutes. ClaudeBot's own runs live in ~/Desktop's folder, so they never count.
"""
import re
import subprocess
from pathlib import Path

BUSY_WINDOW = 120  # seconds
CHECKPOINT_SUBJECT = "chore: checkpoint uncommitted work before ClaudeBot task"
PROTECTED_BRANCHES = ("main", "master")
# Josh develops Transcriber (ClaudeBot's own app) on main, so main and master are fine there.
TRANSCRIBER = (Path.home() / "Desktop" / "transcriber").resolve()
FILE_TOOLS = ("Edit", "Write", "NotebookEdit")
# ClaudeBot's own safety code in transcriber: its tasks never change it.
OWN_GUARD = ("claudebot_guard.py", "claudebot_hook.py", "meeting_task.py")
OWN_GUARD_REFUSED = "ClaudeBot doesn't change its own guard; Josh changes that"


def run_git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def project_folder(repo: Path, home: Path) -> Path:
    """Claude Code's transcript folder for a working directory: every non-alphanumeric is a '-'."""
    return home / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(repo))


def is_busy(repo: Path, now: float, home: Path, window: float = BUSY_WINDOW) -> bool:
    folder = project_folder(repo, home)
    if not folder.is_dir():
        return False
    return any(now - f.stat().st_mtime < window for f in folder.rglob("*.jsonl"))


def _existing_dir(path: Path) -> Path:
    path = path if path.is_dir() else path.parent
    while not path.exists():
        path = path.parent
    return path


def repo_of(path: Path) -> Path | None:
    result = run_git(_existing_dir(path), "rev-parse", "--show-toplevel")
    return Path(result.stdout.strip()) if result.returncode == 0 else None


def own_guard() -> set[Path]:
    return {TRANSCRIBER / name for name in OWN_GUARD}


def _own_guard_among(repo: Path, names: str) -> Path | None:
    """The first of ClaudeBot's guard files among git's -z list of repo-relative names."""
    guarded = own_guard()
    return next((repo / n for n in names.split("\0") if n and (repo / n).resolve() in guarded), None)


def _checkpoint(repo: Path, git) -> str | None:
    """Commits the tracked files with changes, alone. Returns an error, or None when done."""
    changed = git(repo, "diff", "HEAD", "--name-only", "-z")
    if changed.returncode != 0:
        return f"couldn't list the changes in {repo}: {changed.stderr.strip()}"
    files = [f for f in changed.stdout.split("\0") if f]
    if not files:
        return None
    body = "Files:\n" + "\n".join(f"- {f}" for f in files)
    done = git(repo, "commit", "-q", "-m", CHECKPOINT_SUBJECT, "-m", body, "--", *files)
    if done.returncode != 0:
        output = done.stderr.strip() or done.stdout.strip()
        return f"the checkpoint commit in {repo} failed: {output}"
    return None


def check(path: Path, tool: str, state: dict, now: float, home: Path, git=run_git) -> tuple[bool, str]:
    """(allowed, reason) for ClaudeBot's tool call touching path (a file, or the repo for a commit)."""
    path = Path(path).resolve()
    if tool in FILE_TOOLS and path in own_guard():
        return False, f"{path} is part of the guard; {OWN_GUARD_REFUSED}"
    repo = repo_of(path)
    if repo is None:
        if tool not in FILE_TOOLS:
            return False, f"{path} isn't in a git repo, so there's nothing to add or commit"
        if path.exists():
            return False, f"{path} is outside any git repo; ClaudeBot only creates new files there"
        return True, "not in a git repo"
    if is_busy(repo, now, home):
        return False, f"{repo} is busy: someone's Claude session is working there"
    branch = git(repo, "symbolic-ref", "--short", "-q", "HEAD")
    if branch.returncode != 0:
        return False, f"{repo} is on a detached HEAD; ClaudeBot only commits on a branch"
    if branch.stdout.strip() in PROTECTED_BRANCHES and repo.resolve() != TRANSCRIBER:
        return False, f"{repo} is on {branch.stdout.strip()}; ClaudeBot doesn't change main or master"
    created = state.setdefault("created", [])
    if tool in FILE_TOOLS and path.exists() and str(path) not in created:
        tracked = git(repo, "ls-files", "--error-unmatch", "--", str(path))
        if tracked.returncode != 0:
            return False, f"{path} is untracked; ClaudeBot never edits files it didn't create"
    repos = state.setdefault("repos", [])
    if str(repo) not in repos:
        error = _checkpoint(repo, git)
        if error:
            return False, error
        repos.append(str(repo))
    if tool in FILE_TOOLS and not path.exists():
        created.append(str(path))  # ClaudeBot's own new file: it may edit it again
    return True, "ok"


ADD_OPTIONS = ("-u", "--update", "-v", "--verbose")


def check_add(repo_dir: Path, args: list[str], state: dict, now: float, home: Path,
              git=run_git) -> tuple[bool, str]:
    """(allowed, reason) for `git add <args>` run in repo_dir: only tracked files or ClaudeBot's own."""
    allowed, reason = check(repo_dir, "Bash", state, now, home, git)
    if not allowed:
        return allowed, reason
    repo_dir = Path(repo_dir).resolve()
    options, paths = [], []
    for i, arg in enumerate(args):
        if arg == "--":
            paths += args[i + 1:]
            break
        (options if arg.startswith("-") else paths).append(arg)
    for option in options:
        if option not in ADD_OPTIONS:
            return False, f"`git add {option}` could stage files ClaudeBot didn't create; add files by name"
    if "-u" in options or "--update" in options:
        repo = repo_of(repo_dir)
        guarded = _own_guard_among(repo, git(repo, "diff", "--name-only", "-z").stdout) if repo else None
        if guarded:
            return False, f"`git add -u` would stage {guarded}; {OWN_GUARD_REFUSED}"
        return True, "ok"  # stages tracked files only
    created = state.get("created", [])
    for raw in paths:
        if any(c in raw for c in "*?[:"):
            return False, f"`git add {raw}` is a pattern; add files by name"
        path = (repo_dir / Path(raw).expanduser()).resolve()
        if path in own_guard():
            return False, f"{path} is part of the guard; {OWN_GUARD_REFUSED}"
        if path.is_dir():
            return False, f"`git add {raw}` adds a whole folder, untracked files too; add files by name"
        if str(path) in created:
            continue
        if git(repo_dir, "ls-files", "--error-unmatch", "--", str(path)).returncode != 0:
            return False, f"{path} is untracked and ClaudeBot didn't create it; it never commits such files"
    return True, "ok"


VALUE_OPTIONS = "mFcCt"  # short commit options whose value may follow in the same word


def _commits_all(args: list[str]) -> bool:
    """Whether `git commit <args>` sweeps in every changed tracked file (-a, --all, -am …)."""
    for arg in args:
        if arg == "--":
            return False
        if arg == "--all":
            return True
        if arg.startswith("-") and not arg.startswith("--"):
            for ch in arg[1:]:
                if ch == "a":
                    return True
                if ch in VALUE_OPTIONS:
                    break
    return False


def check_commit(repo_dir: Path, args: list[str], state: dict, now: float, home: Path,
                 git=run_git) -> tuple[bool, str]:
    """(allowed, reason) for `git commit <args>` run in repo_dir: as for any change, and in
    transcriber never with ClaudeBot's own guard files in it."""
    allowed, reason = check(repo_dir, "Bash", state, now, home, git)
    if not allowed:
        return allowed, reason
    repo_dir = Path(repo_dir).resolve()
    repo = repo_of(repo_dir)
    if repo is None or repo.resolve() != TRANSCRIBER:
        return True, "ok"
    for raw in args:
        if (repo_dir / Path(raw).expanduser()).resolve() in own_guard():
            return False, f"`git commit` names {raw}; {OWN_GUARD_REFUSED}"
    guarded = _own_guard_among(repo, git(repo, "diff", "--cached", "--name-only", "-z").stdout)
    if guarded is None and _commits_all(args):
        guarded = _own_guard_among(repo, git(repo, "diff", "--name-only", "-z").stdout)
    if guarded:
        return False, f"the commit would include {guarded}; {OWN_GUARD_REFUSED}"
    return True, "ok"
