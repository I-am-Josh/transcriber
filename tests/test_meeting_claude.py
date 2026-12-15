import json
import subprocess

import pytest

import meeting_claude as mc
from meeting import BOT, Line


def line(text, start=0.0, speaker="Them"):
    return Line(speaker, start, start + 1, text)


def test_not_due_without_new_lines():
    assert not mc.due([], 0, None, 100)


def test_due_at_once_after_joining():
    assert mc.due([line("hi")], 99, None, 100)


def test_due_at_once_when_spoken_to():
    assert mc.due([line("ClaudeBot, what does the gate do?")], 99.9, 99, 100)


@pytest.mark.parametrize("text", ["ClaudeBot, check this", "hey claude bot can you", "Clawed bot?", "cloud bot, look", "clod-bot please"])
def test_claudebot_wakes_it(text):
    assert mc.talks_to_claudebot(line(text))


@pytest.mark.parametrize("text", ["Claude, what does the gate do?", "we use Claude Code", "the bot is slow", "it runs in the cloud"])
def test_plain_claude_or_bot_does_not(text):
    assert not mc.talks_to_claudebot(line(text))


def test_its_own_lines_never_wake_it():
    assert not mc.talks_to_claudebot(line("ClaudeBot here", speaker=BOT))


def test_runs_on_sonnet():
    assert "sonnet" in mc.command("claude", None)


def test_waits_between_looks():
    assert not mc.due([line("hi")], 0, 80, 100)


def test_waits_for_a_pause():
    assert not mc.due([line("hi")], 99, 0, 100)
    assert mc.due([line("hi")], 96, 0, 100)


def test_pass_means_nothing():
    assert mc.reply_text("PASS") is None
    assert mc.reply_text(" PASS.\n") is None
    assert mc.reply_text("") is None
    assert mc.reply_text(None) is None
    assert mc.reply_text(" The gate is in speech.py. ") == "The gate is in speech.py."


def test_first_look_starts_a_session_later_ones_resume_it():
    assert "--resume" not in mc.command("claude", None)
    args = mc.command("claude", "abc")
    assert args[args.index("--resume") + 1] == "abc"


def test_never_allowed_to_edit():
    args = mc.command("claude", None)
    assert "Edit" in args[args.index("--disallowedTools") + 1]
    assert "Edit" not in args[args.index("--allowedTools") + 1].split()


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def fake_claude(results, calls):
    """Answers each look with the next of `results`."""
    def run(args, input, **kwargs):
        calls.append((args, input))
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return subprocess.CompletedProcess(args, 0, json.dumps({"result": result, "session_id": "s1"}), "")
    return run


def make(results, calls):
    said, statuses, clock = [], [], Clock()
    claude = mc.MeetingClaude(said.append, statuses.append, run=fake_claude(results, calls), clock=clock, claude="claude")
    return claude, said, statuses, clock


def test_catches_up_then_waits_then_speaks():
    calls = []
    claude, said, statuses, clock = make(["PASS", "Check the gate first."], calls)
    claude.hear([line("first", 1), line("second", 2, "Me")])
    claude.step()
    assert calls[0][1] == "\n".join(mc.format_line(l) for l in [line("first", 1), line("second", 2, "Me")])
    assert said == []

    claude.hear([line("third", 3)])
    clock.now += 10
    claude.step()
    assert len(calls) == 1  # too soon

    clock.now += mc.ASK_EVERY
    claude.step()
    assert calls[1][1] == mc.format_line(line("third", 3))
    assert calls[1][0][calls[1][0].index("--resume") + 1] == "s1"
    assert said == ["Check the gate first."]
    assert statuses[-1] == "listening"


def test_a_line_heard_twice_is_sent_once():
    calls = []
    claude, *_ = make(["PASS"], calls)
    claude.hear([line("hello", 1)])
    claude.hear([line("hello", 1)])
    claude.step()
    assert calls[0][1].count("hello") == 1


def test_its_own_lines_are_not_sent_back():
    calls = []
    claude, *_ = make(["PASS"], calls)
    claude.hear([line("hello", 1), line("I said this", 2, BOT)])
    claude.step()
    assert "I said this" not in calls[0][1]


def test_a_failed_look_says_so_and_the_next_one_clears_it():
    calls = []
    claude, said, statuses, clock = make([subprocess.TimeoutExpired("claude", 1), "PASS"], calls)
    claude.hear([line("hello", 1)])
    claude.step()
    assert "couldn't answer" in statuses[-1]
    claude.hear([line("ClaudeBot?", 2)])
    claude.step()
    assert statuses[-1] == "listening"


def test_nothing_said_after_dismissal():
    calls = []
    claude, said, statuses, clock = make(["Something"], calls)
    claude.hear([line("hello", 1)])
    claude.stop()
    claude.step()
    assert said == []


def test_without_claude_code_it_says_so():
    statuses = []
    claude = mc.MeetingClaude(lambda t: None, statuses.append, claude=None)
    claude.claude = None
    claude.start()
    assert "isn't installed" in statuses[-1]
