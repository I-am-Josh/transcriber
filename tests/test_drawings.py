import json
from types import SimpleNamespace

from drawings import Drawings, svg_in

SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 800"><rect width="800" height="800"/></svg>'


def drawn(answer):
    sent, posted = [], []
    result = json.dumps({"type": "result", "result": answer})
    drawings = Drawings(lambda *what: sent.append(what), posted.append, claude="claude",
                        run=lambda args, **kwargs: SimpleNamespace(stdout=result, returncode=0))
    drawings.draw("a cat")
    return sent, posted


def test_sends_what_claude_draws():
    assert drawn(f"```svg\n{SVG}\n```") == ([(SVG, "a cat")], [])


def test_says_so_when_there_is_no_picture():
    for answer in ("NO", "<svg><rect></svg>", SVG.replace("</svg>", "")):
        sent, posted = drawn(answer)
        assert sent == [] and "couldn't draw" in posted[0]


def test_only_a_whole_svg_counts():
    assert svg_in(f"Here: {SVG}") == SVG
    assert svg_in("<svg><rect/></svg>") is None  # without its namespace no browser shows it
