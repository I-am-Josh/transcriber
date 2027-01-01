import json
import subprocess
import threading
import time

import pytest

import meeting_claude as mc
from meeting import BOT, CALL, Line


def line(text, start=0.0, speaker="Them"):
    return Line(speaker, start, start + 1, text)


def test_not_due_without_new_lines():
    assert not mc.due([], 0, None, 100)


def test_due_at_once_after_joining():
    assert mc.due([line("hi")], 99, None, 100)


def test_due_at_once_when_spoken_to():
    assert mc.due([line("ClaudeBot, what does the gate do?")], 99.9, 99, 100)


@pytest.mark.parametrize("text", ["ClaudeBot, check this", "hey claude bot can you", "Clawed bot?", "cloud bot, look", "clod-bot please",
                                  "Clubbot, are you there?", "clot bot what do you think", "Clawd bot"])
def test_claudebot_wakes_it(text):
    assert mc.talks_to_claudebot(line(text))


@pytest.mark.parametrize("text", ["Claude, what does the gate do?", "we use Claude Code", "the bot is slow", "it runs in the cloud"])
def test_plain_claude_or_bot_does_not(text):
    assert not mc.talks_to_claudebot(line(text))


def test_its_own_lines_never_wake_it():
    assert not mc.talks_to_claudebot(line("ClaudeBot here", speaker=BOT))


def test_runs_on_sonnet():
    assert "sonnet" in mc.command("claude", None)


def test_waits_between_looks():
    assert not mc.due([line("hi")], 0, 80, 100)


def test_waits_for_a_pause():
    assert not mc.due([line("hi")], 99, 0, 100)
    assert mc.due([line("hi")], 96, 0, 100)


def test_parses_json_look():
    look = mc.parse_look('{"say": "Hi", "takeaways": "Fix interests first", "brain_update": "Josh ships simple first", "could_do": null, "task": null}', addressed=False)
    assert look == mc.Look("Hi", "Fix interests first", "Josh ships simple first", None, None)


def test_pass_is_nothing():
    for text in ("PASS", " PASS.\n", "", None, "{}", '{"say": "PASS"}'):
        assert mc.parse_look(text, addressed=False) is None


def test_prose_becomes_a_say_line():
    assert mc.parse_look("The gate waits 3 s.", addressed=True) == mc.Look("The gate waits 3 s.", None, None, None, None)


@pytest.mark.parametrize("text", [
    '{"say": "Hi", "takeaways": }', '```json\n{"say": "Hi",}\n```', '{"say": "Hi"',
    'Here: {"say": "Hi", "task": oops}',
])
def test_malformed_look_keeps_only_its_say(text):
    assert mc.parse_look(text, addressed=False) == mc.Look("Hi", None, None, None, None)


@pytest.mark.parametrize("text", ['{"takeaways": "x",}', '{"say": nope}', "{not json at all", '"could_do": 1'])
def test_malformed_look_without_a_say_is_nothing(text, capsys):
    assert mc.parse_look(text, addressed=False) is None
    assert "malformed" in capsys.readouterr().out


def test_other_malformed_json_is_said_not_crashed_on():
    assert mc.parse_look("[1, 2]", addressed=False).say == "[1, 2]"


def test_fenced_json_is_parsed():
    assert mc.parse_look('```json\n{"say": "Yes"}\n```', addressed=True).say == "Yes"


def test_json_inside_a_chatty_reply_is_found():
    assert mc.parse_look('Here you go:\n```json\n{"say": "x"}\n```', addressed=False).say == "x"
    assert mc.parse_look('Sure. {"say": "x", "takeaways": "t"} Done.', addressed=False) == mc.Look("x", "t", None, None, None)
    assert mc.parse_look("Use {braces} like so.", addressed=False).say == "Use {braces} like so."


@pytest.mark.parametrize("text", ["Run {} to start.", 'Here: {"foo": 1} and that is all.'])
def test_braces_without_look_keys_stay_spoken(text):
    assert mc.parse_look(text, addressed=False).say == text


def test_unasked_task_joins_an_existing_idea():
    look = mc.parse_look('{"could_do": "fix label", "task": "rename it"}', addressed=False)
    assert look.could_do == "fix label rename it" and look.task is None


def test_task_dropped_unless_addressed():
    look = mc.parse_look('{"task": "rename the button"}', addressed=False)
    assert look.task is None and look.could_do == "rename the button"
    assert mc.parse_look('{"task": "rename the button"}', addressed=True).task == "rename the button"


def test_first_look_starts_a_session_later_ones_resume_it():
    assert "--resume" not in mc.command("claude", None)
    args = mc.command("claude", "abc")
    assert args[args.index("--resume") + 1] == "abc"


def test_never_allowed_to_edit():
    args = mc.command("claude", None)
    assert "Edit" in args[args.index("--disallowedTools") + 1]
    assert "Edit" not in args[args.index("--allowedTools") + 1].split()


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def fake_claude(results, calls):
    """Answers each look with the next of `results`."""
    def run(args, input, **kwargs):
        calls.append((args, input))
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return subprocess.CompletedProcess(args, 0, json.dumps({"result": result, "session_id": "s1"}), "")
    return run


def fake_run(results, calls=None):
    return fake_claude(results, [] if calls is None else calls)


def make_claude(run, **callbacks):
    callbacks.setdefault("say", lambda text: None)
    callbacks.setdefault("status", lambda text: None)
    return mc.MeetingClaude(run=run, clock=Clock(), claude="claude", **callbacks)


def make(results, calls):
    said, statuses, clock = [], [], Clock()
    claude = mc.MeetingClaude(said.append, statuses.append, run=fake_claude(results, calls), clock=clock, claude="claude")
    return claude, said, statuses, clock


def test_catches_up_then_waits_then_speaks():
    calls = []
    claude, said, statuses, clock = make(["PASS", "Check the gate first."], calls)
    claude.hear([line("first", 1), line("second", 2, "Me")])
    claude.step()
    assert calls[0][1] == "\n".join(mc.format_line(l) for l in [line("first", 1), line("second", 2, "Me")])
    assert said == []

    claude.hear([line("third", 3)])
    clock.now += 10
    claude.step()
    assert len(calls) == 1  # too soon

    clock.now += mc.ASK_EVERY
    claude.step()
    assert calls[1][1] == mc.format_line(line("third", 3))
    assert calls[1][0][calls[1][0].index("--resume") + 1] == "s1"
    assert said == ["Check the gate first."]
    assert statuses[-1] == "listening"


def test_a_line_heard_twice_is_sent_once():
    calls = []
    claude, *_ = make(["PASS"], calls)
    claude.hear([line("hello", 1)])
    claude.hear([line("hello", 1)])
    claude.step()
    assert calls[0][1].count("hello") == 1


def test_its_own_lines_are_not_sent_back():
    calls = []
    claude, *_ = make(["PASS"], calls)
    claude.hear([line("hello", 1), line("I said this", 2, BOT)])
    claude.step()
    assert "I said this" not in calls[0][1]


def test_a_failed_look_says_so_and_the_next_one_clears_it():
    calls = []
    claude, said, statuses, clock = make([subprocess.TimeoutExpired("claude", 1), "PASS"], calls)
    claude.hear([line("hello", 1)])
    claude.step()
    assert "couldn't answer" in statuses[-1]
    claude.hear([line("ClaudeBot?", 2)])
    claude.step()
    assert statuses[-1] == "listening"


def test_nothing_said_after_dismissal():
    calls = []
    claude, said, statuses, clock = make(["Something"], calls)
    claude.hear([line("hello", 1)])
    claude.stop()
    claude.step()
    assert said == []


def test_without_claude_code_it_says_so():
    statuses = []
    claude = mc.MeetingClaude(lambda t: None, statuses.append, claude=None)
    claude.claude = None
    claude.start()
    assert "isn't installed" in statuses[-1]


def test_step_routes_each_part():
    look = json.dumps({"say": "On it.", "takeaways": "Rename first", "brain_update": "Josh likes short names", "could_do": "Also fix the label", "task": "rename the button"})
    said, posted, tasks = [], [], []
    claude = make_claude(fake_run([look]), say=said.append, post=lambda l, t: posted.append((l, t)), start_task=tasks.append)
    claude.hear([line("ClaudeBot, rename it", speaker="Me")])
    claude.step()
    assert said == ["On it."]
    assert [l for l, _ in posted] == ["Takeaways:", "Proposed brain update:", "Could do:"]
    assert tasks == ["rename the button"]


def test_no_task_starts_unless_the_batch_addressed_claudebot():
    look = json.dumps({"task": "rename the button"})
    posted, tasks = [], []
    claude = make_claude(fake_run([look]), post=lambda l, t: posted.append((l, t)), start_task=tasks.append)
    claude.hear([line("someone should rename it")])
    claude.step()
    assert tasks == [] and posted == [("Could do:", "rename the button")]


def test_a_them_line_addressing_claudebot_gets_answers_but_starts_no_task():
    look = json.dumps({"say": "Sure.", "task": "rename the button"})
    said, posted, tasks = [], [], []
    claude = make_claude(fake_run([look]), say=said.append, post=lambda l, t: posted.append((l, t)), start_task=tasks.append)
    claude.hear([line("ClaudeBot, rename the button", speaker="Them")])
    claude.step()
    assert said == ["Sure."] and tasks == []
    assert posted == [("Could do:", "rename the button")]


def test_a_me_line_addressing_claudebot_starts_the_task():
    tasks = []
    claude = make_claude(fake_run([json.dumps({"task": "rename the button"})]), start_task=tasks.append)
    claude.hear([line("ClaudeBot, rename the button", speaker="Me")])
    claude.step()
    assert tasks == ["rename the button"]


def test_only_them_addressing_in_a_mixed_batch_starts_no_task():
    tasks = []
    claude = make_claude(fake_run([json.dumps({"task": "rename the button"})]), start_task=tasks.append)
    claude.hear([line("sounds good", start=1.0, speaker="Me"), line("ClaudeBot, rename the button", start=2.0, speaker="Them")])
    claude.step()
    assert tasks == []


def test_the_prompt_says_only_josh_can_ask_for_changes():
    assert "Josh has to ask" in mc.PROMPT


def test_the_prompt_says_changes_go_through_a_task():
    assert "Never change files" not in mc.PROMPT
    assert '"task"' in mc.PROMPT
    assert "separate ClaudeBot session" in mc.PROMPT
    assert "commits" in mc.PROMPT
    assert "never tell Josh you can't make a change" in mc.PROMPT


def test_the_prompt_tells_claudebot_about_its_own_code_and_voice():
    assert "Transcriber" in mc.PROMPT and "~/Desktop/transcriber" in mc.PROMPT
    assert "meeting_voice.py" in mc.PROMPT
    assert "Puck" in mc.PROMPT and "Heart" in mc.PROMPT and "Voice menu" in mc.PROMPT
    assert "convose-native and transcriber" in mc.PROMPT


def test_josh_answering_soon_after_claudebot_spoke_is_due_at_once():
    follow_up = line("Okay, do it", start=110, speaker="Me")
    assert mc.due([follow_up], 110, 105, 110.5, last_said=100)
    assert not mc.due([follow_up], 110, 105, 110.5, last_said=None)
    late = line("Okay, do it", start=100 + mc.FOLLOW_UP + 1, speaker="Me")
    assert not mc.due([late], late.start, late.start - 5, late.start + 0.5, last_said=100)
    them = line("Okay, do it", start=110, speaker="Them")
    assert not mc.due([them], 110, 105, 110.5, last_said=100)


def follow_up_after_a_say(seconds, speaker):
    """ClaudeBot answers Josh by name, then `speaker` says something `seconds` later
    without its name. Returns (calls, tasks, posted, clock, claude)."""
    calls, tasks, posted, clock = [], [], [], Clock()
    run = fake_claude([json.dumps({"say": "Yes, that works."}),
                       json.dumps({"say": "On it.", "task": "add an instant filler"})], calls)
    claude = mc.MeetingClaude(lambda t: None, lambda t: None, post=lambda l, t: posted.append((l, t)),
                              start_task=tasks.append, run=run, clock=clock, claude="claude")
    claude.hear([line("ClaudeBot, can you answer quicker?", start=clock.now, speaker="Me")])
    claude.step()
    clock.now += seconds
    claude.hear([line("Okay, so you can directly make that change.", start=clock.now, speaker=speaker)])
    claude.step()
    return calls, tasks, posted, clock, claude


def test_josh_answering_10s_after_a_say_is_talking_to_claudebot():
    calls, tasks, posted, *_ = follow_up_after_a_say(10, "Me")
    assert len(calls) == 2  # looked at once, without waiting for the usual 45 s
    assert tasks == ["add an instant filler"]


def test_josh_speaking_45s_after_a_say_is_not():
    calls, tasks, posted, clock, claude = follow_up_after_a_say(45, "Me")
    clock.now += mc.PAUSE
    claude.step()
    assert len(calls) == 2
    assert tasks == [] and posted == [("Could do:", "add an instant filler")]


def test_them_answering_soon_after_a_say_is_not():
    calls, tasks, posted, clock, claude = follow_up_after_a_say(10, "Them")
    assert len(calls) == 1  # not looked at at once
    clock.now += mc.ASK_EVERY
    claude.step()
    assert len(calls) == 2
    assert tasks == [] and posted == [("Could do:", "add an instant filler")]


def test_team_prompt_unchanged_users_prompt_adds_the_users_framing():
    team = mc.call_command("claude", None)
    users = mc.call_command("claude", None, "Users")
    assert team[team.index("--system-prompt") + 1] == mc.CALL_PROMPT + mc.WHO_BUILT
    prompt = users[users.index("--system-prompt") + 1]
    assert prompt.startswith(mc.CALL_PROMPT) and "TALKING WITH CONVOSE USERS" in prompt
    assert "Never talk about the code" in prompt
    notes = mc.command("claude", None, "Users")
    assert notes[notes.index("--append-system-prompt") + 1] == mc.PROMPT + mc.NOTES_USERS_PROMPT


def test_audience_is_read_before_each_look_and_a_switch_is_noted():
    calls, audience = [], ["Team"]
    claude = make_claude(fake_claude(["PASS", "PASS", "PASS"], calls), audience=lambda: audience[0])
    claude.hear([line("ClaudeBot, hi", 1)])
    claude.step()
    audience[0] = "Users"
    claude.hear([line("ClaudeBot, hello", 2)])
    claude.step()
    claude.hear([line("ClaudeBot, again", 3)])
    claude.step()
    prompts = [args[args.index("--append-system-prompt") + 1] for args, _ in calls]
    assert prompts[0] == mc.PROMPT and prompts[1] == prompts[2] == mc.prompt_for("Users")
    assert not calls[0][1].startswith("[Note")
    assert calls[1][1].startswith(mc.SWITCHED["Users"])
    assert not calls[2][1].startswith("[Note")  # only once per switch


def test_room_notes_go_along_with_the_next_look_in_time_order():
    calls = []
    claude = make_claude(fake_claude(["PASS"], calls))
    claude.hear_room("Sarah joined the call. Sarah is speaking right now.", at=5)
    assert not mc.due(claude.new, 0, None, 10)  # a room note alone starts no look
    claude.hear([line("hiking is great", 6), line("ClaudeBot, hi", 4, "Me")])
    claude.step()
    sent = calls[0][1].splitlines()
    assert [s.split("] ")[1].split(":")[0] for s in sent] == ["Me", mc.ROOM, "Them"]


def test_room_notes_alone_never_start_a_look():
    calls = []
    claude = make_claude(fake_claude([], calls))
    claude.last_asked = 0.0
    claude.hear_room("Bob left the call.", at=1)
    claude.step()
    assert calls == []


def test_looks_stream_at_low_effort():
    args = mc.command("claude", None)
    assert args[args.index("--effort") + 1] == "low"
    assert args[args.index("--output-format") + 1] == "stream-json"
    assert "--include-partial-messages" in args


def event(kind, text=None):
    inner = {"type": kind}
    if text is not None:
        inner["delta"] = {"type": "text_delta", "text": text}
    return json.dumps({"type": "stream_event", "event": inner}) + "\n"


def streaming(pieces, said, seen_mid_stream):
    def run(args, input, on_line, **kwargs):
        on_line(event("message_start"))
        for piece in pieces:
            on_line(event("content_block_delta", piece))
            seen_mid_stream.append(list(said))
        result = json.dumps({"type": "result", "result": "".join(pieces), "session_id": "s1"})
        return subprocess.CompletedProcess(args, 0, result + "\n", "")
    return run


def test_say_is_spoken_before_the_rest_of_the_reply_and_only_once():
    said, seen, posted = [], [], []
    pieces = ['{"say": "Yes', ', it does."', ', "takeaways": "Ship it"}']
    claude = make_claude(streaming(pieces, said, seen), say=said.append, post=lambda l, t: posted.append(t))
    claude.hear([line("ClaudeBot, does it?", speaker="Me")])
    claude.step()
    assert seen == [[], ["Yes, it does."], ["Yes, it does."]]
    assert said == ["Yes, it does."] and posted == ["Ship it"]
    assert claude.last_said is not None


@pytest.mark.parametrize("pieces, expected", [
    (['{"say": "PASS"', "}"], []),
    (["PASS"], []),
    (["The gate ", "waits 3 s."], ["The gate waits 3 s."]),
])
def test_nothing_is_spoken_early_for_a_pass_or_plain_words(pieces, expected):
    said, seen = [], []
    claude = make_claude(streaming(pieces, said, seen), say=said.append)
    claude.hear([line("ClaudeBot?", speaker="Me")])
    claude.step()
    assert all(s == [] for s in seen) and said == expected


def slow_look(meanwhile, seconds=40, reply='{"say": "Yes, I can hear you."}'):
    """One look that takes `seconds`, during which `meanwhile` is said.
    Returns (claude, said, calls)."""
    said, calls, clock = [], [], Clock()

    def run(args, input, **kwargs):
        calls.append(input)
        if len(calls) == 1:
            clock.now += seconds
            claude.hear([line(meanwhile, start=1005, speaker="Me")])
        return subprocess.CompletedProcess(args, 0, json.dumps({"result": reply}), "")

    claude = mc.MeetingClaude(said.append, lambda t: None, run=run, clock=clock, claude="claude")
    claude.hear([line("ClaudeBot, can you hear me?", start=1000, speaker="Me")])
    claude.step()
    return claude, said, calls


def test_a_late_reply_is_dropped_once_the_talk_has_moved_on():
    claude, said, calls = slow_look("Now let's look at the signup screen instead")
    assert said == [] and claude.last_said is None
    claude.step()  # looks again at once, and this reply is delivered
    assert calls[1].startswith(mc.DROPPED)
    assert said == ["Yes, I can hear you."]


@pytest.mark.parametrize("meanwhile, seconds", [
    ("Yeah. Okay, mm, right.", 40),
    ("Now let's look at the signup screen instead", 5),
])
def test_a_brief_yeah_or_a_quick_reply_is_kept(meanwhile, seconds):
    _, said, _ = slow_look(meanwhile, seconds)
    assert said == ["Yes, I can hear you."]


def test_a_reply_that_starts_a_task_is_never_dropped():
    _, said, _ = slow_look("Now let's look at the signup screen instead",
                           reply='{"say": "On it.", "task": "rename it"}')
    assert said == ["On it."]


def test_stream_hands_over_lines_and_times_out(tmp_path):
    got = []
    done = mc.stream(["cat"], input="a\nb\n", on_line=got.append, timeout=5, cwd=tmp_path)
    assert got == ["a\n", "b\n"] and done.stdout == "a\nb\n"
    with pytest.raises(subprocess.TimeoutExpired):
        mc.stream(["sleep", "5"], input="", on_line=got.append, timeout=0.1, cwd=tmp_path)


def test_prompt_explains_room_lines_and_users_prompt_keeps_the_thread():
    assert '"Room"' in mc.PROMPT
    assert '"Room"' in mc.CALL_PROMPT
    users = mc.call_prompt_for("Users")
    assert "Keep the thread" in users and "Never change the subject" in users


def test_prompt_stays_on_the_current_thread():
    for audience in ("Team", "Users"):
        prompt = mc.prompt_for(audience)
        assert "Stay on the current thread" in prompt
        assert "ambiguous request as continuing it" in prompt
        assert "clearly asks for a different one" in prompt


class FakeProcess:
    """A `claude -p --input-format stream-json` that answers each message it's sent."""

    def __init__(self, args, answers, **kwargs):
        import queue
        self.args, self.answers, self.sent = args, answers, []
        self.out = queue.Queue()
        self.stdin = self
        self.stdout = iter(self.out.get, None)
        self.killed = False

    def write(self, text):
        message = json.loads(text)["message"]["content"]
        self.sent.append(message)
        answer = self.answers.pop(0)
        if answer is None:
            return  # never answers
        self.out.put(json.dumps({"type": "stream_event", "event": {
            "type": "content_block_delta", "delta": {"text": answer}}}) + "\n")
        self.out.put(json.dumps({"type": "result", "result": answer, "session_id": "s9"}) + "\n")

    def flush(self):
        pass

    def close(self):
        self.out.put(None)

    def poll(self):
        return 0 if self.killed else None

    def kill(self):
        self.killed = True
        self.out.put(None)

    def wait(self, timeout=None):
        return 0


def session_with(answers):
    started = []

    def popen(args, **kwargs):
        started.append(FakeProcess(args, answers))
        return started[-1]
    return mc.Session(popen=popen), started


def test_session_keeps_one_claude_running_across_looks():
    run, started = session_with(['{"say": "Hi."}', '{"say": "Pizza."}'])
    lines = []
    args = ["claude", "-p", "--model", "sonnet"]
    first = run(args, input="Call: hi", on_line=lines.append, timeout=5, cwd=None)
    second = run(args + ["--resume", "s9"], input="Call: food?", on_line=lines.append, timeout=5, cwd=None)
    assert len(started) == 1
    assert "--input-format" in started[0].args and "stream-json" in started[0].args
    assert started[0].sent == ["Call: hi", "Call: food?"]
    assert mc._answer(first.stdout)["result"] == '{"say": "Hi."}'
    assert mc._answer(second.stdout)["result"] == '{"say": "Pizza."}'
    assert any("content_block_delta" in l for l in lines)  # streamed for the early say


def test_session_starts_a_new_claude_when_the_prompt_changes():
    run, started = session_with(["PASS", "PASS"])
    run(["claude", "--system-prompt", "team"], input="a", on_line=print, timeout=5, cwd=None)
    run(["claude", "--system-prompt", "users"], input="b", on_line=print, timeout=5, cwd=None)
    assert len(started) == 2 and started[0].killed


def test_session_gives_up_on_a_silent_claude_and_starts_afresh():
    run, started = session_with([None, "PASS"])
    with pytest.raises(subprocess.TimeoutExpired):
        run(["claude"], input="a", on_line=print, timeout=0.1, cwd=None)
    assert started[0].killed
    run(["claude"], input="b", on_line=print, timeout=5, cwd=None)
    assert len(started) == 2


def test_session_warm_starts_claude_before_the_first_look():
    run, started = session_with(["PASS"])
    run.warm(["claude"], cwd=None)
    assert len(started) == 1
    run(["claude"], input="a", on_line=print, timeout=5, cwd=None)
    assert len(started) == 1
    run.close()
    assert started[0].killed


def test_call_claudebot_uses_a_session_and_closes_it_on_stop():
    call = mc.CallClaude(say=lambda text: None, claude="claude")
    assert isinstance(call.run, mc.Session)
    closed = []
    call.run.close = lambda: closed.append(True)
    call.stop()
    assert closed == [True]


def test_call_claudebot_uses_haiku_for_users_and_sonnet_for_the_team():
    users = mc.call_command("claude", None, "Users")
    team = mc.call_command("claude", None, "Team")
    assert users[users.index("--model") + 1] == "haiku"
    assert team[team.index("--model") + 1] == mc.MODEL


def test_call_claudebot_starts_a_fresh_short_session_now_and_then():
    calls = []
    call = mc.CallClaude(say=lambda text: None, claude="claude", run=fake_claude(["PASS"] * 50, calls),
                         clock=Clock())
    closed = []
    call.run.close = lambda: closed.append(True)
    for i in range(mc.FRESH_AFTER + 1):
        call.ask([Line("Call", i, i + 1, f"line {i}")])
    last_args, last_input = calls[-1]
    assert "--resume" not in last_args  # a new session
    assert closed == [True]
    # ...that knows the recent talk, but not all of it
    assert "line 40" in last_input and "line 39" in last_input
    assert f"line {mc.FRESH_AFTER - mc.FRESH_KEEP - 1}\n" not in last_input
    assert "line 0\n" not in last_input


def test_call_claudebot_does_not_answer_a_bare_okay_great():
    call = mc.CallClaude(say=lambda text: None, claude="claude", run=fake_claude([], []), clock=Clock())
    assert not call.addressed_to(Line("Call", 10, 11, "Okay, great."), last_said=5)
    assert not call.addressed_to(Line("Call", 10, 11, "Yeah, yeah."), last_said=5)
    assert call.addressed_to(Line("Call", 10, 11, "Okay, what model are you?"), last_said=5)
    assert call.addressed_to(Line("Call", 10, 11, "ClaudeBot, yeah."), last_said=None)


def test_call_claudebot_drops_a_reply_when_someone_has_started_talking_again():
    # "Um my question is" → it answered "Go ahead, Josh" while he went on.
    said = []
    talking = [False]
    look = '{"say": "Go ahead, Josh, I\'m listening."}'
    call = mc.CallClaude(say=said.append, claude="claude", run=fake_claude([look, look], []),
                         clock=Clock(), talking=lambda: talking[0])
    call.hear([Line("Call", 999, 1000, "ClaudeBot, um my question is")])
    talking[0] = True
    call.step()
    assert said == []  # left out: he's still going
    talking[0] = False
    call.hear([Line("Call", 1000.5, 1001, "can you see my interests?")])
    call.step()  # at once, with the whole question; never dropped twice in a row
    assert said == ["Go ahead, Josh, I'm listening."]


def test_the_call_prompt_waits_out_an_unfinished_sentence():
    assert "unfinished" in mc.CALL_PROMPT
    assert "Go on." not in mc.CALL_PROMPT and "that interrupts them" in mc.CALL_PROMPT








def test_its_questions_are_worded_as_questions():
    # Kokoro says "Want to try it?" just like "Want to try it." (2026-12-25)
    assert '"Would you like to try it?", not "Want to try it?"' in mc.CALL_PROMPT
    # It copies the prompt's own examples: "Something about clothes?"
    assert "something about" not in mc.CALL_PROMPT
    assert "So your rule is" not in mc.USERS_PROMPT


def test_users_prompt_fits_how_many_are_in_the_call():
    assert "With one person and you" in mc.USERS_PROMPT
    assert "interests they share" in mc.USERS_PROMPT


def test_one_to_one_every_line_is_for_the_call_claudebot():
    call = mc.CallClaude(say=lambda text: None, claude="claude", run=fake_claude([], []), clock=Clock())
    line = Line("Call", 990, 991, "Are you there?")
    assert not call.addressed_to(line, last_said=None)
    call.hear_room("People in this call with you right now: Josh.", 980)
    assert call.addressed_to(line, last_said=None)
    assert not call.addressed_to(Line("Call", 990, 991, "Yeah."), last_said=None)
    call.hear_room("People in this call with you right now: Josh and Sarah.", 985)
    assert not call.addressed_to(line, last_said=None)


def test_after_a_dropped_reply_the_next_lines_still_count_as_answers():
    said = []
    talking = [True]
    call = mc.CallClaude(say=said.append, claude="claude",
                         run=fake_claude(['{"say": "Here is a topic."}'], []),
                         clock=Clock(), talking=lambda: talking[0])
    call.hear([Line("Call", 999, 1000, "ClaudeBot, suggest a topic")])
    call.step()
    assert said == [] and call.addressed_to(Line("Call", 1000.5, 1001, "Are you there?"), call.last_said)


def test_call_claudebot_answers_only_the_latest_when_more_was_said_meanwhile():
    # "What would you…" / "recommend…" each got a reply, played back to back.
    said = []
    call = None

    def run(args, input, **kwargs):
        if len(said) == 0 and "recommend" not in input:
            call.hear([Line("Call", 1000.2, 1001, "recommend me something to rewatch")])
            reply = '{"say": "This is a voice call on Convose."}'
        else:
            reply = '{"say": "Try Back to the Future."}'
        return subprocess.CompletedProcess(args, 0, json.dumps({"result": reply, "session_id": "s1"}), "")
    call = mc.CallClaude(say=said.append, claude="claude", run=run, clock=Clock())
    call.hear([Line("Call", 999, 1000, "ClaudeBot, what would you")])
    call.step()
    assert said == []  # more came while it was made: left out
    call.step()
    assert said == ["Try Back to the Future."]


def test_a_yeah_meanwhile_does_not_leave_a_reply_out():
    said = []
    call = None

    def run(args, input, **kwargs):
        call.hear([Line("Call", 1000.2, 1000.5, "Yeah.")])
        return subprocess.CompletedProcess(args, 0, json.dumps(
            {"result": '{"say": "Sure."}', "session_id": "s1"}), "")
    call = mc.CallClaude(say=said.append, claude="claude", run=run, clock=Clock())
    call.hear([Line("Call", 999, 1000, "ClaudeBot, can you hear me?")])
    call.step()
    assert said == ["Sure."]


def test_call_claudebot_does_not_answer_again_what_was_said_before_its_reply_went_out():
    # "…towards TV series?" answered; "Why do you think that is?", said as the
    # answer was made, was answered again: the same answer twice.
    said, calls = [], []
    clock = Clock()
    look = '{"say": "Series give you room to follow characters."}'
    call = mc.CallClaude(say=said.append, claude="claude", run=fake_claude([look, look, look], calls),
                         clock=clock)
    call.hear_room("People in this call with you right now: Josh.")
    call.hear([Line("Call", 990, 999, "Is there a shift from movies towards TV series?")])
    call.step()
    assert len(said) == 1 and call.last_said == 1000.0
    call.hear([Line("Call", 999.5, 1003, "Why do you think that is?")])
    clock.now = 1004
    call.step()
    assert len(said) == 1 and len(calls) == 1  # no second look for it
    call.hear([Line("Call", 1006, 1008, "Hmm, maybe it's the time it takes.")])
    clock.now = 1009
    call.step()  # something said after it: answered, the earlier line along with it
    assert len(said) == 2 and "Why do you think that is?" in calls[-1][1]


def one_to_one(said, run, clock):
    call = mc.CallClaude(say=said.append, claude="claude", run=run, clock=clock)
    call.hear_room("People in this call with you right now: Josh.")
    call.hear([Line("Call", 994, 997, "Can you hear me? Whoa, that was very slow.")])
    call.step()  # its reply is ready at 1000, but waits to be played
    assert len(said) == 1
    return call


def test_what_is_said_while_a_reply_waits_to_play_is_not_answered_after_it():
    # 2026-12-22 17:53: "Sorry about that" was ready at :01 and played at :05;
    # "Yeah, this product should be fine", said at :01, got a second reply
    # that played straight after it.
    said, calls, clock = [], [], Clock()
    call = one_to_one(said, fake_claude(['{"say": "Sorry about that."}', '{"say": "Glad to hear it."}'], calls), clock)
    clock.now = 1004
    call.played()
    call.hear([Line("Call", 1000.5, 1003.5, "Yeah, this product should be fine.")])
    call.step()
    assert len(said) == 1 and len(calls) == 1
    call.hear([Line("Call", 1006, 1008, "So what is new?")])
    clock.now = 1009
    call.step()  # said after the reply was heard: answered
    assert len(said) == 2 and "this product" in calls[-1][1]


def test_a_reply_being_made_is_left_out_if_the_one_before_starts_playing():
    said, clock, call = [], Clock(), None

    def run(args, input, **kwargs):
        if said:
            clock.now = 1005
            call.played()  # the first reply starts while the second is made
        return subprocess.CompletedProcess(args, 0, json.dumps(
            {"result": '{"say": "A reply."}', "session_id": "s1"}), "")
    call = one_to_one(said, run, clock)
    call.hear([Line("Call", 1000.5, 1003.5, "Yeah, this product should be fine.")])
    clock.now = 1004
    call.step()
    assert len(said) == 1


def test_a_question_that_took_back_a_waiting_reply_is_answered():
    said, calls, clock = [], [], Clock()
    call = one_to_one(said, fake_claude(['{"say": "Sorry."}', '{"say": "I am good at chess."}'], calls), clock)
    clock.now = 1004
    call.unheard(999.5)
    call.hear([Line("Call", 999.5, 1003, "What are you good at?")])
    call.step()
    assert said == ["Sorry.", "I am good at chess."]
    assert "never heard" in calls[-1][1]


def test_one_to_one_it_is_not_told_who_is_speaking():
    call = mc.CallClaude(say=lambda text: None, claude="claude", run=fake_claude([], []), clock=Clock())
    call.hear_room("People in this call with you right now: Josh.")
    call.hear_room("Josh is speaking right now.")
    assert len(call.room) == 1
    call.hear_room("People in this call with you right now: Josh and Sarah.")
    call.hear_room("Josh is speaking right now.")
    assert len(call.room) == 3


def group_call(audience="Users"):
    clock = Clock()
    call = mc.CallClaude(say=lambda text: None, claude="claude", run=fake_claude([], []), clock=clock,
                         audience=lambda: audience)
    call.hear_room("People in this call with you right now: Ben and Josh.")
    call.last_asked = clock()
    return call, clock


def said(clock, text):
    return Line(CALL, clock() - 1, clock(), text)


def test_an_unanswered_question_is_looked_at_soon():
    # 2026-12-22 21:07: "Or what percentage will it stop about?" waited 7 s.
    call, clock = group_call()
    call.hear([said(clock, "Or what percentage will it stop about?")])
    assert not call.is_due()  # someone may answer
    clock.now += mc.QUESTION_WAIT
    assert call.is_due() and not call.lull


def answer(clock, text, name="Ben"):
    return Line(CALL, clock() - 1, clock(), text, name)


def typed(clock, text, name="Josh"):
    return Line(mc.CHAT, clock(), clock(), text, f"{name} (typed)")


def answered_call():
    """It asked something 5 s ago, and Ben has answered in pieces, already looked at."""
    call, clock = group_call()
    call.played(2.0, "What would make exams useful?")
    clock.now += 5
    call.hear([answer(clock, "If we also use that knowledge."), answer(clock, "uh educational system.")])
    call.new = []
    call.last_asked = clock()
    return call, clock


def test_a_finished_answer_is_replied_to_soon_also_when_someone_types():
    # 2026-12-23 17:12: A caller's finished answer waited 14 s for a reply.
    call, clock = answered_call()
    clock.now += 2
    call.hear([typed(clock, "No worries")])
    call.new, call.last_asked = [], clock()  # looked at
    assert not call.is_due()
    clock.now += mc.ANSWERED - 2
    assert call.is_due() and call.finished == "Ben"
    sent = []
    call.sending = lambda batch, transcript: sent.append(transcript)
    call.run = fake_claude(["PASS"], [])
    call.ask([])
    assert "Ben has finished answering you" in sent[0] and "Nobody has said" not in sent[0]
    clock.now += 1
    assert not call.is_due()  # once


def test_others_talking_to_each_other_get_the_long_silence():
    call, clock = answered_call()
    call.hear([answer(clock, "I think so too.", "Josh")])
    call.new, call.last_asked = [], clock()
    clock.now += mc.ANSWERED + 1
    assert not call.is_due()
    call, clock = answered_call()
    call.hear([answer(clock, "Josh, what about you?")])
    call.new, call.last_asked = [], clock()
    assert call.answering() is None


def test_talk_with_someone_else_is_no_answer_to_it():
    # 2026-12-23 18:08: Josh told Eapen about levels, and it kept replying in the middle.
    call, clock = answered_call()
    assert call.answering() == "Ben"
    clock.now += mc.ANSWERS_WITHIN + 2
    call.hear([answer(clock, "Anyway, you can see in the chat how it works.")])
    assert call.answering() is None  # long after
    for line, who in [("Thanks, Ben. Josh, what do you think?", None), ("Ben, what do you think?", "Ben"),
                      ("What do you both think?", "Ben"), ("Josh, Ben, prove me wrong.", "Ben")]:
        call.played(1.0, line)
        clock.now += 3
        call.hear([answer(clock, "I like that idea.")])
        assert call.answering() == who, line


def test_it_is_told_what_it_has_asked_already():
    # 2026-12-23 18:01: "Should zoos be closed?", eight times over in eight minutes.
    call, clock = group_call()
    sent = []
    call.sending = lambda batch, transcript: sent.append(transcript)
    call.run = fake_claude(["PASS"] * 2, [])
    call.ask([answer(clock, "Hi there.")])
    call.played(1.0, "Should zoos be closed?")
    call.played(1.0, "Fair enough, Ben.")
    call.ask([answer(clock, "The sound is breaking up.")])
    assert "asked this already" not in sent[0]
    assert sent[1].count('"Should zoos be closed?"') == 1 and "Fair enough" not in sent[1]


def test_an_answer_in_pieces_is_put_together():
    call, clock = answered_call()
    sent = []
    call.sending = lambda batch, transcript: sent.append(transcript)
    call.run = fake_claude(["PASS"], [])
    call.ask([answer(clock, "uh educational system.")])
    assert '"If we also use that knowledge. uh educational system."' in sent[0]


def test_what_is_typed_waits_for_someone_talking_but_not_for_long():
    call, clock = group_call()
    call.last_asked = None
    call.talking = lambda: True
    call.hear([typed(clock, "Claude, are you there?")])
    assert not call.is_due()
    clock.now += mc.CHAT_WAITS
    assert call.is_due()


def test_speech_is_answered_before_what_was_typed_to_it():
    call, clock = group_call()
    aloud, chat = answer(clock, "I disagree with that."), typed(clock, "Claude, are you there?")
    now, later = call.take([aloud, chat])
    assert now == [aloud] and later == [chat]
    assert call.take([chat]) == ([chat], [])
    call.hear([chat])  # waits for the next look
    call.run = fake_claude(['{"say": "Why, Ben?"}', '{"say": "I am."}'], [])
    spoken = []
    call.say = lambda text: spoken.append((text, call.answering_chat))
    call.ask([aloud])
    assert not call.answering_chat and not call.outdated([aloud])
    call.new = []
    call.ask([chat])
    assert call.answering_chat
    aside = typed(clock, "No worries")
    call.run = fake_claude(["PASS"], [])
    call.owed_from = None
    call.ask([aloud, aside])  # said aloud, so answered aloud
    assert not call.answering_chat


def test_a_reply_in_the_chat_does_not_hide_what_is_being_said_aloud():
    call, clock = group_call()
    call.last_asked = clock()
    call.played(1.0, "What do you think?")
    clock.now += 8
    call.answering_chat = True
    call.speak("You're doing well.")
    line = Line(CALL, clock() - 2, clock(), "We use that knowledge daily.", "Ben")
    call.hear([line])
    assert call.is_due()
    assert call.addressed_to(typed(clock, "thanks, that helps me"), None)


def test_its_first_hello_comes_sooner_than_a_welcome():
    # 2026-12-23 17:21: people waited half a minute for it to say anything.
    call, clock = group_call()
    clock.now += mc.FIRST_HELLO
    assert call.is_due() and call.welcome
    call.run = fake_claude(['{"say": "Hi Ben!"}'], [])
    call.ask([])
    call.played(1.0, "Hi Ben!")
    clock.now += 10
    call.hear_room("Sarah joined the call.")
    clock.now += mc.FIRST_HELLO
    assert not call.is_due()
    clock.now += mc.LULL_ALONE
    assert call.is_due() and call.welcome == ["Sarah"]


@pytest.mark.parametrize("heard, meant", [
    ("Loth, have you ever fallen in love with someone?", "Claude, have you ever fallen in love with someone?"),
    ("That was a very slow response, Squad.", "That was a very slow response, Claude."),
    ("Hey Lord, can you tell me", "Hey Claude, can you tell me"),
    ("Hey, uh cloud.", "Hey, uh Claude."),
    ("Hey Clockbot, are you there?", "Hey ClaudeBot, are you there?"),
    ("Did you hear my question, Wodbot?", "Did you hear my question, ClaudeBot?"),
])
def test_its_misheard_name_is_put_right(heard, meant):
    assert mc.fix_name(heard) == meant
    call, clock = group_call()
    assert call.called(answer(clock, mc.fix_name(heard)))


@pytest.mark.parametrize("text", [
    "Law, oh no, that's tough.", "I know a lot of people.", "Thanks a lot.", "Hey, a lot of my friends do.",
    "It helps to say it out loud.", "Everything is closed.", "Lots, really."])
def test_other_words_are_left_as_they_are(text):
    assert mc.fix_name(text) == text


@pytest.mark.parametrize("text, called", [
    ("Oh Claude, have you ever fallen in love with someone?", True),
    ("Are you there, Claude? Are you still there in the voice call?", True),
    ("Uh I'm good, thanks, Claude. How are you?", True),
    ("Oh Claude, can we", True), ("Ask Claude to give some topic.", True),
    ("Yes. Uh Claude But are you there?", True),
    ("Could be that Claude also missed some of the words.", False),
    ("Uh Claude is still under testing.", False),
    ("Let me rephrase the question that Claude asked.", False)])
def test_who_says_its_name_to_it(text, called):
    call, clock = group_call()
    assert call.called(answer(clock, text)) is called


def test_the_latest_question_wins_over_a_reply_to_an_older_one():
    # 2026-12-23 17:22: another asked it something as it answered a caller, and it went on with that.
    call, clock = group_call()
    older = answer(clock, "Give us some topics.")
    call.dropped = True  # one reply was left out already
    assert not call.outdated([older])
    call.hear([answer(clock, "I like music too.", "Josh")])
    assert not call.outdated([older])
    call.hear([answer(clock, "Claude, I wanna ask you something.", "Josh")])
    assert call.outdated([older])


def test_it_waits_for_what_is_still_being_written_down():
    call, clock = group_call()
    looks = []
    call.run = fake_claude(["PASS"], looks)
    call.hear([answer(clock, "Claude, give us a topic.")])
    call.behind = lambda: True
    call.step()
    assert not looks
    call.behind = lambda: False
    call.step()
    assert len(looks) == 1


def test_a_silence_is_looked_at_once():
    call, clock = group_call()
    call.hear([said(clock, "So that was my trip to Turkey.")])
    clock.now += mc.LULL - 1
    assert not call.is_due()
    call.talking = lambda: True
    clock.now += 1
    assert not call.is_due()
    call.talking = lambda: False
    call.played(3.0)  # its own line still playing isn't silence
    assert not call.is_due()
    clock.now += 4
    call.hear([said(clock, "Yeah.")])
    call.new.clear()
    clock.now += mc.LULL
    assert call.is_due() and call.lull
    call.step()
    clock.now += 60
    call.hear([said(clock, "Yeah.")])
    clock.now += mc.LULL
    call.new.clear()
    assert not call.is_due()  # asked once; they'd rather be quiet


def test_it_doesnt_speak_twice_in_a_row_when_nobody_answers():
    # 2026-12-23 15:19: "How about you?", 4 s of nothing, then "are you here for the chat?"
    call, clock = group_call()
    call.alone_with = True
    call.hear([said(clock, "Hey Claude, how's it going?")])
    call.new.clear()  # answered
    call.played(4.0)
    call.hear([said(clock, "Mm-hmm.")])  # while it was speaking: no answer
    call.new.clear()
    clock.now += 60
    assert not call.is_due()
    call.hear([said(clock, "Yeah.")])  # this is one
    clock.now += mc.LULL_ALONE
    assert call.is_due() and call.lull


def test_a_reply_still_being_made_counts_as_spoken():
    # 2026-12-23 15:33: its voice took 5 s to make, and a "Yeah." from before
    # it played got a second reply, played straight after the first.
    call, clock = group_call()
    call.alone_with = True
    call.run = fake_claude(['{"say": "Doing well, Josh."}'], [])
    call.hear([said(clock, "Hey Claude, I'm doing good, how are you?")])
    call.step()
    call.hear([said(clock, "Yeah.")])
    clock.now += mc.LULL_ALONE + 2
    assert not call.is_due()
    call.unheard(clock())  # never played: a silence is one again
    clock.now += mc.LULL_ALONE
    assert call.is_due()


def test_what_interrupted_it_is_answered_at_once():
    call, clock = group_call()
    call.alone_with = True
    call.played(6.0)
    clock.now += 0.3
    line = Line(CALL, clock() - 2, clock() - 0.5, "What do you think?")
    call.interrupted(line.start)
    call.hear([line])
    assert call.is_due()
    sent = []
    call.run = fake_claude(["PASS"], [])
    call.sending = lambda batch, transcript: sent.append(transcript)
    call.step()
    assert "You were interrupted" in sent[0] and "What do you think?" in sent[0]


def test_each_session_gets_other_topics_to_argue_about():
    # 2026-12-23: asked for a controversial topic, it was social media every time.
    call, _ = group_call()
    sent = []
    call.run = fake_claude(["PASS"] * 3, [])
    call.sending = lambda batch, transcript: sent.append(transcript)
    call.ask([])
    call.ask([])
    call.looks = mc.FRESH_AFTER
    call.ask([])
    given = [[t for t in mc.TOPICS if t in transcript] for transcript in sent]
    assert [len(topics) for topics in given] == [mc.TOPICS_GIVEN, 0, mc.TOPICS_GIVEN]
    assert not set(given[0]) & set(given[2])
    team, _ = group_call("Team")
    team.run = fake_claude(["PASS"], [])
    team.sending = lambda batch, transcript: sent.append(transcript)
    team.ask([])
    assert "topics to argue about" not in sent[-1]


def test_a_topic_it_opens_is_passed_on_once_its_line_is_heard():
    call, clock = group_call()
    told = []
    call.on_topic = told.append
    look = '{"say": "Tips are a scam, agree?", "topic": "Should tipping be abolished?"}'
    call.run = fake_claude([look, look, '{"say": "Why, Ben?"}'], [])
    call.ask([said(clock, "Give us a topic.")])
    assert told == []  # not heard yet: it may be taken back
    call.played(3.0, "Tips are a scam, agree?")
    assert told == ["Should tipping be abolished?"]
    call.ask([])  # the same one again
    call.ask([])
    call.played(1.0, "Why, Ben?")
    assert told == ["Should tipping be abolished?"]


def test_a_topic_can_arrive_after_its_line_started():
    call, clock = group_call()
    told = []
    call.on_topic = told.append
    call.run = fake_claude(['{"say": "Tips are a scam, agree?", "topic": "Should tipping be abolished?"}'] * 2, [])
    call.played(3.0, "Tips are a scam, agree?")
    call.ask([said(clock, "Give us a topic.")])
    assert told == ["Should tipping be abolished?"]
    typed = Line(mc.CHAT, clock(), clock(), "claudebot, a topic?", "Ann (typed)")
    call.posted_topic = None
    call.ask([typed])  # answered in the chat: it's there already
    assert len(told) == 1


def test_what_it_is_asked_to_write_goes_in_the_chat():
    call, clock = group_call()
    written = []
    call.on_write = written.append
    call.run = fake_claude(['{"say": "It\'s in the chat, Mia.", "write": "Add sculpting to your profile."}',
                            '{"write": "Demon Slayer"}', '{"say": "Hi"}'], [])
    call.owed_from = clock()
    assert call.ask([said(clock, "He asked you to write it, Claude.")]).say == "It's in the chat, Mia."
    call.owed_from = clock()
    assert call.ask([said(clock, "Write the film's name, Claude.")]) is None
    assert call.owed_from is None  # that was the answer
    call.ask([said(clock, "Hi Claude.")])
    assert written == ["Add sculpting to your profile.", "Demon Slayer"]


def test_a_topic_the_people_moved_on_to_is_passed_on_without_a_word():
    # 2026-12-23 21:30: from an AI judge to whether AI is safe with secrets; the chat never said.
    for audience, expected in (("Users", ["Is AI safe?", "Is luck real?", "Is AI safe?"]), ("Team", [])):
        call, clock = group_call(audience)
        told, spoken = [], []
        call.on_topic, call.speak = told.append, spoken.append
        call.run = fake_claude([f'{{"topic": "{t}"}}' for t in
                                ("Is AI safe?", "is AI safe?", "Is luck real?", "Is AI safe?")], [])
        for _ in range(4):
            assert call.ask([said(clock, "I would not give it my PIN.")]) is None
        assert told == expected and spoken == []  # the same one twice is one; going back to one is a change


def test_it_leaves_silences_alone_with_the_team_and_with_nobody_there():
    for audience, note in (("Team", "Josh is speaking right now."), ("Users", mc.ALONE)):
        call, clock = group_call(audience)
        call.hear([said(clock, "Hello.")])
        call.hear_room(note)
        call.new.clear()
        clock.now += 60
        assert not call.is_due()


def test_it_keeps_up_with_who_is_in_the_call():
    call, _ = group_call()
    assert not call.alone_with
    call.hear_room("Ben left the call. Josh is speaking right now.")
    assert call.people == {"Josh"} and call.alone_with
    call.hear_room("Ann and Sam joined the call. Josh left the call.")
    assert call.people == {"Ann", "Sam"} and not call.alone_with


def test_names_misheard():
    for text in ("What do you think, Lord Bot?", "Quadbot, hi", "Are you there, Claude Bot?"):
        assert mc.NAME.search(text)
    for text in ("It should stop the bot accounts.", "I built this voice bot, so", "Most bot accounts"):
        assert not mc.NAME.search(text)


def test_speech_not_written_down_yet_is_no_silence():
    # 2026-12-22 21:54: "Nobody has said anything for 8 seconds" as a 5 s line
    # was being transcribed, and again with the next look.
    call, clock = group_call()
    call.run = fake_claude(["PASS", "PASS"], [])
    call.hear([said(clock, "The environment, the house.")])
    clock.now += mc.LULL
    call.speech_at = lambda: clock.now - 1
    assert not call.is_due()
    call.speech_at = lambda: clock.now - mc.LULL
    sent = []
    call.sending = lambda batch, transcript: sent.append(transcript)
    call.step()
    call.dropped = True
    call.hear([said(clock, "I don't understand.")])
    call.step()
    assert ["Nobody has said" in transcript for transcript in sent] == [True, False]


def test_something_typed_to_it_is_answered_in_the_chat():
    call, clock = group_call()
    typed = Line(mc.CHAT, clock(), clock(), "claude what is a phrasal verb", "Jamal (typed)")
    assert call.addressed_to(typed)
    assert call.addressed_to(typed._replace(speaker=CALL))  # aloud too, since 2026-12-23
    sent = []
    call.run = fake_claude(["PASS", "PASS"], [])
    call.sending = lambda batch, transcript: sent.append(transcript)
    call.ask([said(clock, "Hello."), typed])
    assert call.answering_chat and "Jamal (typed): claude what is" in sent[0]
    aloud = Line(CALL, clock() + 1, clock() + 2, "Never mind.")
    call.ask([typed, aloud])
    assert call.answering_chat
    call.run = fake_claude(["PASS"], [])
    call.ask([typed._replace(text="deepak where are you from"), aloud])
    assert not call.answering_chat


@pytest.mark.parametrize("text", ["Hey clayd", "I mean Claude @ClaudBot", "cluade?", "@ClaudBot hi"])
def test_its_name_typed_with_a_slip_still_counts(text):
    call, clock = group_call()
    assert call.called(Line(mc.CHAT, clock(), clock(), text, "Ahmad (typed)"))


def test_an_answer_in_the_chat_isnt_left_out_for_people_talking():
    # 2026-12-23 00:08: "Hi Ahmad, I'm ClaudeBot..." was dropped as two others talked.
    call, clock = group_call()
    answers = []
    call.say = answers.append
    call.run = fake_claude(['{"say": "Hi Ahmad!"}'], [])
    call.talking = lambda: True
    call.hear([Line(mc.CHAT, clock(), clock(), "I mean Claude @ClaudBot", "Ahmad (typed)")])
    clock.now += mc.CHAT_WAITS
    call.step()
    assert answers == ["Hi Ahmad!"] and not call.dropped


def test_a_silence_is_shorter_with_one_person():
    # 2026-12-22 22:28: 10 s of nothing after "No, in the drones, the stadium."
    call, clock = group_call()
    call.alone_with = True
    call.hear([said(clock, "No, no, no, in the drones, the stadium.")])
    call.new.clear()  # looked at, and passed over
    clock.now += mc.LULL_ALONE - 1
    assert not call.is_due()
    clock.now += 1
    sent = []
    call.run = fake_claude(["PASS"], [])
    call.sending = lambda batch, transcript: sent.append(transcript)
    call.step()
    assert f"Nobody has said anything for {mc.LULL_ALONE} seconds" in sent[0]


def test_a_yeah_to_what_it_asked_in_a_silence_is_an_answer():
    # 2026-12-22 22:30: its question got "Yeah.", then 33 s of nothing.
    call, clock = group_call()
    call.hear([said(clock, "In English it's a stadium.")])
    clock.now += mc.LULL
    assert call.is_due() and call.lull
    clock.now += 1
    call.played(6.0)  # "Is that the name of the stadium?"
    clock.now += 7
    call.hear([said(clock, "Yeah.")])
    clock.now += mc.LULL
    assert call.is_due() and call.lull


def test_someone_with_few_interests_is_told_once_in_a_silence():
    call, clock = group_call()
    call.hear_room("What these people are interested in (background, not topics to raise) — "
                   "Ben: English, Books [Reading Books, Novels], New Friends. Josh: Chess, Welding, "
                   "Travel, Dr. Who, Coding. Stay on whatever the conversation is about: ...")
    assert call.few == {"Ben": 3}
    sent = []
    call.run = fake_claude(["PASS", "PASS", '{"say": "Ben, add more interests to your profile!"}', "PASS"], [])
    call.sending = lambda batch, transcript: sent.append(transcript)

    def silence():
        call.lull = True
        call.ask([])
        return "Ben has only 3 interests on" in sent[-1]

    assert not silence()  # not heard from yet
    for _ in range(mc.HEARD_FROM):
        call.hear([Line(CALL, clock(), clock() + 1, "I like it.", "Ben")])
    assert silence() and silence()  # said something else the first time
    assert not silence()


@pytest.mark.parametrize("text", ["Hello, Cloud, not CloudBot.", "Hello. Hello, Claude. Can you hear me?",
                                  "So Claude, what does Josh need to improve?", "Claude?", "Hey cloud"])
def test_users_can_call_it_plain_claude(text):
    call, clock = group_call()
    assert call.called(said(clock, text))


@pytest.mark.parametrize("text", ["I use Claude, and it's good.", "Cloud computing is my major.", "Is Claude any good?",
                                  "Hello, Josh.", "Hello?"])
def test_but_not_when_they_only_mention_claude(text):
    call, clock = group_call()
    assert not call.called(said(clock, text))
    call, clock = group_call("Team")
    assert not call.called(said(clock, text))


def test_who_called_it_is_owed_an_answer_until_it_gives_one():
    # 2026-12-22 23:55: "Hello, Cloud", "Hello?", 21 s and three looks before a word.
    call, clock = group_call()
    sent = []
    call.run = fake_claude(["PASS", "PASS", '{"say": "Yes, I\'m here!"}', "PASS"], [])
    call.sending = lambda batch, transcript: sent.append("still waiting: answer now" in transcript)
    call.hear([said(clock, "Hello, Cloud.")])
    call.step()
    clock.now += 4
    call.hear([said(clock, "Hello?")])
    call.step()
    clock.now += mc.QUESTION_WAIT  # and asked again soon if it still says nothing
    call.step()
    clock.now += 1
    call.hear([said(clock, "So where are you from, Josh?")])
    call.step()
    assert sent == [True, True, True, False]


def test_a_reply_held_back_for_a_mere_noise_is_said_after_all():
    call, clock = group_call()
    said_aloud = []
    call.say = said_aloud.append
    call.run = fake_claude(['{"say": "Hi Josh, I\'m well!"}'] * 2 + ["PASS"], [])
    call.talking = lambda: True  # a noise
    call.hear([said(clock, "Hey Claudot, how's it going?")])
    call.step()
    assert said_aloud == [] and call.dropped
    call.talking = lambda: False
    call.step()
    assert said_aloud == []  # whatever it was is still being written down
    call.said_nothing()
    call.step()
    assert said_aloud == ["Hi Josh, I'm well!"] and not call.dropped
    call.said_nothing()
    call.step()
    assert len(said_aloud) == 1


@pytest.mark.parametrize("text", ["Hey Claudot, how's it going?", "I said hey Claude Potter.", "Claude Bots. Say hello to Ann.",
                                  "Does it correct our mistakes, Lardboard?"])
def test_more_spellings_of_its_name(text):
    assert mc.NAME.search(text)


@pytest.mark.parametrize("text", ["Did you answer Claude Bott's question?", "I use Claude every day.", "The cloud is dark."])
def test_not_every_claude_is_its_name(text):
    assert not mc.NAME.search(text)


def people_call():
    call, clock = group_call()
    call.audience = lambda: "Users"
    call.hear_room("People in this call with you right now: Ann, Ben and Sam.")
    return call, clock


@pytest.mark.parametrize("text", [
    "Hey ClaudeBot, how's it going?", "ClaudeBot, any ideas?", "Ann, wait. ClaudeBot, what do you think?",
    "What do you think, ClaudeBot?", "Can you suggest a topic ClaudeBot", "I like that, ClaudeBot."])
def test_said_to_it(text):
    call, clock = people_call()
    assert call.called(said(clock, text))


@pytest.mark.parametrize("text", [
    "how we can improve Claudot.", "Please, we're having ClaudeBot assess our English.",
    "Ann, do you know what ClaudeBot does?", "Do you like it, Ben? The ClaudeBot"])
def test_said_about_it(text):
    call, clock = people_call()
    assert not call.called(said(clock, text))


def test_what_follows_someone_elses_name_is_for_them():
    call, clock = people_call()
    call.hear([said(clock, "Say some more things, Ann. So")])
    line = said(clock, "do you have some ideas on how we can improve ClaudeBot")
    assert not call.called(line)
    clock.now += mc.TO_ANOTHER + 5
    assert call.called(said(clock, "do you have some ideas ClaudeBot"))


def test_no_second_reply_straight_after_its_own_line():
    # 2026-12-23 02:04: "Claude, please." over its line got "Yes, I'm here." right after it.
    call, clock = people_call()
    call.played(11.0)
    clock.now += 3
    call.hear([said(clock, "Claude, please.")])
    assert not call.is_due() and not call.owes()
    clock.now += 8.5  # done half a second ago
    assert not call.is_due()
    clock.now += 1.5
    assert call.is_due()


def test_an_answer_to_its_line_is_not_held_up():
    call, clock = people_call()
    call.played(4.0)
    clock.now += 5.2
    call.hear([said(clock, "I like jazz the most.")])
    assert call.is_due()


def test_what_is_typed_or_said_after_it_was_cut_off_is_not_held_up():
    call, clock = people_call()
    call.played(11.0)
    clock.now += 3
    call.hear([Line(mc.CHAT, clock(), clock(), "Hey ClaudeBot, are you there?", "Ann (typed)")])
    assert call.is_due() and call.owes()
    call, clock = people_call()
    call.played(11.0)
    clock.now += 3
    call.stopped_speaking()
    clock.now += 1.2
    call.hear([said(clock, "ClaudeBot, wait, what about films?")])
    assert call.is_due() and call.owes()


@pytest.mark.parametrize("text", ["What do you think, Claude?", "Can you suggest a topic Claude", "What are you talking about? Claude?",
                                  "Hey Claude, how's it going?"])
def test_plain_claude_is_its_name_with_users(text):
    call, clock = people_call()
    assert call.called(said(clock, text))


@pytest.mark.parametrize("text", ["Do you use Claude?", "Did you like Claude?", "Have you heard of Claude?",
                                  "Ann, what do you think, is it better than Claude"])
def test_plain_claude_is_not_always_its_name(text):
    call, clock = people_call()
    assert not call.called(said(clock, text))


def test_users_are_talked_with_before_josh():
    users, team = mc.call_prompt_for("Users"), mc.call_prompt_for("Team")
    assert "leave Josh out" in users and "leave Josh out" not in team
    assert "Josh is into" not in users  # an example that had it bring Josh in


def quiet_call(people="Sarah"):
    clock, sent = Clock(), []
    call = mc.CallClaude(say=lambda text: None, claude="claude", clock=clock, audience=lambda: "Users",
                         run=fake_claude(['{"say": "Hi, how are you?"}'] * 5, []))
    call.sending = lambda batch, transcript: sent.append(transcript)
    call.hear_room(f"People in this call with you right now: {people}.")
    return call, clock, sent


def test_someone_who_joins_a_silent_call_is_welcomed_once():
    # Covo's lesson: a newcomer met by silence thinks the bot is dead.
    call, clock, sent = quiet_call()
    assert not call.is_due()  # they may speak first
    clock.now += mc.LULL_ALONE
    call.step()
    assert "Sarah has just joined" in sent[0]
    call.played(2.0)
    clock.now += 60
    assert not call.is_due()  # no answer: left be
    call.hear_room("Ben joined the call.")
    clock.now += mc.LULL_ALONE
    call.step()
    assert "Ben has just joined" in sent[1] and "Sarah has" not in sent[1]


def test_nobody_is_welcomed_into_live_talk():
    call, clock, _ = quiet_call()
    call.talking = lambda: True
    clock.now += mc.LULL_ALONE
    assert not call.is_due()
    call.talking = lambda: False
    call.hear([said(clock, "So as I was saying about Turkey.")])
    call.new.clear()
    call.nudged = True
    clock.now += 60
    assert not call.is_due()


def test_the_owner_is_not_welcomed_while_others_are_there():
    call, clock, sent = quiet_call(f"{mc.OWNER} and Sarah")
    clock.now += mc.LULL_ALONE
    call.step()
    assert "Sarah has just joined" in sent[0] and f"{mc.OWNER} has" not in sent[0]


def test_only_what_was_heard_is_carried_into_a_fresh_session():
    call, clock = group_call()
    call.run = fake_claude(['{"say": "Never played."}', '{"say": "In the chat."}'], [])
    call.hear([said(clock, "ClaudeBot, hello.")])
    call.step()
    assert "Claude (you): Never played." not in call.recent
    call.played(1.0, "Heard.")
    assert "Claude (you): Heard." in call.recent
    clock.now += 60
    call.hear([Line(mc.CHAT, clock(), clock(), "claude hi", "Ann (typed)")])
    call.step()
    assert "Claude (you): In the chat." in call.recent


# With ElevenLabs talking, Claude is its other half: it only writes.
def chat_call(results=(), audience="Users"):
    clock, calls, wrote, topics, posted = Clock(), [], [], [], []
    call = mc.ChatClaude(say=lambda text: posted.append((text, call.answering_chat)), claude="claude",
                         run=fake_claude(list(results), calls), clock=clock, audience=lambda: audience)
    call.on_write, call.on_topic = wrote.append, topics.append
    call.hear_room("People in this call with you right now: Ben and Josh.")
    call.last_asked = clock()
    return call, clock, calls, wrote, topics, posted


def test_asked_aloud_the_chat_part_writes_and_says_nothing():
    call, clock, calls, wrote, _, posted = chat_call(['{"say": "Done!", "write": "Try the film Heat."}'])
    call.hear([answer(clock, "Claude, can you put that in the chat?")])
    call.step()
    assert wrote == ["Try the film Heat."] and posted == []
    args = calls[0][0]
    assert args[args.index("--system-prompt") + 1] == mc.call_prompt_for("Users", chat_only=True)
    assert "topics to argue about" not in calls[0][1] and "answer now" not in calls[0][1]


def test_the_chat_part_answers_what_is_typed_to_it():
    call, clock, _, _, _, posted = chat_call(['{"say": "Yep, I\'m here!"}'])
    call.hear([typed(clock, "claude are u there?")])
    call.step()
    assert posted == [("Yep, I'm here!", True)]


def test_the_chat_part_leaves_silences_and_newcomers_to_the_voice():
    call, clock, calls, *_ = chat_call()
    call.last_heard = clock()
    call.hear_room("Sarah joined the call.")
    for _ in range(60):
        clock.now += 1
        assert not call.is_due()
    call.hear([said(clock, "Or what percentage will it stop about?")])
    clock.now += mc.QUESTION_WAIT
    call.last_asked = clock()
    assert not call.is_due() and calls == []


def test_the_chat_part_knows_what_the_voice_said():
    call, clock, calls, *_ = chat_call(["PASS"])
    call.played(2.0, "I watched Heat. Sam joined the call.")
    assert call.people == {"Ben", "Josh"} and not call.is_due()
    clock.now += 3
    call.hear([answer(clock, "Can you write that down?")])  # soon after it spoke: to it
    assert call.is_due()
    call.step()
    assert 'Your voice said aloud: "I watched Heat. Sam joined the call."' in calls[0][1]
    assert "Claude (you): I watched Heat. Sam joined the call." in call.recent


@pytest.mark.parametrize("audience", ["Users", "Team"])
@pytest.mark.parametrize("reply", ['{"topic": "Is AI art real art?"}', '{"say": "New topic!", "topic": "Is AI art real art?"}'])
def test_the_chat_part_posts_a_new_topic_once(audience, reply):
    call, clock, _, _, topics, posted = chat_call([reply, reply], audience)
    for _ in range(2):
        call.hear([answer(clock, "Claude, AI art isn't art, is it?")])
        call.step()
        clock.now += 60
    assert topics == ["Is AI art real art?"] and posted == []


@pytest.mark.parametrize("new", [mc.ChatClaude, mc.CallClaude])
def test_who_takes_over_mid_call_knows_the_call_so_far(new):
    old, clock, *_ = chat_call(["PASS"])
    old.hear([answer(clock, "Claude, I love Heat.")])
    old.step()
    old.post_topic("Best film ever?")
    calls = []
    call = new(say=lambda text: None, claude="claude", run=fake_claude(["PASS"], calls), clock=clock,
               audience=lambda: "Users")
    call.adopt(old)
    assert call.people == {"Ben", "Josh"} and call.posted_topic == "Best film ever?"
    assert call.lines_from["Ben"] == 1 and not call.is_due()  # nobody is welcomed again
    call.hear([answer(clock, "Claude, what did I say?")])
    call.step()
    assert "I love Heat." in calls[0][1] and "Best film ever?" in calls[0][1]


@pytest.mark.parametrize("audience", ["Users", "Team"])
@pytest.mark.parametrize("text", [
    "Hey Claude, how's it going?", "Claude, any ideas?", "Uh Claude can you write it?",
    "Covo, any ideas?", "Hey Kovo, are you there?"])  # its name until 2026-12-25
def test_its_name_calls_it(audience, text):
    call, clock = group_call(audience)
    assert call.called(said(clock, mc.fix_name(text)))
    assert not mc.talks_to_claudebot(line(mc.fix_name(text)))  # the notes' ClaudeBot sleeps on


@pytest.mark.parametrize("text", ["Convose, is it down?", "Hey Convos, listen.", "I like guava.", "Hi Kova, nice to meet you.",
                                  "We should fix Claude today.", "Claude is still under testing."])
def test_but_only_when_called(text):
    for audience in ("Users", "Team"):
        call, clock = group_call(audience)
        assert not call.called(said(clock, mc.fix_name(text)))


def test_its_name_typed_is_for_it():
    call, clock = group_call("Team")
    assert call.called(typed(clock, "claude what's the topic")) and call.called(typed(clock, "covo what's the topic"))
    assert not call.called(typed(clock, "convose is great"))


def test_the_call_prompts_say_claude():
    for audience in ("Users", "Team"):
        for chat_only in (False, True):
            prompt = mc.call_prompt_for(audience, chat_only)
            assert prompt.startswith("You are Claude") and '"Covo, ' not in prompt


def test_what_it_wrote_is_known_after_a_fresh_start_so_it_is_not_written_again():
    call, clock, calls, *_ = chat_call(['{"write": "Try the film Heat."}', "PASS", "PASS"])
    call.hear([answer(clock, "Claude, can you write that film in the chat?")])
    call.step()
    call.looks = mc.FRESH_AFTER
    call.ask([answer(clock, "I'll watch it tonight.")])
    assert "--resume" not in calls[1][0]
    assert "Claude (you, in the chat): Try the film Heat." in calls[1][1]


@pytest.mark.parametrize("switched", [True, False])
def test_a_fresh_start_knows_who_is_here_and_their_interests(switched):
    call, clock, calls, *_ = chat_call(["PASS", "PASS"])
    call.hear_room("Ann joined the call.")
    call.hear_room("What these people are interested in (from their public profiles) — Ann: Juggling, Chess. Ben: Tea. "
                   "Stay on whatever the conversation is about: bring one up only if it fits.")
    call.hear_room("Ben left the call.")
    call.hear([answer(clock, "Claude, hello.", "Ann")])
    call.step()
    if switched:
        new = mc.CallClaude(say=lambda text: None, claude="claude", run=call.run, clock=clock, audience=lambda: "Users")
        new.adopt(call)
        call = new
        assert not call.newcomers()
    call.looks = mc.FRESH_AFTER
    call.ask([answer(clock, "Still here.", "Ann")])
    assert "In the call now: Ann, Josh." in calls[1][1] and "Ann: Juggling, Chess." in calls[1][1]
    assert "Tea" not in calls[1][1] and "Stay on whatever" not in calls[1][1]


def test_closing_does_not_wait_for_a_look():
    run, started = session_with([None])
    ended = []

    def look():
        try:
            run(["claude"], input="a", on_line=print, timeout=20, cwd=None)
        finally:
            ended.append(True)

    thread = threading.Thread(target=look)
    thread.start()
    while not (started and started[0].sent):
        time.sleep(0.01)
    began = time.monotonic()
    run.close()
    thread.join(2)
    assert time.monotonic() - began < 1 and ended and started[0].killed


def test_only_users_are_kept_from_the_code():
    assert "Never write about the code" in " ".join(mc.call_prompt_for("Users", chat_only=True).split())
    assert "Never write about the code" not in " ".join(mc.call_prompt_for("Team", chat_only=True).split())


@pytest.mark.parametrize("audience", ["Users", "Team"])
@pytest.mark.parametrize("text", ["Claude write that in the chat", "Okay Claude put it in the chat please",
                                  "Can you ask Claude to write that?", "Claude post the link"])
def test_asked_to_write_without_a_comma(audience, text):
    call, clock = group_call(audience)
    assert call.called(said(clock, text))


def test_asked_for_a_gif_a_drawing_or_the_game_it_passes_that_on():
    for make in (call_claude_for_pictures, lambda results: chat_call(results)[:2]):
        call, clock = make(['{"say": "Game on!", "game": "start", "theme": "famous actors"}', '{"gif": "happy cat"}', '{"draw": "a red bus"}'])
        did = []
        call.on_gif, call.on_draw = (lambda what, k=k: did.append((k, what)) for k in ("gif", "draw"))
        call.on_game = lambda *what: did.append(("game", *what))
        for asked in ("Claude, can we play a game?", "Claude, send a happy cat GIF", "Claude, draw a red bus"):
            clock.now += 30
            call.hear([answer(clock, asked)])
            call.step()
        assert did[0][:5] == ("game", "start", "famous actors", None, None) and did[1:] == [ ("gif", "happy cat"), ("draw", "a red bus")]
        assert call.owed_from is None  # that was the answer


def test_something_funny_gets_a_gif_unasked_now_and_then_but_not_in_a_game():
    for make in (call_claude_for_pictures, lambda results: chat_call(results)[:2]):
        call, clock = make(['{"react": "laughing"}'] * 4)
        sent = []
        call.on_react = sent.append
        for after, playing, count in ((30, False, 1), (30, False, 1), (mc.REACT_EVERY, True, 1), (30, False, 2)):
            clock.now += after
            call.playing = lambda: playing
            call.hear([answer(clock, "Claude, my cat ordered a pizza again")])
            call.step()
            assert len(sent) == count
        assert sent[0] == "laughing"


def call_claude_for_pictures(results):
    clock = Clock()
    call = mc.CallClaude(say=lambda text: None, claude="claude", run=fake_claude(list(results), []), clock=clock,
                         audience=lambda: "Users")
    call.hear_room("People in this call with you right now: Ben and Josh.")
    return call, clock


def test_a_silence_during_the_game_is_left_alone():
    for playing in (True, False):
        call, clock = call_claude_for_pictures([])
        call.playing = lambda: playing
        call.joined.clear()  # welcomed already
        call.last_heard = clock()
        due = False
        for _ in range(60):
            clock.now += 1
            due = due or call.is_due()
        assert due is not playing


def test_both_parts_are_told_what_they_can_send():
    for chat_only in (True, False):
        prompt = mc.call_prompt_for("Users", chat_only=chat_only)
        assert '{"game": "start"}' in prompt and '{"gif": "happy cat"}' in prompt and "{EXTRAS}" not in prompt
        assert '{"react": "laughing"}' in prompt and "{REACTION}" not in prompt


def test_only_typing_counts_in_the_game_only_when_someone_asked_for_it():
    for asked, by in (("Claude, play the GIF game about food", None), ("Claude, GIF game, typing only", "typing")):
        call, clock = call_claude_for_pictures(['{"game": "start", "answer_by": "typing"}'])
        did = []
        call.on_game = lambda *what: did.append(what)
        call.hear([answer(clock, asked)])
        call.step()
        assert did[0][:4] == ("start", None, by, None) and asked in did[0][4]


def test_another_game_is_asked_for_with_what_they_said():
    call, clock = call_claude_for_pictures(['{"game": "start", "play": "20 questions about animals"}'])
    did = []
    call.on_game = lambda *what: did.append(what)
    call.hear([answer(clock, "Claude, let's play 20 questions, only animals")])
    call.step()
    assert did[0][:4] == ("start", None, None, "20 questions about animals") and "only animals" in did[0][4]


def test_what_was_typed_before_it_came_is_background_and_no_news_of_who_is_there():
    call = mc.CallClaude(say=lambda text: None, claude="claude", run=fake_run([]))
    call.hear_room("People in this call with you right now: Josh.", 1)
    note = f"{mc.EARLIER_CHAT} now, oldest first.\nSam (2 h ago): Mia joined the call."
    call.hear_room(note, 2)
    assert call.people == {"Josh"} and call.room[-1].text == note
