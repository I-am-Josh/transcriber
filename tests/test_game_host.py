import json
import threading
import time
from types import SimpleNamespace

import game_host
from game_host import GameHost, steps_in


class Talk:
    """A game with Claude's replies given: `replies` are dicts, or functions of (host) for what happens while it thinks."""

    def __init__(self, replies, titled=lambda word, words: (f"gif of {word}", 1.0), draw=lambda of: f"<svg {of}>", quick=True):
        self.replies, self.chat, self.told, self.passed = list(replies), [], [], []
        self.host = GameHost(self.put("write"), self.put("gif"), self.put("draw"), draw, people=lambda: {"Mia", "Sam"},
                             pass_on=self.passed.extend, run=lambda: self.run, claude="claude",
                             find=lambda words: (f"any {words}", 1.0), titled=titled)

    def put(self, kind):
        return lambda what, *more: self.chat.append((kind, what)) or True

    def run(self, args, input, **kwargs):
        self.told.append(input)
        reply = self.replies.pop(0) if self.replies else {"over": True, "steps": [{"write": "END"}]}
        if callable(reply):
            reply = reply(self.host)
        result = reply if isinstance(reply, str) else json.dumps(reply)
        return SimpleNamespace(stdout=json.dumps({"type": "result", "result": result}), returncode=0)

    def play(self, *lines):
        """`lines`: (name, text) or (name, text, True) for said, each once the game waits for one."""
        self.host.start("a game", "Mia: play a game")
        for line in lines:
            self.waits()
            self.host.hear(line[0], line[1], len(line) > 2, line)
        thread = self.host.thread
        if thread:
            thread.join(3)
        assert not self.host.on
        return self.chat

    def waits(self):
        looked = len(self.told)
        until = time.time() + 2
        while time.time() < until and not (self.host.wake.is_set() is False and self.told and not self.host.heard and self.chat
                                           and len(self.told) >= looked and self.settled()):
            time.sleep(0.005)

    def settled(self):
        before = (len(self.told), len(self.chat))
        time.sleep(0.03)
        return before == (len(self.told), len(self.chat))


def quick(monkeypatch, wait=5.0):
    for name in ("GATHER", "IN_A_RACE"):
        monkeypatch.setattr(game_host, name, 0.01)
    monkeypatch.setattr(game_host, "SHORTEST", 0.01)
    monkeypatch.setattr(game_host, "WAIT", wait)


def test_a_race_is_won_by_the_first_right_answer_and_goes_on(monkeypatch):
    quick(monkeypatch)
    talk = Talk([{"steps": [{"write": "Capitals!"}, {"write": "Capital of France?"}], "answers": ["Paris"]},
                 {"steps": [{"write": "Mia wins!"}], "over": True}])
    chat = talk.play(("Mia", "I think it's Paris", True))
    assert chat == [("write", "Capitals!"), ("write", "Capital of France?"), ("write", "✅ Mia got it: Paris! That's 1 point so far."), ("write", "Mia wins!")]
    assert "a game" in talk.told[0] and "Mia: play a game" in talk.told[0] and "Mia was first" in talk.told[1]


def test_claude_judges_and_the_score_is_counted_for_it(monkeypatch):
    quick(monkeypatch)
    talk = Talk([{"steps": [{"write": "Funniest ending wins!"}], "secret": "x"},
                 {"points": {"sam": 2, "Nobody Here": 5, "Mia": "3"}, "steps": [{"write": "Ha!"}], "over": True}])
    chat = talk.play(("Sam", "a duck in a suit"))
    assert ("write", "✅ 2 points for Sam! That's 2 points so far.") in chat and talk.host.score == {"Sam": 2}
    assert "Sam (typed): a duck in a suit" in talk.told[1]


def test_the_gif_of_a_race_shows_its_answer_and_others_are_any(monkeypatch):
    quick(monkeypatch)
    talk = Talk([{"steps": [{"gif": "happy"}, {"draw": "a cat"}]}, {"steps": [{"gif": "owl bird"}], "answers": ["owl"]}])
    chat = talk.play(("Sam", "nice"), ("Sam", "owl"))
    assert chat[:3] == [("gif", "any happy"), ("draw", "<svg a cat>"), ("gif", "gif of owl")]
    assert "✅ Sam got it: owl!" in chat[3][1]


def test_without_its_gif_no_round_is_on_and_claude_is_told(monkeypatch):
    quick(monkeypatch)
    talk = Talk([{"steps": [{"write": "Round 1"}, {"gif": "x"}, {"write": "Go!"}], "answers": ["x"]}], titled=lambda *a: None)
    chat = talk.play()
    assert chat == [("write", "Round 1"), ("write", "END")] and "No GIF was found" in talk.told[1]


def test_a_reply_made_while_someone_won_is_not_sent(monkeypatch):
    quick(monkeypatch)
    def late(host):
        host.hear("Mia", "paris", False)
        return {"steps": [{"write": "A hint: Eiffel"}]}
    talk = Talk([{"steps": [{"write": "Q"}], "answers": ["Paris"]}, late])
    chat = talk.play(("Sam", "London"))
    assert ("write", "A hint: Eiffel") not in chat and "was not sent" in talk.told[2] and "Mia was first" in talk.told[2]


def test_a_hint_leaves_the_race_on_and_giving_up_ends_it(monkeypatch):
    quick(monkeypatch)
    first = {"steps": [{"write": "Q"}], "answers": ["Paris"]}
    chat = Talk([first, {"steps": [{"write": "A hint: Eiffel"}]}]).play(("Sam", "London"), ("Sam", "Paris"))
    assert "✅ Sam got it: Paris!" in chat[2][1]
    chat = Talk([first, {"steps": [{"write": "It was Paris."}], "answers": []}]).play(("Sam", "London"), ("Sam", "Paris"))
    assert not any("got it" in text for _, text in chat)


def test_it_moves_on_when_time_is_up_and_ends_when_nobody_plays(monkeypatch):
    quick(monkeypatch, wait=0.02)
    talk = Talk([{"steps": [{"write": "Q"}]}, {"steps": [{"write": "A hint"}]}, "PASS"])
    chat = talk.play()
    assert "Time is up" in talk.told[1] and "stop the game here" in chat[-1][1]


def test_when_time_is_up_it_judges_what_they_said(monkeypatch):
    quick(monkeypatch, wait=0.15)
    talk = Talk([{"steps": [{"draw": "a cat on the moon"}]}, "PASS"])
    talk.play(("Sam", "a cat in space"))
    assert "a cat in space" in talk.told[1] and "for you to judge" in talk.told[2]


def test_what_is_no_part_of_the_game_goes_to_the_other_half(monkeypatch):
    quick(monkeypatch)
    talk = Talk([{"steps": [{"write": "Q"}]}, {"pass_on": True, "over": True}])
    talk.play(("Sam", "covo, play the GIF game instead"))
    assert talk.passed == [("Sam", "covo, play the GIF game instead")]


def test_stopped_or_failing_it_ends(monkeypatch):
    quick(monkeypatch)
    talk = Talk([{"steps": [{"write": "Q"}]}])
    talk.host.start("a game")
    talk.waits()
    talk.host.stop()
    assert not talk.host.on and not talk.host.hear("Mia", "x", False)
    def broken(host):
        raise OSError
    talk = Talk([broken])
    assert "lost track" in talk.play()[-1][1]


def test_steps_in_takes_only_what_can_be_done():
    assert steps_in({"steps": [{"write": " hi "}, {"sing": "la"}, "x", {"gif": 3}, {"draw": "a cat"}]}) == [("write", "hi"), ("draw", "a cat")]
    assert steps_in({}) == [] and steps_in({"steps": "x"}) == []
