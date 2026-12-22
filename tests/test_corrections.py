import json
import subprocess

import corrections
from corrections import Corrector


def make(answer, level="B2"):
    sent, posted, asked = [], [], []

    def run(args, input, **kwargs):
        judging = corrections.LEVEL_PROMPT in args
        asked.append(("level" if judging else "mistakes", input))
        return subprocess.CompletedProcess(
            args, 0, json.dumps({"result": level if judging else json.dumps(answer)}), "")

    corrector = Corrector(lambda name, text: sent.append((name, text)), posted.append, run=run, claude="claude")
    return corrector, sent, posted, asked


MISTAKE = {"name": "Josh", "level": "A2", "mistake": "I didn't went there", "correction": "I didn't go there"}


def test_everyone_is_corrected_privately():
    corrector, sent, posted, asked = make([MISTAKE, {**MISTAKE, "name": "Sarah"}])
    corrector.hear("Josh", "I didn't went there yesterday.")
    corrector.hear("Sarah", "I didn't went there also.")
    corrector.hear(None, "I didn't went there either.")  # unsure who said it
    corrector.check()
    corrector.check()  # nothing new
    assert asked == [("mistakes", "Josh: I didn't went there yesterday.\nSarah: I didn't went there also.")]
    assert sent == [(name, "A2 mistake\n❌ I didn't went there\n✅ I didn't go there") for name in ("Josh", "Sarah")]
    assert posted == []


def test_someone_who_says_stop_gets_no_more():
    corrector, sent, posted, asked = make([MISTAKE])
    corrector.hear("Josh", "I didn't went there yesterday.")
    corrector.hear("Josh", "Please stop correcting me now.")
    corrector.hear("Josh", "I didn't went there yesterday. " * 100)
    corrector.check()
    assert asked == [] and sent == [] and posted == []


def test_a_level_is_posted_once_when_enough_was_heard():
    corrector, sent, posted, asked = make([])
    line = "I went there and it was really good fun."
    for _ in range(corrections.LEVEL_WORDS // len(line.split())):
        assert posted == []
        corrector.hear("Josh", line)
        corrector.check()
    corrector.hear("Josh", line)
    corrector.check()
    assert posted == ["Now that I've heard enough words from Josh, I have assessed their "
                      "English level to be around B2."]


def test_no_level_is_posted_when_the_answer_isnt_one():
    corrector, _, posted, _ = make([], level="Hard to say")
    corrector.hear("Josh", "word " * corrections.LEVEL_WORDS)
    corrector.check()
    assert posted == []


def test_an_unusable_answer_sends_nothing_and_a_flood_is_cut():
    assert corrections.found("Nothing to correct.", {"Josh"}) == []
    assert corrections.found('[{"name": "Josh"}, 3]', {"Josh"}) == []
    assert len(corrections.found(json.dumps([MISTAKE] * 5), {"Josh"})) == corrections.MAX_EACH
