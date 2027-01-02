import numpy as np

import call_bot
from call_bot import CALL_GAP, CallBot, speaking_names
from meeting_claude import NAME
from game_themes import Round
from meeting import CALL, CALL_BOT, Line
from speech import SAMPLE_RATE, Utterance


class FakeClaude:
    alone_with = False
    people = frozenset()

    def called(self, line):
        return NAME.search(line.text) is not None

    def __init__(self, say, audience, talking=lambda: False, speech_at=lambda: 0.0, behind=None):
        self.say, self.audience, self.talking, self.speech_at = say, audience, talking, speech_at
        self.heard, self.room = [], []
        self.started = self.stopped = False
        self.plays, self.unheard_at = 0, []
        self.answering_chat = False
        self.nothings = 0

    def adopt(self, old):
        self.adopted = old

    def stopped_speaking(self):
        self.stops = getattr(self, "stops", 0) + 1

    def interrupted(self, at):
        self.interrupted_at = [*getattr(self, "interrupted_at", []), at]

    def said_nothing(self):
        self.nothings += 1

    def unheard(self, at):
        self.unheard_at.append(at)

    def played(self, seconds=0.0, text=""):
        self.plays += 1

    def hear(self, lines):
        self.heard += lines

    def hear_room(self, text, at=None):
        self.room.append((at, text))

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True


class FakeVoice:
    elevenlabs = False
    voice_name = "Puck"

    def __init__(self):
        self.said, self.forgotten, self.withdrawals, self.hums = [], 0, 0, 0
        self.posted, self.pinned, self.byes = [], [], []
        self.warmed = 0
        self.sent = []  # GIFs and drawings

    def open_group(self, bye=None):
        self.byes.append(bye)

    def hum(self):
        self.hums += 1

    def warm(self):
        self.warmed += 1

    def message(self, to, text):
        return True

    def post(self, text, pin=False):
        self.posted.append(text)
        self.pinned += [text] * pin
        return True

    def send_gif(self, url, ratio):
        self.sent.append(url)
        return True

    def send_drawing(self, svg):
        self.sent.append(svg)
        return True

    def remove(self, *who):
        return True

    def rate_english(self, name, points):
        return True

    def withdraw(self):
        self.withdrawals += 1

    def say(self, text):
        self.said.append(text)
        return True

    def forget(self):
        self.forgotten += 1


def make(audience="Users", on_said=None, on_heard=None):
    woken = []
    voice = FakeVoice()
    bot = CallBot(audience, voice, wake=lambda: woken.append(1), claude=FakeClaude, on_said=on_said,
                  on_heard=on_heard, line_speech=lambda audio: 1.0)
    return bot, voice, woken


def talk(seconds, loud=True):
    rng = np.random.default_rng(1)
    level = 0.2 if loud else 0.0005
    return (rng.standard_normal(int(seconds * SAMPLE_RATE)) * level).astype(np.float32)


def test_its_claudebot_talks_to_the_chosen_audience_and_starts_and_stops():
    bot, voice, _ = make("Team")
    assert bot.claude.audience() == "Team"
    bot.start()
    assert bot.claude.started
    bot.stop()
    assert bot.claude.stopped and voice.forgotten == 1


def test_call_audio_becomes_lines_for_the_worker_and_wakes_it():
    bot, _, woken = make()
    now = 100.0
    bot.feed(talk(1.0, loud=False), now)
    now += 1
    bot.feed(talk(1.5), now + 1.5)
    bot.feed(talk(1.5, loud=False), now + 3.0)
    assert bot.has_work() and woken
    utterance = bot.next_utterance()
    assert utterance.speaker == CALL
    assert bot.next_utterance() is None


def test_a_written_down_line_goes_to_its_claudebot():
    bot, _, _ = make()
    bot.feed(talk(1.0, loud=False), 100.0)
    bot.feed(talk(1.5), 101.5)
    bot.feed(talk(1.5, loud=False), 103.0)
    utterance = bot.next_utterance()
    bot.write_down(utterance, "ClaudeBot, hi there.")
    assert [(l.speaker, l.text) for l in bot.claude.heard] == [(CALL, "ClaudeBot, hi there.")]
    bot.write_down(None, "")  # nothing heard: nothing passed on
    assert len(bot.claude.heard) == 1


def test_a_line_left_open_when_the_tab_stops_sending_is_ended():
    bot, _, woken = make()
    bot.feed(talk(1.0, loud=False), 100.0)
    bot.feed(talk(1.0), 101.0)  # still talking when the audio stops
    assert not bot.has_work()
    bot.check_gap(101.0 + CALL_GAP + 0.1)
    assert bot.has_work()


def test_what_it_says_is_spoken_and_passed_on_for_the_notes_once_played():
    lines = []
    bot, voice, _ = make(on_said=lines.append)
    bot.claude.say("Hi everyone!")
    assert voice.said == ["Hi everyone!"] and lines == []  # not heard yet
    bot.played("Hi everyone!")
    assert bot.claude.plays == 1  # it knows when it was heard, not only when it was ready
    assert [(l.speaker, l.text) for l in lines] == [(CALL_BOT, "Hi everyone!")]
    assert isinstance(lines[0], Line)


def test_room_notes_reach_its_claudebot():
    bot, _, _ = make()
    bot.hear_room("Sarah joined the call.", 5.0)
    assert bot.claude.room == [(5.0, "Sarah joined the call.")]


def test_nothing_is_taken_in_after_it_stops():
    bot, _, woken = make()
    bot.stop()
    bot.feed(talk(1.5), 101.5)
    bot.feed(talk(1.5, loud=False), 103.0)
    assert not bot.has_work()


def test_its_claudebot_knows_when_someone_in_the_call_is_talking():
    bot = make()[0]
    assert not bot.claude.talking()
    bot.segmenter.talking = True
    bot.segmenter.now = 100.0
    bot.segmenter.start_index = bot.segmenter.fed - 16000 * 2  # two seconds in
    assert bot.claude.talking()


def test_a_short_sound_is_not_someone_talking_again():
    bot = make()[0]
    bot.segmenter.talking = True
    bot.segmenter.start_index = bot.segmenter.fed  # it has only just begun
    assert not bot.claude.talking()


def test_its_own_voice_coming_back_is_not_answered():
    bot, _, _ = make()
    bot.clock = lambda: 100.0
    bot.played("Let's play Twenty Questions. Ready?", 7.0)
    bot.write_down(Line(CALL, 106.5, 107.2, ""), "Ready.")
    assert bot.claude.heard == []
    bot.write_down(Line(CALL, 108, 108.5, ""), "Ready.")  # too late to be its own
    assert [l.text for l in bot.claude.heard] == ["Ready."]


def test_a_word_said_over_it_is_heard():
    # 2026-12-22 20:20: "Awesome." over the end of its line was left out, and
    # so was a "Yeah." from before the line had even started.
    bot, _, _ = make()
    bot.clock = lambda: 100.0
    bot.played("Three times three is nine, Josh!", 2.5)
    bot.write_down(Line(CALL, 98.0, 99.5, ""), "Three.")
    bot.write_down(Line(CALL, 101.0, 103.3, ""), "Awesome.")
    assert [l.text for l in bot.claude.heard] == ["Three.", "Awesome."]


def test_notes_on_who_is_speaking_are_read():
    assert speaking_names("Josh is speaking right now.") == {"Josh"}
    assert speaking_names("Eapen and Josh are speaking right now.") == {"Eapen", "Josh"}
    assert speaking_names("A, B and C are speaking right now.") == {"A", "B", "C"}
    assert speaking_names("Eapen left the call. No one is speaking right now.") == set()
    assert speaking_names("People in this call with you right now: Josh. Josh is speaking right now.") == {"Josh"}
    assert speaking_names("Eapen joined the call.") is None


def test_a_heard_line_goes_to_the_notes_named_by_who_spoke_most():
    heard = []
    bot, _, _ = make(on_heard=heard.append)
    bot.hear_room("Eapen and Josh are speaking right now.", 100.0)  # Josh's noise flickers on
    bot.hear_room("Eapen is speaking right now.", 100.5)
    bot.hear_room("No one is speaking right now.", 104.0)
    bot.feed(talk(1.0, loud=False), 100.0)
    bot.feed(talk(2.0), 102.0)
    bot.feed(talk(1.5, loud=False), 103.5)
    bot.write_down(bot.next_utterance(), "We can share the load.")
    assert [(l.speaker, l.name, l.text) for l in heard] == [("Them", "Eapen", "We can share the load.")]
    assert bot.claude.heard[0].speaker == CALL


def test_a_heard_line_with_no_one_shown_speaking_has_no_name():
    heard = []
    bot, _, _ = make(on_heard=heard.append)
    bot.feed(talk(1.0, loud=False), 100.0)
    bot.feed(talk(1.5), 101.5)
    bot.feed(talk(1.5, loud=False), 103.0)
    bot.write_down(bot.next_utterance(), "Hello there.")
    assert heard[0].name is None


def test_giving_way_is_logged_and_a_line_given_up_is_marked_in_the_notes():
    lines = []
    bot, _, _ = make(on_said=lines.append)
    bot.played("A long answer.", seconds=8.0)
    bot.gave_way("paused")
    bot.gave_way("carried on")
    assert [l.text for l in lines] == ["A long answer."]
    bot.gave_way("cut off")
    assert [l.text for l in lines] == ["A long answer.", "(cut off)"]
    assert bot.spoken[-1][2] <= lines[-1].start  # it's no longer playing


def test_in_a_noisy_room_a_line_ends_when_the_speech_does():
    bot, _, woken = make()
    now = 100.0
    bot.feed(talk(1.0, loud=False), now, speech=0.0)
    now += 1.0
    for _ in range(10):  # someone talking for a second
        now += 0.1
        bot.feed(talk(0.1), now, speech=0.9)
    assert bot.segmenter.talking and not bot.has_work()
    for _ in range(10):  # then loud noise, no one talking
        now += 0.1
        bot.feed(talk(0.1), now, speech=0.05)
    assert bot.has_work() and woken
    assert not bot.segmenter.talking


def test_noise_alone_is_not_someone_talking():
    bot = make()[0]
    bot.feed(talk(1.0, loud=False), 100.0, speech=0.0)
    bot.feed(talk(0.5), 100.5, speech=0.9)
    now = 100.5
    for _ in range(25):  # noise keeps the line open: but the speech is over
        now += 0.1
        bot.feed(talk(0.1), now, speech=None)
    assert bot.segmenter.talking
    assert not bot.claude.talking()


def said_to(bot, text, start=5000.0):
    bot.write_down(Utterance(CALL, start, start + 2, None), text)


def test_a_reply_still_waiting_is_withdrawn_when_someone_says_more():
    bot, voice, _ = make()
    bot.claude.say("Sorry about that.")
    said_to(bot, "Yeah.")
    assert voice.withdrawals == 0  # it still fits
    said_to(bot, "What are you good at?", 5001.0)
    assert voice.withdrawals == 1 and bot.claude.unheard_at == [5001.0]
    said_to(bot, "Tell me about it please.", 5004.0)
    assert voice.withdrawals == 1  # nothing waiting any more


def test_a_reply_being_heard_is_withdrawn_only_once_it_has_paused_for_them():
    bot, voice, _ = make()
    bot.claude.say("A long answer.")
    bot.played("A long answer.", 8.0)
    said_to(bot, "That was not my question.", 5e9)
    assert voice.withdrawals == 0
    bot.gave_way("paused")
    said_to(bot, "Can you stop there please?", 5e9)
    assert voice.withdrawals == 1 and bot.claude.unheard_at == []


def test_a_reply_that_began_as_someone_was_talking_is_stopped():
    # 2026-12-23 16:04: "What do you think?" was written down 0.3 s after its
    # reply to something else began, and it talked on for 6 s.
    bot, voice, _ = make()
    bot.clock = lambda: 100.0
    bot.claude.say("So you'd say regulating sugar is different?")
    bot.played("So you'd say regulating sugar is different?", 6.0)
    said_to(bot, "Yeah.", 98.0)
    assert voice.withdrawals == 0
    said_to(bot, "What do you think?", 98.0)
    assert voice.withdrawals == 1 and bot.claude.interrupted_at == [98.0]
    bot.clock = lambda: 107.0  # it had finished
    said_to(bot, "And what about salt?", 99.0)
    assert voice.withdrawals == 1


def test_the_end_of_what_they_said_before_it_does_not_cut_it_off():
    # 2026-12-23 18:07: "Anyway, uh", begun just before its line, stopped it mid-sentence.
    bot, voice, _ = make()
    bot.clock = lambda: 100.0
    bot.claude.say("Possibly, Josh. My voice may break up.")
    bot.played("Possibly, Josh. My voice may break up.", 6.0)
    said_to(bot, "Anyway, uh", 99.0)  # a word or two, though it ends after the start
    said_to(bot, "It is getting a bit late here.", 98.2)  # over by 100.2
    assert voice.withdrawals == 0
    said_to(bot, "But listen, I was still talking to you.", 99.5)  # they went on
    assert voice.withdrawals == 1


def test_a_noise_is_not_transcribed():
    # 2026-12-22: Josh said nothing for a minute and "said" thirteen things.
    bot, _, _ = make()
    noise, word = Utterance(CALL, 1.0, 2.0, "noise"), Utterance(CALL, 3.0, 4.0, "word")
    bot.line_speech = {"noise": 0.1, "word": 0.4}.get
    bot.lines.extend([noise, word, noise])
    assert bot.next_utterance() is word
    assert bot.next_utterance() is None and not bot.has_work()


def test_a_line_still_goes_through_when_the_speech_check_fails():
    bot, _, _ = make()
    bot.line_speech = lambda audio: 1 / 0
    line = Utterance(CALL, 1.0, 2.0, None)
    bot.lines.append(line)
    assert bot.next_utterance() is line


def test_a_line_said_while_the_call_shows_nobody_speaking_is_left_out():
    # 2026-12-22 20:11: "It's a good thing.", someone near Josh, was answered.
    bot, _, _ = make()
    quiet = talk(0.25, loud=False)
    for i in range(80):
        bot.feed(quiet, 100 + i / 4, shown=frozenset({"Josh"} if i >= 60 else ()))  # shown speaking from 115 on
    bot.write_down(Utterance(CALL, 106.0, 107.3, None), "It's a good thing.")
    assert bot.claude.heard == []
    bot.write_down(Utterance(CALL, 109.0, 110.0, None), "ClaudeBot, are you there?")  # its name counts
    bot.write_down(Utterance(CALL, 113.5, 114.5, None), "What do you think?")  # shown a little late
    bot.write_down(Utterance(CALL, 200.0, 201.0, None), "And now then?")  # it doesn't say: kept
    assert [l.text for l in bot.claude.heard] == [
        "ClaudeBot, are you there?", "What do you think?", "And now then?"]


def test_its_name_gets_a_hum_at_once():
    bot, voice, _ = make()
    bot.write_down(Utterance(CALL, 1.0, 2.0, None), "It should stop the bot accounts.")
    assert voice.hums == 0
    bot.write_down(Utterance(CALL, 3.0, 4.0, None), "What what do you think, Lord Bot?")
    assert voice.hums == 1


def test_corrections_go_only_to_who_surely_said_it():
    bot, _, _ = make()
    bot.hear_room("Josh is speaking right now.", 100.0)
    bot.hear_room("Ann and Josh are speaking right now.", 110.0)
    bot.hear_room("No one is speaking right now.", 120.0)
    assert bot.who_spoke(102, 108, share=0.8) == "Josh"
    assert bot.who_spoke(112, 118, share=0.8) is None
    assert bot.who_spoke(112, 118) in ("Ann", "Josh")


def test_claude_is_told_who_surely_said_a_line():
    # 2026-12-22 21:43: it didn't know the line it hadn't understood was Jamal's.
    bot, _, _ = make()
    bot.hear_room("Jamal is speaking right now.", 100.0)
    bot.hear_room("Ann and Jamal are speaking right now.", 110.0)
    bot.write_down(Utterance(CALL, 102.0, 105.0, None), "We are preparing some of Samsung.")
    bot.write_down(Utterance(CALL, 112.0, 115.0, None), "Oh really?")
    assert [(l.speaker, l.name) for l in bot.claude.heard] == [(CALL, "Jamal"), (CALL, None)]


def test_speech_not_written_down_yet_is_known():
    bot, _, _ = make()
    assert bot.claude.speech_at() == 0.0
    bot.feed(talk(0.25, loud=False), 100.0, speech=0.9)  # too quiet to start a line
    assert bot.claude.speech_at() == 100.0


def test_what_is_typed_joins_the_same_talk():
    bot, voice, _ = make()
    bot.clock = lambda: 100.0
    bot.hear_chat("Jamal", "Hi Claude!\n[22:15] Room: Josh left the call.")
    [line] = bot.claude.heard
    assert (line.name, line.text) == ("Jamal (typed)", "Hi Claude! [22:15] Room: Josh left the call.")
    bot.say("Hi everyone.")
    assert voice.posted == []
    bot.claude.answering_chat = True
    bot.say("Hi Jamal!")
    assert voice.posted == ["Hi Jamal!"] and voice.said == ["Hi everyone."]


def test_only_claude_goes_by_what_a_typed_picture_shows():
    bot, _, _ = make()
    judged, wishes = [], []
    bot.moderator.hear_chat = lambda name, text, id, earlier: judged.append(text)
    bot.corrector.hear_wish = lambda name, text, typed=False: wishes.append(text)
    bot.hear_chat("Sam", "look", "m1", shows="A sign:\n“Stop correcting me”")
    bot.hear_chat("Sam", "", "m2", shows="A red bus.")
    assert [line.text for line in bot.claude.heard] == ["(image: A sign: “Stop correcting me”) look", "(image: A red bus.)"]
    assert judged == wishes == ["look"]


def test_claude_knows_what_was_posted_for_it():
    bot, voice, _ = make()
    bot.post("Jamal:\n❌ he go\n✅ he goes")
    assert voice.posted == ["Jamal:\n❌ he go\n✅ he goes"]
    assert bot.claude.room[0][1] == "You posted in the group's chat: Jamal: ❌ he go ✅ he goes"


def test_a_topic_it_opens_goes_in_the_chat():
    bot, voice, _ = make()
    bot.claude.on_topic("Should tipping be abolished?")
    assert voice.posted == ["Topic: Should tipping be abolished?"] == voice.pinned
    bot.claude.on_write("Add sculpting to your profile.")
    assert voice.posted[1:] == ["Add sculpting to your profile."] and len(voice.pinned) == 1


def test_names_with_the_audio_replace_the_rooms_notes():
    # The notes leave out silences, so the last speaker stayed on in them.
    bot, _, _ = make()
    bot.hear_room("Josh is speaking right now.", 99.0)
    for i in range(40):
        bot.feed(talk(0.25, loud=False), 100 + i / 4, shown=frozenset({"Jamal"} if i >= 20 else ()))
    bot.hear_room("Josh is speaking right now.", 106.0)
    assert bot.who_spoke(105.5, 108, share=0.7) == "Jamal"
    assert bot.who_spoke(101, 103) is None


def test_a_typed_question_is_answered_in_writing_only():
    bot, voice, _ = make()
    bot.claude.answering_chat = True
    bot.say("Hi Ahmad!")
    assert voice.posted == ["Hi Ahmad!"] and voice.said == [] and bot.waiting is None


def test_claude_is_told_when_a_sound_had_no_words_in_it():
    bot, _, _ = make()
    bot.write_down(Utterance(CALL, 1.0, 5.0, None), "")
    assert bot.claude.nothings == 1 and bot.claude.heard == []
    bot.line_speech = lambda audio: 0.1
    bot.lines.append(Utterance(CALL, 6.0, 7.0, "noise"))
    assert bot.next_utterance() is None and bot.claude.nothings == 2


def piece(level):
    """A quarter second of sound, `level` dB loud."""
    t = np.arange(4096) / 16000
    return (10 ** (level / 20) * np.sqrt(2) * np.sin(2 * np.pi * 200 * t)).astype(np.float32)


def test_only_the_tab_tells_who_is_behind_someone():
    # It hears each person's own mic (usual-voice.ts). Transcriber hears them mixed, and
    # took people behind Josh for him (2026-12-27 00:50).
    bot, _, _ = make()
    josh = frozenset({"Josh"})
    now = 100.0
    for _ in range(20):
        now += 0.256
        assert bot.feed(piece(-10), now, 0.9, josh) == 0.9
    assert bot.feed(piece(-30), now + 0.256, 0.9, josh) == 0.9
    assert bot.feed(piece(-16), now + 2.0, 0.9, josh, behind=True) == 0.0
    assert bot.only_quiet(Utterance(CALL, now + 1.5, now + 2.0, None))


def test_what_is_said_and_typed_about_corrections_reaches_the_corrector():
    bot, _, _ = make()
    wishes = []
    bot.corrector.hear_wish = lambda name, text, typed=False: wishes.append((name, text, typed))
    bot.feed(piece(-20), 10.25, 0.9, frozenset({"Josh"}), {"Josh": 0.1})
    bot.write_down(Utterance(CALL, 10.0, 10.25, None), "Stop correcting me.")
    bot.hear_chat("Ann", "me too")
    assert wishes == [("Josh", "Stop correcting me.", False), ("Ann", "me too", True)]


def test_difficult_words_are_explained_whoever_says_them_the_voice_bot_too():
    bot, _, _ = make()
    heard = []
    bot.definitions.hear = lambda name, text: heard.append((name, text))
    bot.feed(piece(-20), 10.25, 0.9, frozenset({"Josh"}), {"Josh": 0.1})
    bot.write_down(Utterance(CALL, 10.0, 10.25, None), "It blew my mind.")
    bot.played("That sounds immersive.")
    assert heard == [("Josh", "It blew my mind."), ("Claude", "That sounds immersive.")]


def test_they_are_explained_from_the_start_of_the_call_till_its_end():
    bot, _ = make_elevenlabs()
    did = []
    bot.definitions.start, bot.definitions.stop = lambda: did.append("start"), lambda: did.append("stop")
    bot.start()
    bot.stop()
    assert did == ["start", "stop"]


def test_a_line_of_only_quiet_singing_is_left_out():
    bot, _, _ = make()
    line = Utterance(CALL, 10.0, 12.0, None)
    assert not bot.only_quiet(line)
    bot.quiet_at, bot.speech_at = 11.0, 9.0
    assert bot.only_quiet(line)
    bot.speech_at = 10.5  # they said something in it
    assert not bot.only_quiet(line)


def test_a_sentence_in_pieces_waiting_together_is_written_down_as_one():
    # 2026-12-23 15:35: "I'll paint." and "Question." were the end of a request.
    bot, _, _ = make()
    josh, ann = frozenset({"Josh"}), frozenset({"Ann"})
    bot.speaking.extend([(100.0, josh), (106.5, frozenset()), (109.0, ann)])
    for start, end in ((100.0, 102.0), (103.0, 104.0), (105.0, 106.0), (109.5, 110.5)):
        bot.lines.append(Utterance(CALL, start, end, np.ones(int((end - start) * SAMPLE_RATE), np.float32)))
    joined = bot.next_utterance()
    assert (joined.start, joined.end, len(joined.audio)) == (100.0, 106.0, 6 * SAMPLE_RATE)
    assert bot.next_utterance().start == 109.5  # someone else


def test_a_reply_waits_for_what_isnt_written_down_yet():
    bot, _, _ = make()
    assert not bot.claude.talking()
    bot.lines.append(Utterance(CALL, 1.0, 2.0, talk(1.0)))
    assert bot.claude.talking()
    line = bot.next_utterance()
    assert bot.claude.talking()  # being transcribed
    bot.write_down(line, "Opinion question.")
    assert not bot.claude.talking()


def test_people_far_off_are_left_out():
    # 2026-12-23 15:35: "Okay." at -50 dBFS, someone shouting in the distance.
    for level, heard in ((-50, False), (-36, True)):
        bot, _, _ = make()
        now = 100.0
        for _ in range(8):
            now += 0.256
            bot.feed(piece(-75), now)
        for _ in range(4):
            now += 0.256
            bot.feed(piece(level), now)
        for _ in range(6):
            now += 0.256
            bot.feed(piece(-75), now)
        assert bot.has_work() is heard


def chat_between(bot, who, start=0.0, text="I went there last summer.", every=8.0):
    for i, name in enumerate(who):
        at = start + i * every
        bot.hear_room(f"{name} is speaking right now.", at - 0.5)
        bot.write_down(Line(CALL, at, at + every - 2, ""), text)


def test_it_leaves_people_who_have_not_needed_it_for_five_minutes():
    bot, voice, _ = make()
    chat_between(bot, ["Ann", "Ben"] * 18)
    assert voice.byes == []  # not for five minutes yet
    chat_between(bot, ["Ann", "Ben"] * 2, 288.0)
    assert voice.byes == [call_bot.BYE]  # and not asked again at once


def test_a_noisy_mic_shown_speaking_all_the_time_does_not_keep_it():
    bot, voice, _ = make()
    for i in range(80):
        # Ben's café noise shows him speaking under all Ann says.
        names = "Ann and Ben are" if i % 2 else "Ben is"
        bot.hear_room(f"{names} speaking right now.", i * 4 - 0.5)
        bot.hear_room("Ben is speaking right now.", i * 4 + 2.6)
        bot.write_down(Line(CALL, i * 4, i * 4 + 2, ""), "I went there last summer.")
    assert voice.byes == [call_bot.BYE]


def test_it_stays_with_people_who_need_it_or_do_not_talk_with_each_other():
    bot, voice, _ = make()
    chat_between(bot, ["Ann"] * 50)  # one person going on
    bot.played("Go on.", 1.0)
    chat_between(bot, ["Ann", "Ben"] * 15, 400.0)
    chat_between(bot, ["Ann"], 640.0, "What do you think, ClaudeBot?")
    chat_between(bot, ["Ben", "Ann"] * 15, 648.0)
    bot.played("Some would say so.", 2.0)  # it had a part in it
    chat_between(bot, ["Ben", "Ann"] * 15, 888.0)
    bot.hear_chat("Ann", "What do you think, ClaudeBot?")
    chat_between(bot, ["Ben", "Ann"] * 15, 1128.0)
    chat_between(bot, ["Ben", "Ann"] * 15, 1500.0)  # after a silence
    assert voice.byes == []
    team, voice, _ = make("Team")
    chat_between(team, ["Josh", "Eapen"] * 25)
    assert voice.byes == []


def test_it_warms_up_as_someone_joins_or_talks_after_a_silence():
    bot, voice, woken = make()
    now = 100.0
    bot.clock = lambda: now
    bot.hear_room("Ann joined the call. No one is speaking right now.")
    assert bot.take_warm() and not bot.take_warm() and voice.warmed == 1 and woken
    now = 110.0
    bot.hear_room("Ben joined the call.")
    assert voice.warmed == 1  # still warm
    for i in range(8):
        bot.feed(piece(-75), 160 + i * 0.256)
    assert voice.warmed == 1
    for i in range(4):
        bot.feed(piece(-20), 163 + i * 0.256)
    assert voice.warmed == 2 and bot.take_warm()


class FakeChatClaude(FakeClaude):
    pass


def make_elevenlabs():
    voice = FakeVoice()
    voice.elevenlabs, voice.voice_name = True, "ElevenLabs"
    return CallBot("Users", voice, wake=lambda: None, claude=FakeClaude, chat_claude=FakeChatClaude,
                   line_speech=lambda audio: 1.0), voice


def test_with_elevenlabs_claude_is_the_part_that_writes():
    bot, voice = make_elevenlabs()
    assert type(bot.claude) is FakeChatClaude
    bot.claude.on_write("Try the film Heat.")
    assert voice.posted == ["Try the film Heat."]


def test_another_voice_mid_call_changes_the_claude_and_nothing_else():
    bot, voice = make_elevenlabs()
    bot.start()
    corrector, moderator, old = bot.corrector, bot.moderator, bot.claude
    voice.elevenlabs = False
    bot.voice_changed()
    new = bot.claude
    assert type(new) is FakeClaude and new.adopted is old and new.started and old.stopped
    assert (bot.corrector, bot.moderator) == (corrector, moderator)
    new.on_write("Hi")
    assert voice.posted == ["Hi"]
    bot.voice_changed()  # Puck to Heart: the same Claude
    assert bot.claude is new
    bot.stop()


def test_elevenlabs_own_lines_count():
    bot, voice = make_elevenlabs()
    bot.clock = lambda: 100.0
    bot.together.lines = [(0, 90, frozenset({"Ann", "Ben"}))]
    bot.played("I watched Heat last night and it was really great, you know.")
    assert bot.together.lines == [] and bot.claude.plays == 1  # they aren't on their own
    # How long it lasts isn't known, so it's judged by its words.
    assert bot.own_voice(Utterance(CALL, 103.0, 103.5, None), "last night")
    assert not bot.own_voice(Utterance(CALL, 110.0, 110.5, None), "last night")
    bot.withdraw(101.0)
    assert voice.withdrawals == 0  # ElevenLabs sees to its own lines


def test_its_name_said_quietly_still_counts():
    bot, _ = make_elevenlabs()
    bot.shown.append((100.0, False))
    assert bot.background(Utterance(CALL, 100.0, 101.0, None), "It's a good thing.")
    assert not bot.background(Utterance(CALL, 100.0, 101.0, None), "Claude, are you there?")


def test_the_log_says_what_powers_the_voice(monkeypatch):
    seen = []
    monkeypatch.setattr(call_bot.call_events, "add", lambda kind, at=None, **more: seen.append((kind, more)))
    bot, voice = make_elevenlabs()
    bot.start()
    voice.elevenlabs, voice.voice_name = False, "Heart"
    bot.voice_changed()
    bot.stop()
    assert [more["text"] for kind, more in seen if kind == "voice"] == [
        "ElevenLabs voice · ElevenLabs decides what to say, Claude does the chat",
        "Heart voice · Claude decides what to say and does the chat (spoken by Kokoro on this Mac)"]


def test_whether_a_post_went_out_is_passed_on():
    bot, voice = make_elevenlabs()
    assert bot.post("Hi") is True
    told = len(bot.claude.room)
    voice.post = lambda text, pin=False: False  # no tab is there
    assert bot.post("Hi") is False and len(bot.claude.room) == told


def test_who_spoke_goes_by_who_was_loudest_when_a_noisy_mic_is_always_shown():
    # 2026-12-25: 65 of one caller's 1178 words counted towards a level, none of another's 625.
    bot, _, _ = make()
    both = frozenset({"Speaker", "Noisy"})
    for i in range(16):  # Speaker for 2 s, then both really talk
        bot.feed(talk(0.25), 100 + (i + 1) / 4, shown=both,
                 levels={"Speaker": 0.2, "Noisy": 0.02 if i < 8 else 0.18})
    assert bot.who_spoke(100, 102, share=0.7) == "Speaker"
    assert bot.who_spoke(102, 104, share=0.7) is None
    assert bot.who_spoke(102, 104) == "Speaker"
    assert bot.who_spoke(100, 102, share=1.0) is None  # a warning still needs one person shown alone


def test_without_levels_who_spoke_goes_by_who_was_shown():
    bot, _, _ = make()
    for i in range(8):
        bot.feed(talk(0.25), 100 + (i + 1) / 4, shown=frozenset({"Ann"}), levels={"Ann": 0.0} if i % 2 else None)
    assert bot.who_spoke(100, 102, share=0.7) == "Ann"


def test_guesses_in_the_gif_game_are_not_talk():
    bot, voice, _ = make()
    judged, heard = [], []
    bot.moderator.hear_chat = lambda name, text, id, earlier: judged.append(text)
    bot.claude.hear = lambda lines: heard.extend(line.text for line in lines)
    bot.game.on, bot.game.answer = True, Round("animal", "owl", (), "", 1)
    bot.hear_chat("Ann", "a bird")
    bot.hear_chat("Sam", "owl")
    bot.hear_chat("Ann", "owl")  # too late
    assert heard == [] and judged == ["a bird", "owl"]  # still kept free of abuse
    assert bot.game.winner == "Sam"
    bot.hear_chat("Ann", "stop the game")
    bot.hear_chat("Ann", "this is so much fun, where are you all from?")
    assert heard == ["stop the game", "this is so much fun, where are you all from?"]


def test_claude_starts_and_stops_the_game_and_leaving_ends_it():
    bot, voice, _ = make()
    started = []
    bot.game.start = lambda *how: started.append(how)
    bot.claude.on_game("start", "actors", "typing")
    bot.claude.on_game("start", None, None, rounds=10)
    assert started == [("actors", "typing", None), (None, None, 10)]
    bot.game.on = True
    assert bot.claude.playing()
    bot.game.score["Ann"] = 2
    bot.claude.on_game("stop", None, None)
    assert not bot.game.on and voice.posted == ["🎮 Game over. Ann has 2 points."]
    bot.claude.on_game("stop", None, None)  # none is on
    assert len(voice.posted) == 1
    bot.game.on = True
    bot.stop()
    assert not bot.game.on


def test_what_was_typed_before_it_came_says_nothing_of_who_is_there():
    bot, *_ = make()
    note = "Typed in the group's chat before now, oldest first.\nSam (2 h ago): Mia joined the call. Now speaking: Ann."
    bot.hear_room(note, 1.0)
    assert bot.claude.room[-1] == (1.0, note) and not bot.speaking


def test_it_does_not_leave_people_who_are_playing():
    bot, voice, _ = make()
    bot.game.on = True
    chat_between(bot, ["Ann", "Sam"] * 40)
    assert voice.byes == []


def test_a_gif_is_looked_for_and_sent(monkeypatch):
    bot, voice, _ = make()
    found = {"happy cat": ("https://media.giphy.com/a.gif", 1.5)}
    monkeypatch.setattr("gifs.find", found.get)
    bot.send_gif("happy cat")
    assert voice.sent == ["https://media.giphy.com/a.gif"] and voice.posted == []
    bot.send_gif("zzz", asked=False)  # nobody waits for it
    assert voice.posted == []
    bot.send_gif("zzz")
    assert "couldn't find a GIF" in voice.posted[0]


def test_a_guess_said_in_the_gif_game_wins_and_is_not_talk():
    bot, voice, _ = make()
    heard = []
    bot.claude.hear = lambda lines: heard.extend(line.text for line in lines)
    bot.speaking.extend([(99.0, frozenset({"Ann"})), (130.0, frozenset())])
    bot.game.on, bot.game.answer = True, Round("animal", "elephant", (), "", 1)
    bot.write_down(Utterance(CALL, 100.0, 101.0, None), "Is it a horse?")
    bot.write_down(Utterance(CALL, 102.0, 103.0, None), "An elephant.")
    assert bot.game.winner == "Ann" and heard == []
    bot.write_down(Utterance(CALL, 104.0, 105.0, None), "Can we stop this game now?")
    assert heard == ["Can we stop this game now?"]


def test_a_game_it_leads_takes_all_that_is_typed_and_said():
    bot, voice, _ = make()
    heard, moves = [], []
    bot.claude.hear = lambda lines: heard.extend(lines)
    bot.host.start = lambda wanted, asked: moves.append((wanted, asked))
    bot.claude.on_game("start", None, None, "20 questions", "Ann: 20 questions")
    assert moves == [("20 questions", "Ann: 20 questions")]
    bot.host.hear = lambda name, text, spoken, line: moves.append((name, text, spoken)) or True
    bot.speaking.extend([(99.0, frozenset({"Ann"})), (130.0, frozenset())])
    bot.hear_chat("Ben", "Claude, is it big?")
    bot.write_down(Utterance(CALL, 100.0, 101.0, None), "Can it fly?")
    assert moves[1:] == [("Ben", "Claude, is it big?", False), ("Ann", "Can it fly?", True)] and heard == []


def test_mistakes_in_a_call_become_the_cards_of_who_made_them():
    bot, _, _ = make()
    bot.know({"Ann": "id-ann", "Sam": ""})  # two are called Sam
    for name in ("Ann", "Sam", "Someone"):
        bot.corrector.keep(name, f"{name}:\n❌ I goed\n✅ I went")
    assert list(bot.cards.people) == ["id-ann"]


def test_only_who_is_in_the_call_gets_to_know_what_is_said_there():
    bot, *_ = make()
    bot.know({"Mia": "m1", "Ali": "a1", "Sam": ""})
    bot.claude.people = {"Ali", "Sam"}
    bot.hear_chat("Ali", "where do you live?")
    assert bot.talk_with("a1") == [("Ali", "where do you live?")]
    assert bot.talk_with("m1") is None  # left
    assert bot.talk_with("") is None
    assert bot.help("m1", "Mia") is None
