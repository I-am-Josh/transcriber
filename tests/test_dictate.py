"""The meeting's plumbing in dictate.py, without the window, the model or the helper."""
import queue
import threading
import time
from types import SimpleNamespace

import numpy as np

import dictate
from dictate import FLUSH, FLUSHED, Meeting
from meeting import BOT, CALL_BOT
from speech import SAMPLE_RATE, Utterance

T0 = 1_700_000_000.0


class FakeDictation:
    def __init__(self):
        self.events = queue.Queue()
        self.calls = []  # (method name, args) the meeting asked the main thread to run
        self.voice = FakeVoice()
        self.dev_server = FakeDevServer()

    def ui(self, method, *args):
        self.calls.append((method.__name__, args))


class FakeDevServer:
    def __init__(self, elsewhere=False):
        self.ensured = []
        self.stops = 0
        self.running = False  # one started here
        self.elsewhere = elsewhere  # something else listens on the port

    def ours(self):
        return self.running

    def is_listening(self):
        return self.running or self.elsewhere

    def ensure(self, status):
        self.ensured.append(status)
        if not self.elsewhere:
            self.running = True

    def stop(self, wait=False):
        self.stops += 1
        self.running = False


class FakeVoice:
    def __init__(self, tab=False):
        self.tab = tab  # a bot tab is in the call
        self.said = []
        self.posted = []
        self.audience = "Team"
        self.group = None
        self.in_call = False
        self.chosen = None
        self.kept = {}

    def saved(self):
        return self.kept

    def save(self, key, value):
        self.kept[key] = value

    def set_voice(self, name):
        self.chosen = name

    def open_group(self, after_load=False, asked=False):
        self.group = "after load" if after_load else "asked"

    def start(self):
        return True

    def connected(self):
        return self.tab

    def say(self, text):
        if self.tab:
            self.said.append(text)
        return self.tab

    def forget(self):
        pass

    def load(self):
        pass

    def post(self, text):
        self.posted.append(text)
        return self.tab


def talk(seconds):
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (0.1 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)


def quiet(seconds):
    rng = np.random.default_rng(0)
    return (rng.standard_normal(int(seconds * SAMPLE_RATE)) * 1e-4).astype(np.float32)


def feed(meeting, speaker, audio, start):
    step = SAMPLE_RATE // 10
    for i in range(0, len(audio), step):
        meeting.feed(speaker, audio[i : i + step], start + (i + step) / SAMPLE_RATE)


def take(meeting, seconds=3):
    """Everything the segmenting thread sends the worker, until FLUSHED."""
    got = []
    end = time.time() + seconds
    while time.time() < end:
        try:
            item = meeting.utterances.get(timeout=0.1)
        except queue.Empty:
            continue
        got.append(item)
        if item == FLUSHED:
            break
    return got


def meeting_with_thread():
    meeting = Meeting(FakeDictation(), window=None)
    meeting.thread.start()
    return meeting


def stop(meeting):
    meeting.raw.put(None)
    meeting.thread.join(timeout=2)
    assert not meeting.thread.is_alive()


def test_segmenting_survives_an_error():
    meeting = meeting_with_thread()
    real_feed = meeting.me.feed
    broken = [True]

    def feed_once_broken(chunk, now):
        if broken[0]:
            broken[0] = False
            raise ValueError("boom")
        return real_feed(chunk, now)

    meeting.me.feed = feed_once_broken
    try:
        feed(meeting, "Them", np.concatenate([quiet(1), talk(1), quiet(1)]), T0)
        feed(meeting, "Me", np.concatenate([quiet(1), talk(1), quiet(1)]), T0)
        meeting.raw.put(FLUSH)
        got = take(meeting)
    finally:
        stop(meeting)
    assert got[-1] == FLUSHED
    assert sorted(u.speaker for u in got[:-1]) == ["Me", "Them"]


def test_close_is_answered_even_if_ending_lines_fails():
    meeting = meeting_with_thread()

    def broken_flush(now):
        raise ValueError("boom")

    meeting.them.flush = broken_flush
    try:
        meeting.raw.put(FLUSH)
        got = take(meeting)
    finally:
        stop(meeting)
    assert got == [FLUSHED]
    assert "meeting" in list(meeting.dictation.events.queue)


class FakeWindow:
    def __init__(self, will_ask=True):
        self.will_ask = will_ask
        self.status = None
        self.inserted = []
        self.asked = []

    def set_status(self, text):
        self.status = text

    def set_claude(self, state):
        self.claude = state

    def set_dev(self, state):
        self.dev = state

    def insert(self, index, line):
        self.inserted.insert(index, line)

    def ask_save(self, text, file_name, on_done):
        self.asked.append(on_done)
        return self.will_ask

    def open(self, started):
        pass

    def close(self):
        pass

    def front(self):
        pass


class FakeMenu:
    def __init__(self):
        self.status = None

    def set_status(self, text, opens_settings=False):
        self.status = text

    def set_meeting(self, running):
        pass


def controller(window):
    """A Dictation whose meeting is closing, without its thread, mic or helper."""
    dictation = dictate.Dictation(overlay=None, menu=FakeMenu())
    meeting = Meeting(dictation, window)
    dictation.meeting = meeting
    return dictation, meeting


def test_refused_question_goes_back_to_recording():
    dictation, meeting = controller(FakeWindow(will_ask=False))
    meeting.finish()
    dictation.meeting_done(meeting, [], "some notes")
    assert not meeting.asking
    assert not meeting.finishing  # so closing again asks again
    assert meeting.window.status is None


def test_meeting_events_backlog_is_dropped_in_one_go():
    # One "meeting" event per line: a backlog of them must not make a "start"
    # (fn pressed) wait for one transcription per event.
    dictation = dictate.Dictation(overlay=None, menu=FakeMenu())
    for event in ["meeting", "meeting", "start", "meeting", "meeting_start", "stop", "meeting"]:
        dictation.events.put(event)
    assert dictation.drop_meeting_events() is True  # a "meeting_start" was among them
    assert list(dictation.events.queue) == ["start", "stop"]
    assert dictation.drop_meeting_events() is False
    assert dictation.events.get_nowait() == "start"


def test_silence_warning_clears_when_the_other_side_is_heard():
    dictation, meeting = controller(FakeWindow())
    meeting.show_problem(dictate.SILENT_OTHER_SIDE)
    assert meeting.window.status == dictate.SILENT_OTHER_SIDE
    assert dictation.menu.status == dictate.SILENT_OTHER_SIDE
    meeting.clear_problem(dictate.SILENT_OTHER_SIDE)
    assert meeting.window.status is None
    assert meeting.problem is None
    assert dictation.menu.status == dictation.status
    # After Cancel it doesn't come back.
    meeting.finish()
    dictation.answered(meeting, "cancelled")
    assert meeting.window.status is None


def test_clearing_the_silence_warning_keeps_other_problems():
    dictation, meeting = controller(FakeWindow())
    meeting.show_problem("system-audio-tap: tap failed (-1)")
    meeting.clear_problem(dictate.SILENT_OTHER_SIDE)
    assert meeting.window.status == "system-audio-tap: tap failed (-1)"
    assert meeting.problem == "system-audio-tap: tap failed (-1)"


def test_segmenting_clears_the_silence_warning_on_first_sound():
    meeting = meeting_with_thread()
    meeting.silence.started -= 120  # the meeting began two minutes ago
    try:
        now = time.time()
        feed(meeting, "Them", np.zeros(SAMPLE_RATE, dtype=np.float32), now)
        feed(meeting, "Them", quiet(1), now + 1)
        meeting.raw.put(FLUSH)
        take(meeting)
    finally:
        stop(meeting)
    calls = [(name, args) for name, args in meeting.dictation.calls]
    assert ("show_problem", (dictate.SILENT_OTHER_SIDE,)) in calls
    assert ("clear_problem", (dictate.SILENT_OTHER_SIDE,)) in calls
    assert calls.index(("show_problem", (dictate.SILENT_OTHER_SIDE,))) < calls.index(
        ("clear_problem", (dictate.SILENT_OTHER_SIDE,)))


def test_worker_error_replaces_loading_in_the_window():
    dictation, meeting = controller(FakeWindow())
    meeting.set_status(dictate.LOADING_MODEL)
    error = "Transcriber stopped because of an error. Quit and open it again."
    dictation.worker_stopped(error)
    assert meeting.window.status == error
    # Cancel after closing brings the error back, not "Loading the model…".
    meeting.finish()
    dictation.answered(meeting, "cancelled")
    assert meeting.window.status == error


def test_waiting_for_accessibility_leaves_the_window_alone():
    dictation, meeting = controller(FakeWindow())
    meeting.set_status(dictate.LOADING_MODEL)
    dictation.worker_stopped()
    assert meeting.window.status == dictate.LOADING_MODEL


def test_meeting_started_after_a_worker_error_says_so(monkeypatch):
    monkeypatch.setattr(dictate, "MeetingWindow", lambda *args, **kwargs: FakeWindow())
    monkeypatch.setattr(dictate.SystemAudio, "start", lambda self: None)
    dictation = dictate.Dictation(overlay=None, menu=FakeMenu())
    dictation.main_window = FakeMainWindow()
    error = "Transcriber stopped because of an error. Quit and open it again."
    dictation.worker_stopped(error)  # before any meeting
    dictation.meeting_notes()
    try:
        assert dictation.meeting.window.status == error
    finally:
        dictation.meeting.raw.put(None)
        dictation.meeting.thread.join(timeout=2)


def test_paste_is_command_v_only_even_while_fn_is_held(monkeypatch):
    """The paste runs while fn may already be down for the next take: a ⌘V
    that picks up the held fn is fn⌘V, which apps don't treat as Paste."""
    posted = []
    monkeypatch.setattr(dictate.Quartz, "CGEventPost", lambda tap, event: posted.append(event))
    monkeypatch.setattr(dictate.time, "sleep", lambda s: None)
    monkeypatch.setattr(dictate, "PASTE_WAIT", 0, raising=False)
    dictate.type_text("hi", board=private_board())
    keys = [
        (dictate.Quartz.CGEventGetIntegerValueField(e, dictate.Quartz.kCGKeyboardEventKeycode),
         dictate.Quartz.CGEventGetType(e) == dictate.Quartz.kCGEventKeyDown,
         dictate.Quartz.CGEventGetFlags(e) & dictate.MODIFIER_FLAGS)
        for e in posted
    ]
    cmd = dictate.Quartz.kCGEventFlagMaskCommand
    assert keys == [(dictate.V_KEYCODE, True, cmd), (dictate.V_KEYCODE, False, cmd)]


def test_backspace_goes_before_the_paste_without_command(monkeypatch):
    posted = []
    monkeypatch.setattr(dictate.Quartz, "CGEventPost", lambda tap, event: posted.append(event))
    monkeypatch.setattr(dictate.time, "sleep", lambda s: None)
    monkeypatch.setattr(dictate, "PASTE_WAIT", 0, raising=False)
    dictate.type_text(". Hi ", board=private_board(), backspace=True)
    keys = [
        (dictate.Quartz.CGEventGetIntegerValueField(e, dictate.Quartz.kCGKeyboardEventKeycode),
         dictate.Quartz.CGEventGetFlags(e) & dictate.MODIFIER_FLAGS)
        for e in posted
    ]
    cmd = dictate.Quartz.kCGEventFlagMaskCommand
    assert keys == [(dictate.DELETE_KEYCODE, 0)] * 2 + [(dictate.V_KEYCODE, cmd)] * 2


def test_the_next_take_gives_the_last_one_its_full_stop_back():
    assert dictate.carries_on("I think so", unstopped_at=100, touched=90)
    assert not dictate.carries_on("on what we do", unstopped_at=100, touched=90)  # same sentence
    assert not dictate.carries_on("I think so", unstopped_at=100, touched=101)  # sent, typed or clicked since
    assert not dictate.carries_on("I think so", unstopped_at=0, touched=90)  # no full stop was dropped


def private_board():
    """A pasteboard of our own, so tests never touch your real clipboard."""
    return dictate.AppKit.NSPasteboard.pasteboardWithUniqueName()


PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)


def put_image(board):
    board.clearContents()
    data = dictate.AppKit.NSData.dataWithBytes_length_(PNG, len(PNG))
    board.setData_forType_(data, dictate.AppKit.NSPasteboardTypePNG)


def read_text(board):
    return board.stringForType_(dictate.AppKit.NSPasteboardTypeString)


def test_a_copied_image_is_still_there_after_pasting_into_a_text_field(monkeypatch):
    board = private_board()
    pasted = []
    monkeypatch.setattr(dictate.Quartz, "CGEventPost", lambda tap, event: pasted.append(read_text(board)))
    monkeypatch.setattr(dictate.time, "sleep", lambda s: None)
    put_image(board)
    assert dictate.type_text("hello ", board=board)
    assert pasted[0] == "hello "
    assert bytes(board.dataForType_(dictate.AppKit.NSPasteboardTypePNG)) == PNG
    assert board.stringForType_(dictate.AppKit.NSPasteboardTypeString) is None


def test_text_that_may_not_have_landed_stays_on_the_clipboard(monkeypatch):
    monkeypatch.setattr(dictate.Quartz, "CGEventPost", lambda tap, event: None)
    board = private_board()
    put_image(board)
    dictate.type_text("hello ", keep_on_clipboard=True, board=board)
    assert board.stringForType_(dictate.AppKit.NSPasteboardTypeString) == "hello "


def test_a_busy_app_that_pastes_late_still_gets_the_text(monkeypatch):
    monkeypatch.setattr(dictate.Quartz, "CGEventPost", lambda tap, event: None)
    board = private_board()
    put_image(board)
    landed = []
    typing = threading.Thread(target=lambda: landed.append(dictate.type_text("hello ", board=board)))
    typing.start()
    typing.join(2.5)  # longer than the 1.5s it used to wait
    assert read_text(board) == "hello "
    typing.join(5)
    assert landed == [True]
    assert bytes(board.dataForType_(dictate.AppKit.NSPasteboardTypePNG)) == PNG


def test_text_no_app_picked_up_stays_on_the_clipboard(monkeypatch):
    monkeypatch.setattr(dictate.Quartz, "CGEventPost", lambda tap, event: None)
    monkeypatch.setattr(dictate, "PASTE_WAIT", 0.1, raising=False)
    board = private_board()
    put_image(board)
    assert not dictate.type_text("hello ", board=board)
    assert read_text(board) == "hello "


def test_something_copied_while_pasting_is_not_overwritten(monkeypatch):
    monkeypatch.setattr(dictate.Quartz, "CGEventPost", lambda tap, event: read_text(board))
    board = private_board()
    put_image(board)

    def copy_meanwhile(seconds):
        board.clearContents()
        board.setString_forType_("copied meanwhile", dictate.AppKit.NSPasteboardTypeString)

    monkeypatch.setattr(dictate.time, "sleep", copy_meanwhile)
    dictate.type_text("hello ", board=board)
    assert board.stringForType_(dictate.AppKit.NSPasteboardTypeString) == "copied meanwhile"


class FakeClaude:
    def __init__(self, say, status, post=None, start_task=None, audience=None):
        self.say, self.status, self.post, self.start_task = say, status, post, start_task
        self.audience = audience
        self.heard, self.started, self.stopped = [], False, False
        self.room = []

    def hear_room(self, text, at=None):
        self.room.append((at, text))

    def hear(self, lines):
        self.heard += lines

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True


def test_invited_claude_catches_up_and_its_lines_are_written_down(monkeypatch):
    monkeypatch.setattr(dictate, "MeetingClaude", FakeClaude)
    window = FakeWindow()
    meeting = Meeting(FakeDictation(), window)
    earlier = dictate.Line("Them", 1.0, 2.0, "what does the gate do")
    meeting.transcript.add(earlier)
    meeting.transcript.take_new()

    meeting.toggle_claude()
    claude = meeting.claude
    assert claude.started and claude.heard == [earlier]

    claude.say("It drops speech below the room's noise.")
    assert meeting.dictation.events.get_nowait() == "meeting"
    new = meeting.write_down(None, "")
    meeting.show_lines(new)
    assert [l.speaker for l in window.inserted] == [BOT]
    assert [l.speaker for l in meeting.transcript.lines] == ["Them", BOT]
    assert claude.heard[-1].speaker == BOT  # it's told, and MeetingClaude skips its own

    meeting.toggle_claude()
    assert claude.stopped and meeting.claude is None and window.claude is None


def test_call_claudebots_lines_are_in_the_notes_and_not_written_down_twice(monkeypatch):
    monkeypatch.setattr(dictate.time, "time", lambda: 100.0)
    meeting = Meeting(FakeDictation(), FakeWindow())
    meeting.dictation.voice.tab = True
    said = dictate.Line(CALL_BOT, 100.0, 100.0, "The watchdog only exempts bots, so check the sender first.")
    meeting.call_said(said)
    assert meeting.dictation.events.get_nowait() == "meeting"

    heard = Utterance("Them", 105.0, 109.0, None)
    meeting.pending = 2
    meeting.write_down(heard, "The watchdog only exempts bots so check the sender first.")
    meeting.write_down(Utterance("Them", 112.0, 113.0, None), "Okay, checking the sender now.")
    assert [(l.speaker, l.text) for l in meeting.transcript.lines] == [
        (CALL_BOT, "The watchdog only exempts bots, so check the sender first."),
        ("Them", "Okay, checking the sender now."),
    ]


def test_the_notes_claudebot_is_never_spoken(monkeypatch):
    monkeypatch.setattr(dictate, "MeetingClaude", FakeClaude)
    meeting = Meeting(FakeDictation(), FakeWindow())
    meeting.dictation.voice.tab = True
    meeting.toggle_claude()
    meeting.claude.say("Josh, that commit is in.")
    assert meeting.dictation.voice.said == []


def test_without_a_tab_nothing_is_dropped(monkeypatch):
    monkeypatch.setattr(dictate, "MeetingClaude", FakeClaude)
    monkeypatch.setattr(dictate.time, "time", lambda: 100.0)
    meeting = Meeting(FakeDictation(), FakeWindow())
    meeting.toggle_claude()
    meeting.claude.say("The watchdog only exempts bots, so check the sender first.")
    meeting.pending = 1
    meeting.write_down(Utterance("Them", 105.0, 109.0, None), "The watchdog only exempts bots so check the sender first.")
    assert [l.speaker for l in meeting.transcript.lines] == [BOT, "Them"]  # Eapen reading it out


def test_posts_show_in_notes_with_label(monkeypatch):
    monkeypatch.setattr(dictate, "MeetingClaude", FakeClaude)
    window = FakeWindow()
    meeting = Meeting(FakeDictation(), window)
    meeting.toggle_claude()
    meeting.claude.post("Takeaways:", "x")
    assert meeting.dictation.events.get_nowait() == "meeting"
    meeting.show_lines(meeting.write_down(None, ""))
    assert [(l.speaker, l.text) for l in window.inserted] == [(BOT, "Takeaways: x")]
    assert meeting.dictation.voice.posted == []  # private: never in the call's chat
    assert meeting.dictation.voice.said == []


def test_talking_with_users_posts_stay_in_the_notes(monkeypatch):
    monkeypatch.setattr(dictate, "MeetingClaude", FakeClaude)
    window = FakeWindow()
    meeting = Meeting(FakeDictation(), window)
    meeting.toggle_claude()
    meeting.dictation.voice.audience = "Users"
    assert meeting.claude.audience() == "Users"
    meeting.claude.post("Takeaways:", "x")
    meeting.show_lines(meeting.write_down(None, ""))
    assert [(l.speaker, l.text) for l in window.inserted] == [(BOT, "Takeaways: x")]
    assert meeting.dictation.voice.posted == []


def test_room_notes_reach_claudebot_and_a_later_one_catches_up(monkeypatch):
    monkeypatch.setattr(dictate, "MeetingClaude", FakeClaude)
    monkeypatch.setattr(dictate.time, "time", lambda: 50.0)
    meeting = Meeting(FakeDictation(), FakeWindow())
    meeting.hear_room("People in this call with you right now: Josh and Sarah.")
    meeting.toggle_claude()
    assert meeting.claude.room == [(50.0, "People in this call with you right now: Josh and Sarah.")]
    meeting.hear_room("Sarah is speaking right now.")
    assert meeting.claude.room[-1] == (50.0, "Sarah is speaking right now.")


class FakeRunner:
    made = []

    def __init__(self, say, late_say=None):
        self.say, self.late_say = say, late_say
        self.started, self.stopped = [], False
        FakeRunner.made.append(self)

    def start(self, request, transcript):
        self.started.append((request, transcript))
        return True

    def stop(self):
        self.stopped = True


def test_task_gets_the_transcript_and_a_fresh_runner_each_invitation(monkeypatch):
    monkeypatch.setattr(dictate, "MeetingClaude", FakeClaude)
    monkeypatch.setattr(dictate, "TaskRunner", FakeRunner)
    FakeRunner.made = []
    meeting = Meeting(FakeDictation(), FakeWindow())
    meeting.transcript.add(dictate.Line("Them", T0, T0 + 1, "fix the badge"))
    meeting.toggle_claude()
    meeting.claude.start_task("fix the badge")
    (request, transcript), = FakeRunner.made[0].started
    assert request == "fix the badge" and "Them: fix the badge" in transcript
    meeting.toggle_claude()
    assert FakeRunner.made[0].stopped
    meeting.toggle_claude()
    assert len(FakeRunner.made) == 2 and FakeRunner.made[1] is not FakeRunner.made[0]


def test_a_dismissed_claudebots_task_request_is_ignored(monkeypatch):
    monkeypatch.setattr(dictate, "MeetingClaude", FakeClaude)
    monkeypatch.setattr(dictate, "TaskRunner", FakeRunner)
    FakeRunner.made = []
    meeting = Meeting(FakeDictation(), FakeWindow())
    meeting.toggle_claude()
    old = meeting.claude
    meeting.toggle_claude()
    old.start_task("fix the badge")  # its last look, finishing after Dismiss
    meeting.toggle_claude()
    old.start_task("fix the badge")
    assert all(r.started == [] for r in FakeRunner.made)
    meeting.claude.start_task("fix the badge")
    assert [len(r.started) for r in FakeRunner.made] == [0, 1]


def test_task_report_is_written_but_never_spoken(monkeypatch):
    monkeypatch.setattr(dictate, "MeetingClaude", FakeClaude)
    monkeypatch.setattr(dictate, "TaskRunner", FakeRunner)
    FakeRunner.made = []
    meeting = Meeting(FakeDictation(), FakeWindow())
    meeting.dictation.voice.tab = True
    meeting.toggle_claude()
    runner = FakeRunner.made[0]
    runner.say("Done, commit abc123.")
    meeting.toggle_claude()
    runner.late_say("Done later, commit def456.")
    assert meeting.dictation.voice.said == []
    assert [l.text for l in meeting.claude_said] == ["Done, commit abc123.", "Done later, commit def456."]
    assert all(l.speaker == BOT for l in meeting.claude_said)


class FakeMainWindow:
    notes_pane = None

    def __init__(self):
        self.call = None
        self.meeting = False

    def set_call(self, audience):
        self.call = audience

    def set_meeting(self, running):
        self.meeting = running


class FakeCallBot:
    made = []

    def __init__(self, audience, voice, wake, on_said=None, on_heard=None, listen=None):
        self.audience, self.voice, self.wake, self.on_said = audience, voice, wake, on_said
        self.on_heard = on_heard
        self.started = self.stopped = False
        self.fed, self.room = [], []
        FakeCallBot.made.append(self)

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def take_warm(self):
        return False

    def next_utterance(self):
        return None

    def voice_changed(self):
        self.voice_changes = getattr(self, "voice_changes", 0) + 1

    def feed(self, pcm, now, speech=None, shown=None, levels=None, behind=False):
        self.fed.append(pcm)

    def hear_room(self, text, at=None):
        self.room.append(text)


class NoticeOverlay:
    def __init__(self):
        self.notices = []

    def notice(self, text, seconds=2):
        self.notices.append(text)

    def stop_waves(self):
        pass


def call_dictation(monkeypatch, dev_server=None):
    monkeypatch.setattr(dictate, "open_tab", lambda wait=0: None)
    monkeypatch.setattr(dictate, "CallBot", FakeCallBot)
    dictation = dictate.Dictation(overlay=NoticeOverlay(), menu=FakeMenu())
    dictation.voice = FakeVoice()
    dictation.voice.set_audience = lambda name: setattr(dictation.voice, "audience", name)
    dictation.dev_server = dev_server or FakeDevServer()
    dictation.main_window = FakeMainWindow()
    dictation.ui = lambda method, *args: method(*args)
    return dictation


def test_claudebot_joins_the_call_for_an_audience_without_meeting_notes(monkeypatch):
    dictation = call_dictation(monkeypatch)
    dictation.set_call_bot("Users")
    bot = dictation.call_bot
    assert bot.started and bot.audience == "Users" and dictation.voice.audience == "Users"
    assert dictation.main_window.call == "Users"
    assert len(dictation.dev_server.ensured) == 1  # the voice tab needs the dev server
    assert dictation.events.get_nowait() == "meeting_start"
    dictation.call_audio(np.zeros(10, np.float32))
    dictation.room_note("Sarah joined the call.")
    assert len(bot.fed) == 1 and bot.room == ["Sarah joined the call."]

    assert dictation.voice.group == "after load"  # a group of its own, for users

    dictation.set_call_bot("Team")  # the other button: a fresh ClaudeBot for the team
    assert dictation.voice.group is None  # the team has one
    assert bot.stopped and dictation.call_bot.audience == "Team"
    assert len(dictation.dev_server.ensured) == 1  # already running
    dictation.set_call_bot(None)
    assert dictation.call_bot is None and dictation.main_window.call is None
    assert dictation.dev_server.stops == 0  # the dev server stays up for the bot tab


def test_after_a_restart_the_voice_bot_goes_on_by_itself_but_not_when_it_was_off(monkeypatch, tmp_path):
    flag = tmp_path / "restarting"
    monkeypatch.setattr(dictate, "RESTART_FLAG", flag)
    monkeypatch.setattr(dictate, "tab_code", lambda: "abc")
    before = call_dictation(monkeypatch)
    before.set_call_bot("Users")
    assert before.voice.code == "abc"
    flag.touch()
    before.should_quit()

    def opened_again(kept, running):
        again = call_dictation(monkeypatch, FakeDevServer(elsewhere=running))
        again.voice.kept = kept
        again.resume_call_bot()
        return again

    again = opened_again(before.voice.kept, running=True)
    assert again.call_bot.audience == "Users" and again.voice.group is None  # its tab is still in the call
    assert opened_again(before.voice.kept, running=False).voice.group == "after load"
    again.should_quit()  # by hand
    assert opened_again(again.voice.kept, running=True).call_bot is None
    again.set_call_bot("Team")
    again.set_call_bot(None)
    assert opened_again(again.voice.kept, running=True).call_bot is None


def test_elevenlabs_talks_only_while_it_is_in_the_call_and_its_voice_can_change_there(monkeypatch):
    dictation = call_dictation(monkeypatch)
    dictation.set_voice("Puck")  # not in a call
    assert dictation.voice.chosen == "Puck" and not dictation.voice.in_call
    dictation.set_call_bot("Users")
    assert dictation.voice.in_call
    dictation.set_voice("ElevenLabs")
    assert dictation.voice.chosen == "ElevenLabs" and dictation.call_bot.voice_changes == 1
    dictation.call_moved()
    assert dictation.voice.in_call  # in the new group's call
    bot, seen = dictation.call_bot, []
    bot.stop = lambda: seen.append(dictation.voice.in_call)
    dictation.set_call_bot(None)
    assert seen == [False] and not dictation.voice.in_call  # silent first: stopping can take a moment


def test_a_new_call_gets_a_claude_that_knows_nothing_of_the_last(monkeypatch):
    dictation = call_dictation(monkeypatch)
    dictation.call_moved()  # taken out meanwhile: nothing to do
    dictation.set_call_bot("Users")
    dictation.voice.group = None
    dictation.room_note("Sarah joined the call.")
    old = dictation.call_bot
    dictation.call_moved()
    new = dictation.call_bot
    assert old.stopped and new is not old and new.started and new.audience == "Users"
    assert new.room == [] and dictation.voice.group is None  # nor another group


def test_what_the_call_claudebot_says_reaches_running_meeting_notes(monkeypatch):
    dictation = call_dictation(monkeypatch)
    dictation.call_bot_said(dictate.Line(CALL_BOT, 1.0, 1.0, "Hi!"))  # no meeting: nothing to do
    dictation.meeting = Meeting(dictation, FakeWindow())
    dictation.call_bot_said(dictate.Line(CALL_BOT, 1.0, 1.0, "Hi!"))
    assert [l.text for l in dictation.meeting.claude_said] == ["Hi!"]


def test_with_claudebot_in_the_call_the_notes_name_the_other_side(monkeypatch):
    dictation = call_dictation(monkeypatch)
    dictation.meeting = meeting = Meeting(dictation, FakeWindow())
    dictation.set_call_bot("Team")
    heard = dictation.call_bot.on_heard
    heard(dictate.Line("Them", 100.0, 102.0, "We can share the load.", "Eapen"))
    heard(dictate.Line("Them", 103.0, 104.0, "That's my line.", "Josh"))  # already in as Me's
    meeting.pending = 1
    # What this Mac heard of the other side: the call bot has it, with a name
    meeting.write_down(Utterance("Them", 100.0, 102.0, None), "We can share the load.")
    assert [(l.speaker, l.name, l.text) for l in meeting.transcript.lines] == [
        ("Them", "Eapen", "We can share the load.")]
    assert dictate.format_line(meeting.transcript.lines[0]).endswith("Eapen: We can share the load.")


def test_claudebot_opens_its_tab_once_the_dev_server_is_up(monkeypatch):
    dictation = call_dictation(monkeypatch)
    opened = []
    monkeypatch.setattr(dictate, "open_tab", lambda wait=0: opened.append(wait))
    dictation.set_call_bot("Users")
    assert opened == []  # still starting
    status = dictation.dev_server.ensured[0]
    status(None)
    assert opened == [dictate.TAB_RECONNECTS]
    dictation.set_call_bot("Team")  # already up
    assert opened == [dictate.TAB_RECONNECTS, 0]
    dictation.set_call_bot(None)
    status(None)  # taken out before the server was up
    assert len(opened) == 2


def test_dev_server_problem_stops_it_and_is_shown(monkeypatch):
    dictation = call_dictation(monkeypatch)
    dictation.set_call_bot("Users")
    status = dictation.dev_server.ensured[0]
    status(dictate.DEV_STARTING)
    status(None)  # it's up
    assert dictation.dev_server.stops == 0 and dictation.overlay.notices == []
    status("dev server didn't start (see Transcriber-devserver.log)")
    assert dictation.dev_server.stops == 1
    assert dictation.overlay.notices == ["dev server didn't start (see Transcriber-devserver.log)"]


class FakeOverlay:
    def stop_waves(self):
        pass


def released(monkeypatch, control):
    dictation = dictate.Dictation(overlay=FakeOverlay(), menu=FakeMenu())
    dictation.menu.set_listening = lambda listening: None
    dictation.recording = True
    monkeypatch.setattr(dictate, "control_held", lambda: control)
    dictation.release()
    return dictation


def test_fn_released_with_control_goes_to_claude(monkeypatch):
    dictation = released(monkeypatch, True)
    assert dictation.to_claude and dictation.events.get_nowait() == "stop"


def test_fn_released_alone_is_typed(monkeypatch):
    dictation = released(monkeypatch, False)
    assert not dictation.to_claude and dictation.events.get_nowait() == "stop"


class FakeEvent:
    def __init__(self, key, flags):
        self._key, self._flags = key, flags

    def keyCode(self):
        return self._key

    def modifierFlags(self):
        return self._flags


CONTROL_KEYCODE = 59


def test_control_let_go_just_before_fn_still_goes_to_claude(monkeypatch):
    dictation = dictate.Dictation(overlay=FakeOverlay(), menu=FakeMenu())
    dictation.menu.set_listening = lambda listening: None
    monkeypatch.setattr(dictation, "press", lambda: setattr(dictation, "recording", True))
    monkeypatch.setattr(dictate, "control_held", lambda: False)
    control, fn = dictate.AppKit.NSEventModifierFlagControl, dictate.FN_FLAG
    dictation.on_flags_changed(FakeEvent(dictate.FN_KEYCODE, fn))
    dictation.on_flags_changed(FakeEvent(CONTROL_KEYCODE, fn | control))
    dictation.on_flags_changed(FakeEvent(CONTROL_KEYCODE, fn))
    dictation.on_flags_changed(FakeEvent(dictate.FN_KEYCODE, 0))
    assert dictation.to_claude


def test_control_down_before_fn_goes_to_claude(monkeypatch):
    dictation = dictate.Dictation(overlay=FakeOverlay(), menu=FakeMenu())
    dictation.menu.set_listening = lambda listening: None
    monkeypatch.setattr(dictation, "press", lambda: setattr(dictation, "recording", True))
    monkeypatch.setattr(dictate, "control_held", lambda: False)
    control, fn = dictate.AppKit.NSEventModifierFlagControl, dictate.FN_FLAG
    dictation.on_flags_changed(FakeEvent(dictate.FN_KEYCODE, fn | control))
    dictation.on_flags_changed(FakeEvent(CONTROL_KEYCODE, fn))
    dictation.on_flags_changed(FakeEvent(dictate.FN_KEYCODE, 0))
    assert dictation.to_claude


def test_the_notes_claudebot_keeps_quiet_while_claudebot_is_in_the_call(monkeypatch):
    monkeypatch.setattr(dictate, "MeetingClaude", FakeClaude)
    dictation = FakeDictation()
    meeting = Meeting(dictation, FakeWindow())
    meeting.toggle_claude()
    dictation.call_bot = object()  # the call ClaudeBot answers; two answers confuse
    meeting.claude.say("Yes, I'm here, Josh.")
    meeting.claude.post("Takeaways:", "x")
    assert [l.text for l in meeting.claude_said] == ["Takeaways: x"]
    dictation.call_bot = None
    meeting.claude.say("Yes, I'm here, Josh.")
    assert [l.text for l in meeting.claude_said][-1] == "Yes, I'm here, Josh."


def test_a_call_claudebot_added_later_still_hears_who_is_in_the_call(monkeypatch):
    # The tab tells who joined and their interests once; ClaudeBot may be
    # added to the call after that.
    dictation = call_dictation(monkeypatch)
    dictation.room_note("Sarah joined the call.")
    dictation.room_note("What these people are interested in — Sarah: juggling.")
    dictation.set_call_bot("Users")
    assert dictation.call_bot.room == ["Sarah joined the call.",
                                       "What these people are interested in — Sarah: juggling."]
    dictation.set_call_bot("Team")
    assert len(dictation.call_bot.room) == 2


def test_meeting_notes_start_without_claudebot_until_it_is_invited(monkeypatch):
    made = []
    monkeypatch.setattr(dictate, "MeetingWindow", lambda *args, **kwargs: made.append(kwargs) or FakeWindow())
    monkeypatch.setattr(dictate.SystemAudio, "start", lambda self: None)
    monkeypatch.setattr(dictate, "MeetingClaude", FakeClaude)
    dictation = dictate.Dictation(overlay=None, menu=FakeMenu())
    dictation.main_window = FakeMainWindow()
    dictation.meeting_notes()
    assert dictation.main_window.meeting
    try:
        assert dictation.meeting.claude is None
        made[0]["on_claude"]()  # the notes' Invite ClaudeBot button
        assert dictation.meeting.claude is not None
    finally:
        dictation.meeting.raw.put(None)
        dictation.meeting.thread.join(timeout=2)


def test_a_restart_drops_running_meeting_notes_without_asking(monkeypatch, tmp_path):
    flag = tmp_path / "restarting"
    monkeypatch.setattr(dictate, "RESTART_FLAG", flag)
    monkeypatch.setattr(dictate, "MeetingWindow", lambda *args, **kwargs: FakeWindow())
    monkeypatch.setattr(dictate.SystemAudio, "start", lambda self: None)
    dictation = dictate.Dictation(overlay=None, menu=FakeMenu())
    dictation.main_window = FakeMainWindow()
    stops = []
    dictation.dev_server.stop = lambda wait=False: stops.append(wait)
    dictation.meeting_notes()
    meeting = dictation.meeting
    flag.touch()
    try:
        assert dictation.should_quit() == dictate.AppKit.NSTerminateNow
        assert dictation.meeting is None and not flag.exists() and not dictation.main_window.meeting
        assert stops == []  # the dev server stays up for the bot tab
    finally:
        meeting.raw.put(None)
        meeting.thread.join(timeout=2)


def test_drop_full_stop():
    from dictate import drop_full_stop
    assert drop_full_stop("Hello there.") == "Hello there"
    assert drop_full_stop("Is it done?") == "Is it done?"
    assert drop_full_stop("Wait...") == "Wait..."
    assert drop_full_stop("") == ""


def test_drop_hesitations():
    from dictate import drop_hesitations as drop
    assert drop("Uh can you check this?") == "Can you check this?"
    assert drop("Um uh but instead of that") == "But instead of that"
    assert drop("Is it big? Uh I think so.") == "Is it big? I think so."
    assert drop("But uh I think, uh, we can") == "But I think we can"
    assert drop("In the branch? Uh") == "In the branch?"
    assert drop("Is that it uh?") == "Is that it?"
    assert drop("Uh.") == "" and drop("") == ""
    assert drop("Uh-huh, the umbrella is up.") == "Uh-huh, the umbrella is up."
    assert drop("Wir treffen uns um 5 Uhr") == "Wir treffen uns um 5 Uhr"


def test_a_word_made_up_from_a_noise_is_left_out():
    from dictate import is_guess
    sound = np.full(8000, 0.01, np.float32)
    assert is_guess("Yeah.", sound, lambda audio: 0.05)
    assert not is_guess("Yeah.", sound, lambda audio: 0.4)  # really said
    assert not is_guess("", sound, lambda audio: 0.0)
    assert not is_guess("I whispered this whole sentence.", sound, lambda audio: 0.0)
    assert not is_guess("Yeah.", sound, lambda audio: 1 / 0)  # better one too many


def test_a_quiet_word_is_kept():
    from dictate import is_guess
    quiet = np.full(8000, 0.008, np.float32)  # -42 dBFS, as when "There" was lost
    assert not is_guess("There", quiet, lambda audio: 0.3 if abs(audio).max() > 0.4 else 0.0)
    # Holding fn, any speech will do; in meeting notes it takes more.
    assert not is_guess("There", quiet, lambda audio: 0.03, enough=0.01)
    assert is_guess("There", quiet, lambda audio: 0.03)
    assert is_guess("Yeah.", np.zeros(8000, np.float32), lambda audio: 0.0, enough=0.01)


def test_it_quits_at_once_with_no_teardown_to_crash_in(monkeypatch):
    # 2026-12-23 15:30: Cmd+R gave "Transcriber quit unexpectedly".
    codes = []
    monkeypatch.setattr(dictate.os, "_exit", codes.append)
    dictate.AppDelegate.alloc().init().applicationWillTerminate_(None)
    assert codes == [0]


def test_cmd_r_restarts_it(monkeypatch):
    started = []
    monkeypatch.setattr(dictate.subprocess, "Popen", lambda args, **kwargs: started.append((args, kwargs)))
    actions = dictate.MenuActions.alloc().init()
    menu = dictate.build_main_menu(actions).itemAtIndex_(0).submenu()
    item = menu.itemWithTitle_("Restart Transcriber")
    assert item.keyEquivalent() == "r" and item.target() is actions
    actions.restart_(item)
    [(args, kwargs)] = started
    assert args[0].endswith("/transcriber/restart.sh") and kwargs["start_new_session"]


def test_the_call_is_written_down_while_josh_dictates():
    # 2026-12-23: ClaudeBot heard nothing of the call while fn was held, up to 42 s.
    steps = []
    app = SimpleNamespace(call_bot=None, voice_waiting=lambda: False, call_step=lambda model, loaded: steps.append(model) or (model, loaded))
    assert dictate.Dictation.keep_up(app, "model", "key") == ("model", "key") and not steps
    app.call_bot = SimpleNamespace(has_work=lambda: False)
    dictate.Dictation.keep_up(app, "model", "key")
    assert not steps
    app.call_bot = SimpleNamespace(has_work=lambda: True)
    assert dictate.Dictation.keep_up(app, "model", "key") == ("model", "key") and steps == ["model"]
    app.call_bot, app.voice_waiting = SimpleNamespace(has_work=lambda: False), lambda: True  # nor does a voice message
    dictate.Dictation.keep_up(app, "model", "key")
    assert steps == ["model"] * 2


def test_what_is_said_with_control_goes_to_claude_in_convose_terminal(monkeypatch):
    asked = []
    monkeypatch.setattr(dictate.convose_app, "ask_claude", lambda said: asked.append(said) or True)
    dictation = dictate.Dictation(overlay=NoticeOverlay(), menu=FakeMenu())
    dictation.ui = lambda method, *args: method(*args)
    dictation.send_to_claude("Start the dev server.")
    assert asked == ["Start the dev server."] and dictation.overlay.notices[-1] == "Sent to Claude"
    dictation.recording = True  # the box shows the next thing being said
    dictation.overlay.notices.clear()
    dictation.send_to_claude("Fix the badge.")
    assert "Sent to Claude" not in dictation.overlay.notices


def test_what_claude_couldnt_get_is_kept_on_the_clipboard(monkeypatch):
    board = private_board()
    monkeypatch.setattr(dictate.convose_app, "ask_claude", lambda said: False)
    dictation = dictate.Dictation(overlay=NoticeOverlay(), menu=FakeMenu())
    dictation.ui = lambda method, *args: method(*args)
    dictation.send_to_claude("Fix the badge.", board=board)
    assert read_text(board) == "Fix the badge."
    assert "copied to clipboard" in dictation.overlay.notices[-1]


def test_the_worker_writes_down_a_voice_message_after_what_is_said_in_the_call(monkeypatch):
    dictation = call_dictation(monkeypatch)
    dictation.set_call_bot("Users")
    dictation.line_speech = lambda audio: 9
    order = []
    monkeypatch.setattr(dictate, "transcribe", lambda model, audio: order.append(len(audio)) or "can you hear me clawed")
    monkeypatch.setattr(dictate, "load_words", lambda: [])
    monkeypatch.setattr(dictate.voice_notes, "fetch", lambda url: None if url == "gone" else np.zeros(7, np.float32))
    assert dictation.voice_note("gone") is None
    got = []
    asking = threading.Thread(target=lambda: got.append(dictation.voice_note("u1")))
    asking.start()
    while not dictation.voice_waiting():
        time.sleep(0.01)
    dictation.call_step("model", dictate.chosen_model())
    asking.join(5)
    assert got == ["can you hear me clawed"] and order == [7] and not dictation.voice_waiting()


def test_it_goes_where_it_is_invited_only_from_the_users_call(monkeypatch):
    dictation = call_dictation(monkeypatch)
    assert not dictation.may_go()
    dictation.set_call_bot("Team")
    assert not dictation.may_go()
    dictation.set_call_bot("Users")
    assert dictation.may_go()


def test_it_opens_a_group_for_who_calls_it_only_from_the_users_call(monkeypatch):
    dictation = call_dictation(monkeypatch)
    assert not dictation.called()
    dictation.set_call_bot("Team")
    assert not dictation.called() and dictation.voice.group is None
    dictation.set_call_bot("Users")
    dictation.voice.group = None
    assert dictation.called() and dictation.voice.group == "asked"
