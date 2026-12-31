from flashcards import DAY, Flashcards, parse


def made(tmp_path):
    now = [1000.0 * DAY]
    return Flashcards(tmp_path / "cards.json", clock=lambda: now[0]), now


def test_reads_a_correction_as_the_bot_writes_it():
    assert parse("Mia:\n❌ I goed\n✅ I went") == ("I goed", "I went")
    assert parse("❌ I goed ✅ I went") == ("I goed", "I went")
    assert parse("Hi!") is None and parse("") is None


def test_the_mistakes_made_most_come_first_and_past_ones_count_once(tmp_path):
    cards, _ = made(tmp_path)
    for text, again in (("❌ I am agree\n✅ I agree", True), ("❌ I goed\n✅ I went", True), ("❌ I goed\n✅ I went", False),
                        ("❌ he go\n✅ he goes", True), ("❌ he goo\n✅ He goes", True)):
        cards.add("mia", text, again)
    cards.add(None, "❌ x\n✅ y")
    cards.add("", "❌ x\n✅ y")
    told = cards.about("mia").splitlines()
    assert told == ["Their native language: not known yet.", "Their mistakes to test them on, 3 due now:",
                    "3. ❌ he go ✅ he goes (made 2 times)", "1. ❌ I am agree ✅ I agree", "2. ❌ I goed ✅ I went"]
    assert list(cards.people) == ["mia"]
    assert "no mistakes of theirs" in cards.about("sam")


def test_what_they_know_comes_back_later_and_what_they_miss_at_once(tmp_path):
    cards, now = made(tmp_path)
    cards.add("mia", "❌ a\n✅ b")
    cards.add("mia", "❌ c\n✅ d")
    cards.take("mia", '<message>Yes!</message>\n<test>{"on": true, "language": "Spanish", "right": [1], "wrong": [2]}</test>')
    told = cards.about("mia")
    assert "Spanish" in told and "A test is on" in told and "1 due now" in told and "2. ❌ c ✅ d (wrong in tests 1 times)" in told and "1. ❌" not in told
    now[0] += DAY
    assert "2 due now" in cards.about("mia")
    cards.take("mia", '<test>{"on": false, "right": [1, 2], "wrong": []}</test>')
    assert not cards.testing("mia")
    now[0] += DAY  # the second is due after one day, the first after three
    assert "1 due now" in cards.about("mia")
    now[0] += 2 * DAY
    assert "2 due now" in cards.about("mia")
    again = Flashcards(tmp_path / "cards.json", clock=lambda: now[0])
    assert again.about("mia") == cards.about("mia")


def test_none_due_and_notes_it_cannot_read(tmp_path):
    cards, _ = made(tmp_path)
    cards.add("mia", "❌ a\n✅ b")
    cards.take("mia", '<test>{"right": [1]}</test>')
    assert "know all their cards" in cards.about("mia") and "1. ❌ a ✅ b" in cards.about("mia")
    for bad in ("<test>nope</test>", "<test>[1]</test>", '<test>{"right": 3}</test>', "no note"):
        cards.take("mia", bad)
