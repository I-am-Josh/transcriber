import json
import urllib.request

import pytest

import bot_name
import direct
import meeting_claude as mc
import meeting_voice as mv


@pytest.fixture
def covo(monkeypatch):
    monkeypatch.setattr(bot_name, "name", "Covo")


def test_the_prompts_say_the_name_of_its_account(covo):
    for audience in ("Users", "Team"):
        for chat_only in (False, True):
            prompt = mc.call_prompt_for(audience, chat_only)
            assert prompt.startswith("You are Covo") and "or Claude, your old name" in prompt
    for about in (direct.PROMPT, direct.GROUP_PROMPT):
        prompt = direct.prompt(about)
        assert prompt.startswith("You are Covo") and "you run on Claude, by Anthropic" in prompt


def test_every_prompt_says_who_built_it_and_how_to_reach_josh():
    prompts = [mc.call_prompt_for(audience, chat_only) for audience in ("Users", "Team") for chat_only in (False, True)]
    for prompt in [*prompts, direct.prompt(direct.PROMPT), direct.prompt(direct.GROUP_PROMPT)]:
        assert "Josh, the founder of Convose" in prompt and "https://www.convose.com/@josh" in prompt
        assert "both cofounders: Josh, the founder, and Eapen, the backend developer" in prompt


def test_claude_stays_as_it_was():
    assert bot_name.name == "Claude" and direct.prompt().startswith("You are Claude")
    assert mc.call_prompt_for("Users") == mc.CALL_PROMPT + mc.USERS_PROMPT + mc.WHO_BUILT


@pytest.mark.parametrize("heard, meant", [
    ("Hey Cavo, how are you?", "Hey Covo, how are you?"),
    ("Kavo, can you give us a topic?", "Covo, can you give us a topic?"),
    ("What do you think, Kabo?", "What do you think, Covo?"),
    ("So Cavo, what is the capital of France?", "So Covo, what is the capital of France?"),
    ("What do you think, cover?", "What do you think, Covo?")])
def test_covo_misheard_is_put_right(covo, heard, meant):
    assert mc.fix_name(heard) == meant


@pytest.mark.parametrize("text", ["Under the cover, it's fine.", "I had covid last year.", "Cover it up.", "Convose is great."])
def test_words_like_covo_are_left(covo, text):
    assert mc.fix_name(text) == text


def test_the_tab_says_the_name_and_it_is_remembered(monkeypatch, tmp_path):
    monkeypatch.setattr(bot_name, "name", "Claude")
    settings = tmp_path / "claudebot.json"
    voice = mv.Voice(synthesize=lambda text: None, settings=settings)
    voice.call_it(None)
    assert bot_name.name == "Claude" and not settings.exists()
    voice.call_it("Covo")
    assert bot_name.name == "Covo" and json.loads(settings.read_text())["name"] == "Covo"
    monkeypatch.setattr(bot_name, "name", "Claude")
    mv.Voice(synthesize=lambda text: None, settings=settings)
    assert bot_name.name == "Covo"


def test_asking_for_speech_with_a_name_works(monkeypatch, tmp_path):
    monkeypatch.setattr(bot_name, "name", "Claude")
    monkeypatch.setattr(mv, "PORT", 0)
    monkeypatch.setattr(mv, "WAIT", 0)
    voice = mv.Voice(synthesize=lambda text: None, settings=tmp_path / "claudebot.json")
    assert voice.start()
    try:
        port = voice.server.server_address[1]
        assert urllib.request.urlopen(f"http://127.0.0.1:{port}/speech?as=Covo", timeout=5).status == 204
        assert bot_name.name == "Covo"
    finally:
        voice.server.shutdown()
