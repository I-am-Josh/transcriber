import json

import gif_game
from gif_game import GifGame, is_right

GIFS = {"animal": {"owl": [["o1", 1.5]], "penguin": [["p1", 1.0]], "rabbit": [["r1", 1.0]]}}


def played(rounds, gifs=GIFS, wins=None):
    """A whole game. `rounds`: per round what is typed, as (name, text), with WORD for its answer."""
    posted, sent, rounds = [], [], list(rounds)

    def wait(seconds):
        if seconds == gif_game.ROUND:
            for name, text in rounds.pop(0) if rounds else ():
                if text is None:
                    game.stop()
                else:
                    game.hear(name, text.replace("WORD", game.answer or "?"))

    game = GifGame(lambda text: posted.append(text) or True, lambda *gif: sent.append(gif) or True, gifs, wait)
    game.on = True
    game.run()
    return posted, sent, game


def test_the_first_to_win_three_rounds_wins():
    posted, sent, game = played([[("Mia", "WORD")], [("Sam", "it's a WORD!"), ("Mia", "WORD")],
                                 [("Mia", "WORDs")], [("Sam", "dog"), ("Mia", "WORD")]])
    assert len(sent) == 4 and sent[0][0].startswith("https://media.giphy.com/media/")
    assert "Mia wins the game! Mia 3, Sam 1" in posted[-1]
    assert "Mia got it" in posted[2] and "Sam got it" in posted[4] and "Mia 1, Sam 1" in posted[4]
    assert not game.on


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
    assert "I'll stop the game here. Score: Mia 1." in posted[-1] and not game.on


def test_stopped_it_says_nothing_more():
    posted, sent, _ = played([[("Mia", None)]])
    assert len(posted) == 2 and len(sent) == 1


def test_it_ends_when_the_bot_has_left():
    game = GifGame(lambda text: False, lambda *gif: False, GIFS, lambda seconds: None)
    game.on = True
    game.run()
    assert not game.on


def test_only_the_first_right_answer_counts_and_none_between_rounds():
    game = GifGame(None, None, GIFS)
    game.on, game.answer = True, "owl"
    assert not game.hear("Mia", "eagle") and game.hear("Sam", "Owl") and not game.hear("Mia", "owl")
    assert dict(game.score) == {"Sam": 1}


def test_what_counts_as_right():
    for text, word in (("ELEPHANT!!", "elephant"), ("an elephant", "elephant"), ("elephants", "elephant"),
                       ("elefant", "elephant"), ("pengiun", "penguin"), ("bunny", "rabbit"), ("bike", "bicycle"),
                       ("I think it's an owl", "owl"), ("a hot air balloon", "balloon")):
        assert is_right(text, word), text
    for text, word in (("", "owl"), ("bowl", "owl"), ("cat dog cow pig owl horse", "owl"), ("tiger", "turtle"),
                       ("(voice message) owl", "owl"), ("dolphin", "penguin"), ("bowling", "boxing")):
        assert not is_right(text, word), text


def test_its_gifs_are_usable():
    for kind, words in gif_game.GIFS.items():
        assert len(words) >= 5, kind
        for word, found in words.items():
            assert found and all(gif.isalnum() and 0.3 < ratio < 4 for gif, ratio in found), word
    known = {word for words in gif_game.GIFS.values() for word in words}
    assert set(gif_game.ALSO) <= known, set(gif_game.ALSO) - known
