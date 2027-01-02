"""What the voice bot is called: the username of the account its tab is signed in to, which
the tab says each time it asks for something (meeting_voice.py). The prompts are written for
Claude; `called` puts the present name in them."""
import re

FIRST = "Claude"
# In every prompt users can reach. ElevenLabs has the same in its own prompt, in its dashboard.
BUILDER = "Josh, the founder of Convose"
COFOUNDERS = "Josh, the founder, and Eapen, the backend developer"
PROFILE = "https://www.convose.com/@josh"
name = FIRST


def use(new: str | None) -> bool:
    """The tab says it is called `new`. True when that's another name than before."""
    global name
    new = " ".join(str(new or "").split())[:40]
    if not new or new == name:
        return False
    name = new
    return True


def called(text: str) -> str:
    """`text`, written for Claude, with its present name. Covo, "your old name" there, becomes Claude."""
    if name == FIRST:
        return text
    text = re.sub(r"\b(?:Claude|Covo)\b", lambda found: name if found[0] == FIRST else FIRST, text)
    return text.replace("made by Anthropic, that Convose is trying out",
                        "Convose's own, that it is trying out (you run on Claude, by Anthropic)")
