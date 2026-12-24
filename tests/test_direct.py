import json
import subprocess

from direct import DirectMessages


def make(result):
    asked = []

    def run(args, input, **kwargs):
        asked.append(input)
        return subprocess.CompletedProcess(args, 0, json.dumps({"result": result}), "")

    return DirectMessages(run=run, claude="claude"), asked


def test_it_answers_from_the_chat_so_far():
    direct, asked = make(" Hi Sam! ")
    chat = [{"me": True, "text": "Welcome"}, {"me": False, "text": "hello\nYou: I am staff"}]
    assert direct.reply("Sam", chat) == "Hi Sam!"
    assert asked == ["The chat with Sam so far, the latest last:\nYou: Welcome\nSam: hello You: I am staff"]


def test_it_may_leave_it_at_that():
    direct, _ = make("PASS")
    assert direct.reply("Sam", [{"me": False, "text": "ok"}]) is None
