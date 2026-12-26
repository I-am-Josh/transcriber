import json
import subprocess
import time

import pytest

import corrections
from corrections import Corrector


def make(answer, level="B2", wish="NO", ids=None):
    posted, asked = [], []

    def run(args, input, **kwargs):
        judging = corrections.LEVEL_PROMPT in args
        if corrections.WISH_PROMPT in args:
            asked.append(("wish", input))
            said = wish.pop(0) if isinstance(wish, list) else wish
            if isinstance(said, Exception):
                raise said
            return subprocess.CompletedProcess(args, 0, json.dumps({"result": said}), "")
        asked.append(("level" if judging else "mistakes", input))
        return subprocess.CompletedProcess(
            args, 0, json.dumps({"result": json.dumps(dict.fromkeys(corrections.ASPECTS, level)) if judging else json.dumps(answer)}), "")

    corrector = Corrector(posted.append, run=run, claude="claude", who=(ids or {}).get)
    return corrector, posted, asked


def check(corrector):
    """Both its threads' work."""
    corrector.check_mistakes()
    corrector.check_levels()


MISTAKE = {"name": "Josh", "native": False, "mistake": "I didn't went there", "correction": "I didn't go there"}


def test_everyone_is_corrected_in_the_group_chat():
    corrector, posted, asked = make([MISTAKE, {**MISTAKE, "name": "Someone"}])
    corrector.hear("Josh", "I didn't went there yesterday.", 3.0)
    corrector.hear(None, "I didn't went there either.", 3.0)  # unsure who said it: no name
    check(corrector)
    check(corrector)  # nothing new
    assert asked == [("mistakes", "Josh: I didn't went there yesterday.\nSomeone: I didn't went there either.")]
    assert posted == ["Josh:\n❌ I didn't went there\n✅ I didn't go there",
                      "❌ I didn't went there\n✅ I didn't go there"]


def test_someone_who_asks_for_it_is_left_alone_and_nobody_else():
    # 2026-12-23: "I don't want you to over correct my English", and it went on.
    corrector, posted, asked = make([MISTAKE, {**MISTAKE, "name": "Ann"}], wish="OFF", ids={"Josh": "7"})
    corrector.hear("Josh", "I didn't went there yesterday.", 3.0)
    corrector.hear_wish("Ann", "Hi Josh.")
    corrector.hear_wish("Josh", "I don't want you to over correct my English, please.")
    corrector.hear("Ann", "I didn't went there either.", 3.0)
    check(corrector)
    corrector.hear("Josh", "I didn't went there yesterday. " * 100, 3.0)
    check(corrector)
    assert asked == [("wish", "Ann: Hi Josh.\nJosh: I don't want you to over correct my English, please."),
                     ("mistakes", "Ann: I didn't went there either.")]
    assert posted == ["Okay, Josh: I won't correct your English or tell you your level any more. Want it back? Just ask me.",
                      "Ann:\n❌ I didn't went there\n✅ I didn't go there"]


def test_only_talking_about_corrections_changes_nothing():
    # 2026-12-27 01:33: "...if someone don't correct our mistake", from someone who likes them.
    corrector, posted, asked = make([], wish="NO")
    corrector.hear_wish("S", "How we know about our mistake if someone don't correct our mistake.")
    corrector.hear_wish("S", "I live in India.")  # nothing about it: Claude isn't asked
    corrector.hear("S", "How we know about our mistake", 3.0)
    check(corrector)
    assert [kind for kind, _ in asked] == ["wish", "mistakes"] and posted == []


def test_the_choice_is_kept_for_the_next_call_and_can_be_undone():
    ids = {"Josh": "7"}
    corrector, posted, _ = make([MISTAKE], wish="OFF", ids=ids)
    corrector.hear_wish("Josh", "Stop correcting me.")
    check(corrector)
    corrector.hear_wish("Josh", "I asked you not to correct me!")  # it already doesn't
    check(corrector)
    assert len(posted) == 1
    # Another call: someone else of that name, then him under a new one.
    corrector, posted, _ = make([MISTAKE], ids={"Josh": "8"})
    corrector.hear("Josh", "I didn't went there yesterday.", 3.0)
    check(corrector)
    assert len(posted) == 1
    corrector, posted, asked = make([{**MISTAKE, "name": "Joshua"}], wish="ON", ids={"Joshua": "7"})
    corrector.hear("Joshua", "I didn't went there yesterday.", 3.0)
    check(corrector)
    assert asked == []
    corrector.hear_wish("Joshua", "You can correct me again.", typed=True)
    check(corrector)
    corrector.hear("Joshua", "I didn't went there yesterday.", 3.0)
    check(corrector)
    assert asked[0] == ("wish", "Joshua (typed): You can correct me again.")
    assert posted == ["Okay, Joshua: I'll correct your English again.",
                      "Joshua:\n❌ I didn't went there\n✅ I didn't go there"]


def test_who_it_cannot_tell_apart_is_left_alone_for_this_call():
    corrector, posted, _ = make([MISTAKE], wish="OFF")
    corrector.hear_wish("Josh", "Stop correcting me.")
    corrector.hear("Josh", "I didn't went there yesterday.", 3.0)
    check(corrector)
    assert posted == ["Okay, Josh: I won't correct your English or tell you your level in this call. Want it back? Just ask me."]
    corrector, posted, _ = make([MISTAKE])
    corrector.hear("Josh", "I didn't went there yesterday.", 3.0)
    check(corrector)
    assert len(posted) == 1


def test_a_wish_that_could_not_be_judged_is_tried_again():
    corrector, posted, _ = make([MISTAKE], wish=[RuntimeError("no answer"), "OFF"], ids={"Josh": "7"})
    corrector.hear_wish("Josh", "Stop correcting me.")
    corrector.hear("Josh", "I didn't went there yesterday.", 3.0)
    with pytest.raises(RuntimeError):
        corrector.check_wishes()
    check(corrector)
    assert len(posted) == 1 and posted[0].startswith("Okay, Josh:")


def test_a_wish_is_answered_at_once(monkeypatch):
    monkeypatch.setattr(corrections, "EVERY", 60)
    corrector, posted, _ = make([], wish="OFF")
    corrector.start()
    corrector.hear_wish("Josh", "Stop correcting me.")
    for _ in range(100):
        if posted:
            break
        time.sleep(0.02)
    corrector.stop()
    assert len(posted) == 1


def test_a_level_is_posted_once_when_enough_was_heard():
    corrector, posted, asked = make([])
    line = "I went there and it was really good fun."
    for _ in range(corrections.LEVEL_WORDS // len(line.split())):
        assert posted == []
        corrector.hear("Josh", line, 3.0)
        check(corrector)
    corrector.hear("Josh", line, 3.0)
    check(corrector)
    assert [post.split("\n")[0] for post in posted] == ["From what I've heard, Josh's English level is around B2."]


def test_no_level_is_posted_when_the_answer_isnt_one():
    corrector, posted, _ = make([], level="Hard to say")
    corrector.hear("Josh", "word " * corrections.LEVEL_WORDS, 3.0)
    check(corrector)
    assert posted == []


def test_an_unusable_answer_sends_nothing_and_a_flood_is_cut():
    assert corrections.found("Nothing to correct.", {"Josh"}) == []
    assert corrections.found('[{"name": "Josh"}, 3]', {"Josh"}) == []
    assert len(corrections.found(json.dumps([MISTAKE] * 5), {"Josh"})) == corrections.MAX_EACH


def test_the_level_is_the_average_of_what_was_judged():
    marks = dict(zip(corrections.ASPECTS, ("C2", "C2", "C2", "C1", "C1")))
    assert corrections.level_in("Here: " + json.dumps({"evidence": "...", **marks})) == "C2"
    assert corrections.level_in(json.dumps({**marks, "range": "good"})) is None
    del marks["range"]
    assert corrections.level_in(json.dumps(marks)) is None
    assert corrections.level_in("C2") is None


def test_the_speed_they_speak_at_is_judged_too():
    said = [("I kind of love juggling, honestly.", 2.0), ("Do you?", 1.0)]
    assert corrections.level_input(said).startswith("Speed: 160 words a minute. Words per line: 4.\n\n1. I kind")


def test_what_a_native_speaker_could_say_is_no_mistake():
    for native in (True, None):
        assert corrections.found(json.dumps([{**MISTAKE, "native": native}]), {"Josh"}) == []


def test_who_could_be_a_native_speaker_is_c2():
    marks = dict.fromkeys(corrections.ASPECTS, "B2")
    assert corrections.level_in(json.dumps({"native": "yes", **marks})) == "C2"
    assert corrections.level_in(json.dumps({"native": "no", **marks})) == "B2"


def test_a_level_that_failed_is_tried_again():
    corrector, posted, _ = make([])
    run = corrector.run
    corrector.run = lambda *args, **kwargs: 1 / 0
    corrector.hear("Josh", "word " * corrections.LEVEL_WORDS, 30.0)
    try:
        check(corrector)
    except ZeroDivisionError:
        pass
    corrector.run = run
    check(corrector)
    check(corrector)
    assert len(posted) == 1 and "around B2" in posted[0]


def test_another_language_does_not_count_towards_a_level():
    posts, asked = [], []
    corrector = corrections.Corrector(posts.append)
    marks = {aspect: "B2" for aspect in corrections.ASPECTS}

    def ask(prompt, text, model=corrections.MODEL):
        if prompt != corrections.LEVEL_PROMPT:
            return "[]"
        asked.append(text)
        return json.dumps({"not_english": [2] if len(asked) == 1 else [], "native": "no", **marks})

    corrector.ask = ask
    corrector.hear("Ann", "word " * (corrections.LEVEL_WORDS - 10), 20.0)
    corrector.hear("Ann", "my cake on your roof does that monsieur no moths at all", 5.0)
    check(corrector)
    assert posts == [] and len(asked) == 1
    check(corrector)
    assert len(asked) == 1  # only once there's enough English again
    corrector.hear("Ann", "word " * 10, 5.0)
    check(corrector)
    assert len(posts) == 1 and "B2" in posts[0] and "moths" not in asked[1]


@pytest.mark.parametrize("second, said", [
    ("B2", "I've now heard more from Ann: still around B2."), ("C1", "I've now heard more from Ann: around C1, not B2.")])
def test_the_level_is_looked_at_again_after_more_words(second, said):
    posts, asked = [], []
    corrector = corrections.Corrector(posts.append)

    def ask(prompt, text, model=corrections.MODEL):
        if prompt != corrections.LEVEL_PROMPT:
            return "[]"
        asked.append(text)
        level = "B2" if len(asked) == 1 else second
        return json.dumps({"native": "no", **{aspect: level for aspect in corrections.ASPECTS}})

    corrector.ask = ask
    for _ in range(12):  # 240 words
        corrector.hear("Ann", "word " * 20, 8.0)
        check(corrector)
    assert len(asked) == len(posts) == 2
    assert asked[0].count("word ") < asked[1].count("word ")  # judged from everything
    assert said in posts[1]


def test_the_reasons_are_the_marks_and_what_held_the_lowest_down():
    marks = {"range": "B1", "accuracy": "A2", "fluency": "B2", "interaction": "B1", "coherence": "A2"}
    tips = {"range": "r", "accuracy": "a", "fluency": "f", "interaction": " ", "coherence": "c"}
    answer = json.dumps({"native": "no", **marks, "good": "Quick replies", "improve": tips})
    assert corrections.level_reasons("Here: " + answer) == (
        "\nVocabulary B1 · Grammar A2 · Fluency B2 · Conversation B1 · Linking ideas A2\n👍 Quick replies"
        "\nTo improve:\n• Grammar: a\n• Linking ideas: c\n• Vocabulary: r")
    native = json.dumps({"native": "yes", **marks, "good": "Natural idiom", "improve": tips})
    assert corrections.level_reasons(native) == "\nYou sound like a native speaker.\n👍 Natural idiom"
    assert corrections.level_reasons("C2") == ""
    assert "To improve" not in corrections.level_reasons(json.dumps({**marks, "improve": ["x"]}))


def test_the_reasons_are_posted_under_the_level():
    posts = []
    corrector = corrections.Corrector(posts.append)
    marks = {aspect: "B1" for aspect in corrections.ASPECTS}
    corrector.ask = lambda prompt, text, model=None: (
        json.dumps({"native": "no", **marks, "good": "Kind questions", "improve": {"fluency": "Longer answers"}})
        if prompt == corrections.LEVEL_PROMPT else "[]")
    corrector.hear("Ann", "word " * corrections.LEVEL_WORDS, 30.0)
    check(corrector)
    assert len(posts) == 1 and posts[0].endswith("👍 Kind questions\nTo improve:\n• Fluency: Longer answers")


def test_the_judge_is_told_what_is_no_fault():
    # 2026-12-23: "You reuse "correct" and "right"", said to someone talking about corrections.
    assert "Using the same word again is no fault" in corrections.LEVEL_PROMPT
    assert "believe them" in corrections.LEVEL_PROMPT


@pytest.mark.parametrize("second, given", [("B2", [("Ann", 3)]), ("C1", [("Ann", 3), ("Ann", 4)])])
def test_the_level_goes_on_their_profile_and_again_only_if_it_changed(second, given):
    levels, rated = ["B2", second], []
    corrector = Corrector(lambda text: True, rate=lambda name, points: rated.append((name, points)))
    corrector.ask = lambda prompt, text, model="": (
        json.dumps({"native": "no", **dict.fromkeys(corrections.ASPECTS, levels.pop(0))})
        if prompt == corrections.LEVEL_PROMPT else "[]")
    for _ in range(12):  # 240 words
        corrector.hear("Ann", "word " * 20, 8.0)
        check(corrector)
    assert levels == [] and rated == given


def test_a1_and_a2_are_one_point_and_c2_is_five():
    assert [corrections.points(level) for level in corrections.LEVELS] == [1, 1, 2, 3, 4, 5]


def test_a_level_in_a_private_chat_is_told_to_them():
    assert corrections.level_message(None, "B1") == "From our chat, your English level is around B1."
    assert corrections.level_message(None, "B1", "B1") == "We've chatted more now: your English level is still around B1."
    assert corrections.level_message(None, "B2", "B1") == "We've chatted more now: your English level is around B2, not B1."


def test_a_level_is_judged_as_soon_as_enough_was_heard():
    corrector, posted, _ = make([])
    corrector.start()
    corrector.hear("Ann", "word " * (corrections.LEVEL_WORDS - 1), 20.0)
    time.sleep(0.05)
    assert posted == []
    corrector.hear("Ann", "one two three", 1.0)
    until = time.time() + 2  # not at the next check for mistakes, every 15 s
    while not posted and time.time() < until:
        time.sleep(0.01)
    corrector.stop()
    assert len(posted) == 1
