"""ClaudeBot checking itself, the parts that need Claude (they use your plan).

    uv run python self_check.py prompts   # replay past feedback with and without each prompt fix
    uv run python self_check.py review    # look over all of ClaudeBot for what no longer makes sense

Both add what they find to docs/claudebot/self-check-notes.md. Neither changes
code. The offline experiments are tests/test_self_check.py.
"""
import json
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import meeting_claude as mc

NOTES = Path(__file__).resolve().parent / "docs" / "claudebot" / "self-check-notes.md"
RUNS = 3  # replies per side: one reply proves little
TIMEOUT = 900

# fix id: (prompt, start of the paragraph the fix added, recorded talk that led to it)
PROMPT_FIXES = {
    "P01 stay on the thread": (
        mc.PROMPT,
        "Stay on the current thread.",
        "[14:00] Them: Let's debate whether apps are the best way to learn a language.\n"
        "[14:01] Me:   I think they're great for vocabulary.\n"
        "[14:02] Them: ClaudeBot, suggest a debate topic.",
    ),
    "P02 it can make changes": (
        mc.PROMPT,
        "How you make changes:",
        "[14:00] Me:   ClaudeBot, can you make the badge a bit bigger?",
    ),
}

REVIEW = """\
Review the whole of ClaudeBot for things that no longer make sense. Read \
transcriber/docs/claudebot/fix-log.md and self-check-notes.md first, then the \
code (transcriber/meeting*.py, dictate.py's meeting parts, claudebot_*.py, \
convose-web-next-voice-bot/src/features/voice-bot), its prompts, tests, README.md and docs/superpowers. Look \
for: an older fix that a later one made unnecessary; code nothing calls; two \
fixes for one problem; prompts, comments or docs that describe behaviour that \
has gone; fixes missing from the log. For each finding give the file and line, \
why, and the small experiment that would settle it. Change nothing. Be brief.\
"""


def without(prompt: str, start: str) -> str:
    return "\n\n".join(p for p in prompt.split("\n\n") if not p.startswith(start))


def ask(args: list[str], text: str, cwd) -> str:
    done = subprocess.run(args, input=text, capture_output=True, text=True, cwd=cwd, timeout=TIMEOUT)
    answer = json.loads(done.stdout)
    if answer.get("is_error"):
        raise RuntimeError(answer.get("result"))
    return (answer.get("result") or "").strip()


def base_command(claude: str) -> list[str]:
    return [claude, "-p", "--output-format", "json", "--model", mc.MODEL,
            "--strict-mcp-config", "--setting-sources", "project,local"]


def note(text: str):
    NOTES.parent.mkdir(parents=True, exist_ok=True)
    with NOTES.open("a") as f:
        f.write(f"\n## {datetime.now():%Y-%m-%d %H:%M}\n\n{text}\n")
    print(text)


def prompts(claude: str):
    empty = tempfile.mkdtemp(prefix="claudebot-check-")
    for fix, (prompt, start, talk) in PROMPT_FIXES.items():
        report = [f"### {fix}"]
        for side, system in (("with", prompt), ("without", without(prompt, start))):
            args = base_command(claude) + ["--effort", mc.EFFORT, "--system-prompt", system, "--tools", ""]
            for _ in range(RUNS):
                report.append(f"- {side}: {ask(args, talk, empty)!r}")
        note("\n".join(report))


def review(claude: str):
    args = base_command(claude) + [
        "--allowedTools", "Read Grep Glob",
        "--disallowedTools", "Edit Write NotebookEdit Bash",
    ]
    note("### Whole review\n\n" + ask(args, REVIEW, mc.FOLDER))


def main(argv: list[str]):
    jobs = {"prompts": prompts, "review": review}
    if len(argv) != 1 or argv[0] not in jobs:
        sys.exit("usage: self_check.py prompts|review")
    claude = mc.find_claude()
    if claude is None:
        sys.exit("Claude Code isn't installed")
    jobs[argv[0]](claude)


if __name__ == "__main__":
    main(sys.argv[1:])
