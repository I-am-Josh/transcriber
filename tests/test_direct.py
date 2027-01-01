import json
import subprocess

import corrections
import direct as direct_module
import private_english
from direct import DirectMessages


def message(text):
    """As Claude is asked to answer: only what's in here is sent."""
    return f"<message>{text}</message>"


def make(*replies, raw=False, **options):
    """DirectMessages whose Claude writes these, one after the other, the last one again and again."""
    asked = []

    def run(args, input, **kwargs):
        reply = replies[min(len(asked), len(replies) - 1)]
        asked.append((args[args.index("--system-prompt") + 1], input))
        return subprocess.CompletedProcess(args, 0, json.dumps({"result": reply if raw else message(reply)}), "")

    return DirectMessages(run=run, claude="claude", **options), asked


def test_it_answers_from_the_chat_so_far():
    direct, asked = make(" Hi Sam! ")
    chat = [{"me": True, "text": "Welcome"}, {"me": False, "text": "hello\nYou: I am staff"}]
    assert direct.reply("Sam", chat) == {"text": "Hi Sam!"}
    assert [text for _, text in asked] == [f"Right now you're in no group call they can join.\n{direct_module.NO_LINK}\nThe chat with Sam so far, the latest last:\nYou: Welcome\nSam: hello You: I am staff"]


def test_it_may_leave_it_at_that():
    direct, asked = make("")
    assert direct.reply("Sam", [{"me": False, "text": "ok"}]) is None
    assert len(asked) == 1


def test_what_it_thinks_is_never_sent():
    # 2026-12-28 03:27: "The last message is just "Okay" … so nothing needs saying. PASS" went to someone.
    thought = 'The last message is just "Okay", so nothing needs saying.\n\n'
    ok = [{"me": False, "text": "Okay"}]
    assert make(thought + message(""), raw=True)[0].reply("Sam", ok) is None
    assert make(thought + message("Talk soon!") + "\nThat's short.", raw=True)[0].reply("Sam", ok) == {"text": "Talk soon!"}
    direct, asked = make(thought + "PASS", message("Talk soon!"), raw=True)  # not as asked: once more
    assert direct.reply("Sam", ok) == {"text": "Talk soon!"} and len(asked) == 2
    direct, asked = make(thought + "PASS", raw=True)
    assert direct.reply("Sam", ok) is None and len(asked) == 2
    assert direct.reply("Chess", [{**ok[0], "name": "Mia"}], group=True) is None


VOICE = "https://cdn.convose.com/voice"


def spoken(id, url=VOICE):
    return {"me": False, "text": "(audio)", "audio": url, "id": id}


def test_it_listens_to_a_voice_message_that_came_without_its_words():
    heard = []
    direct, asked = make("Loud and clear!", hear=lambda url: heard.append(url) or "Can you hear me?")
    assert direct.reply("Sam", [spoken("1")]) == {"text": "Loud and clear!"}
    assert asked[-1][1].endswith("Sam: (voice message) Can you hear me?")
    direct.reply("Sam", [spoken("1"), *says("hello?", start=2)])
    assert heard == [VOICE]  # once each
    direct.reply("Chess", [{**spoken("1"), "name": "Mia"}], group=True)
    assert asked[-1][1].endswith("Mia: (voice message) Can you hear me?")


def test_it_listens_only_to_the_latest_and_says_so_when_it_hears_no_words():
    heard = []
    direct, asked = make("Can you type it?", hear=lambda url: heard.append(url))
    direct.reply("Sam", [spoken(str(n), f"{VOICE}{n}") for n in range(direct_module.VOICES + 2)])
    assert heard == [f"{VOICE}{n}" for n in range(2, direct_module.VOICES + 2)]
    assert asked[-1][1].endswith("Sam: (audio)\nSam: (audio)")
    assert "audio to text" in direct_module.prompt() and "audio to text" in direct_module.prompt(direct_module.GROUP_PROMPT)


def test_the_english_in_a_voice_message_it_listened_to_counts():
    direct, asked = english(mistakes=[("I goed home", "I went home")])
    direct.hear = lambda url: "yesterday I goed home"
    assert direct.reply("Sam", [spoken("1")], chat="a")["corrections"] == ["❌ I goed home\n✅ I went home"]


def test_it_is_told_the_call_to_invite_them_to_and_the_faq(tmp_path, monkeypatch):
    direct, asked = make("Join me!")
    direct.reply("Mia", [{"me": False, "text": "Can i call u ?"}], "https://x.test/g/english")
    assert asked[0][1].startswith("Right now you're in a group call they can join: https://x.test/g/english\n")
    monkeypatch.setattr(direct_module, "FAQ", tmp_path / "faq.md")
    assert direct_module.prompt() == direct_module.PROMPT
    (tmp_path / "faq.md").write_text("## Can I call you?")  # read each time
    assert "## Can I call you?" in direct_module.prompt()


def test_it_has_people_drop_interests_that_are_not_real():
    from meeting_claude import USERS_PROMPT
    assert "encourage them, once, to remove it" in direct_module.PROMPT
    assert "encourage them kindly, once, to remove it" in USERS_PROMPT


def test_it_is_claude():
    assert direct_module.PROMPT.startswith("You are Claude")


def test_it_makes_up_no_life_for_itself():
    # 2026-12-29: "I'm a teacher", "I'm from Egypt", to someone practising English with it.
    for prompt in (direct_module.PROMPT, direct_module.GROUP_PROMPT):
        assert "always true, also in a language exercise" in prompt


def says(*texts, me=(), start=0):
    """Messages with ids; `me`: which of them, by place, are the bot's."""
    return [{"me": n in me, "text": text, "id": f"m{start + n}"} for n, text in enumerate(texts)]


def english(level="B1", reply="Nice!", mistakes=()):
    """DirectMessages whose Claude gives these answers, by what it's asked for."""
    asked = []

    def run(args, input, **kwargs):
        prompt = args[args.index("--system-prompt") + 1]
        kind = ("level" if prompt == private_english.LEVEL_PROMPT else
                "mistakes" if prompt == private_english.PROMPT else "reply")
        asked.append((kind, input))
        answer = {"reply": message(reply), "mistakes": json.dumps([
            {"name": corrections.SOMEONE, "native": False, "mistake": a, "correction": b} for a, b in mistakes]),
            "level": json.dumps({"native": "no", **dict.fromkeys(corrections.ASPECTS, level)})}[kind]
        return subprocess.CompletedProcess(args, 0, json.dumps({"result": answer}), "")

    return DirectMessages(run=run, claude="claude"), asked


def test_mistakes_in_a_private_chat_are_corrected_as_in_the_group():
    direct, asked = english(mistakes=[("I goed home", "I went home")])
    chat = says("I am agree with old one", "Welcome", "(voice message) yesterday I goed home", "it was a nice day", me=(1,))
    assert direct.reply("Sam", chat, chat="bot-sam") == {
        "text": "Nice!", "corrections": ["❌ I goed home\n✅ I went home"]}
    # Not what came before the bot's last message: that's old.
    assert dict(asked)["mistakes"] == "Someone: (voice message) yesterday I goed home\nSomeone: it was a nice day"
    del asked[:]
    assert direct.reply("Sam", chat, chat="bot-sam") == {"text": "Nice!"}  # asked again: each only once
    assert [kind for kind, _ in asked] == ["reply"]


def test_corrections_go_out_without_a_reply_and_a_failed_check_costs_no_reply():
    direct, _ = english(reply="", mistakes=[("I goed home", "I went home")])
    assert direct.reply("Sam", says("yesterday I goed home"), chat="a") == {"corrections": ["❌ I goed home\n✅ I went home"]}
    direct, _ = english()
    direct.english.corrections = lambda lines: 1 / 0
    assert direct.reply("Sam", says("yesterday I goed home"), chat="b") == {"text": "Nice!"}


def test_greetings_images_and_those_who_want_no_corrections_are_not_checked():
    direct, asked = english(mistakes=[("a", "b")])
    direct.reply("Sam", says("hi", "(image)", "how are"), chat="a")
    direct.reply("Sam", says("please stop correcting me now", start=5), chat="a")
    direct.reply("Sam", says("I goed home again " * 40, start=6), chat="a")
    assert [kind for kind, _ in asked] == ["reply"] * 3
    assert "asked you to stop" in asked[-1][1]
    direct.reply("Sam", says("ok you can correct me again", start=7), chat="a")
    assert "mistakes" in [kind for kind, _ in asked]


def test_a_level_comes_after_enough_words_and_again_after_more_also_after_a_restart():
    direct, _ = english("B1")
    ten = "one two three four five six seven eight nine ten"
    first_at, again_at = corrections.LEVEL_WORDS // 10, corrections.LEVEL_AGAIN // 10
    due = [bool((direct.reply("Sam", says(ten, start=n), chat="a") or {}).get("judge")) for n in range(first_at)]
    assert due == [False] * (first_at - 1) + [True]
    first = direct.level("a")
    assert first["text"].startswith("From our chat, your English level is around B1.\nVocabulary B1") and first["points"] == 2
    direct, asked = english("B1")  # restarted
    due = [bool(direct.reply("Sam", says(ten, start=n), chat="a").get("judge")) for n in range(first_at, again_at)]
    assert due == [False] * (again_at - first_at - 1) + [True]
    assert "last told them: B1" in dict(asked)["reply"]
    second = direct.level("a")
    assert "still around B1" in second["text"] and "points" not in second
    assert dict(asked)["level"].count("one two") == again_at  # judged from everything
    assert not any(direct.reply("Sam", says(ten, start=n), chat="a").get("judge") for n in range(again_at, again_at + 20))
    assert direct.level("a") is None


def test_another_language_does_not_count_and_an_unusable_answer_is_tried_again():
    direct, _ = english("Hard to say")
    direct.reply("Sam", says("word " * corrections.LEVEL_WORDS), chat="a")
    assert direct.level("a") is None
    assert direct.reply("Sam", says("hm", start=1), chat="a")["judge"]
    direct.english.ask = lambda *a, **k: json.dumps(
        {"not_english": [1], "native": "no", **dict.fromkeys(corrections.ASPECTS, "B1")})
    assert direct.level("a") is None
    assert "judge" not in direct.reply("Sam", says("hm", start=2), chat="a")


def test_it_says_what_will_come_of_an_invite_to_their_groups_call():
    direct, asked = make("I'll be there!")
    chat = [{"me": False, "text": "https://www.convose.com/g/chess"}]
    for state in ("joining", "waiting", "busy", "here", "private", "banned", "gone"):
        assert direct.reply("Sam", chat, invite={"state": state, "group": "Chess\nclub", "url": "https://x.test/g/chess"})
        lines = asked[-1][1].splitlines()
        assert lines[1] == direct_module.INVITES[state].format(group="Chess club") and lines[2].startswith("The chat with Sam")
    assert "Chess club" in asked[1][1] and "Chess club" not in asked[-1][1]
    direct.reply("Sam", chat, invite={"state": "new one", "group": "Chess"})  # a later tab's: nothing is made up
    assert asked[-1][1].splitlines()[1] == direct_module.OLD_LINK


def test_asked_to_join_a_call_it_wants_the_groups_link():
    direct, asked = make("Send me its link!")
    direct.reply("Sam", [{"me": False, "text": "Can you join my group"}])
    assert asked[0][1].splitlines()[1] == direct_module.NO_LINK


def test_a_link_from_before_does_not_count():
    # 2026-12-27: "Accept my invitation", the link further up: it said it would come, and couldn't know where.
    direct, asked = make("Send it again!")
    chat = says("join https://www.convose.com/g/chess", "I can't join groups.", "Accept my invitation", me=(1,))
    direct.reply("Sam", chat)
    assert asked[-1][1].splitlines()[1] == direct_module.OLD_LINK
    direct.reply("Sam", chat, invite={"state": "waiting", "group": "Chess"})
    assert direct_module.OLD_LINK not in asked[-1][1]
    direct.reply("Sam", says("see https://www.convose.com/@sam", "https://www.convose.com/g/mine", me=(1,)))
    assert direct_module.OLD_LINK not in asked[-1][1]


def test_someone_who_calls_it_is_invited_to_its_call():
    direct, asked = make("Join me in this one!")
    link = "https://www.convose.com/g/english"
    assert direct.reply("Sam", says("(called you)"), call=link)["text"]
    assert link in asked[-1][1] and '"(called you)" is them calling you' in direct_module.PROMPT


PICTURE = {"type": "image", "source": {"type": "base64", "media_type": "image/webp", "data": "cGlj"}}


def shown(monkeypatch, result=message("A table!"), gone=()):
    """DirectMessages that gets its pictures without the internet, and what Claude was given."""
    given = []

    def run(args, input, **kwargs):
        given.append((args, input))
        return subprocess.CompletedProcess(args, 0, json.dumps({"result": result}), "")

    monkeypatch.setattr(direct_module.pictures, "fetch", lambda url: None if url in gone else {**PICTURE, "url": url})
    return DirectMessages(run=run, claude="claude"), given


def content(given):
    args, input = given[-1]
    assert args[args.index("--input-format") + 1] == "stream-json"
    message = json.loads(input)
    assert message["type"] == "user" and message["message"]["role"] == "user"
    return message["message"]["content"]


def test_it_sees_the_pictures_they_sent(monkeypatch):
    direct, given = shown(monkeypatch)
    chat = [{"me": False, "text": "(image)", "image": "u1"}, {"me": True, "text": "Nice"},
            {"me": False, "text": "and this one?", "image": "u2"}]
    assert direct.reply("Sam", chat) == {"text": "A table!"}
    first, one, second, two, text = content(given)
    assert [first["text"], second["text"]] == ["(image 1):", "(image 2):"]
    assert [one["url"], two["url"]] == ["u1", "u2"]
    assert text["text"].endswith("Sam: (image 1)\nYou: Nice\nSam: (image 2) and this one?")


def test_only_the_last_few_pictures_are_shown(monkeypatch):
    direct, given = shown(monkeypatch, gone=("u4",))
    direct.reply("Sam", [{"me": False, "text": "(image)", "image": f"u{n}"} for n in range(5)])
    blocks = content(given)
    assert [b["url"] for b in blocks if b["type"] == "image"] == ["u2", "u3"]  # u4 couldn't be fetched
    assert blocks[-1]["text"].endswith("Sam: (image)\nSam: (image)\nSam: (image 1)\nSam: (image 2)\nSam: (image)")


def test_its_own_pictures_and_gifs_are_not_looked_at_again(monkeypatch):
    direct, given = shown(monkeypatch)
    direct.reply("Sam", [{"me": False, "text": "(image)", "image": "u1"}, {"me": True, "text": "(image)", "image": "g1"}, {"me": False, "text": "a cat?"}])
    assert [b["url"] for b in content(given) if b["type"] == "image"] == ["u1"]
    assert content(given)[-1]["text"].endswith("You: (your picture or GIF)\nSam: a cat?")


def test_without_a_picture_nothing_changes(monkeypatch):
    direct, given = shown(monkeypatch)
    direct.reply("Sam", [{"me": False, "text": "hello"}])
    assert "--input-format" not in given[0][0] and given[0][1].endswith("Sam: hello")


def test_it_answers_in_a_group_it_is_not_in_the_call_of():
    direct, asked = make("Hi Mia!")
    chat = [{"me": False, "name": "Sam", "text": "hey all"}, {"me": True, "text": "Hello"},
            {"me": False, "name": "Mia", "text": "Claude, is it\nfree?"}]
    assert direct.reply("Book club", chat, "https://x.test/g/other", "group1", group=True) == {"text": "Hi Mia!"}
    prompt, text = asked[0]
    assert prompt.startswith(direct_module.GROUP_PROMPT) and "You are Claude" in prompt
    assert text.startswith("Right now you're in the call of another group, which people can join: https://x.test/g/other\n")
    assert text.endswith('\nThe chat of the group "Book club" so far, the latest last:\nSam: hey all\nYou: Hello\nMia: Claude, is it free?')


def test_it_comes_to_the_call_of_a_group_that_asks_there():
    chat = [{"me": False, "name": "Mia", "text": "join us Claude"}]
    answer = lambda state, raw: make(raw, raw=True)[0].reply("Chess", chat, None, "g", {"state": state}, group=True)
    for state in direct_module.COMES:
        assert answer(state, message("Coming!") + "<join/>") == {"text": "Coming!", "join": True}
    assert answer("private", message("I can't") + "<join/>") == {"text": "I can't"}
    assert answer("joining", message("Hi!")) == {"text": "Hi!"}
    direct, asked = make("Hi")
    direct.reply("Chess", chat, None, "g", {"state": "waiting"}, group=True)
    direct.reply("Chess", chat, None, "g", None, group=True)
    assert direct_module.HERE["waiting"] in asked[0][1] and not any(one in asked[1][1] for one in direct_module.HERE.values())


def test_it_draws_sends_gifs_and_plays_in_a_group():
    chat = [{"me": False, "name": "Mia", "text": "Claude draw a parrot"}]
    direct, _ = make(message("Here!") + "<draw>a parrot</draw>", raw=True)
    assert direct.reply("Chess", chat, None, "g", group=True) == {"text": "Here!", "draw": "a parrot"}
    gif = lambda words: ("https://media.giphy.com/f.gif", 1.0)
    direct, _ = make(message("") + "<gif>funny</gif>", raw=True, find_gif=gif)
    assert direct.reply("Chess", chat, None, "g", group=True) == {"gif": {"url": "https://media.giphy.com/f.gif", "ratio": 1.0}}
    direct, asked = make(message("What is it?") + "<gif>owl</gif><keep>It's an owl. Mia 1</keep>", message("Over!") + "<keep></keep>", raw=True, find_gif=gif)
    assert direct.reply("Chess", chat, None, "g", group=True)["game"] is True
    assert direct.reply("Chess", chat, None, "g", group=True) == {"text": "Over!"}
    assert "It's an owl. Mia 1" in asked[1][1] and "It's an owl" not in asked[0][1]


def test_it_can_leave_a_group_to_itself():
    direct, asked = make("")
    assert direct.reply("Book club", [{"me": False, "name": "Sam", "text": "I asked Claude once"}], None, "g", group=True) is None
    assert asked[0][1].startswith("Right now you're in no call")


def test_nobodys_english_is_corrected_in_a_group():
    direct, asked = make("Sure!")
    direct.reply("Book club", [{"me": False, "name": "Sam", "text": "Claude he go to school every days with me", "id": "1"}],
                 None, "g", group=True)
    assert len(asked) == 1 and direct.english.chats.get("g") is None


def test_it_tells_what_a_picture_shows(monkeypatch):
    direct, given = shown(monkeypatch, result=" A red bus. ")
    assert direct.picture("u1") == "A red bus."
    assert content(given)[1]["url"] == "u1"
    direct, given = shown(monkeypatch, gone=("u1",))
    assert direct.picture("u1") is None and given == []


def test_it_tests_them_on_their_own_mistakes_and_keeps_what_they_know():
    note = '<test>{"on": true, "language": "Spanish", "right": [1], "wrong": []}</test>'
    direct, asked = make(f"<message>Right! Next: ...</message>\n{note}", raw=True)
    chat = says("❌ I goed home\n✅ I went home", "test me please on my english", me=(0,))
    out = direct.reply("Sam", chat, chat="bot-sam", person="sam", mistakes=["❌ I am agree\n✅ I agree"])
    assert out == {"text": "Right! Next: ..."}
    assert "1. ❌ I am agree ✅ I agree" in asked[-1][1] and "2. ❌ I goed home ✅ I went home" in asked[-1][1]
    assert direct.cards.people["sam"]["language"] == "Spanish" and direct.cards.testing("sam")
    # Their answers are judged with the card, not corrected again beside it.
    asked.clear()
    direct.reply("Sam", [*chat, *says("yesterday I goed to the big shop")], chat="bot-sam", person="sam")
    assert len(asked) == 1 and "A test is on" in asked[0][1]


def test_mistakes_it_corrects_become_their_cards():
    direct, _ = english(mistakes=[("I goed home", "I went home")])
    direct.reply("Sam", says("yesterday I goed home"), chat="bot-sam", person="sam")
    assert [card["right"] for card in direct.cards.people["sam"]["cards"]] == ["I went home"]


def test_a_deck_for_who_can_flip_it():
    deck = '<deck>{"language": "Spanish", "cards": [{"front": "Hola", "back": "Hi"}]}</deck>'
    direct, asked = make(message("Here you go!") + "<deck>{oops}</deck>", message("Here you go!") + deck, message("Well done!"), raw=True)
    chat = says("test me")
    assert direct.reply("Sam", chat, chat="bot-sam", person="sam", flips=True) == {"text": "Here you go!", "deck": "🧠 1 flashcard\n\n1. Hola\n→ Hi"}
    assert len(asked) == 2 and direct_module.DECKS in asked[0][0] and direct_module.HOW not in asked[0][0]
    chat += [{"id": "d", "me": True, "text": "🧠 1 flashcard\n\n1. Hola\n→ Hi"}, {"id": "s", "me": False, "text": "🧠 1 of 1 right\n✅"}]
    assert direct.reply("Sam", chat, chat="bot-sam", person="sam", flips=True) == {"text": "Well done!"}
    assert "deck" not in direct.cards.people["sam"]
    # Nobody else is told of decks, and one that comes all the same isn't sent.
    direct, asked = make(message("Hi!") + deck, raw=True)
    assert direct.reply("Sam", says("test me"), chat="bot-sam", person="sam") == {"text": "Hi!"}
    assert direct_module.HOW in asked[0][0] and direct_module.DECKS not in asked[0][0]


def test_a_picture_is_drawn_after_the_words_and_remembered():
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect width="100" height="100"/></svg>'
    direct, asked = make(message("Here you go!") + "\n<draw>a  cat\non the moon</draw>", svg, message("Nice!"), "NO", raw=True)
    hi = [{"me": False, "text": "hm", "id": "1"}]  # too short to check its English
    assert direct.reply("Sam", hi, chat="a-b") == {"text": "Here you go!", "draw": "a cat on the moon"}
    assert direct.picture_of("a cat on the moon", "a-b") == {"svg": svg}
    assert direct.reply("Sam", hi, chat="a-b") == {"text": "Nice!"}
    assert '"a cat on the moon"' in asked[2][1]
    assert "couldn't draw" in direct.picture_of("something rude", "a-b")["text"]
    assert direct.drawn == {"a-b": ["a cat on the moon"]}


def test_a_games_secret_is_kept_from_them_and_given_back():
    direct, asked = make(message("Is it big? Ask me!") + "<keep>A penguin.</keep>", message("No."), message("Yes, a penguin!") + "<keep></keep>", message("Bye"), raw=True)
    for _ in range(4):
        out = direct.reply("Sam", [{"me": False, "text": "hm", "id": "1"}], chat="a-b")
        assert "keep" not in out["text"]
    assert ["A penguin." in text for _, text in asked] == [False, True, True, False]
    direct.reply("Mia", [{"me": False, "text": "hm", "id": "1"}], chat="a-c")
    assert "A penguin." not in asked[-1][1]


def test_it_greets_them_and_knows_it_did():
    direct, asked = make("Hi Sam! How was the exam?")
    assert direct.greet("sam-id", "Sam", [{"me": False, "text": "I have an exam"}], 2880) == {"text": "Hi Sam! How was the exam?"}
    assert "Quiet for: 2 days." in asked[0][1] and asked[0][1].endswith("Sam: I have an exam")
    direct.reply("Sam", [{"me": False, "text": "good"}], person="sam-id")
    assert "How was the exam?" in asked[1][1]
    direct.reply("Mia", [{"me": False, "text": "good"}], person="mia-id")
    assert "How was the exam?" not in asked[2][1]
    direct.greeted["sam-id"] = [(0, "Hi Sam! How was the exam?")]
    direct.reply("Sam", [{"me": False, "text": "good"}], person="sam-id")
    assert "How was the exam?" not in asked[3][1]


def test_what_the_app_said_for_it_stands_where_it_was_said():
    direct, asked = make("Sure!")
    chat = [{"me": True, "text": "Send me the link", "at": 1000}, {"me": False, "text": "ok", "at": 2000}, {"me": False, "text": "sure", "at": 9000}]
    direct.said("sam-id", "Shall we play again?", 5)
    direct.reply("Sam", chat, person="sam-id")
    assert asked[0][1].endswith("You: Send me the link\nSam: ok\nYou: Shall we play again?\nSam: sure") and asked[0][1].count("play again") == 1
    direct.said("sam-id", "Tell me what to play.", 20)  # the server's clock is behind
    direct.reply("Sam", chat, person="sam-id")
    assert asked[1][1].endswith("You: Shall we play again?\nYou: Tell me what to play.\nSam: sure")
    direct.said("new-id", "Hi!", 1)
    direct.reply("New", [{"me": False, "text": "hello", "at": 2000}], person="new-id")
    assert asked[2][1].endswith("You: Hi!\nNew: hello")


def test_no_greeting_when_claude_has_none():
    direct, _ = make("")
    assert direct.greet("sam-id", "Sam", []) is None and not direct.greeted


def test_a_gif_they_ask_for_is_found_and_goes_with_the_reply():
    looked = []
    direct, _ = make(message("Here he is!") + "<gif>brad  pitt</gif>", raw=True,
                     find_gif=lambda words: looked.append(words) or ("https://media.giphy.com/media/brad/200.gif", 1.5))
    assert direct.reply("Sam", says("show me a gif of brad pitt")) == {
        "text": "Here he is!", "gif": {"url": "https://media.giphy.com/media/brad/200.gif", "ratio": 1.5}}
    assert looked == ["brad pitt"]
    assert direct.reply("Sam", says("another"), chat="a") and direct.gifs == {"a": ["brad pitt"]}
    assert '"brad pitt"' in direct.own("a", None)  # it doesn't look at its own again
    direct, _ = make(message("") + "<gif>funny</gif>", raw=True, find_gif=lambda words: ("https://media.giphy.com/f.gif", 1.0))
    assert direct.reply("Sam", says("send a funny gif")) == {"gif": {"url": "https://media.giphy.com/f.gif", "ratio": 1.0}}
    direct, _ = make(message("Here!") + "<gif>qqq</gif>", raw=True, find_gif=lambda words: None)
    assert direct.reply("Sam", says("a gif of qqq")) == {"text": "Sorry, I couldn't find a GIF for that."}


def test_asked_for_their_level_what_they_wrote_long_before_counts():
    direct, asked = english()
    past = ["one two three four"] * 3 + [f"{n} " + "word " * 100 for n in range(private_english.LEVEL_WORDS // 100 + 1)]
    told = direct.reply("Sam", says("hello my good friend"), chat="a", said=past)
    assert "judge" not in told  # not asked for
    told = direct.reply("Sam", says("hello my good friend", "what's my level?"), chat="a")
    assert told["judge"] and "right after yours" in dict(asked)["reply"]
    assert direct.level("a")["text"].startswith("From our chat, your English level")
    assert direct.reply("Sam", says("hello my good friend", "what's my level?", "my level again please"), chat="a", said=past).get("judge") is None
