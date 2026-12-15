"""ClaudeBot's busy check and checkpoint commit, on real temporary git repos."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import claudebot_guard as guard
import claudebot_hook

NOW = 1_800_000_000.0


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def touch(path: Path, mtime: float):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}\n")
    os.utime(path, (mtime, mtime))


def modify(path: Path):
    path.write_text(path.read_text() + "changed\n")


def make_repo(path: Path, branch: str) -> Path:
    path.mkdir()
    git(path, "init", "-q", "-b", branch)
    git(path, "config", "user.name", "Test")
    git(path, "config", "user.email", "test@example.com")
    (path / "a.txt").write_text("a\n")
    (path / "b.txt").write_text("b\n")
    git(path, "add", "a.txt", "b.txt")
    git(path, "commit", "-q", "-m", "initial")
    return path.resolve()


@pytest.fixture
def home(tmp_path):
    return tmp_path / "home"


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "repo", "15/dec/26")


@pytest.fixture
def repo_on_main(tmp_path):
    return make_repo(tmp_path / "repo", "main")


def last_commit_subject(repo):
    return git(repo, "log", "-1", "--format=%s")


def last_commit_body(repo):
    return git(repo, "log", "-1", "--format=%b")


def commit_count(repo):
    return int(git(repo, "rev-list", "--count", "HEAD"))


def test_slug_matches_claude_code(tmp_path):
    folder = guard.project_folder(Path("/Users/josh/Desktop/convose-web-next"), tmp_path)
    assert folder == tmp_path / ".claude" / "projects" / "-Users-josh-Desktop-convose-web-next"


def test_slug_replaces_dots(tmp_path):
    assert guard.project_folder(Path("/a/b.c"), tmp_path).name == "-a-b-c"


def test_busy_when_a_session_wrote_recently(repo, home):
    touch(guard.project_folder(repo, home) / "s.jsonl", mtime=NOW - 30)
    assert guard.is_busy(repo, NOW, home)


def test_idle_session_is_not_busy(repo, home):
    touch(guard.project_folder(repo, home) / "s.jsonl", mtime=NOW - 600)
    assert not guard.is_busy(repo, NOW, home)


def test_parent_folder_session_does_not_count(repo, home):  # ClaudeBot's own runs live in ~/Desktop
    touch(guard.project_folder(repo.parent, home) / "s.jsonl", mtime=NOW)
    assert not guard.is_busy(repo, NOW, home)


def test_repo_of_finds_the_top_for_a_new_file_in_a_new_folder(repo):
    assert guard.repo_of(repo / "new" / "deeper" / "c.txt") == repo


def test_busy_repo_is_refused(repo, home):
    touch(guard.project_folder(repo, home) / "s.jsonl", mtime=NOW)
    allowed, reason = guard.check(repo / "b.txt", "Edit", {}, NOW, home)
    assert not allowed
    assert str(repo) in reason and "someone's Claude session is working there" in reason


def test_refuses_on_main(repo_on_main, home):
    allowed, reason = guard.check(repo_on_main / "b.txt", "Edit", {}, NOW, home)
    assert allowed is False and "main" in reason


def test_refuses_on_master(tmp_path, home):
    repo = make_repo(tmp_path / "m", "master")
    assert guard.check(repo / "b.txt", "Edit", {}, NOW, home)[0] is False


def test_refuses_detached_head(repo, home):
    git(repo, "checkout", "-q", "--detach")
    allowed, reason = guard.check(repo / "b.txt", "Edit", {}, NOW, home)
    assert allowed is False and "detached" in reason


def test_refuses_existing_untracked_file(repo, home):
    (repo / "secrets.json").write_text("{}")
    allowed, reason = guard.check(repo / "secrets.json", "Write", {}, NOW, home)
    assert allowed is False and "untracked" in reason


def test_new_file_is_allowed(repo, home):
    assert guard.check(repo / "src" / "new.txt", "Write", {}, NOW, home)[0]


def test_its_own_new_file_can_be_edited_again(repo, home):
    state = {}
    assert guard.check(repo / "new.txt", "Write", state, NOW, home)[0]
    (repo / "new.txt").write_text("new\n")
    assert guard.check(repo / "new.txt", "Edit", state, NOW, home)[0]


def test_checkpoints_tracked_changes_once(repo, home):
    modify(repo / "a.txt")
    state = {}
    assert guard.check(repo / "b.txt", "Edit", state, NOW, home)[0]
    assert last_commit_subject(repo) == "chore: checkpoint uncommitted work before ClaudeBot task"
    assert "a.txt" in last_commit_body(repo)
    modify(repo / "b.txt")  # ClaudeBot's own change now
    assert guard.check(repo / "b.txt", "Edit", state, NOW, home)[0]
    assert commit_count(repo) == 2  # initial + one checkpoint, not another


def test_clean_repo_gets_no_checkpoint(repo, home):
    assert guard.check(repo / "b.txt", "Edit", {}, NOW, home)[0]
    assert commit_count(repo) == 1


def test_untracked_files_never_checkpointed(repo, home):
    modify(repo / "a.txt")
    (repo / "loadtest").mkdir()
    (repo / "loadtest" / "accounts.json").write_text("{}")
    assert guard.check(repo / "b.txt", "Edit", {}, NOW, home)[0]
    assert git(repo, "show", "--name-only", "--format=", "HEAD") == "a.txt"
    assert "?? loadtest/" in git(repo, "status", "--porcelain")


def test_failing_commit_hook_denies_with_the_reason(repo, home):
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho 'lint failed' >&2\nexit 1\n")
    hook.chmod(0o755)
    modify(repo / "a.txt")
    allowed, reason = guard.check(repo / "b.txt", "Edit", {}, NOW, home)
    assert allowed is False and "lint failed" in reason
    assert commit_count(repo) == 1


def test_busy_mid_task_blocks_next_edit(repo, home):  # Review Focus 4
    state = {}
    assert guard.check(repo / "b.txt", "Edit", state, NOW, home)[0]
    touch(guard.project_folder(repo, home) / "s.jsonl", mtime=NOW)
    assert guard.check(repo / "b.txt", "Edit", state, NOW, home)[0] is False


def hook_input(cwd, tool, **tool_input):
    return json.dumps({"session_id": "sess", "cwd": str(cwd), "hook_event_name": "PreToolUse",
                       "tool_name": tool, "tool_input": tool_input})


def test_hook_denies_a_busy_repo_and_allows_an_idle_one(repo, home):
    event = hook_input(repo.parent, "Edit", file_path=str(repo / "b.txt"))
    assert claudebot_hook.main(event, home=home, now=NOW) == ""
    touch(guard.project_folder(repo, home) / "s.jsonl", mtime=NOW)
    decision = json.loads(claudebot_hook.main(event, home=home, now=NOW))["hookSpecificOutput"]
    assert decision["hookEventName"] == "PreToolUse"
    assert decision["permissionDecision"] == "deny"
    assert "someone's Claude session is working there" in decision["permissionDecisionReason"]


def test_hook_keeps_state_per_session(repo, home):
    modify(repo / "a.txt")
    event = hook_input(repo, "Write", file_path="new.txt")  # relative to the hook's cwd
    assert claudebot_hook.main(event, home=home, now=NOW) == ""
    state = json.loads((home / ".claudebot" / "sess.json").read_text())
    assert state["repos"] == [str(repo)]
    modify(repo / "b.txt")
    assert claudebot_hook.main(event, home=home, now=NOW) == ""
    assert commit_count(repo) == 2


def test_hook_checks_git_commit_in_the_cd_target(repo, home):
    touch(guard.project_folder(repo, home) / "s.jsonl", mtime=NOW)
    event = hook_input(repo.parent, "Bash", command=f"cd {repo} && git commit -m 'x'")
    assert claudebot_hook.main(event, home=home, now=NOW) != ""
    event = hook_input(repo, "Bash", command="git commit -m 'x'")
    assert claudebot_hook.main(event, home=home, now=NOW) != ""


def test_hook_lets_other_bash_through(repo, home):
    touch(guard.project_folder(repo, home) / "s.jsonl", mtime=NOW)
    event = hook_input(repo, "Bash", command="git status && npm test")
    assert claudebot_hook.main(event, home=home, now=NOW) == ""


def test_hook_runs_as_a_script_from_anywhere(repo, home, tmp_path):
    touch(guard.project_folder(repo, home) / "s.jsonl", mtime=10**10)  # busy at any real now
    script = Path(claudebot_hook.__file__).resolve()
    result = subprocess.run([sys.executable, str(script)], cwd=tmp_path, capture_output=True,
                            text=True, input=hook_input(repo, "Edit", file_path=str(repo / "b.txt")),
                            env={**os.environ, "HOME": str(home)})
    assert result.returncode == 0
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_hook_denies_when_it_cannot_check(home):
    decision = json.loads(claudebot_hook.main("not json", home=home, now=NOW))
    assert decision["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_outside_a_repo_only_new_files_are_allowed(tmp_path, home):
    (tmp_path / "loose").mkdir()
    (tmp_path / "loose" / "notes.txt").write_text("mine\n")
    assert guard.check(tmp_path / "loose" / "notes.txt", "Edit", {}, NOW, home)[0] is False
    assert guard.check(tmp_path / "loose" / "new.txt", "Write", {}, NOW, home)[0]
