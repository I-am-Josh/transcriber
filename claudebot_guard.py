"""Whether ClaudeBot may change a repo, and the checkpoint commit before its first change.

Busy = a Claude Code session wrote its transcript under ~/.claude/projects/<repo folder>/
in the last two minutes. ClaudeBot's own runs live in ~/Desktop's folder, so they never count.
"""
import re
import subprocess
from pathlib import Path

BUSY_WINDOW = 120  # seconds
CHECKPOINT_SUBJECT = "chore: checkpoint uncommitted work before ClaudeBot task"
PROTECTED_BRANCHES = ("main", "master")
FILE_TOOLS = ("Edit", "Write", "NotebookEdit")


def run_git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def project_folder(repo: Path, home: Path) -> Path:
    """Claude Code's transcript folder for a working directory: every non-alphanumeric is a '-'."""
    return home / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(repo))


def is_busy(repo: Path, now: float, home: Path, window: float = BUSY_WINDOW) -> bool:
    folder = project_folder(repo, home)
    if not folder.is_dir():
        return False
    return any(now - f.stat().st_mtime < window for f in folder.glob("*.jsonl"))


def _existing_dir(path: Path) -> Path:
    path = path if path.is_dir() else path.parent
    while not path.exists():
        path = path.parent
    return path


def repo_of(path: Path) -> Path | None:
    result = run_git(_existing_dir(path), "rev-parse", "--show-toplevel")
    return Path(result.stdout.strip()) if result.returncode == 0 else None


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
    repo = repo_of(path)
    if repo is None:
        if tool in FILE_TOOLS and path.exists():
            return False, f"{path} is outside any git repo; ClaudeBot only creates new files there"
        return True, "not in a git repo"
    if is_busy(repo, now, home):
        return False, f"{repo} is busy: someone's Claude session is working there"
    branch = git(repo, "symbolic-ref", "--short", "-q", "HEAD")
    if branch.returncode != 0:
        return False, f"{repo} is on a detached HEAD; ClaudeBot only commits on a branch"
    if branch.stdout.strip() in PROTECTED_BRANCHES:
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
