import json
from types import SimpleNamespace

from game_themes import Round, Theme, answers_in, titled_gif


def gif(title):
    size = {"url": f"https://media.giphy.com/{title}", "width": "300", "height": "200"}
    return {"id": title, "title": title, "images": {"fixed_height": size}}


def theme(reply, titles):
    """`reply`: what Claude says the answers are. The theme, and what Claude was asked."""
    asked = []

    def run(args, input, **kwargs):
        asked.append(input)
        return SimpleNamespace(stdout=json.dumps({"type": "result", "result": reply}), returncode=0)
    made = Theme("actors", claude="claude", run=run, search=lambda words, most: [gif(t) for t in titles])
    made.look()
    return made, asked


ONE = json.dumps({"kind": "actor", "answers": [{"answer": "Tom Cruise", "also": ["Cruise"], "search": "tom cruise"}]})


def test_uses_the_first_gif_called_by_the_answer_and_nobody_looks_at_it():
    made, asked = theme(ONE, ["Happy Dog GIF", "Cruise Ship GIF", "Cruise Wow GIF by Tom", "Tom Cruise Run GIF"])
    assert made.next(1) == Round("actor", "Tom Cruise", ("cruise",), "https://media.giphy.com/Cruise Ship GIF", 1.5)
    assert made.next(1) is None and made.next(1) is None
    assert len(asked) == 1 and "Answers: 5" in asked[0]  # for three rounds


def test_one_called_by_all_of_it_comes_first():
    gifs_found = [gif(title) for title in ("Lion GIF", "Happy Lion King GIF")]
    assert titled_gif("The Lion King", "the lion king", lambda words, most: gifs_found)[0].endswith("Happy Lion King GIF")


def test_searched_by_the_answer_itself_when_the_words_bring_none():
    asked = []
    found = titled_gif("Up", "up pixar house film", lambda words, most: asked.append(words) or ([gif("Up GIF")] if words == "Up" else []))
    assert found and asked == ["up pixar house film", "Up"]


def test_none_called_by_it_or_refused_gives_no_rounds():
    assert theme(ONE, ["Happy Dog GIF"])[0].next(1) is None
    assert theme("NO", ["Tom Cruise GIF"])[0].next(1) is None


def test_reads_only_a_usable_answer():
    assert answers_in(ONE)[0] == "actor"
    for bad in ("NO", "{", '{"answers": []}', '{"kind": "x", "answers": 3}'):
        assert answers_in(bad)[1] == []


def test_called_by_any_longer_word_of_it_or_a_short_one_alone():
    def found(title, word):
        return titled_gif(word, word, lambda words, most: [gif(title)]) is not None
    assert found("Cruise Control GIF", "Tom Cruise") and found("Up GIF", "Up")
    assert not found("Tom Hanks GIF", "Tom Cruise") and not found("", "Up")
