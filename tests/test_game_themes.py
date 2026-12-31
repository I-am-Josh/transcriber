import json
from types import SimpleNamespace

from game_themes import Round, Theme, answers_in, labelled


def gif(title):
    size = {"url": f"https://media.giphy.com/{title}", "width": "300", "height": "200"}
    return {"title": title, "images": {"fixed_height": size, "fixed_height_still": size}}


def theme(replies, titles):
    """`replies`: what Claude says to each kind of question."""
    def run(args, **kwargs):
        listing = "You prepare a guessing game" in args[args.index("--system-prompt") + 1]
        return SimpleNamespace(stdout=json.dumps({"type": "result", "result": replies[0 if listing else 1]}), returncode=0)
    made = Theme("actors", claude="claude", run=run, search=lambda words, most: [gif(t) for t in titles],
                 fetch=lambda url: {"type": "image", "source": {}})
    made.look()
    return made


ONE = json.dumps({"kind": "actor", "answers": [{"answer": "Tom Cruise", "also": ["Cruise"], "search": "tom cruise"}]})


def test_uses_the_gif_claude_picks_of_those_labelled_with_the_answer():
    made = theme([ONE, "[2, 1]"], ["Happy Dog GIF", "Tom Cruise Wow GIF", "Tom Cruise Run GIF"])
    assert made.next(1) == Round("actor", "Tom Cruise", ("cruise",), "https://media.giphy.com/Tom Cruise Run GIF", 1.5)
    assert made.next(1) is None and made.next(1) is None


def test_nothing_good_nothing_labelled_or_refused_gives_no_rounds():
    assert theme([ONE, "[]"], ["Tom Cruise GIF"]).next(1) is None
    assert theme([ONE, "[1]"], ["Happy Dog GIF"]).next(1) is None
    assert theme(["NO", "[1]"], ["Tom Cruise GIF"]).next(1) is None


def test_reads_only_a_usable_answer():
    assert answers_in(ONE)[0] == "actor"
    for bad in ("NO", "{", '{"answers": []}', '{"kind": "x", "answers": 3}'):
        assert answers_in(bad)[1] == []


def test_labelled_by_any_longer_word_of_it():
    assert labelled({"title": "Cruise Control GIF"}, "Tom Cruise") and labelled({"title": "Up GIF"}, "Up")
    assert not labelled({"title": "Tom Hanks GIF"}, "Tom Cruise") and not labelled({}, "Up")
