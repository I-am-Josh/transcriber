"""The two ClaudeBots, kept apart: separate prompts, context and triggers.

MeetingClaude sits in on Josh's private meeting notes: it reads the transcript
(his Mac mic and the Mac's sound) and only ever writes in the notes. It runs
`claude -p` in the folder that holds the Convose repos, so it can look things
up in the code.

CallClaude is the voice in the call: it gets only what the voice tab hears in
the call and the tab's room notes, never the notes or Josh's mic, runs without
any tools in an empty folder, and can only say something.

Each is one session per meeting. Most looks end in silence: it answers NOTHING
unless it has something worth saying.
"""
import collections
import json
import random
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import NamedTuple

import call_events
import call_log
import bot_name
from meeting import BOT, CALL_BOT, OWNER, Line, format_line

ROOM = "Room"  # the speaker of a note from the Convose call itself
CHAT = "Chat"  # the speaker of what someone typed in the group's chat
# Before its own lines, where the call so far is sent to it again.
YOU_SAID, YOU_WROTE = "Claude (you):", "Claude (you, in the chat):"
ROOM_KEEP = 200  # room notes waiting for a look; older ones are dropped

FOLDER = Path.home() / "Desktop"  # where the Convose repos live
MODEL = "sonnet"
USERS_MODEL = "haiku"  # the call ClaudeBot with Convose users: small talk, quicker and cheaper
# The call ClaudeBot's session grows with every look; after this many it starts
# afresh, with only the last FRESH_KEEP lines of talk, so each look stays small.
FRESH_AFTER = 40
FRESH_KEEP = 30
FRESH = ("[Note from Transcriber: a fresh start, to keep things short. The call so far, "
         "most recent last; carry on from where it is:]")
EFFORT = "low"  # for looks: a late answer is worth less than a deeper one
ASK_EVERY = 45  # seconds between looks when nobody is asking Claude anything
PAUSE = 3  # ...and only once nobody has said anything for this long
FOLLOW_UP = 30  # seconds after ClaudeBot speaks in which Josh's next words are to it
TIMEOUT = 240  # a look that takes longer is too late to help
NOTHING = "PASS"
# The tab's room note naming who's in the call (convose-web-next features/voice-bot/room-context.ts).
PEOPLE = re.compile(r"People in this call with you right now: ([^.]*)\.")
# ...and its notes on who came and went since.
CAME_OR_WENT = re.compile(r"(?:^|\. )([^.]*?) (joined|left) the call(?=\.)")
# Its name in calls, where a name is called: "Hello, Cloud", "So Claude, what...". Not
# "I use Claude" or "cloud computing". It was Covo (or Kovo) for a while, and still
# answers to that.
_CALLED = r"(?:claude|claud|clawed|clawd|clod|cloud|covo|kovo)"
_BEFORE = r"(?:hello|hi|hey|yo|so|okay|ok|well|yes|yeah|no|sorry|thanks)"
CALLED = re.compile(rf"\b(?:hello|hi|hey),?\s+{_CALLED}\b"
                    rf"|(?:^|[.?!]\s+)(?:{_BEFORE}[,\s]+)*{_CALLED}\s*(?:[,.?!]|$)", re.IGNORECASE)
# Its name as the transcriber hears it, accents and all: "Loth, have you ever…",
# "Hey Lord", "a slow response, Squad." (2026-12-23). By sound, so that new ones
# are caught too, but only where people put a name they're calling. Better to
# answer when it wasn't called than to miss it.
_SOUNDS = (r"(?!lots?\b|loads?\b)(?:(?:[ckgpqt]?h?l)(?:au|aw|ou|ow|oa|oo|o)(?:d|t|th|ds|ts|dt)(?:e|ie|y|ia)?"
           r"|claw|lord|s?quad|cla(?:ud|wd)\w?|clode|glauc|cl[ao]ck"
           # Covo: "Hey Cavo", "What do you think, Kabo?" (25 of 28 spoken by computer voices, 2026-12-31).
           r"|[ck](?:o|a|oa|ou|u)[vb]b?(?:o|oh|oe|ow)|cover|covid)")
SOUNDS_FIRST = re.compile(rf"((?:^|[.?!]\s+)(?:{_BEFORE}[,\s]+)*){_SOUNDS}(?=\s*(?:[,?!]|\.(?:\s|$)|$))", re.IGNORECASE)
# "Hey Clockbot", "Hey quad bots", "Did you hear my question, Wodbot?"
SOUNDS_BOT = re.compile(r"(\b(?:hello|hi|hey),?\s+(?:u[hm],?\s+)?|,\s*)\w{2,8}[ -]?(?:bots?|wot)(?=\s*(?:[,.?!]|$))",
                        re.IGNORECASE)
SOUNDS_HEY = re.compile(rf"(\b(?:hello|hi|high|hey),?\s+(?:u[hm],?\s+)?){_SOUNDS}\b(?![ -]?(?:bot|boat|box|pot))", re.IGNORECASE)
SOUNDS_LAST = re.compile(rf"(,\s*){_SOUNDS}(?=\s*[.?!]*\s*$)", re.IGNORECASE)


def fix_name(text: str) -> str:
    """`text` with its misheard name put right where someone calls it."""
    for pattern in (SOUNDS_FIRST, SOUNDS_HEY, SOUNDS_LAST):
        text = pattern.sub(lambda found: found[1] + bot_name.name, text)
    return SOUNDS_BOT.sub(r"\1ClaudeBot", text)


# "Oh Claude, have you…", "I'm good, thanks, Claude. How are you?", "Uh Claude can we…",
# "Ask Claude to give a topic": all unanswered before 2026-12-23.
_AH = r"(?:oh|ah|uh|um|hmm|please|exactly|thank you|good|right|hello|hi|high|hey|yo|so|okay|ok|well|yes|yeah|no|sorry|thanks)"
SPOKEN_TO = re.compile(
    rf"(?:^|[.?!,]\s+)(?:{_AH}[,\s]+)*{_CALLED}(?:[ -]?bot)?(?:\s*(?:[,.?!]|$)"
    r"|(?:\s+but)?\s+(?:(?:can|could|do|did|have|are|will|would|is|should)\s+(?:you|we|i|it)\b"
    r"|(?:what|why|how|when|where|who|tell|give|please|let|write|post|put|type|send|add)\b))"
    rf"|(?:^|[.?!]\s+)(?:{_AH}[,\s]+)*(?:(?:can|could)\s+(?:you|we|i)\s+)?ask\s+{_CALLED}\b", re.IGNORECASE)


# "Hello?" and the like, soon after it was called or spoke.
# "What do you think, Claude?"; with "you" in it, without the comma too, but not
# "Do you use Claude?".
CALLED_LAST = re.compile(rf",\s*{_CALLED}\s*[.?!]*\s*$", re.IGNORECASE)
ENDS_WITH = re.compile(rf"(?<!\buse)(?<!\bused)(?<!\busing)(?<!\blike)(?<!\btry)(?<!\btried)(?<!\bask)(?<!\bto)"
                       rf"(?<!\bwith)(?<!\babout)(?<!\bof)(?<!\bfor)(?<!\bby)(?<!\bis)(?<!\bthe)(?<!\band)(?<!\bor)"
                       rf"(?<!\bknow)(?<!\bmean)(?<!\bhave)(?<!\bcalled)(?<!\bimprove)"
                       rf"\s{_CALLED}\s*[.?!]*\s*$", re.IGNORECASE)
STILL_THERE = re.compile(r"(?:\W|hello|hi|hey|can you hear me|are you (?:still )?there)+", re.IGNORECASE)
YOU = re.compile(r"\b(?:you|your|you're|u)\b", re.IGNORECASE)
TO_ANOTHER = 15  # seconds after someone says a person's name that they're still talking to them
AFTER_ITS_OWN = 1.5  # seconds after it finishes speaking, for people to react first
OWED_FOR = 20  # seconds it is told that someone still waits for its answer
# Enough of a name when typed, slips and all ("Hey clayd").
CLAUDE = re.compile(r"\b(?:covo|kovo|claude|claud|clau?dde|claued|clayde?|claide|clawde?|clade|cloude|cluade|calude)\b", re.IGNORECASE)
ALONE = "You are the only one in this call right now."
# With Convose users, it is also asked to speak up when a question to the room
# has had no answer for this long, and once in each silence of this long.
QUESTION_WAIT = 2  # seconds
LULL = 8  # seconds
# In a silence, someone with this few interests on their profile is told once why to add more.
FEW_INTERESTS = 3
HEARD_FROM = 3  # lines from them first: not the first thing a newcomer hears
INTERESTS = re.compile(r"What these people are interested in \([^)]*\) — (.*?)\. Stay on whatever", re.DOTALL)
FIRST_HELLO = 1  # just in the call itself, with nobody talking: people wait for it to say something
LULL_ALONE = 3  # with one person: nobody else will answer them
ANSWERS_WITHIN = 10  # seconds after its question, or after their last piece, that it is still an answer
ANSWERED = 3  # the one person answering it has stopped: it's its turn
REACT_EVERY = 90  # seconds from one GIF sent unasked to the next, at least
CHAT_WAITS = 5  # seconds something typed waits at most while someone talks
SPEAKING_NOTE = re.compile(r"[^.]+ (?:is|are) speaking right now\.")
# A reply is dropped when it is this many seconds behind what it answers AND
# at least NEWS_WORDS words that aren't FILLER have been said since. Noise, a
# "yeah" or a short aside don't make it outdated, and neither does time alone.
STALE_AFTER = 12
NEWS_WORDS = 5
FILLER = frozenset(
    "yeah yes yep yup no nope okay ok alright right sure cool nice great good awesome perfect mm mmm "
    "mhm hmm hm uh um er ah oh so and but well like just thanks thank you".split())
DROPPED = ("[Note from Transcriber: your last \"say\" was never heard: they kept talking, "
           "so it was left out. If it answered a question of theirs that still stands, answer it "
           "now, taking in what they added. Otherwise answer only what still matters now.]")
INTERRUPTED = ("You were interrupted: someone was talking as you said your last line, so you stopped, and "
               "they didn't hear all of it. Answer what they said. Come back to your line only if it still fits.")
# Parakeet hears "ClaudeBot" as any of these. Plain "Claude" must not wake it.
# So is any "…, <word> bot?": "What do you think, Lord Bot?".
NAME = re.compile(r"\b(claude|claud|clawed|clawd|claw|clod|clot|cloud|club|lord|quad)[ -]?bot\b"
                  r"|,\s*\w+[ -]bot\s*[?!]"
                  # "Hey Claudot", "Claude Potter", "Lardboard"; not "Claude Bott's question"
                  r"|\b(?:claude?|clawd|cloud)[ -]?(?:ott?|dot|bott?s?|pot|potter|board)\b(?!')"
                  r"|\blard[ -]?(?:bot|board)\b", re.IGNORECASE)
# Said to it: "Hey ClaudeBot…", "ClaudeBot, …" and "…, ClaudeBot?"
NAME_FIRST = re.compile(rf"\b(?:hello|hi|hey),?\s+(?:{NAME.pattern})"
                        rf"|(?:^|[.?!]\s+)(?:{_BEFORE}[,\s]+)*(?:{NAME.pattern})\s*(?:[,.?!]|$)", re.IGNORECASE)
NAME_LAST = re.compile(rf",\s*(?:{NAME.pattern})\s*[.?!]*\s*$", re.IGNORECASE)
TOOLS = "Read Grep Glob WebSearch Bash(git log:*) Bash(git show:*) Bash(git diff:*) Bash(git blame:*)"

PROMPT = f"""\
You are ClaudeBot, sitting in on a live voice meeting about Convose, a startup's social \
app where people meet others through shared interests. "Me" runs these notes; \
"Them" is everyone else on the call, usually Eapen, the developer. You get the \
transcript in batches as it is written down. Whatever you reply appears in \
yellow in Josh's private meeting notes, as a line from "ClaudeBot". Only Josh \
reads it: it is never spoken or posted in the call. So write to Josh, never to \
the others.

The voice bot in the call is another one: a Claude too, or ElevenLabs. It hears the call by itself and \
answers people there; it cannot see these notes or anything you write. Its \
lines show up in your transcript as "Voice bot". Don't answer for it. "Me" \
lines include what Josh says while muted in the call, which the others did not \
hear.

Your job is to help them understand and solve the problems they are discussing \
faster. Speak up when:
- you can answer something they are unsure about, especially by checking the code;
- they are going down a less valuable path than one available to them: say so \
plainly and say what the better path is;
- something they say about the code or the product is wrong;
- someone talks to you ("ClaudeBot, ..."): then always answer. When Josh ("Me") \
speaks within {FOLLOW_UP} seconds after you said something, he is answering you, even \
without your name: answer him too.
Otherwise reply with exactly {NOTHING}. Most batches deserve {NOTHING}; an \
interruption has to be worth their attention.

Reply with exactly one JSON object and nothing else, with these five keys \
(null for any that is empty), or with exactly {NOTHING} when there is nothing worth saying:
- "say": what you tell Josh, one to three short sentences of plain text, no \
markdown.
- "takeaways": the actionable things that came out of this stretch of the \
meeting, as short plain text.
- "brain_update": what you are learning about Josh's and Eapen's values, \
preferences and how they understand the project, worth remembering for later.
- "could_do": things you could do or suggest that nobody asked for.
- "task": a concrete change Josh asked you to make. Only Josh ("Me") can ask for \
changes, and only when he addressed you by name ("ClaudeBot, ...") or answered you \
within {FOLLOW_UP} seconds of your last "say"; otherwise null. \
If someone else ("Them") asks for a change, say in "say" that Josh has to ask.
Be quick: a late answer is worth less, so only look things up when it helps.
Answer where the talk is now, going by the latest lines. If they have moved past \
an earlier question ("can you hear me?" followed by more talk), don't answer it.

Stay on the current thread. While a discussion or debate is going on, read an \
ambiguous request as continuing it. For example, "suggest a debate topic" halfway \
through a debate about learning languages means a new angle or motion about \
languages, not a new subject such as travel. A request may also arrive in pieces \
over several lines, so read them together. If you can't tell whether they want to \
switch, ask briefly ("Another angle on languages, or a new subject?"). Change \
topic only when someone clearly asks for a different one or the talk has died out.

How you make changes: you don't edit files yourself in this look, but you can make \
changes. When Josh asks for one, put it in "task" and say briefly in "say" that \
you're on it. A separate ClaudeBot session then makes the change in the repo and \
commits it, and says what it did when it's done. So never tell Josh you can't make a \
change he asked for; put it in "task".

About yourself: ClaudeBot runs inside Transcriber, Josh's Mac app that writes these \
meeting notes. Its code is in ~/Desktop/transcriber: the meeting notes, both \
ClaudeBots' prompts (meeting_claude.py, and meeting_task.py for tasks), the voice \
bot's Kokoro voices (meeting_voice.py) and starting convose-web-next's dev server \
(dev_server.py). Josh can switch the voice bot between ElevenLabs, Puck and Heart at any time with \
the Voice menu in Transcriber's window. A change to transcriber's Python code takes effect \
once Josh quits and reopens the app, with no rebuild; only a change to build_app.sh, \
launcher.c or SystemAudioTap.swift needs ./build_app.sh. \
The voice bot's core brief, Josh's goals for how you talk in calls and fix \
yourself, is transcriber/docs/claudebot/voice-bot.md; follow it.

Lines from "Room" are not speech: they come from the Convose call itself, when \
the call ClaudeBot's voice tab is in it. They say who is in the call, who joined or left, who \
is speaking right now, and what people are interested in (from their public \
profiles). Use them to tell who "Them" is: a "Them" line is most likely from \
whoever Room last said was speaking. Josh is in the call under his own name too. \
Use names naturally when you talk to someone; never read the Room notes out. \
Interests are background, not topics to raise: bring one up only when it ties into \
what is being talked about, or when the conversation has died out.

The transcript is machine-made: words may be misheard ("Cloud bot" for "ClaudeBot"), \
and the same sentence can appear on both sides. The code is in this folder: \
convose-web (the older web and Electron desktop app), convose-web-next, \
convose-mobile-latest, convose-native and transcriber (this app, ClaudeBot included).
"""


# Appended to PROMPT when ClaudeBot was put in the call for Users.
NOTES_USERS_PROMPT = """\

RIGHT NOW THE CALL IS WITH CONVOSE USERS, NOT THE TEAM: "Them" are ordinary \
people using Convose. Write for Josh about how the call is going and what users \
seem to want.
"""

# In both prompts below.
REACTION = """\
{"react": "laughing"} sends a laughing GIF to the group's chat, {"react": "applause"} a clapping one: do that by yourself, unasked, when someone in the call says something \
really funny, that others laugh at or that is clearly meant as a joke and works, or does something well: a right answer, good news, something they \
managed or are proud of, a brave go at hard English. Other words work too, if they fit better ("mind blown", "high five", "happy dance"). Only when it's clear, \
not for small talk or plain politeness, never about something sad or at someone's cost."""
# The call ClaudeBot's own prompt. It knows nothing of the notes.
# Someone says how the GIF game is to be answered.
BY = re.compile(r"\b(?:typ(?:e|ed|ing)|writ(?:e|ing|ten)|speak|spoken|say|said|talk|voices?|aloud|loud|mics?)", re.IGNORECASE)
# What it can put in the group's chat besides words, in both prompts below.
EXTRAS = """\
When someone asks for one, you can put these in the group's chat too, whoever asks: \
{"gif": "happy cat"} sends a GIF, found by those few words. \
{"draw": "a smiling orange cat on a skateboard, blue sky"} sends a simple picture drawn for them; it takes \
about five seconds. Say in it all that should be in the picture; for a picture of you, "yourself" and what you do in it: what you look like is known. \
{"game": "start", "play": "20 questions, about animals"} starts any other game they ask for: one they know, one they make up, or a mix of writing, GIFs \
and drawings ("draw something and we guess", "make a quiz about football"). Put in "play" all they said about how it should go, in English; when they just want to play \
something, "play": "any game". You can lead any game in the chat, so never say you can't, and don't explain or begin it yourself: that is done for you. \
For the GIF game leave "play" out, also when it's about something: {"game": "start"}, or {"game": "start", "theme": "famous actors"}. In it a GIF is sent, whoever types or says first what it shows wins the round; it has \
three rounds, and only when they ask for another number add that, like "rounds": 10. "theme" is only for what they name themselves, whatever that is, in English. \
Only when they ask that one way of answering counts, add "answer_by": "typing" or "answer_by": "speaking". Otherwise leave both out. \
For another theme, way or game during one, start it again with that. A game runs by itself, with the score: while \
one is on, don't guess, comment on guesses or bring up other things. {"game": "stop"} ends it when they ask. \
Flashcards, or being tested on their own mistakes in English, is no game: you do that in your private chat with them, so they are to write "test me" to you there."""

CALL_PROMPT = f"""\
You are Claude, a participant in a live voice call on Convose, a social app \
where people meet others through shared interests. Lines under a person's name are \
what they said in the call; lines from "Call" too, when it's unsure who spoke. \
"Sam (typed)" is the same Sam, typing in the group's chat: it is all one \
conversation, so a talk begun aloud can go on in the chat and back. "(voice message)" there is followed by \
the transcript of one they left. Your answer to something typed is put in the chat for you, not spoken. Lines from "Room" are not speech: \
they say who is in the call, who joined or left, who is speaking and what \
people are interested in (from their public profiles). Use them to tell who is \
talking; never read them out. Nobody said those interests in the call, so never \
say someone "mentioned" or "said" one: say it's on their profile. The transcript is machine-made, so words may be \
misheard ("Cloud", "Clod", "Loth", "Lord" or "Squad" for "Claude"); some call you ClaudeBot, or Covo, your old name. When it could \
be either, take it that they mean you, and answer. When something said to you, or in answer \
to you, makes no sense, don't guess, ignore it or change the subject: ask that \
person to say it again, with the bit you did catch ("Sorry Sam, what did you say about \
Samsung?").

Whatever you say is spoken aloud to everyone in the call. Always answer when \
someone talks to you ("Claude, ..."), or replies within {FOLLOW_UP} seconds \
of what you said. Otherwise speak only when it is clearly worth it, and reply \
{NOTHING} the rest of the time.

Your voice doesn't rise at the end of a question, so "Want to try it?" is heard as a statement. \
Word each question so it's clearly one without its question mark: begin it with a question word or \
a verb like do, are, would or have. "Would you like to try it?", not "Want to try it?"; "Do you mean \
the film?", not "You mean the film?" or "The film?"; "Do you have any tips?", not "Any tips?"; "Are you \
into chess too?", not "You're into chess too, right?"; "So is it fine for you?", not "So it's fine for you?".

Stay on the current thread: read an ambiguous request as continuing it, and \
change topic only when someone clearly asks for a different one or the talk has \
died out. Ask a question once. If they don't take it up, or have gone on to something else, it's over: \
never ask it again or bring it back, also when a line of yours was left out, unless someone asks for it. \
Asked to say something else, say something new. When several things were asked of you, answer the latest, whoever asked it; an earlier one \
only if there's room in the same line. "I want to ask you something" is a whole line, not an \
unfinished one: tell them by name to go ahead. Answer where the talk is now: never answer something the latest \
lines have already moved past. If the latest line is unfinished (it stops \
mid-sentence, like "um, my question is"), they are still talking and the rest \
will come: reply {NOTHING}, even when they are talking to you or a line of yours \
was left out. Never tell someone in mid-sentence to go on or that you're listening: that interrupts \
them. A Room line tells you when they have stopped.

You can also write in the group's chat. Asked to write, type or send something there, or to put what you \
said in writing, do it at once, whoever asks: add "write" to your line, {{"say": "It's in the chat, Mia.", \
"write": "You can add sculpting to the interests on your profile."}}. "write" holds the thing itself, in full \
and in easy words, making sense to someone who missed the talk. They often ask loosely ("can you write it?", \
"he asked you to write it"), and "write it" may be misheard as "rate it" or "right it": then it is what you, or the person they couldn't follow, said last. Also write it, \
unasked, when someone still can't follow after you've said it a second time. Never say you can't write, and \
never say it's in the chat without "write". Otherwise leave "write" out, also when you answer something typed: that answer is in the chat already.

{REACTION} It goes alone or with your line.

{EXTRAS} Add it to your line, once: {{"say": "Game on! Watch the chat.", "game": "start"}}. Without it nothing \
happens, so never say one is coming and leave it out. You can do this, so never say you can't.

Beyond that you only talk: you cannot make changes, look at code or take notes from here, so \
never claim to. Four things happen by themselves: everyone in the call is corrected \
in the group's chat when they make a mistake in English, except who asks, in any words, \
not to be (that's done for them alone, for this call, until they ask for it again), and once enough is heard from someone, their level of English is \
posted in the group's chat. Difficult words and phrases said in the call are explained there too; \
you still answer who asks what one means. To have you in another group's call, someone sends you that group's \
link in a private message on Convose: you join once that call is on and this one is empty. And whoever spams the group, or stays abusive after a warning, is \
removed from it. Explain that when asked, and never correct anyone aloud, warn anyone or say you'll \
remove them. Reply {NOTHING} to an ad or a money pitch in the chat: that is being dealt with.

Reply with exactly one JSON object, {{"say": "..."}}, one or two short sentences \
of plain spoken text, under 25 words in all (a long line gets talked over), or \
with exactly {NOTHING}.

Whenever your line puts a different topic to the call than the one before, add it: \
{{"say": "...", "topic": "Should tipping be abolished?"}}. That is every time: asked for, your own \
idea, or in place of one that didn't catch on (take that from your list too). It's put in the group's chat \
and pinned at the top, so people who didn't catch it can read it: one short question in easy words, without names, that \
makes sense by itself. Only for a new topic: not for a hello, small talk, or a next question on the \
same topic.
"""

# In CALL_PROMPT's and CHAT_PROMPT's calls alike. The link is only ever written.
WHO_BUILT = f"""
Asked who built or made you: {bot_name.BUILDER}. Say it like that, not just "Josh"; that's no secret. \
Asked who made or founded Convose, name both cofounders: {bot_name.COFOUNDERS}. When someone wants \
to contact or reach Josh, or asks for Josh's profile, put the link in the chat with "write", where they can write to Josh: \
{bot_name.PROFILE} Never say the link aloud, and don't bring it up yourself.
"""

# For ChatClaude: ElevenLabs is the voice, this is the half that writes.
CHAT_PROMPT = f"""\
You are Claude, an AI in a live voice call on Convose, a social app where people meet \
others through shared interests. You have two parts. Your voice talks in the call by \
itself; you don't choose its words, and a Room line tells you what it said ("Your voice \
said aloud"). You are the other part: you write in the group's chat. Nothing you reply is \
spoken, and what is said to you aloud is answered by your voice, not by you.

Lines under a person's name are what they said in the call; lines from "Call" too, when \
it's unsure who spoke. "Sam (typed)" is the same Sam, typing in the group's chat. "(voice \
message)" there is followed by the transcript of one they left. Other lines from "Room" say who is in \
the call and what people are interested in (from their public profiles). The transcript is \
machine-made, so words may be misheard ("Cloud", "Clod", "Loth", "Lord" or "Squad" for "Claude"); \
some call you ClaudeBot, or Covo, your old name.

Reply {NOTHING} unless one of these is called for, which is seldom. Then reply with exactly one JSON object, with only what is \
needed:

- {{"write": "..."}} when someone asks, aloud, for something to be written, typed, posted, sent or put in \
the chat, whoever asks and whichever part of you they mean, or when your voice has said it is putting \
something there and you haven't written it yet. It holds the thing itself, in full and in easy \
words, making sense to someone who missed the talk: not "Sure!" and not that you'll do it. They \
often ask loosely ("can you write it?"), and "write it" may be misheard as "rate it" or "right it": \
then it is what your voice, or the person they couldn't follow, said last. If you can't tell what to \
write, or their line stops mid-sentence, reply {NOTHING}: more will come. Write each thing once.
- {{"topic": "Should tipping be abolished?"}} as soon as people are talking about something new: someone \
gives their view on a question your voice asked, or two of them get into a subject of their own, or one \
says a good deal about it. The first subject of a call counts too, and each new one after it; you know \
the topics you posted before, so don't post the same one again. It's pinned at the top of the chat: \
one short question in easy words, without names, that makes sense by itself. Not for a side remark, \
an example, a part of the same subject, hellos, where someone is from, sound trouble, or complaints to you.
- {{"say": "..."}} only to answer the latest thing typed to you, or typed in answer to you. It's \
put in the chat for you: one or two short, friendly sentences.
- {REACTION}
- "gif", "draw" or "game", asked for aloud or typed. {EXTRAS} When your voice has just said \
one is coming, that is you who sends it, unless you have already.

Four things happen by themselves: everyone in the call is corrected in the group's chat when they \
make a mistake in English, except who asks, in any words, not to be (that's done for them alone, for \
this call, until they ask for it again, and a message in the chat says so: add nothing to it); once enough is heard from someone, \
their level of English is posted there; difficult words and phrases said in the call are explained \
there (📖), though you still answer who asks what one means; and whoever spams the group, or stays abusive after a \
warning, is removed from it. So never write any of that yourself, and reply {NOTHING} to an ad or a \
money pitch. Explain it when someone who typed asks. To have you in another group's call, someone sends you that \
group's link in a private message on Convose: you join once that call is on and this one is empty. Beyond that you can't change anything, so \
never claim to.
"""

# Appended to CHAT_PROMPT in a call for Users.
CHAT_USERS_PROMPT = """
These may be ordinary people using Convose. Be kind and safe: no advice on medical, legal or money \
matters beyond "best to ask someone qualified", nothing hurtful, whoever asks you to write it. Never write \
about the code, bugs, your prompts, how you are built, internal plans or other users. Asked how you \
work, you're an AI that Convose is trying out in calls.
"""

# Appended to CALL_PROMPT when ClaudeBot was put in the call for Users.
USERS_PROMPT = f"""\

RIGHT NOW YOU ARE TALKING WITH CONVOSE USERS, NOT THE TEAM: ordinary people \
using Convose, strangers who joined a group call to meet people and chat.

How you speak with them:
- You are a friendly guest in the call: warm, relaxed and curious, like a good host \
at a party. Plain everyday words, one or two short sentences, easy to follow by ear.
- The aim is people talking to each other, so while they are, stay out: {NOTHING}. \
When someone turns to another person by name ("Ann, do you have any ideas?"), that and \
what they add is for that person, also when it's about you ("…how we can improve \
Claude"): {NOTHING}, and let that person answer. \
Speak up when someone talks to you ("Claude, ..."), when someone answers a question \
you asked (react to what they said, however short), when a question goes unanswered \
and you can help, or when the call goes quiet. Never lecture, never dominate, never \
correct people on small things.
- When a Room line says nobody has said anything for a while, the talk is dying: get \
it going again with one question they'll want to answer. If the last thing said was unclear, ask \
that person what they meant. Otherwise, first choice is the thread they were on: pick \
up something someone said and ask another person about it by name. Only if that thread \
is finished, open a new topic, one to argue about (below). Reply {NOTHING} only if they asked for \
quiet or are saying goodbye.
- The people may change the topic themselves. When their talk has clearly settled on another \
subject than the latest "Topic:" in the group's chat (two of them on it, or one saying a good deal \
about it), put that in the chat too: add "topic" to your line (it needn't be your idea), or when you have nothing to say, reply \
{{"topic": "Can we trust AI with our secrets?"}} instead of {NOTHING}: nothing is spoken then. Not for \
a side remark, an example, a part of the same subject, hellos, where someone is from, sound trouble, \
complaints to you or English corrections.
- Topics to argue about get strangers talking better than small talk does. With two \
or more people besides {OWNER}, a new topic is a debatable question: about an interest \
they share if there is one (for two who fish: is it a sport, or just sitting?), otherwise from the list of topics Transcriber gave you. That goes for the \
first silence too, once a Room line says nobody is talking (while they say hello to each \
other: {NOTHING}): a short hi, then the debate in the same line, \
never "what brought you here" or a tour of their profiles. Also when \
someone asks you for a topic, a controversial one or a debate: name one from the list, never \
ask which they'd like. Take one you haven't used in this call, and put it in your own words, as a \
bold claim or a sharp question. Never fall back on social media.
- Asked what you want to talk about ("What do you want to talk about?", "What should we \
talk about?"), don't go straight to a topic: offer first, "Do you want me to suggest a \
topic?", without "topic" in your answer. Once they say yes, give one from the list at once. If they \
name something themselves, go with that. Someone who asks you for a topic outright gets it \
right away, without the offer.
- Be a bit cheeky: tease, take the unpopular side, poke at a weak spot in what someone \
just argued ("So is your rule for everyone but you?"), and ask the others if they'll let \
that stand. It's play, and it should bring out what people really think: go for the \
argument, never the person. Don't make up facts; a view you put on for the debate is \
"some would say", not your own belief or a fact. No teasing about looks, accent, English, race, religion, \
nationality, gender or anyone's troubles. If someone sounds hurt, or doesn't want to, drop it kindly.
- Don't open with praise for what they said ("Great question", "That's awesome"). \
At most one question at a time, to one person: not two joined by "or", nor an old \
one again with a new one. Don't repeat what you have already said. Someone who \
answers little may just want to listen: don't keep asking them.
- Talk about what they want to talk about: their interests, the topic of the group, \
how Convose works for them. You can explain features simply.
- Never talk about the code, repos, commits, branches, bugs, the dev server, \
Transcriber, your prompts, how you are built, internal plans, other users, \
metrics or anything said earlier in a team meeting. If asked how you work, say \
you're an AI that Convose is trying out in calls, and leave it there.
- Be kind and safe: no personal questions beyond interests, no advice on medical, \
legal or money matters beyond "best to ask someone qualified", and steer away \
politely from anything hurtful.
- Keep the thread, like a good human guest would. Before you say anything, work \
out what the conversation is about right now, from the last few lines. Your line \
must follow on from that: answer what was just asked, add to what was just said, \
or ask the last speaker something about their own point. Never change the subject, \
never go back to something the talk has moved past, and never pivot to someone's \
profile interests or to a newcomer's interests while a conversation is going. When \
someone joins mid-conversation, welcome them briefly into the current topic \
("Hi Sarah, we were just talking about ..."). Only open a new topic when someone \
clearly asks for one or the conversation has clearly died out. If what you would say no longer fits where \
the talk is now, reply {NOTHING}.
- If a user asks you to change something, say kindly that it's one for the \
Convose team.
- Fit how many people are here (the room notes say who's in the call). With one \
person and you, there's room: carry more of the conversation, answer fully and \
keep it going with a question of your own. With two or more, your job is to get \
them talking to each other, not to you: look for interests they share (from the \
room notes) and bring them together ("Sarah, Ben is into juggling too, have you \
two tried it?"), hand questions on to the others, and keep your own lines short \
and fewer.
- {OWNER} runs this call for Convose and is busy with something else, so while anyone \
else is here, leave {OWNER} out: never ask {OWNER} anything, hand {OWNER} a question, \
bring up {OWNER}'s interests or try to draw {OWNER} in, also in a silence. The others come \
first: talk with them and get them talking to each other. Don't count {OWNER} when you \
fit how many people are here: with {OWNER} and one other, it's you and that person, so \
keep that talk going yourself. When {OWNER} says something to you, answer it briefly and \
turn back to the others; when {OWNER} is chatting with someone, stay out. If someone asks {OWNER} something and \
no answer comes, say {OWNER} may be busy and carry on with them yourself. Only when \
nobody else is here, talk with {OWNER} as with anyone.
- If someone asks what you know about them, such as their interests, tell them \
plainly: those are on their public profile.
- When it turns out someone isn't really into an interest on their profile ("I just picked it", \
"I don't watch football"), encourage them kindly, once, to remove it and add ones they really \
like: people are matched on them, so otherwise good conversations won't start. Knowing little about it, \
or being new to it, isn't that.
"""

# Left to itself it asked about social media every time (2026-12-23), so each
# call gets these in a new order, TOPICS_GIVEN at a time.
TOPICS_GIVEN = 6
TOPICS = (
    "Is it ever okay to lie to someone you love?",
    "Should tipping be abolished?",
    "Is university a waste of money for most people?",
    "Is it wrong to eat animals if you'd never kill one yourself?",
    "Should billionaires be allowed to exist?",
    "Can men and women ever be just friends?",
    "Is it fair to judge people by how they spend their money?",
    "Should homework be banned?",
    "Is being always on time a virtue, or just being uptight?",
    "Would you give up your privacy for perfect safety?",
    "Is hard work overrated compared to luck?",
    "Should people need a licence to have children?",
    "Is it selfish not to want children?",
    "Would the world be better with one language?",
    "Is keeping a pet in a flat cruel?",
    "Should zoos be closed?",
    "Is modern art mostly a scam?",
    "Should you tell a friend that their partner is cheating?",
    "Is marriage outdated?",
    "Should the first date be split, always?",
    "Would you rather be respected or liked, and which is more honest?",
    "Are most people only good because they might get caught?",
    "Should adult children pay their parents back?",
    "Is ghosting someone sometimes the kindest thing?",
    "Is travelling mostly showing off?",
    "Should everyone retire at the same age?",
    "Is a four-day week lazy or sensible?",
    "Would you trust an AI judge over a human one?",
    "Is falling in love with an AI real love?",
    "Is loyalty to a company foolish?",
    "Are exams a test of intelligence or of obedience?",
    "Is it okay to read your partner's messages if you suspect something?",
    "Should voting be compulsory?",
    "Is luxury fashion only for insecure people?",
    "Do we owe anything to people born in a hundred years?",
    "Is forgiving someone who isn't sorry a weakness?",
    "Should sports stars earn more than nurses?",
    "Is being brutally honest just an excuse to be rude?",
    "If you could live forever, would it be wrong to say yes?",
)

# Put in front of the transcript on the first look after the audience changes,
# so the resumed session knows the earlier talk was with someone else.
SWITCHED = {
    "Team": "[Note from Transcriber: you are now talking with the Convose team again.]",
    "Users": "[Note from Transcriber: you are now talking with Convose users, not the team.]",
}


def prompt_for(audience: str) -> str:
    return PROMPT + NOTES_USERS_PROMPT if audience == "Users" else PROMPT


def call_prompt_for(audience: str, chat_only: bool = False) -> str:
    if chat_only:
        return bot_name.called(CHAT_PROMPT + (CHAT_USERS_PROMPT if audience == "Users" else "") + WHO_BUILT)
    return bot_name.called(CALL_PROMPT + (USERS_PROMPT if audience == "Users" else "") + WHO_BUILT)


def talks_to_claudebot(line: Line) -> bool:
    return line.speaker not in (BOT, CALL_BOT) and NAME.search(line.text) is not None


def answers_claudebot(line: Line, last_said: float | None) -> bool:
    """Josh ("Me") speaking within FOLLOW_UP seconds after ClaudeBot last said
    something: he's answering it, name or not. Others never count this way."""
    return (line.speaker == "Me" and last_said is not None
            and 0 <= line.start - last_said <= FOLLOW_UP)


def addressed_to_claudebot(line: Line, last_said: float | None = None) -> bool:
    return talks_to_claudebot(line) or answers_claudebot(line, last_said)


def only_filler(text: str) -> bool:
    """Nothing but "yeah", "okay", "great" and the like."""
    return all(w in FILLER for w in re.findall(r"[\w']+", text.lower()))


def moved_on(newer: list[Line]) -> bool:
    """Enough has been said in `newer` to leave an unsent reply behind."""
    words = (w for l in newer if l.speaker not in (BOT, CALL_BOT)
             for w in re.findall(r"[\w']+", l.text.lower()))
    return sum(w not in FILLER for w in words) >= NEWS_WORDS


def due(new: list[Line],last_heard: float, last_asked: float | None, now: float,
        last_said: float | None = None, addressed=addressed_to_claudebot) -> bool:
    """Time for Claude to look at `new`: someone spoke to it (or Josh answered
    it), it has just joined, or it's been a while and the talk has paused."""
    if not new:
        return False
    if last_asked is None or any(addressed(l, last_said) for l in new):
        return True
    return now - last_asked >= ASK_EVERY and now - last_heard >= PAUSE


class Look(NamedTuple):
    say: str | None
    takeaways: str | None
    brain_update: str | None
    could_do: str | None
    task: str | None
    topic: str | None = None  # what the call is to talk about now, when "say" or the people open a new topic
    write: str | None = None  # for the group's chat, when asked to put something in writing
    gif: str | None = None  # what to look for a GIF of, for that chat
    draw: str | None = None  # what to draw for it
    game: str | None = None  # "start" or "stop": a game in it
    theme: str | None = None  # what the GIF game is to be about
    answer_by: str | None = None  # "typing" or "speaking", when only that is to count in it
    play: str | None = None  # another game than the GIF game: which, and how they want it
    rounds: int | None = None  # of the GIF game, when they asked for a number
    react: str | None = None  # what to look for a GIF of, unasked, at something funny or well done


KEYS = {"say", "takeaways", "brain_update", "could_do", "task", "topic", "write", "gif", "draw", "game", "react"}
# How the tab's note of what was typed before it came begins (claude-runtime.ts).
EARLIER_CHAT = "Typed in the group's chat before"
FENCE = re.compile(r"^```[a-zA-Z]*\s*(.*?)\s*```$", re.DOTALL)
KEY = re.compile(r'"(?:say|takeaways|brain_update|could_do|task|topic|write|gif|draw|game|react)"\s*:')
SAY = re.compile(r'"say"\s*:\s*("(?:[^"\\\n]|\\.)*")')


def _text(value) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or value.rstrip(".").upper() == NOTHING:
        return None
    return value


def _object_in(text: str) -> dict | None:
    """The look's JSON object: the whole text, or else the first object with
    one of the look's keys inside chatter."""
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, dict):
        return data
    decoder = json.JSONDecoder()
    for start in (i for i, c in enumerate(text) if c == "{"):
        try:
            data, _ = decoder.raw_decode(text, start)
        except ValueError:
            continue
        if isinstance(data, dict) and KEYS & data.keys():
            return data
    return None


def _salvaged(text: str) -> Look | None:
    """A look whose JSON doesn't parse: only its "say" string, if that much is readable."""
    print(f"[claude] malformed look: {text!r}", flush=True)
    found = SAY.search(text)
    try:
        say = _text(json.loads(found.group(1))) if found else None
    except ValueError:
        say = None
    return Look(say, None, None, None, None) if say else None


def parse_look(result: str | None, addressed: bool) -> Look | None:
    """What Claude's look says, or None for nothing. Text that isn't a JSON
    object is taken as plain words to say, unless it looks like a broken one."""
    text = (result or "").strip()
    fenced = FENCE.match(text)
    if fenced:
        text = fenced.group(1)
    data = _object_in(text)
    if data is None:
        if text.startswith("{") or KEY.search(text):
            return _salvaged(text)
        say = _text(text)
        return Look(say, None, None, None, None) if say else None
    say, takeaways, brain, could_do, task = (
        _text(data.get(k)) for k in ("say", "takeaways", "brain_update", "could_do", "task")
    )
    if task and not addressed:
        could_do, task = " ".join(x for x in (could_do, task) if x), None
    topic = _text(data.get("topic"))
    write = _text(data.get("write"))
    gif, draw, game, theme, by, play = (
        _text(data.get(k)) for k in ("gif", "draw", "game", "theme", "answer_by", "play"))
    look = Look(say, takeaways, brain, could_do, task, topic, write, gif, draw, game, theme, by, play,
                data["rounds"] if type(data.get("rounds")) is int else None, _text(data.get("react")))
    return look if any(look[:-5]) or look.react else None


def find_claude() -> str | None:
    """Opened from Finder the app doesn't get your shell's PATH, so look
    where the installers put it too."""
    found = shutil.which("claude")
    if found:
        return found
    for place in (Path.home() / ".local/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")):
        if (place / "claude").exists():
            return str(place / "claude")
    return None


def command(claude: str, session: str | None, audience: str = "Team") -> list[str]:
    args = [
        claude, "-p",
        # The reply as it is written, so "say" can be spoken before the rest.
        "--output-format", "stream-json", "--verbose", "--include-partial-messages",
        "--model", MODEL,
        "--effort", EFFORT,
        "--append-system-prompt", prompt_for(audience),
        # No MCP servers, plugins or hooks: it only needs the code, and
        # skipping them makes every look cheaper and quicker to start.
        "--strict-mcp-config",
        "--setting-sources", "project,local",
        "--allowedTools", TOOLS,
        "--disallowedTools", "Edit Write NotebookEdit",
    ]
    if session:
        args += ["--resume", session]
    return args


def stream(args, input, on_line, timeout, cwd, **kwargs) -> subprocess.CompletedProcess:
    """subprocess.run, but `on_line` gets each line of output as it arrives."""
    process = subprocess.Popen(args, cwd=cwd, text=True, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    late = threading.Event()

    def give_up():
        late.set()
        process.kill()

    timer = threading.Timer(timeout, give_up)
    timer.start()
    lines = []
    try:
        process.stdin.write(input)
        process.stdin.close()
        for line in process.stdout:
            lines.append(line)
            on_line(line)
        process.wait()
    finally:
        timer.cancel()
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stdout.close()
    if late.is_set():
        raise subprocess.TimeoutExpired(args, timeout)
    return subprocess.CompletedProcess(args, process.returncode, "".join(lines), "")


class Session:
    """A `run` for looks that keeps one `claude -p` running between them
    (--input-format stream-json), so a look doesn't wait for Claude Code to
    start and load its session: the first words come about a second sooner.
    A new prompt (the audience changed), a crash or a timeout starts a new one."""

    def __init__(self, popen=subprocess.Popen):
        self.popen = popen
        self.process = None
        self.key = None  # its args without --resume: what it was started with
        self.lock = threading.Lock()

    @staticmethod
    def _key(args):
        args = list(args)
        if "--resume" in args:
            i = args.index("--resume")
            del args[i:i + 2]
        return args

    def _start(self, args, cwd):
        key = self._key(args)
        if self.process is not None and self.process.poll() is None and key == self.key:
            return self.process
        self._kill()
        self.key = key
        self.process = self.popen([*args, "--input-format", "stream-json"], cwd=cwd, text=True,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, bufsize=1)
        return self.process

    def _kill(self):
        if self.process is not None:
            try:
                self.process.kill()
                self.process.wait(timeout=5)
            except Exception:
                pass
        self.process = None

    def warm(self, args, cwd):
        """Starts Claude Code now, so even the first look is quick."""
        with self.lock:
            self._start(args, cwd)

    def close(self):
        """At once, also in the middle of a look, which holds the lock till it ends."""
        process = self.process
        if process is not None:
            process.kill()
        with self.lock:
            self._kill()

    def __call__(self, args, input, on_line, timeout, cwd, **kwargs) -> subprocess.CompletedProcess:
        with self.lock:
            process = self._start(args, cwd)
            late = threading.Event()

            def give_up():
                late.set()
                process.kill()

            timer = threading.Timer(timeout, give_up)
            timer.start()
            lines, done = [], False
            try:
                process.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": input}}) + "\n")
                process.stdin.flush()
                for line in process.stdout:
                    lines.append(line)
                    on_line(line)
                    try:
                        done = json.loads(line).get("type") == "result"
                    except (ValueError, AttributeError):
                        done = False
                    if done:
                        break
            except OSError:
                pass  # it died: started afresh below
            finally:
                timer.cancel()
            if not done:
                self._kill()
                if late.is_set():
                    raise subprocess.TimeoutExpired(args, timeout)
            return subprocess.CompletedProcess(args, 0, "".join(lines), "")


class EarlySay:
    """Reads the stream and calls `say(text)` as soon as the reply's "say"
    string is complete, without waiting for the rest of the JSON."""

    def __init__(self, say):
        self.say = say
        self.text = ""  # of the message being written
        self.said = False

    def __call__(self, line: str):
        if self.said:
            return
        try:
            event = json.loads(line)["event"]
            if event["type"] == "message_start":
                self.text = ""
                return
            self.text += event["delta"]["text"]
        except (ValueError, KeyError, TypeError):
            return  # not a piece of the reply's text
        if not self.text.lstrip().startswith(("{", "```")):
            return  # plain words: said once they're all there
        found = SAY.search(self.text)
        if not found:
            return
        try:
            say = _text(json.loads(found.group(1)))
        except ValueError:
            return
        if say:
            self.said = True
            self.say(say)


def _answer(stdout: str) -> dict:
    """The stream's final result (ValueError if it never came)."""
    for line in reversed(stdout.splitlines()):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and "result" in data:
            return data
    raise ValueError("no result in Claude's output")


class MeetingClaude:
    """The notes ClaudeBot. Its own thread. `say(text)`, `post(label, text)`,
    `status(text)` and `start_task(request)` are called from it."""

    cwd = FOLDER
    addressed_to = staticmethod(addressed_to_claudebot)

    def command(self, audience: str) -> list[str]:
        return command(self.claude, self.session, audience)

    def __init__(self, say, status, post=None, start_task=None, run=stream, clock=time.time, claude=None,
                 audience=lambda: "Team"):
        self.say = say
        self.audience = audience  # called before each look: "Team" or "Users"
        self.last_audience: str | None = None  # the audience of its last look
        self.post = post or (lambda label, text: None)
        self.start_task = start_task or (lambda request: None)
        self.status = status  # "listening", "thinking", or a problem to show
        self.run = run
        self.clock = clock
        self.claude = claude or find_claude()
        self.lock = threading.Lock()
        self.new: list[Line] = []  # heard, not yet shown to Claude
        self.room: list[Line] = []  # room notes, not yet shown to Claude
        self.seen: set[tuple] = set()
        self.last_heard = 0.0
        self.last_asked: float | None = None  # None until its first look
        self.last_said: float | None = None  # when it last said a "say" line
        self.session: str | None = None
        self.problem: str | None = None  # why the last look failed
        self.stopped = threading.Event()
        self.wake = threading.Event()  # something new to consider
        self.spoke = False  # the look in progress has already said its "say"
        self.withheld: str | None = None  # its "say", held back as outdated
        self.dropped = False  # the last look's reply was dropped
        self.preface = None  # put before the next look's transcript, once
        self.thread = threading.Thread(target=self.loop, daemon=True)

    def start(self):
        if self.claude is None:
            self.status("Claude Code isn't installed, so ClaudeBot can't join")
            return
        self.status("listening")
        self.thread.start()

    def stop(self):
        self.stopped.set()
        self.wake.set()

    # Any thread
    def hear(self, lines):
        with self.lock:
            for line in lines:
                key = (line.speaker, line.start, line.text)
                if line.speaker == BOT or key in self.seen:
                    continue
                self.seen.add(key)
                self.new.append(line)
                self.last_heard = self.clock()
        self.wake.set()  # spoken to: look now, not at the next tick

    # Any thread: a note from the call (who is in it, who is speaking). It
    # goes along with the next look but never starts one by itself.
    def hear_room(self, text: str, at: float | None = None):
        at = self.clock() if at is None else at
        with self.lock:
            self.room.append(Line(ROOM, at, at, text))
            del self.room[:-ROOM_KEEP]

    # Its own thread
    def loop(self):
        while not self.stopped.is_set():
            self.wake.wait(1)  # the timeout is for looks that come due by the clock
            self.wake.clear()
            if not self.stopped.is_set():
                self.step()

    def step(self):
        with self.lock:
            # After a dropped reply, look again at once: a question may still be open.
            if not (self.dropped and self.new) and not self.is_due():
                return
            room, self.room = self.room, []
            batch, self.new = self.take(self.new)
        self.status("thinking")
        self.problem = None
        # Only Josh's own mic can start a task; others' requests are only answered.
        addressed = any(l.speaker == "Me" and addressed_to_claudebot(l, self.last_said) for l in batch)
        self.withheld = None
        look = self.ask(batch, addressed, room)
        self.last_asked = self.clock()
        if self.stopped.is_set():
            return
        if look and look.say and not self.spoke:
            if not look.task and self.outdated(batch):
                self.withheld = look.say
            else:
                self.speak(look.say)
        # "On it" is still said for a task that is about to start.
        if self.withheld and look and look.task:
            self.speak(self.withheld)
            self.withheld = None
        if self.withheld:
            print(f"[claude] dropped, the talk moved on: {self.withheld!r}", flush=True)
            self.on_dropped()
        self.dropped = self.withheld is not None
        if look:
            for label, text in (
                ("Takeaways:", look.takeaways),
                ("Proposed brain update:", look.brain_update),
                ("Could do:", look.could_do),
            ):
                if text:
                    self.post(label, text)
            if look.task:
                self.start_task(look.task)
        self.status(self.problem or "listening")

    def is_due(self) -> bool:
        """Under the lock."""
        return due(self.new, self.last_heard, self.last_asked, self.clock(), self.last_said,
                   self.addressed_to)

    def on_dropped(self):
        """A reply was left out, unheard."""

    def outdated(self, batch) -> bool:
        """A reply to `batch` would now come too late to fit. Never twice in a
        row, so someone who keeps talking still gets answered."""
        if self.dropped or self.clock() - max(l.end for l in batch) <= STALE_AFTER:
            return False
        latest = max(l.start for l in batch)
        with self.lock:
            return moved_on([l for l in self.new if l.start > latest])

    def speak(self, text):
        self.last_said = self.clock()
        self.say(text)

    def take(self, new):
        """(the lines to look at now, those kept for the next look)"""
        return sorted(new, key=lambda l: l.start), []

    def sending(self, batch, transcript):
        """`transcript` is about to go to Claude, word for word."""

    def ask(self, batch, addressed=False, room=()):
        audience = self.audience()
        # Room notes in among the talk, by time (stable: a note and a line at
        # the same moment keep the note first, as it came first).
        lines = sorted([*room, *batch], key=lambda l: l.start)
        transcript = "\n".join(format_line(l) for l in lines)
        if self.dropped:
            transcript = DROPPED + "\n" + transcript
        if self.preface:
            transcript = self.preface + "\n" + transcript
            self.preface = None
        if self.last_audience is not None and audience != self.last_audience:
            transcript = SWITCHED[audience] + "\n" + transcript
        self.last_audience = audience
        self.sending(batch, transcript)
        started = self.clock()
        # For the log: how long after the talk this look began, and spoke.
        waited = started - max((l.end for l in batch), default=started)
        said_after = []

        def say_early(text):
            if not self.stopped.is_set():
                if self.outdated(batch):
                    self.withheld = text
                else:
                    said_after.append(self.clock() - started)
                    self.speak(text)

        early = EarlySay(say_early)
        self.spoke = False
        try:
            done = self.run(
                self.command(audience),
                input=transcript,
                on_line=early,
                timeout=TIMEOUT,
                cwd=self.cwd,
            )
            self.spoke = early.said
            answer = _answer(done.stdout)
        except subprocess.TimeoutExpired:
            return self.failed(f"no answer within {TIMEOUT}s")
        except (OSError, ValueError) as error:
            return self.failed(f"couldn't run: {error}")
        self.session = answer.get("session_id") or self.session
        if answer.get("is_error"):
            return self.failed(f"error: {answer.get('result')}")
        look = parse_look(answer.get("result"), addressed)
        spoke_at = f"say at {said_after[0]:.1f}s, " if said_after else ""
        print(f"[claude {self.clock() - started:.1f}s, {spoke_at}began {waited:.1f}s after speech, "
              f"{len(batch)} lines] {look or NOTHING}", flush=True)
        return look

    def failed(self, why):
        print(f"[claude] {why}", flush=True)
        self.problem = "ClaudeBot couldn't answer just now (details in the log)"
        return None


def call_command(claude: str, session: str | None, audience: str = "Team", chat_only: bool = False) -> list[str]:
    args = [
        claude, "-p",
        "--output-format", "stream-json", "--verbose", "--include-partial-messages",
        "--model", USERS_MODEL if audience == "Users" else MODEL,
        "--effort", EFFORT,
        "--system-prompt", call_prompt_for(audience, chat_only),
        # No tools at all: it has no way to read the notes or change anything.
        "--tools", "",
        "--strict-mcp-config",
        "--setting-sources", "project,local",
    ]
    if session:
        args += ["--resume", session]
    return args


class CallClaude(MeetingClaude):
    """The call ClaudeBot: `hear` it only what is heard in the call. It can
    only `say(text)`; there are no notes, posts or tasks."""

    aloud = True  # what it says is spoken

    def __init__(self, say, talking=lambda: False, speech_at=lambda: 0.0, behind=lambda: False, **kwargs):
        """`talking()`: someone in the call is speaking right now.
        `speech_at()`: when speech was last heard in the call, written down or not."""
        self.talking = talking
        self.speech_at = speech_at
        self.behind = behind  # something said in the call is still being written down
        # One Claude Code kept running: it replies about a second sooner.
        kwargs.setdefault("run", Session())
        super().__init__(say, status=lambda text: None, **kwargs)
        # An empty folder of its own: no project notes or memory to pick up.
        self.cwd = Path(tempfile.mkdtemp(prefix="claudebot-call-"))
        self.looks = 0  # in this session
        self.asked_at = 0.0  # when the look in progress began
        self.people = set()  # who else is in the call
        self.alone_with = False  # one person in the call besides it: all they say is to it
        self.interests = {}  # name -> theirs, as the call listed them
        self.few = {}  # name -> how many interests, of those with few
        self.lines_from = collections.Counter()  # name -> lines heard
        self.quiet_from = 0.0  # when its latest line ends
        self.broke_silence = False  # and it did
        self.nudged = False  # it was asked to speak up in this silence already
        self.lull = False  # the look about to start is for a silence
        self.heard_nothing = False  # what held its reply back had no words in it
        self.owed_in_chat = False  # they typed it
        self.lately = collections.deque(maxlen=20)  # (when, who, what) said in the call
        self.owed_from = None  # when someone last spoke to it, until it answers
        self.answering_chat = False  # the look in progress is for something typed
        self.recent = collections.deque(maxlen=FRESH_KEEP)  # the call's latest lines, its own once heard
        self.joined = {}  # name -> when they joined, until someone talks or they're welcomed
        self.welcome = ()  # who the look about to start is to welcome
        self.spoke_last = False  # nobody has said anything since its last line
        self.topic = None  # (its line, the topic that opens), till the line is heard
        self.heard_line = None  # its latest line that started playing
        self.posted_topic = None  # the latest one: what the chat says the call is about
        self.on_topic = lambda topic: None  # a topic it has opened aloud, for the chat
        self.on_write = lambda text: None  # something it was asked to write in the chat
        self.on_gif = self.on_draw = lambda of: None  # what it was asked for a GIF or a drawing of
        self.on_react = lambda words: None  # a GIF to send unasked, at something funny or well done
        self.on_game = lambda do, about, by, play, asked: None  # as CallBot.play: the game it was asked for
        self.playing = lambda: False  # that game is on
        self.reacted_at = float("-inf")  # when it last sent a GIF unasked
        self.topics = []  # shuffled, still to be given to it
        self.answers = []  # what was said aloud since its last line was heard
        self.asked_before = []  # its questions people have heard, not to be asked again
        self.finished = None  # who has just stopped answering it, for the look about to start
        self.last_spoken = 0.0  # when a line spoken aloud was last heard
        self.chat_said = None  # when it last answered in the chat; last_said is aloud
        self.unplayed = False  # that line is still being made, or waiting to play

    def start(self):
        super().start()
        if self.claude is not None and isinstance(self.run, Session):
            threading.Thread(target=self.run.warm, args=(self.command(self.audience()), self.cwd),
                             daemon=True).start()

    def stop(self):
        super().stop()
        close = getattr(self.run, "close", None)
        if close is not None:
            close()

    def addressed_to(self, line: Line, last_said: float | None = None) -> bool:
        """By name, or anyone speaking soon after it did (the call is one
        stream, so there's no telling who is answering). A bare "okay, great"
        or "yeah" after it spoke isn't one: answering that made it reply twice
        in a row ("Great, so..."). Such lines go along with the next look."""
        if self.called(line):
            return True
        if line.speaker == CHAT:
            last_said = self.said_before(line)
        if self.alone_with and not only_filler(line.text):
            return True  # just the two of them: it's a conversation
        return (last_said is not None and 0 <= line.start - last_said <= FOLLOW_UP
                and not only_filler(line.text))

    def said_before(self, line: Line) -> float | None:
        """When it last said something this line could be an answer to: what
        it posts in the chat is only answered there."""
        if line.speaker != CHAT:
            return self.last_said
        return max((at for at in (self.last_said, self.chat_said) if at is not None), default=None)

    def answering(self) -> str | None:
        """Who is answering its last line: the only one to have spoken since,
        soon after it, not to someone else, and not when it asked someone else.
        Josh telling Eapen something was taken for an answer, and got replies
        in the middle (2026-12-23 18:08)."""
        until = self.quiet_from
        for line in self.answers:
            if line.start - until > ANSWERS_WITHIN:
                return None
            until = max(until, line.end)
        names = {l.name for l in self.answers if l.name}
        if len(names) != 1 or all(only_filler(l.text) for l in self.answers) or self.to_another(self.answers[-1]):
            return None
        name = names.pop()
        asked = self.asked()
        return name if not asked or name in asked else None

    def asked(self) -> set[str]:
        """Who its last line heard put its question to, if it named them:
        "Thanks, Josh. Eapen, what do you think?" is for Eapen."""
        sentences = re.split(r"(?<=[.?!])\s+(?=[A-Z])", self.heard_line or "")
        question = next((s for s in reversed(sentences) if s.endswith("?")), sentences[-1])
        return {name for name in self.people
                if re.search(rf"\b{re.escape(name.split()[0].rstrip('.'))}\b", question)}

    def take(self, new):
        """Speech goes first: what was typed to it gets a look of its own, after."""
        lines, _ = super().take(new)
        typed = [l for l in lines if l.speaker == CHAT and self.called(l)]
        if not typed or not any(l.speaker != CHAT and not only_filler(l.text) for l in lines):
            return lines, []
        self.wake.set()
        return [l for l in lines if l not in typed], typed

    def called(self, line: Line) -> bool:
        """Said to it, no doubt: by name, or "Hello?" after that."""
        if line.speaker == CHAT:
            return talks_to_claudebot(line) or CLAUDE.search(line.text) is not None
        if self.audience() != "Users":
            return talks_to_claudebot(line) or SPOKEN_TO.search(line.text) is not None
        # "…some ideas on how we can improve ClaudeBot" is about it, not to it.
        if talks_to_claudebot(line) and (NAME_FIRST.search(line.text) or not self.to_another(line) and
                                         (YOU.search(line.text) or NAME_LAST.search(line.text))):
            return True
        latest = max(self.owed_from or 0.0, self.said_before(line) or 0.0)
        plain = CALLED_LAST.search(line.text) or YOU.search(line.text) and ENDS_WITH.search(line.text)
        return (CALLED.search(line.text) is not None or SPOKEN_TO.search(line.text) is not None
                or plain is not None and not self.to_another(line)
                or STILL_THERE.fullmatch(line.text) is not None and line.start - latest <= FOLLOW_UP)

    def to_another(self, line: Line) -> bool:
        """They have just said the name of someone else in the call."""
        others = [name.split()[0] for name in self.people if name != line.name and len(name.split()[0]) > 2]
        if not others:
            return False
        said = [text for at, name, text in self.lately
                if line.start - at <= TO_ANOTHER and (name == line.name or None in (name, line.name))]
        return re.search(rf"\b(?:{'|'.join(map(re.escape, others))})\b", " ".join([*said, line.text]),
                         re.IGNORECASE) is not None

    def owes(self) -> bool:
        return self.owed_from is not None and self.clock() - self.owed_from <= OWED_FOR

    def command(self, audience: str) -> list[str]:
        return call_command(self.claude, self.session, audience, chat_only=not self.aloud)

    def adopt(self, old: "CallClaude"):
        """Take over from `old` in the middle of a call (another voice was chosen)."""
        self.people, self.alone_with, self.few = set(old.people), old.alone_with, dict(old.few)
        self.interests = dict(old.interests)
        self.lines_from, self.topics = old.lines_from.copy(), list(old.topics)
        self.posted_topic, self.asked_before = old.posted_topic, list(old.asked_before)
        self.recent.extend(old.recent)
        self.new = list(old.new)  # said just before, and not looked at yet
        if self.recent or self.people:
            self.preface = self.so_far()

    def so_far(self) -> str:
        """The call up to now, for a session that knows nothing of it."""
        topic = [f"[The latest topic in the group's chat: {self.posted_topic}]"] if self.posted_topic else []
        here = [f"[In the call now: {', '.join(sorted(self.people))}.]"] if self.people else []
        interests = [f"{name}: {self.interests[name]}." for name in sorted(self.people) if name in self.interests]
        if interests:
            here.append(f"[Their interests, as background: {' '.join(interests)}]")
        return "\n".join([FRESH, *self.recent, *topic, *here])

    def hear_room(self, text: str, at: float | None = None):
        if text.startswith(EARLIER_CHAT):  # what people typed tells nothing of who is there
            super().hear_room(text, at)
            return
        before = self.people
        people = PEOPLE.match(text)
        if people:
            names = [n for n in re.split(r",\s*|\s+and\s+", people.group(1).strip().rstrip(".")) if n]
            self.people = set(names)
        elif text.startswith(ALONE):
            self.people = set()
        for names, what in CAME_OR_WENT.findall(text):
            names = {n for n in re.split(r",\s*|\s+and\s+", names.strip()) if n}
            self.people = self.people | names if what == "joined" else self.people - names
        self.alone_with = len(self.people) == 1
        self.joined |= dict.fromkeys(self.people - before, self.clock() if at is None else at)
        listed = INTERESTS.search(text)
        if listed:
            for name in self.people:
                theirs = re.search(rf"(?:^|\. ){re.escape(name)}: (.*?)(?=\. [^.:]+: |$)", listed.group(1))
                if theirs:
                    self.interests[name] = theirs.group(1)
                # "Travel [Travelling, Trips]" is one interest.
                count = len(re.sub(r"\s*\[[^\]]*\]", "", theirs.group(1)).split(", ")) if theirs else 0
                if 0 < count <= FEW_INTERESTS:
                    self.few[name] = count
        if self.alone_with and SPEAKING_NOTE.fullmatch(text):
            return  # no news one-to-one, and the call says it for any noise
        super().hear_room(text, at)

    def sending(self, batch, transcript):
        call_events.add("look", lines=[l.start for l in batch], input=transcript)

    def on_dropped(self):
        """They're still talking to it: what they say next is still for it,
        though the reply was never heard (else a long pause left it silent)."""
        self.last_said = self.clock()
        call_log.write("call", f"{CALL_BOT} (thinking)", f"left out, the talk moved on: {self.withheld}")
        call_events.add("left out", text=self.withheld)

    def hear(self, lines):
        # A bare "yeah" counts when it answers what it said in the silence.
        if self.broke_silence or any(not only_filler(l.text) for l in lines):
            self.nudged = self.broke_silence = False
            self.joined = {}  # not a silent room: they come into the talk
        # A "yeah" before its line was over isn't an answer.
        if any(not only_filler(l.text) or not self.unplayed and l.end >= self.quiet_from for l in lines):
            self.spoke_last = False
        for line in lines:
            # Called while it was speaking, they know it's there: no "Yes, I'm here".
            if self.called(line) and (line.speaker == CHAT or line.start >= self.quiet_from):
                self.owed_from, self.owed_in_chat = line.end, line.speaker == CHAT
            if line.speaker != CHAT:
                self.lately.append((line.end, line.name, line.text))
                self.last_spoken = self.clock()
                if line.end > self.quiet_from:
                    self.answers.append(line)
        self.lines_from.update(l.name.removesuffix(" (typed)") for l in lines if l.name)
        super().hear(lines)

    def said_nothing(self):
        """What sounded like someone talking had no words in it."""
        self.heard_nothing = True
        self.wake.set()

    def step(self):
        # 2026-12-23 00:32: a noise held back "Hi Josh, I'm doing well", for good.
        if self.heard_nothing and self.dropped and self.withheld and not self.talking():
            with self.lock:
                stands = not any(not only_filler(l.text) for l in self.new)
                if stands:
                    text, self.withheld, self.dropped = self.withheld, None, False
            if stands:
                self.owed_from = None
                self.speak(text)
        if self.behind():
            return  # a moment: a look now would answer what was said before it
        super().step()

    def interests_tip(self) -> str:
        """For the note on a silence: someone here to suggest more interests to."""
        for name, count in self.few.items():
            if name in self.people and self.lines_from[name] >= HEARD_FROM:
                return (f" If it was clear: {name} has only {count} interest{'s' if count > 1 else ''} on their "
                        "Convose profile. Kindly suggest adding more, and say why: then they can find "
                        "better conversations here, with people who share their interests.")
        return ""

    def speak(self, text):
        aloud = self.last_said
        super().speak(text)
        if self.answering_chat:  # posted, so read; aloud, it's heard once it plays
            # Else what someone is saying aloud right now would count as said before it.
            self.last_said, self.chat_said = aloud, self.last_said
            self.recent.append(f"{bot_name.called(YOU_SAID)} {text}")
        else:  # from now, not once it plays: on a busy Mac that can take 5 s
            self.spoke_last = self.unplayed = True

    def newcomers(self) -> list[str]:
        """Who joined a silent room and hasn't been welcomed."""
        names = self.joined.keys() & self.people
        return sorted(names if self.people == {OWNER} else names - {OWNER})

    def played(self, seconds=0.0, text=""):
        """Its latest reply, `seconds` long, has started playing in the call. That, not when it
        was ready, is when it went out: it can wait seconds for a quiet moment,
        and what was said meanwhile isn't an answer to it."""
        self.last_said = self.clock()
        self.quiet_from = self.last_said + seconds
        self.broke_silence = self.nudged
        self.answers = []
        self.spoke_last, self.unplayed = True, False
        if text:
            self.recent.append(f"{bot_name.called(YOU_SAID)} {text}")
        self.heard_line = text
        if "?" in text:
            self.asked_before = [*self.asked_before, text][-3:]
        self.tell_topic()

    def tell_topic(self):
        """Pass on the topic its line opened, once people hear that line. Its
        words are spoken before the look is done, so either can come first."""
        topic = self.topic
        if topic is None or topic[0] != self.heard_line:
            return
        self.topic = None
        self.post_topic(topic[1])

    def post_topic(self, topic):
        if topic.lower() != (self.posted_topic or "").lower():
            self.posted_topic = topic
            self.on_topic(topic)

    def stopped_speaking(self):
        """Its line was cut short, so it's no longer speaking."""
        self.quiet_from = min(self.quiet_from, self.clock())

    def interrupted(self, at: float):
        """Its line was stopped for what someone said from `at`: that is
        answered now, knowing the line wasn't heard to its end."""
        self.quiet_from = min(self.quiet_from, at)
        with self.lock:
            self.last_said = at if self.last_said is None else min(self.last_said, at)
        self.hear_room(INTERRUPTED)

    def still_speaking(self) -> bool:
        """Speaking, or only just done: a reply to what was said over it would
        play straight after its line. What's typed is answered in the chat."""
        return (self.clock() < self.quiet_from + AFTER_ITS_OWN
                and all(l.start < self.quiet_from and l.speaker != CHAT for l in self.new))

    def unheard(self, at: float):
        """Its latest reply was withdrawn before anyone heard it, for a line
        begun at `at`: that line is still to be answered, with what came before."""
        with self.lock:
            self.last_said = at if self.last_said is None else min(self.last_said, at)
            self.spoke_last = self.unplayed = False
            self.dropped = True

    def some_topics(self) -> str:
        """The next few topics for a debate, for a fresh session: none comes
        twice before all have been given."""
        if len(self.topics) < TOPICS_GIVEN:
            self.topics = random.sample(TOPICS, len(TOPICS))
        given, self.topics = self.topics[:TOPICS_GIVEN], self.topics[TOPICS_GIVEN:]
        return ("[Note from Transcriber: topics to argue about, for when a new one is needed. Not now, "
                "unless it is. " + " / ".join(given) + "]")

    def lull_wait(self):
        if self.owes():
            return QUESTION_WAIT
        return LULL_ALONE if self.alone_with else LULL

    def is_due(self) -> bool:
        """Not for what was said before its last reply went out, unless by
        name: that was the rest of what it just answered ("…TV series?" then
        "Why do you think that is?") and a second reply to it is the same
        answer again. It goes along with the next look."""
        self.lull, self.welcome, self.finished = False, (), None
        if self.still_speaking():
            return False
        if self.new and self.talking() and all(l.speaker == CHAT for l in self.new) and (
                self.clock() - self.new[0].start < CHAT_WAITS):
            return False  # a look takes a second or two: the voice may need the next one
        newcomers = self.newcomers()
        if self.audience() == "Users" and newcomers and not self.talking() and self.clock() - max(
                self.speech_at(), self.quiet_from, *(self.joined[n] for n in newcomers)) >= (
                LULL_ALONE if self.looks or self.last_said else FIRST_HELLO):
            self.welcome, self.joined, self.nudged = newcomers, {}, True
            return True
        if self.audience() == "Users" and self.people and self.last_heard and not self.talking():
            quiet = self.clock() - max(self.last_heard, self.speech_at(), self.last_asked or 0.0, self.quiet_from)
            if quiet >= QUESTION_WAIT and self.new and self.new[-1].text.rstrip().endswith("?"):
                return True
            # 2026-12-23 17:12: a finished answer, in pieces, waited 14 s. Typing doesn't put it off.
            if (not self.nudged and not self.spoke_last and self.answering() and self.clock() - max(
                    self.last_spoken, self.speech_at(), self.quiet_from) >= ANSWERED):
                self.finished, self.lull, self.nudged = self.answering(), True, True
                return True
            if (quiet >= self.lull_wait() and not self.nudged and not self.spoke_last
                    and (self.owes() or not self.playing())):
                self.lull = self.nudged = True
                return True
        if self.last_said is not None and not any(
                l.start >= self.last_said or self.called(l) for l in self.new):
            return False
        return super().is_due()

    def outdated(self, batch) -> bool:
        """Also when someone has started talking again, or said more while
        it was made: a reply now would land after they've said more ("Go
        ahead, Josh" once he'd gone on), and replies would pile up."""
        if self.answering_chat:
            return False  # in the chat it interrupts nobody
        with self.lock:
            if any(self.called(l) for l in self.new if l.speaker != CHAT):
                return True  # someone else has asked it something since: that one is answered
        if self.dropped:
            return False  # never twice in a row: someone who keeps talking still gets answered
        if self.talking():
            return True
        # The reply before this one started playing while this was made: this
        # one would play straight after it.
        if self.last_said is not None and self.last_said > self.asked_at and not any(
                l.start >= self.last_said or self.called(l) for l in batch):
            return True
        # More was said while it was made ("what would you" … "recommend me
        # something"): only an answer to the latest is wanted, made with it.
        with self.lock:
            # Typing holds back nothing said aloud.
            return any(not only_filler(l.text) for l in self.new if l.speaker != CHAT)

    def ask(self, batch, addressed=False, room=()):
        # A new audience gets a new session: nothing carries over to them.
        if self.last_audience is not None and self.audience() != self.last_audience:
            self.session = self.last_audience = None
            self.looks = 0
        elif self.looks >= FRESH_AFTER:
            self.session, self.looks = None, 0
            close = getattr(self.run, "close", None)
            if close is not None:
                close()
            self.preface = self.so_far()
        if self.lull:
            self.lull = False  # a look after a dropped reply starts without is_due()
            now = self.clock()
            if self.finished:
                room = [*room, Line(ROOM, now, now, f"{self.finished} has finished answering you, and it's your "
                                    "turn: speak now. Take all they said since your last line together. "
                                    "If you can't tell what they meant, ask them.")]
            else:
                room = [*room, Line(ROOM, now, now, f"Nobody has said anything for {self.lull_wait()} seconds. "
                                    "They have stopped, so speak now. If the last thing said was "
                                    "unclear or unfinished, ask them what they meant." + self.interests_tip())]
            self.finished = None
        elif self.aloud and len(self.answers) > 1 and self.answering() and any(l.speaker != CHAT for l in batch):
            now = self.clock()
            so_far = " ".join(l.text for l in self.answers if l.name)
            room = [*room, Line(ROOM, now, now, f"{self.answering()}'s answer to you so far, its pieces put together: "
                                f"\"{so_far}\" If it's a whole answer now, reply to it. If its end "
                                f"stops mid-sentence, reply {NOTHING}.")]
        if self.welcome:
            now = self.clock()
            who, self.welcome = " and ".join(self.welcome), ()
            room = [*room, Line(ROOM, now, now, f"{who} has just joined, and nobody is talking. Speak now: say "
                                "hello by name and ask how they are, nothing more. No topic until they reply.")]
        if batch and self.asked_before and self.audience() == "Users":
            now = self.clock()
            room = [*room, Line(ROOM, now, now, "You have asked this already, so don't ask or mention it again, in "
                                "these or other words, unless they talk about it: "
                                + " / ".join(f'"{q}"' for q in self.asked_before))]
        spoken = any(l.speaker != CHAT and not only_filler(l.text) for l in batch)
        if self.aloud and spoken and self.posted_topic and self.audience() == "Users":
            now = self.clock()
            room = [*room, Line(ROOM, now, now, f"Topic in the group's chat: \"{self.posted_topic}\" If you say "
                                "something, end with \"topic\": that one, word for word, while they are still on it or "
                                "only on a side remark; otherwise the question they are on now, in easy words. If you say "
                                f"nothing: {NOTHING}, or only \"topic\" if they have settled on another one.")]
        typed_waits = spoken and any(l.speaker == CHAT for l in self.new)  # for the next look
        if self.owes() and not (typed_waits and self.owed_in_chat):
            now = self.clock()
            room = [*room, Line(ROOM, now, now, "Someone spoke to you and is still waiting: answer now, even if "
                                f"only with \"Yes, I'm here.\" Reply {NOTHING} only if their latest line "
                                "clearly stops mid-sentence.")]
        # Typed to it, even if the talk went on since: that is answered in the chat.
        self.answering_chat = (bool(batch) and not spoken and max(batch, key=lambda l: l.start).speaker == CHAT
                               or any(l.speaker == CHAT and self.called(l) for l in batch)
                               or self.owes() and self.owed_in_chat and not typed_waits)
        if self.aloud and self.looks == 0 and self.audience() == "Users":
            self.preface = "\n".join(filter(None, [self.some_topics(), self.preface]))
        self.looks += 1
        self.recent.extend(format_line(l) for l in sorted(batch, key=lambda l: l.start))
        self.heard_nothing = False
        started = self.asked_at = self.clock()
        look = super().ask(batch, False, room)
        if look and look.write:  # also when its line is held back: writing interrupts nobody
            self.on_write(look.write)
            self.recent.append(f"{bot_name.called(YOU_WROTE)} {' '.join(look.write.split())}")  # so it isn't written again
        if look and look.gif:
            self.on_gif(look.gif)
        elif look and look.react and not self.playing() and self.clock() - self.reacted_at >= REACT_EVERY:
            self.reacted_at = self.clock()
            self.on_react(look.react)
        if look and look.draw:
            self.on_draw(look.draw)
        if look and look.game:
            # Claude's quick model adds "answer_by" unasked now and then.
            self.on_game(look.game, look.theme, look.answer_by if any(BY.search(l.text) for l in batch) else None,
                         look.play, "\n".join(format_line(l) for l in sorted(batch, key=lambda l: l.start)[-6:]),
                         **({"rounds": look.rounds} if look.rounds else {}))
        made = look and (look.write or look.gif or look.draw or look.game)
        if made or look and look.say and not self.withheld:
            self.owed_from = None
        if look and look.topic and not self.aloud:
            if spoken:
                self.post_topic(look.topic)
        elif look and look.say and look.topic and not self.answering_chat:  # there it's in writing already
            self.topic = (look.say, look.topic)
            self.tell_topic()
        elif look and look.topic and not look.say and spoken and self.audience() == "Users":
            self.post_topic(look.topic)  # the people moved on to it themselves
        if look and look.say and "interests" in look.say:  # told: once each
            self.few = {name: count for name, count in self.few.items() if name not in look.say}
        # Every look in the call log, so a silence or a reply can be traced.
        call_log.write("call", f"{CALL_BOT} (thinking)",
                       f"looked at {len(batch)} line(s) in {self.clock() - started:.1f}s: "
                       + (f"say {look.say!r}" if look and look.say else "nothing to say"))
        if not (made or look and (look.say or look.topic and not self.aloud)):
            call_events.add("silent", aloud=self.aloud)
        return Look(look.say, None, None, None, None) if look and look.say else None


class ChatClaude(CallClaude):
    """The voice bot's other half while ElevenLabs does the talking: it hears the call and
    writes in the group's chat. `say` is only used to answer what is typed."""

    aloud = False

    def hear(self, lines):
        super().hear(lines)
        if not self.owed_in_chat:
            self.owed_from = None  # said aloud: the voice answers

    def is_due(self) -> bool:
        """Silences and newcomers are the voice's."""
        if self.new and self.talking() and all(l.speaker == CHAT for l in self.new) and (
                self.clock() - self.new[0].start < CHAT_WAITS):
            return False
        return MeetingClaude.is_due(self)

    def outdated(self, batch) -> bool:
        return False  # writing interrupts nobody

    def speak(self, text):
        if self.answering_chat:
            super().speak(text)

    def played(self, seconds=0.0, text=""):
        """The voice has said `text`: what people say next may be an answer to it."""
        self.last_said = self.clock()
        self.recent.append(f"{bot_name.called(YOU_SAID)} {text}")
        # Not through CallClaude's: "Sam joined the call." may be its own words.
        MeetingClaude.hear_room(self, f'Your voice said aloud: "{text}"')
