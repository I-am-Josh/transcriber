import json
import subprocess

import pytest

import moderation
from moderation import GRACE, GRACE_ALOUD, Moderator, chat_warning


class Group:
    def __init__(self):
        self.now, self.answer, self.connected = 100.0, [], True
        self.posted, self.removed, self.asked = [], [], []
        self.moderator = Moderator(self.post, lambda *who: self.removed.append(who),
                                   run=self.run, claude="claude", clock=lambda: self.now)

    def post(self, text):
        if self.connected:
            self.posted.append(text)
        return self.connected

    def run(self, args, input, **kwargs):
        self.asked.append(input)
        if isinstance(self.answer, Exception):
            raise self.answer
        return subprocess.CompletedProcess(args, 0, json.dumps({"result": json.dumps(self.answer)}), "")

    def decide(self, action, kind, n=1):
        self.answer = [{"n": n, "action": action, "kind": kind, "reason": "why"}]
        self.moderator.check()

    def shown(self):
        """The new lines Claude was last shown."""
        return [json.loads(line) for line in self.asked[-1].split("NEW\n")[1].splitlines()]


@pytest.fixture
def group():
    return Group()


def test_a_spammer_is_removed_with_their_messages(group):
    group.moderator.hear_chat("Sam", "Earn $500 a day!", "m1", ["Buy my course"])
    group.decide("remove", "spam")
    assert group.removed == [("Sam", "why", "m1", True)]
    [line] = group.shown()
    assert (line["in_conversation"], line["earlier"], line["how"]) == (False, ["Buy my course"], "typed")


def test_who_has_spoken_in_the_call_is_in_the_conversation(group):
    group.moderator.hear_voice("Sam", "I make websites for a living.")
    group.moderator.hear_chat("Sam", "Here's mine: sam.dev", "m1")
    group.decide("leave", "spam", 2)
    assert [line["in_conversation"] for line in group.shown()] == [False, True]
    assert not (group.removed or group.posted)


def test_rude_in_the_chat_is_warned_once_then_removed_keeping_their_messages(group):
    group.moderator.hear_chat("Sam", "You idiot", "m1")
    group.decide("warn", "conduct")
    assert group.posted == [chat_warning("Sam")] and group.removed == []
    group.now += 1  # may have been sent before they saw it
    group.moderator.hear_chat("Sam", "Total idiot", "m2")
    group.decide("warn", "conduct")
    assert len(group.posted) == 1 and group.removed == []
    group.now += GRACE
    group.moderator.hear_chat("Sam", "Still an idiot", "m3")
    group.decide("warn", "conduct")
    assert group.shown()[0]["warned"] is True
    assert group.removed == [("Sam", "why", "m3", False)] and len(group.posted) == 1


def test_a_threat_in_the_chat_needs_no_warning(group):
    group.moderator.hear_chat("Sam", "…", "m1")
    group.decide("remove", "conduct")
    assert group.removed == [("Sam", "why", "m1", False)]


def test_a_voice_message_may_be_misheard_so_it_gets_a_warning_first(group):
    group.moderator.hear_chat("Sam", "(voice message) …", "m1")
    group.decide("remove", "conduct")
    assert group.removed == [] and group.posted == [chat_warning("Sam")]


def test_aloud_nobody_is_removed_before_they_could_read_a_warning(group):
    def says():
        group.moderator.hear_voice("Sam", "…")
        group.decide("remove", "conduct")

    says()
    assert group.posted == [chat_warning("Sam")] and group.removed == []
    group.now += GRACE_ALOUD - 1
    says()
    assert len(group.posted) == 1 and group.removed == []
    group.now += 2
    says()
    assert len(group.posted) == 1 and group.removed == [("Sam", "why", None, False)]


def test_an_ad_said_aloud_gets_its_own_warning(group):
    group.moderator.hear_voice("Sam", "…")
    group.decide("remove", "spam")
    assert group.posted == ["Sam, no advertising here, please. If it happens again, I'll remove you from the group."]


def test_nothing_is_done_when_unsure_who_said_it_or_to_josh(group):
    group.moderator.hear_voice(None, "…")
    group.decide("remove", "conduct")
    group.moderator.hear_voice("Josh", "…")
    group.decide("warn", "conduct")
    assert not (group.removed or group.posted)


def test_one_action_each_and_only_about_the_lines_given(group):
    group.moderator.hear_chat("Sam", "Ad", "m1")
    group.moderator.hear_chat("Sam", "Ad", "m2")
    group.answer = [{"n": n, "action": "remove", "kind": "spam", "reason": "why"} for n in (1, 2, 3, 0, "1")]
    group.moderator.check()
    assert group.removed == [("Sam", "why", "m1", True)]


def test_a_failed_check_is_tried_again_but_not_for_ever(group):
    group.moderator.hear_chat("Sam", "Ad", "m1")
    group.answer = RuntimeError("offline")
    with pytest.raises(RuntimeError):
        group.moderator.check()
    group.decide("remove", "spam")
    assert len(group.removed) == 1
    group.moderator.hear_chat("Ann", "Hi", "m2")
    group.now += moderation.TOO_OLD
    group.answer = RuntimeError("offline")
    with pytest.raises(RuntimeError):
        group.moderator.check()
    assert group.moderator.new == []


def test_a_warning_that_could_not_be_posted_does_not_count(group):
    group.connected = False
    group.moderator.hear_voice("Sam", "…")
    group.decide("warn", "conduct")
    group.connected = True
    group.now += 60
    group.moderator.hear_voice("Sam", "…")
    group.decide("warn", "conduct")
    assert group.removed == [] and group.posted == [chat_warning("Sam")]
