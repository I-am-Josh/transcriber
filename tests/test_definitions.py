import json
import subprocess
import time

import definitions
from definitions import Definitions


def make(*answers):
    """Claude gives these answers in turn, the last one again after that."""
    posted, asked = [], []
    answers = list(answers)

    def run(args, input, **kwargs):
        assert definitions.PROMPT in args
        asked.append(input)
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        return subprocess.CompletedProcess(args, 0, json.dumps({"result": answer}), "")

    return Definitions(posted.append, run=run, claude="claude"), posted, asked


def words(*items):
    return json.dumps([dict(zip(("word", "level", "definition"), item)) for item in items])


IMMERSIVE = ("immersive", "C2", "making you feel you are really inside the story")
WANDER = ("wander", "C1", "to stop paying attention")


def test_difficult_words_are_explained_in_the_group_chat():
    bot, posted, asked = make(words(IMMERSIVE, WANDER))
    bot.hear("Claude", "That sounds like a really immersive experience.")
    bot.hear(None, "Yes, my mind wanders.")
    bot.check()
    bot.check()  # nothing new was said
    assert asked == ["Latest lines:\nClaude: That sounds like a really immersive experience.\nSomeone: Yes, my mind wanders."]
    assert posted == ["📖 immersive: making you feel you are really inside the story\n📖 wander: to stop paying attention"]


def test_nothing_is_posted_when_there_is_none():
    for answer in ("[]", "None.", '[{"word": "immersive"}]', '["immersive"]'):
        bot, posted, _ = make(answer)
        bot.hear("Josh", "Hello, how are you?")
        bot.check()
        assert posted == []


def test_an_easier_word_is_left_out():
    bot, posted, _ = make(words(("cheer up", "B2", "to start to feel happier"), WANDER))
    bot.hear("Josh", "Cheer up, my mind wanders too.")
    bot.check()
    assert posted == ["📖 wander: to stop paying attention"]


def test_a_word_is_explained_once_a_call():
    bot, posted, asked = make(words(IMMERSIVE), words(("Immersive", *IMMERSIVE[1:]), WANDER))
    bot.hear("Josh", "It was immersive.")
    bot.check()
    bot.hear("Ann", "Very immersive, but my mind wanders.")
    bot.check()
    assert posted == ["📖 immersive: making you feel you are really inside the story", "📖 wander: to stop paying attention"]
    assert asked[1] == ("Already explained: immersive\n\nLines before:\nJosh: It was immersive.\n\n"
                        "Latest lines:\nAnn: Very immersive, but my mind wanders.")


def test_at_most_two_at_a_time():
    bot, posted, _ = make(words(IMMERSIVE, WANDER, ("pretense", "C2", "acting as if something is true")))
    bot.hear("Josh", "Lots of difficult words in this one.")
    bot.check()
    assert posted[0].count("📖") == definitions.MOST


def test_nothing_is_posted_after_the_call():
    bot, posted, _ = make(words(IMMERSIVE))
    bot.hear("Josh", "It was immersive.")
    bot.stop()
    bot.check()
    assert posted == []


def test_a_line_is_looked_at_as_soon_as_it_is_heard():
    # 2026-12-30: "verbosity" was explained 15 s after its line, most of it waiting for the next check.
    bot, posted, _ = make(words(IMMERSIVE))
    bot.start()
    bot.hear("Josh", "It was immersive.")
    until = time.monotonic() + 2
    while not posted and time.monotonic() < until:
        time.sleep(0.01)
    bot.stop()
    assert posted == ["📖 immersive: making you feel you are really inside the story"]


def test_only_the_last_few_lines_before_are_shown():
    bot, _, asked = make("[]")
    for number in range(8):
        bot.hear("Josh", f"This is line {number}")
        bot.check()
    assert asked[-1] == ("Lines before:\n" + "\n".join(f"Josh: This is line {n}" for n in range(3, 7))
                         + "\n\nLatest lines:\nJosh: This is line 7")
