"""ClaudeBot's self-check, offline: each old fix is switched off and the past
feedback that led to it is replayed. See docs/claudebot/fix-log.md (the ids).

Each test first requires the cases to pass with the fix on, then prints what is
lost without it (never a failure): `uv run pytest -s tests/test_self_check.py`.
"Nothing lost" makes a fix a candidate for removal, not proof: the cases are
only the feedback recorded so far.
"""
import re

import pytest

import dictate
import meeting
import meeting_claude as mc
import meeting_voice
import self_check
from meeting import BOT, Line, Transcript

SPELLINGS = ["claude", "claud", "clawed", "clawd", "claw", "clod", "clot", "cloud", "club", "lord", "quad"]
# What Parakeet has written for "ClaudeBot" (design doc and commit messages),
# plus the joined forms, which words.txt can't fix (it swaps whole words only).
HEARD = [
    "Claude bot, look", "Claudbot, are you there", "Clawed bot?", "Clawedbot?", "Clawd bot",
    "Claw bot", "clod-bot please", "clot bot what do you think", "cloud bot, look", "Clubbot",
]


def name_pattern(spellings):
    return r"\b(" + "|".join(spellings) + r")[ -]?bot\b"


def wakes(text):
    """As in a meeting: the word list first, then the wake word."""
    fixed = dictate.fix_words(text, dictate.load_words())
    return mc.talks_to_claudebot(Line("Them", 0, 1, fixed))


def test_the_spelling_list_is_the_one_in_use():
    assert mc.NAME.pattern.startswith(name_pattern(SPELLINGS) + "|")  # or "…, <word> bot?"


@pytest.mark.parametrize("spelling", SPELLINGS)
def test_F01_wake_spelling(spelling, monkeypatch):
    assert [t for t in HEARD if not wakes(t)] == []
    rest = [s for s in SPELLINGS if s != spelling]
    monkeypatch.setattr(mc, "NAME", re.compile(name_pattern(rest), re.IGNORECASE))
    lost = [t for t in HEARD if not wakes(t)]
    print(f"\nF01 without '{spelling}': lost {lost or 'nothing (candidate for removal)'}")


def shown(*lines):
    transcript = Transcript()
    for line in lines:
        transcript.add(line)
    transcript.release_all()
    return [line.speaker for line in transcript.lines]


def echo_case():
    said = "we should move the badge beside the picture"
    return shown(Line("Them", 10, 14, said), Line("Me", 10.5, 14.5, said)) == ["Them"]


def short_reply_case():
    return shown(Line("Them", 10, 14, "okay shall we start"), Line("Me", 13, 14, "Okay.")) == ["Them", "Me"]


def own_voice_case():
    said = "The watchdog only exempts bots, so check the sender first."
    return meeting.is_claude_voice(Line("Them", 105, 109, said), [Line(BOT, 100, 100, said)])


def chatty_case():
    look = mc.parse_look('Sure! {"say": "Hi", "takeaways": "Ship it"}', addressed=False)
    return look is not None and (look.say, look.takeaways) == ("Hi", "Ship it")


def broken_case():
    look = mc.parse_look('{"say": "Hi", "task": ', addressed=False)
    return look is not None and look.say == "Hi"


def path_case():
    return meeting_voice.speakable("see src/bot/elevenLabs.js:108") == "see elevenLabs.js"


def whole_json_only(text):
    try:
        data = mc.json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


# fix id: (module, name, what stands in when the fix is off, cases)
EXPERIMENTS = {
    "F02 speaker echo": (meeting, "is_echo", lambda me, *them: False, [echo_case]),
    "F03 short replies kept": (meeting, "ECHO_MIN_WORDS", 1, [short_reply_case]),
    "F04 own voice dropped": (meeting, "is_claude_voice", lambda line, spoken: False, [own_voice_case]),
    "F05 JSON inside chatter": (mc, "_object_in", whole_json_only, [chatty_case]),
    "F06 broken JSON salvaged": (mc, "_salvaged", lambda text: None, [broken_case]),
    "F07 paths not read out": (meeting_voice, "speakable", lambda text: text, [path_case]),
}


@pytest.mark.parametrize("fix", list(EXPERIMENTS))
def test_without_the_fix(fix, monkeypatch):
    module, name, off, cases = EXPERIMENTS[fix]
    assert [c.__name__ for c in cases if not c()] == []
    monkeypatch.setattr(module, name, off)
    lost = [c.__name__ for c in cases if not c()]
    print(f"\n{fix}: without it, lost {lost or 'nothing (candidate for removal)'}")


@pytest.mark.parametrize("fix", list(self_check.PROMPT_FIXES))
def test_prompt_experiments_still_find_their_paragraph(fix):
    prompt, start, _ = self_check.PROMPT_FIXES[fix]
    assert start in prompt
    assert start not in self_check.without(prompt, start)
