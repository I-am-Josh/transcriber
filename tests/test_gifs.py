import io
import json

import gifs


def giphy(data, asked=None):
    def open_url(request, timeout):
        if asked is not None:
            asked.append(request.full_url)
        return io.BytesIO(json.dumps({"data": data}).encode())
    return open_url


def test_finds_a_gif_fit_for_all_ages():
    asked = []
    gif = {"images": {"fixed_height": {"url": "https://media.giphy.com/a.gif", "width": "300", "height": "200"}}}
    assert gifs.find("happy cat", open_url=giphy([gif], asked), key=lambda: "k") == ("https://media.giphy.com/a.gif", 1.5)
    assert "q=happy+cat" in asked[0] and "rating=g" in asked[0]


def test_nothing_found_or_giphy_away_is_none():
    def away(request, timeout):
        raise OSError("no network")
    assert gifs.find("x", open_url=giphy([]), key=lambda: "k") is None
    assert gifs.find("x", open_url=away, key=lambda: "k") is None


def test_the_best_match_comes_first_and_the_same_one_only_when_all_were_sent():
    size = {"width": "300", "height": "200"}
    found = [{"id": f"funny{n}", "images": {"fixed_height": {**size, "url": f"u{n}"}}} for n in range(3)]
    assert [gifs.best(found)[0] for _ in range(5)] == ["u0", "u1", "u2", "u0", "u1"]
