import threading

import gif_game
from game_themes import Round
from gif_game import ALSO, GifGame, is_right

GIFS = {"animal": {"owl": [["o1", 1.5]], "penguin": [["p1", 1.0]], "rabbit": [["r1", 1.0]]}}


def played(rounds, gifs=GIFS, about="", by=None, theme=None, rounds_asked=None):
    """A whole game. `rounds`: per round what is typed, as (name, text), with WORD for its answer; said with a third, True."""
    posted, sent, rounds = [], [], list(rounds)

    def wait(seconds):
        if seconds == gif_game.ROUND:
            for name, text, *spoken in rounds.pop(0) if rounds else ():
                if text is None:
                    game.stop()
                else:
                    game.hear(name, text.replace("WORD", game.answer.word if game.answer else "?"), *spoken)

    game = GifGame(lambda text: posted.append(text) or True, lambda *gif: sent.append(gif) or True, gifs, wait, theme)
    game.thread = threading.current_thread()
    game.run(about, by, rounds=rounds_asked)
    return posted, sent, game


def test_who_won_most_of_three_rounds_wins():
    posted, sent, game = played([[("Mia", "WORD")], [("Sam", "it's a WORD!"), ("Mia", "WORD")],
                                 [("Sam", "dog"), ("Mia", "WORDs")]])
    assert "3 rounds." in posted[0] and len(sent) == 3 and sent[0][0].startswith("https://media.giphy.com/media/")
    assert "Mia wins the game! Score: Mia has 2, Sam has 1." in posted[-1]
    assert "Mia got it" in posted[2] and "Sam got it" in posted[4] and "Score: Mia has 1, Sam has 1." in posted[4]
    assert not game.on


def test_a_draw_nobody_right_and_as_many_rounds_as_they_ask_for():
    posted, _, _ = played([[("Mia", "WORD")], [("Sam", "WORD")], []])
    assert "Time's up" in posted[-1] and "It's a draw! Score: Mia has 1, Sam has 1." in posted[-1]
    posted, sent, _ = played([[]], rounds_asked=1)
    assert len(sent) == 1 and "1 round." in posted[0] and "Nobody won this time." in posted[-1]
    _, sent, _ = played([[("Mia", "WORD")]] * 9, rounds_asked=5)
    assert len(sent) == 5


def test_nothing_said_before_the_answer_gives_it_away():
    posted, _, _ = played([[("Mia", "WORD")]] * 3)
    asked = [text for text in posted if text.startswith("Round")]
    assert asked == [f"Round {n}: which animal is this?" for n in (1, 2, 3)]


def test_no_word_comes_twice_before_all_have():
    _, sent, _ = played([[("Mia", "WORD")]] * 3)
    assert len(set(sent)) == 3


def test_it_ends_when_nobody_plays():
    posted, sent, game = played([[("Mia", "WORD")], [], [("Sam", "no idea")]])
    assert len(sent) == 3 and "Time's up" in posted[4]
    assert "I'll stop the game here. Mia has 1 point." in posted[-1] and not game.on


def test_stopped_it_says_nothing_more():
    posted, sent, _ = played([[("Mia", None)]])
    assert len(posted) == 2 and len(sent) == 1


def test_it_ends_when_the_bot_has_left():
    game = GifGame(lambda text: False, lambda *gif: False, GIFS, lambda seconds: None)
    game.thread = threading.current_thread()
    game.run()
    assert not game.on


def test_only_the_first_right_answer_counts_and_none_between_rounds():
    game = GifGame(None, None, GIFS)
    game.on, game.answer = True, Round("animal", "owl", (), "", 1)
    assert not game.hear("Mia", "eagle") and game.hear("Sam", "Owl") and not game.hear("Mia", "owl")
    assert dict(game.score) == {"Sam": 1}


def test_what_counts_as_right():
    for text, word in (("ELEPHANT!!", "elephant"), ("an elephant", "elephant"), ("elephants", "elephant"),
                       ("elefant", "elephant"), ("pengiun", "penguin"), ("bunny", "rabbit"), ("bike", "bicycle"),
                       ("I think it's an owl", "owl"), ("a hot air balloon", "balloon")):
        assert is_right(text, word, ALSO.get(word, ())), text
    for text, word in (("", "owl"), ("bowl", "owl"), ("cat dog cow pig owl horse", "owl"), ("tiger", "turtle"),
                       ("(voice message) owl", "owl"), ("dolphin", "penguin"), ("bowling", "boxing")):
        assert not is_right(text, word, ALSO.get(word, ())), text


def test_its_gifs_are_usable():
    for kind, words in gif_game.GIFS.items():
        assert len(words) >= 5, kind
        for word, found in words.items():
            assert found and all(gif.isalnum() and 0.3 < ratio < 4 for gif, ratio in found), word
    known = {word for words in gif_game.GIFS.values() for word in words}
    assert set(gif_game.ALSO) <= known, set(gif_game.ALSO) - known


def test_an_answer_said_aloud_counts_too_unless_they_asked_for_typing_only():
    said = [[("Mia", "I think it might be an WORD", True)]] * 3
    assert "Mia wins" in played(said)[0][-1]
    posted, _, game = played(said, by="typing")
    assert "I'll stop the game" in posted[-1] and "you type what" in posted[0]
    posted, _, _ = played([[("Sam", "WORD"), ("Mia", "WORD", True)]] * 3, by="speaking")
    assert "Mia wins the game with 3 points!" in posted[-1] and "you say what" in posted[0]


def test_nobody_known_to_have_said_it_wins_nothing():
    game = GifGame(None, None, GIFS)
    game.on, game.answer = True, Round("animal", "owl", (), "", 1)
    assert not game.hear(None, "owl", True) and game.answer


def test_names_count_by_surname_or_nearly_right():
    for text in ("tom cruise", "Cruise!", "tom cruz", "Tom Cruse", "is it tom cruise"):
        assert is_right(text, "Tom Cruise", ("cruise",)), text
    for text in ("tom hanks", "tom", "brad pitt"):
        assert not is_right(text, "Tom Cruise", ("cruise",)), text


class FakeTheme:
    found = []
    asked = []

    def __init__(self, about, not_again, rounds):
        self.about, self.left = about, list(self.found)
        self.asked.append((about, list(not_again)))

    def start(self):
        return self

    def next(self, timeout):
        return self.left.pop(0) if self.left else None

    def stop(self):
        pass


def test_a_game_about_what_they_ask_for():
    FakeTheme.asked = []
    FakeTheme.found = [Round("actor", name, (), f"https://x.giphy.com/{name}", 1.2) for name in ("Tom Cruise", "Will Smith")]
    posted, sent, game = played([[("Mia", "WORD")]] * 3, about="famous actors", theme=FakeTheme)
    assert "GIF game: famous actors!" in posted[0] and posted[1] == "Round 1: which actor is this?"
    assert len(sent) == 2 and "all the GIFs I have" in posted[-1] and "Mia has 2 points." in posted[-1]
    assert game.had["famous actors"] == ["Tom Cruise", "Will Smith"]  # others next time


def test_a_theme_nothing_is_found_for():
    FakeTheme.found = []
    posted, sent, _ = played([], about="xyz", theme=FakeTheme)
    assert "couldn't make a game about that" in posted[-1] and sent == []


def test_a_theme_of_ours_needs_no_search():
    posted, sent, _ = played([[("Mia", "WORD")]] * 3, about="Animals")
    assert "Mia wins" in posted[-1] and len(sent) == 3


def test_asked_for_another_theme_the_first_game_gives_way():
    FakeTheme.asked = []
    FakeTheme.found = [Round("actor", "Tom Cruise", (), "https://x.giphy.com/a", 1.2)]
    posted = []
    shown = threading.Event()
    game = GifGame(lambda text: posted.append(text) or True, lambda *gif: shown.set() or True, GIFS, theme=FakeTheme)
    game.start()
    game.start()  # one is on: nothing
    game.start("actors")
    assert shown.wait(3)
    assert game.on and [text for text in posted if "actors!" in text] and len(posted) <= 3
    game.stop()
    assert not game.on and game.thread is None


def test_a_slip_is_forgiven_but_another_answer_is_not():
    for text, word in (("volcanoe", "volcano"), ("Chees", "cheese"), ("Elephat", "elephant"), ("tortois?", "turtle"), ("Cycle", "bicycle"),
                       ("giraf", "giraffe"), ("buterfly", "butterfly"), ("hellicopter", "helicopter"),
                       ("leonardo di caprio", "Leonardo DiCaprio"), ("Eifel tower", "Eiffel Tower"), ("squirel", "squirrel")):
        assert is_right(text, word, ALSO.get(word, ("dicaprio", "di caprio") if "Leo" in word else ())), text
    for text, word in (("austria", "Australia"), ("north korea", "South Korea"), ("slovenia", "Slovakia"), ("iran", "Iraq"),
                       ("captain marvel", "Captain America"), ("jennifer lopez", "Jennifer Lawrence"), ("goat", "Boat")):
        assert not is_right(text, word), text
