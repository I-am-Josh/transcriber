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


def test_busy_when_a_subagent_wrote_recently(repo, home):
    touch(guard.project_folder(repo, home) / "s" / "subagents" / "agent-1.jsonl", mtime=NOW - 30)
    touch(guard.project_folder(repo, home) / "s.jsonl", mtime=NOW - 600)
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


def test_transcriber_is_the_desktop_checkout():
    assert guard.TRANSCRIBER == (Path.home() / "Desktop" / "transcriber").resolve()


@pytest.mark.parametrize("branch", ["main", "master"])
def test_allows_main_and_master_in_transcriber(tmp_path, home, monkeypatch, branch):
    repo = make_repo(tmp_path / "transcriber", branch)
    monkeypatch.setattr(guard, "TRANSCRIBER", repo)
    assert guard.check(repo / "b.txt", "Edit", {}, NOW, home) == (True, "ok")
    modify(repo / "a.txt")
    assert bash(repo, home, COMMIT_WITH_HEREDOC)


@pytest.mark.parametrize("branch", ["main", "master"])
def test_still_refuses_main_and_master_in_other_repos(tmp_path, home, monkeypatch, branch):
    monkeypatch.setattr(guard, "TRANSCRIBER", make_repo(tmp_path / "transcriber", "main"))
    repo = make_repo(tmp_path / "convose-web-next", branch)
    allowed, reason = guard.check(repo / "b.txt", "Edit", {}, NOW, home)
    assert allowed is False and branch in reason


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


@pytest.mark.parametrize("command", [
    "npm test", "CI=true npm test -- src/x", "npx tsc --noEmit", "uv run pytest -q",
    "npm run lint", "npm run lint -- src/x.ts", "cd {repo} && CI=true npm test -- src/x 2>&1",
    "npx tsc --noEmit -p tsconfig.json", "npx tsc -p . --noEmit",
])
def test_hook_lets_the_repos_checks_through(tmp_path, home, command):
    repo = make_repo(tmp_path / "r", "main")  # on main and busy, but checks don't change files
    touch(guard.project_folder(repo, home) / "s.jsonl", mtime=NOW)
    event = hook_input(repo, "Bash", command=command.replace("{repo}", str(repo)))
    assert hook_decision(claudebot_hook.main(event, home=home, now=NOW)) == "allow"


def hook_decision(out):
    return json.loads(out)["hookSpecificOutput"]["permissionDecision"] if out else None


def test_hook_approves_a_checked_cd_and_git_command(repo, home):
    """Claude Code asks before `cd <repo> && git ...`, and a task has nobody to ask,
    so the hook approves the commands it has checked itself."""
    event = hook_input(repo.parent, "Bash", command=f"cd {repo} && git status --short")
    out = json.loads(claudebot_hook.main(event, home=home, now=NOW))["hookSpecificOutput"]
    assert out["hookEventName"] == "PreToolUse"
    assert out["permissionDecision"] == "allow"


def test_hook_leaves_file_edits_to_the_permission_mode(repo, home):
    event = hook_input(repo.parent, "Edit", file_path=str(repo / "b.txt"))
    assert claudebot_hook.main(event, home=home, now=NOW) == ""


@pytest.mark.parametrize("command", [
    "rm secrets.json", "sed -i '' s/a/b/ a.txt", "mv secrets.json x.json", "cp a.txt secrets.json",
    "npm run lint -- --fix", "npm run lint:fix", "npm run lint --fix", "npm run lint:js",
    "touch x.txt", "mkdir x", "rmdir x", "ln -s a.txt l", "echo x | tee a.txt", "echo x > a.txt",
    "ls ~/.gitconfig-like", "cat a.txt", "npm test -- -u", "CI=true npm test -- --updateSnapshot",
    "CI=true rm a.txt", "CI=false npm test", "npm install", "npx prettier --write .",
    "cd {repo} && rm a.txt", "npm test; rm a.txt", "uv run pytest && cp a.txt b.txt",
    "npm test -m \"$(cat <<'EOF'\n-u\nEOF\n)\"",
    "npx tsc", "npx tsc -p .", "npx tsc --outDir out", "npx tsc --noEmit false", "npx tsc -b --noEmit",
])
def test_hook_refuses_every_other_bash_command(repo_on_main, home, command):
    (repo_on_main / "secrets.json").write_text("{}")
    touch(guard.project_folder(repo_on_main, home) / "s.jsonl", mtime=NOW)
    assert not bash(repo_on_main, home, command.replace("{repo}", str(repo_on_main)))
    assert (repo_on_main / "secrets.json").exists()


def test_refusal_says_to_change_files_with_edit_and_write(repo, home):
    out = claudebot_hook.main(hook_input(repo, "Bash", command="rm a.txt"), home=home, now=NOW)
    reason = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
    assert "`rm a.txt`" in reason and "Edit and Write" in reason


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


def bash(repo, home, command, cwd=None):
    """The hook's decision for a Bash command: True when allowed."""
    out = claudebot_hook.main(hook_input(cwd or repo, "Bash", command=command), home=home, now=NOW)
    return hook_decision(out) == "allow"


COMMIT_WITH_HEREDOC = """git add a.txt && git commit -m "$(cat <<'EOF'
fix: it's ClaudeBot's change; git add . && git commit -a

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
)\""""


@pytest.mark.parametrize("command", [
    "git add -A && git commit -m x",
    "cd {repo} && git add a.txt && git commit -m x",
    "git add . ; git commit -m x",
    "git -C {repo} commit -m x",
    "git status\ngit commit -m x",
    "true || git commit -m x",
    COMMIT_WITH_HEREDOC,
])
def test_hook_checks_a_commit_anywhere_in_the_command(tmp_path, home, command):
    repo = make_repo(tmp_path / "r", "main")  # on main and busy: every form must be refused
    touch(guard.project_folder(repo, home) / "s.jsonl", mtime=NOW)
    cwd = tmp_path if "{repo}" in command else repo
    assert not bash(repo, home, command.replace("{repo}", str(repo)), cwd=cwd)


def test_hook_allows_the_usual_commit_on_an_idle_branch(repo, home):
    modify(repo / "a.txt")
    assert bash(repo, home, COMMIT_WITH_HEREDOC)


def test_git_c_targets_that_repo_not_the_cwd(tmp_path, repo, home):
    other = make_repo(tmp_path / "other", "15/dec/26")
    touch(guard.project_folder(other, home) / "s.jsonl", mtime=NOW)
    assert bash(repo, home, f"git -C {repo} commit -m x", cwd=other)
    assert not bash(repo, home, f"git -C {other} commit -m x", cwd=repo)


@pytest.mark.parametrize("command", [
    "git add -A", "git add --all", "git add .", "git add src", "git add -f a.txt",
    "git add '*.txt'", "git add secrets.json", "git add a.txt secrets.json",
    "git add -- secrets.json",
])
def test_git_add_refuses_untracked_or_sweeping_adds(repo, home, command):
    (repo / "src").mkdir()
    (repo / "src" / "x.txt").write_text("x")
    (repo / "secrets.json").write_text("{}")
    assert not bash(repo, home, command)


@pytest.mark.parametrize("command", ["git add a.txt", "git add a.txt b.txt", "git add -u", "git add -u ."])
def test_git_add_allows_tracked_files(repo, home, command):
    (repo / "secrets.json").write_text("{}")
    assert bash(repo, home, command)


def test_git_add_allows_files_claudebot_created(repo, home):
    write = hook_input(repo, "Write", file_path=str(repo / "new.txt"))
    assert claudebot_hook.main(write, home=home, now=NOW) == ""
    (repo / "new.txt").write_text("new\n")
    assert bash(repo, home, "git add new.txt && git commit -m 'feat: new'")


def test_git_add_is_refused_in_a_busy_repo(repo, home):
    touch(guard.project_folder(repo, home) / "s.jsonl", mtime=NOW)
    assert not bash(repo, home, "git add a.txt")


@pytest.mark.parametrize("command", [
    "echo \"$(git commit -m x)\"", "env git commit -m x", "git --git-dir=/x commit -m x",
    "git --work-tree=/x commit -m x", "cd $REPO && git commit -m x", "git commit -m 'unclosed",
    "sh -c 'git add -A && git commit -m x'", 'bash -c "git commit -m x"',
    "python3 -c \"import os; os.system('git commit -m x')\"",
    "bash <<EOF\ngit commit -m x\nEOF", "$(which git) commit -m x", "G=git; $G commit -m x",
    "git -c alias.ci=commit ci -m x", "git ci -m x", "GIT_DIR=/x/.git GIT_WORK_TREE=/x git commit -m x",
    "export GIT_DIR=/x/.git; git commit -m x", "pushd /x && git commit -m x",
    "if true; then cd /x; fi; git commit -m x", "{ cd /x; }; git commit -m x",
    "cd -P /x && git commit -m x", "(cd /x); git commit -m x", "git stage -A", "git stage a.txt",
    "git merge other", "git cherry-pick abc", "git revert HEAD", "git am p.patch", "git rebase main",
    "git stash", "git commit-tree HEAD^{tree}", "git apply --cached p.patch",
    "git status | head", "git status & git commit -m x", "true || git commit -m x",
    "git add a.txt > out.txt", "git commit -m `date`", "git commit --no-verify -m x",
    "git commit -nm x", "git commit --amend -m x", "git diff --output=x.txt",
    "npm test && git status", "git", "cd && git commit -m x",
])
def test_anything_but_plain_git_is_refused(repo, home, command):
    # An idle feature-branch repo: every refusal here comes from not understanding the command.
    assert not bash(repo, home, command)


@pytest.mark.parametrize("command", [
    "git add a.txt 2>&1", "git add a.txt >/dev/null", "git add a.txt 2>/dev/null",
    "git add a.txt &>/dev/null", "git add -u>/dev/null",
    "git status && git diff && git log --oneline -3 && git show HEAD",
    "git -C {repo} status", "cd '{repo}' && git add a.txt; git commit -m 'feat: x'",
])
def test_plain_git_commands_are_accepted(repo, home, command):
    modify(repo / "a.txt")
    assert bash(repo, home, command.replace("{repo}", str(repo)))


USUAL_COMMIT = """git add a.txt b.txt && git commit -m "$(cat <<'EOF'
fix: it's ClaudeBot's change; $HOME `x` | & ( "quoted"

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
)\""""


def test_claudes_usual_commit_is_accepted_on_an_idle_feature_branch(repo, home):
    modify(repo / "a.txt")
    modify(repo / "b.txt")
    assert bash(repo, home, USUAL_COMMIT)


def test_hook_fails_closed_when_the_guard_cannot_load(tmp_path):
    lonely = tmp_path / "lonely"
    lonely.mkdir()
    (lonely / "claudebot_hook.py").write_text(Path(claudebot_hook.__file__).read_text())
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    result = subprocess.run([sys.executable, str(lonely / "claudebot_hook.py")], cwd=tmp_path,
                            capture_output=True, text=True, env=env,
                            input=hook_input(tmp_path, "Edit", file_path=str(tmp_path / "x")))
    assert result.returncode == 2
    assert "claudebot_guard" in result.stderr


@pytest.mark.parametrize("command", ["cd nowhere && npm test", "cd a.txt && git status"])
def test_cd_to_a_folder_that_does_not_exist_is_refused(repo, home, command):
    assert not bash(repo, home, command)


@pytest.mark.parametrize("command", ["git add notes.txt", "git commit -m x", "git add -u"])
def test_git_add_and_commit_outside_a_repo_are_refused(tmp_path, home, command):
    loose = tmp_path / "loose"
    loose.mkdir()
    (loose / "notes.txt").write_text("mine\n")
    assert not bash(loose, home, command)


OWN_GUARD = ("claudebot_guard.py", "claudebot_hook.py", "meeting_task.py")


@pytest.fixture
def transcriber(tmp_path, monkeypatch):
    """A transcriber checkout on main, with ClaudeBot's own guard files committed."""
    repo = make_repo(tmp_path / "transcriber", "main")
    for name in OWN_GUARD:
        (repo / name).write_text("# guard\n")
    git(repo, "add", *OWN_GUARD)
    git(repo, "commit", "-q", "-m", "guard")
    monkeypatch.setattr(guard, "TRANSCRIBER", repo)
    return repo


def decision(event, home):
    out = claudebot_hook.main(event, home=home, now=NOW)
    return json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"] if out else None


@pytest.mark.parametrize("name", OWN_GUARD)
@pytest.mark.parametrize("tool, key", [("Edit", "file_path"), ("Write", "file_path"),
                                       ("NotebookEdit", "notebook_path")])
def test_tasks_cannot_edit_claudebots_own_guard(transcriber, home, name, tool, key):
    reason = decision(hook_input(transcriber, tool, **{key: str(transcriber / name)}), home)
    assert reason and "ClaudeBot doesn't change its own guard; Josh changes that" in reason


def test_tasks_can_edit_the_rest_of_transcriber(transcriber, home):
    assert decision(hook_input(transcriber, "Edit", file_path=str(transcriber / "a.txt")), home) is None


def test_same_names_in_another_repo_are_not_protected(transcriber, tmp_path, home):
    other = make_repo(tmp_path / "other", "15/dec/26")
    (other / "claudebot_guard.py").write_text("x\n")
    git(other, "add", "claudebot_guard.py")
    git(other, "commit", "-q", "-m", "x")
    assert decision(hook_input(other, "Edit", file_path=str(other / "claudebot_guard.py")), home) is None


@pytest.mark.parametrize("name", OWN_GUARD)
def test_tasks_cannot_add_or_commit_claudebots_own_guard(transcriber, home, name):
    for command in (f"git add {name}", f"git commit -m x {name}", f"git commit -m x -- {name}"):
        reason = decision(hook_input(transcriber, "Bash", command=command), home)
        assert reason and "its own guard" in reason, command


def test_tasks_cannot_commit_a_staged_or_swept_up_guard_change(transcriber, home):
    state_file = home / ".claudebot" / "sess.json"
    state_file.parent.mkdir(parents=True)
    state_file.write_text(json.dumps({"repos": [str(transcriber)]}))  # checkpointed already
    modify(transcriber / "claudebot_hook.py")  # Josh's change after the checkpoint
    for command in ("git add -u", "git commit -a -m x", "git commit -am x"):
        reason = decision(hook_input(transcriber, "Bash", command=command), home)
        assert reason and "its own guard" in reason, command
    git(transcriber, "add", "claudebot_hook.py")
    reason = decision(hook_input(transcriber, "Bash", command="git commit -m x"), home)
    assert reason and "its own guard" in reason


def test_tasks_still_commit_other_transcriber_changes(transcriber, home):
    modify(transcriber / "a.txt")
    assert bash(transcriber, home, COMMIT_WITH_HEREDOC)
