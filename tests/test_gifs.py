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
