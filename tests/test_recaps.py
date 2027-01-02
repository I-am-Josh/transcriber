import json

from flashcards import parse
from recaps import COMMON, DAY, GONE, Recaps, likes, message

IDS = {"Mia": "m1", "Ali": "a1", "Sam": "s1"}
LIKES = {"Mia": "English, Anime, Travel [Travelling, Trips]", "Ali": "anime [Japanese Animation], English", "Sam": "Chess"}


class Clock:
    now = 1e9

    def __call__(self):
        return self.now


def recaps(tmp_path, ok=True):
    clock, sent = Clock(), []
    return Recaps(lambda *one: sent.append(one) or ok, file=tmp_path / "recaps.json", clock=clock), clock, sent


def talk(bot, clock, minutes=5):
    bot.here({"Mia", "Ali", "Sam"})
    bot.hear("Mia", "word " * 40)
    bot.hear("Ali", "word " * 20)
    bot.hear("Sam", "word " * 90)
    bot.corrected("Mia", "Mia:\n❌ I am agree\n✅ I agree")
    clock.now += minutes * 60


def test_who_left_gets_one_message_with_their_mistakes_and_someone_like_them(tmp_path):
    bot, clock, sent = recaps(tmp_path)
    talk(bot, clock)
    bot.here({"Ali", "Sam"})
    bot.check(IDS, LIKES)
    assert sent == []  # they may come back
    clock.now += GONE
    bot.check(IDS, LIKES)
    bot.check(IDS, LIKES)
    [(person, text, link)] = sent
    assert (person, link) == ("m1", "a1")
    assert text == ("Nice talking today, Mia! 👋\nTo remember:\n• I agree  (not “I am agree”)\n"
                    "You and Ali both like Anime. Say hi again:")
    assert json.loads((tmp_path / "recaps.json").read_text()) == {"m1": clock.now}


def test_once_a_day_also_after_a_restart(tmp_path):
    bot, clock, sent = recaps(tmp_path)
    for _ in range(2):
        talk(bot, clock)
        bot.here({"Ali"})
        clock.now += GONE
        bot.check({"Mia": "m1"}, {})
    again = Recaps(lambda *one: sent.append(one), file=tmp_path / "recaps.json", clock=clock)
    talk(again, clock)
    again.here(set())
    clock.now += GONE
    again.check({"Mia": "m1"}, {})
    assert len(sent) == 1
    clock.now += DAY
    talk(again, clock)
    again.here(set())
    clock.now += GONE
    again.check({"Mia": "m1"}, {})
    assert len(sent) == 2


def test_not_for_who_came_back_hardly_spoke_was_there_briefly_or_isnt_known(tmp_path):
    bot, clock, sent = recaps(tmp_path)
    talk(bot, clock)
    bot.here({"Ali", "Sam"})
    clock.now += GONE / 2
    bot.here({"Mia", "Ali"})  # Mia is back, Sam goes
    clock.now += GONE
    bot.check({"Mia": "m1", "Sam": ""}, LIKES)
    bot.here(set())
    bot.words["Mia"] = 5
    clock.now += GONE
    bot.check({"Mia": "m1"}, LIKES)
    short, clock, _ = recaps(tmp_path)
    short.send = lambda *one: sent.append(one)
    talk(short, clock, minutes=1)
    short.here(set())
    clock.now += GONE
    short.check(IDS, LIKES)
    assert sent == []


def test_nothing_to_say_sends_nothing_and_unwanted_corrections_stay_out(tmp_path):
    bot, clock, sent = recaps(tmp_path)
    talk(bot, clock)
    bot.here(set())
    clock.now += GONE
    bot.check({"Mia": "m1"}, LIKES, unwanted={"Mia"})
    assert sent == []


def test_what_they_like():
    assert likes("English, Anime [x, y], New Friends, Practicing English") == {"anime": "Anime"}
    assert COMMON.search("Learning English")


def test_a_recap_isnt_taken_for_a_correction():
    assert parse(message("Mia", ("Ali", None), [("a b", "a c"), ("d", "e")])) is None
