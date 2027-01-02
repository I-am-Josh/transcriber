# The voice bot: what it is for and where it is going

This is the voice bot's core brief. Read it before any change to how ClaudeBot
hears, decides to speak, thinks, talks or gives way in a call. When a decision
here changes, change this file in the same commit. (Set by Josh, 2026-12-18.)

## The goal

The voice bot is the main thing being built. It should hold a conversation the
way a person does: answer quickly, take turns well, not get stopped by noise,
and sound natural. That holds for two audiences, with one shared voice bot
underneath:

- **Josh**, while he works with it (planning, asking for changes, feedback).
- **Convose users**, talking with it in Convose calls.

Most of what makes it feel human is shared by both: hearing, turn-taking,
reply speed, the voice itself. Get that working well first; everything else
comes after.

## Self-fixing while talking

Josh wants ClaudeBot to fix itself while he talks to it through the voice bot:
he gives feedback out loud, and ClaudeBot turns it into changes to its own
code, without him stopping to use a terminal. Josh prefers a steady stream of
feedback and fast iteration over careful upfront specification: reversible code
changes get corrected by later feedback. Still ask first before anything hard
to undo (deleted data, something sent or published).

Each fix goes in `fix-log.md` with the feedback behind it, so the self-check
(`self-check-notes.md`, `self_check.py`) can later test whether it is still
needed.

## What "human" means here (what good looks like)

- **Reply gap:** people answer within about half a second of each other. Aim
  for speech starting well under a second after the other person finishes.
- **End of turn:** decide someone has finished from what they said and how,
  not only from a fixed silence timer. Don't jump in on a mid-sentence pause.
- **Being interrupted:** stop quickly when someone really talks over it. Don't
  stop for coughs, clicks, hum, background chatter, or a "yeah" / "mm-hmm".
- **Backchannels:** treat "yeah", "mm-hmm", "right" as listening, not as a turn
  to answer.
- **Short spoken replies:** one or two sentences; start speaking as soon as the
  first sentence is ready instead of waiting for the whole reply.
- **Never late:** a reply the talk has moved past is dropped, not delivered.
- **Heard:** what it says in the notes should also be heard in the call.

## Where it is today (measured 2026-12-18, Transcriber.log)

- Hearing: Transcriber on Josh's Mac transcribes (Parakeet) the Mac's mic and
  sound. The bot tab in the Convose call (convose-web-next `src/features/voice-bot`, branch feat/claude-voice-bot; ported 2026-12-23 from convose-web `src/bot`, no longer changed) plays the voice.
- Thinking: every reply runs the Claude Code CLI (`claude -p`). A look starts a
  median 3.6 s after speech ends (1 in 10 over 20 s) and takes a median 2 s more,
  so about 5 to 7 s of silence before it speaks.
- Voice: Kokoro on the Mac, fast (seconds of speech in well under a second).
- Giving way: the tab stops on any sound lasting 0.7 s and gives the line up
  after 3 s (`claudeYield.js`): noise and chatter cut it off.
- The call voice (`CallClaude`) is meant to hear only the call, not Josh's
  private notes; the split was left half-done (the tab doesn't send call audio
  to `/hear` yet).

## The usual way to get there

Voice-bot practice (Pipecat, LiveKit Agents) and what it would mean here:

- Speech detection (Silero VAD) instead of loudness, for giving way and for
  noticing speech.
- An end-of-turn model (Pipecat's Smart Turn) instead of a silence timer.
- Call Claude directly through the API with streaming (a fast model such as
  Haiku, prompt caching), not the CLI: the call voice needs no tools.
- Stream the reply sentence by sentence into the voice.

## Decisions

- **Where it runs (2026-12-18, Claude's call; Josh handed these over):** from
  Josh's Mac through the bot tab in the call, as now. It already reaches Convose
  users that way. Build each piece so it could later move to a server (the
  call ClaudeBot hears only the tab's audio and room notes, nothing Mac-only).
- **Thinking:** keep the Claude Code CLI (it runs on Josh's plan; there is no
  API key), but as one long-running session per call (`meeting_claude.Session`),
  started when ClaudeBot is invited. Measured: a reply's first words 0.7 to 1.1 s
  after the line arrives, against about 2 s when each look started the CLI.

- **Tokens (2026-12-18):** the call ClaudeBot runs Haiku with Convose users
  (small talk) and Sonnet with the team. Its session starts afresh every 40
  looks with only the last 30 lines, so a long call doesn't make every look
  bigger. Lasting goals live in this file, not in a session.

## Progress log

- 2026-12-18: the tab sends call audio to Transcriber (`/hear`), so the call
  ClaudeBot hears the call (convose-web 9eb8c6d7d); notes/call split finished.
- 2026-12-18: persistent session for the call ClaudeBot.
- 2026-12-23: levels checked against examiners, on the NICT JLE corpus (free
  transcripts of graded interviews with Japanese learners; its grades 1-9 are about
  A1 to 4, A2 at 5, B1 at 6-8, B2 and up at 9). From 120 words, 80 speakers: all
  within one level, about two in three exact, 10 of 10 native speakers C2. From 60
  words, 2 of 52 were two levels off. Beginners mostly come out A2, not A1. A longer
  description of A1 and B2 in the prompt changed nothing, so it was left out.
- 2026-12-23: a level comes with its reasons: the mark for each of the five aspects,
  one thing done well, and what held the (up to three) lowest marks down, from their
  own words, nothing private quoted.
- 2026-12-23: in the call it's called Claude now, easier to say; "ClaudeBot" still
  works. With Users plain "Claude" calls it when said to it. In Team calls and the
  meeting notes only "ClaudeBot" does: there "Claude" is often Claude Code, and the
  notes one can start changes to the code.
- 2026-12-23: music with singing behind someone passed as speech, so replies
  waited for a quiet that never came. Speech more than 12 dB below how loud
  that person usually talks no longer counts (since 2026-12-27 the tab tells: `usual-voice.ts`).
- 2026-12-18: gives way only for speech: Transcriber runs Silero VAD on the
  call audio and answers each /hear with the chance it was speech; the tab
  pauses only when it is both loud enough and speech (transcriber 85765fb,
  convose-web 7ee4cd008). A "yeah" still needs 0.7 s to stop it.
- 2026-12-18: the tab sends call audio from the start (it waited up to 20 s
  for its first /speech answer, so ClaudeBot was deaf at first).
- 2026-12-18: the Claude tasks window is the dashboard; ClaudeBot joins the
  call from its bar, for Users or Team, without meeting notes (`call_bot.py`).
- 2026-12-24: the Users button also has the tab create a new group, "English
  group", with one of the icons marked "keep" in convose-animations
  (`group_icon.py`), start its call and unmute. Once per click, not on a reload;
  Claude owns the group, so it can remove spammers there. Team opens none.
- 2026-12-24: asked to write something, it does so in the chat ("write" in its
  answer); its "Topic: …" posts are pinned, one per change of topic, in groups
  its account owns (only an owner can pin).
- 2026-12-24: with Users, once people have talked with each other for five
  minutes without needing it (`TalkingTogether` in `call_bot.py`), it posts a goodbye, leaves
  and opens a new group's call. A fresh Claude starts there, so nobody hears
  of the last call. The group it left is no longer moderated.
- 2026-12-25: sooner replies. The tab gets a line's first sentence as soon as it's
  made and the rest after it (a "more" item). Smart Turn (`TurnEnd` in
  `meeting_voice.py`) hears whether someone has finished: a line ends after 0.3 s
  of quiet if they surely have, 1.3 s if they stopped mid-sentence, else 0.7 s as
  before; in noise that is never quiet, still 0.8 s. Transcriber and voice are used
  once as someone joins, since the first use after a minute is slow, and the
  chirp before its first words goes 1.5 s after they join. Not yet heard live.
- 2026-12-25: Kokoro says a "?" like a "." (measured, both voices), so "Want to try
  it?" sounded like a statement. The prompt now asks for questions that are ones by
  their words ("Would you like to try it?"); "Want…?" that slips by is said "Do you want…?".
- 2026-12-25: someone who isn't really into an interest on their profile is encouraged
  to remove it and add real ones, in calls and in private. `faq.md` now has Josh's
  usual answers, from convose-web-next's `smart-replies.json` (without links and dates).
- Next: check it live in the Convose Team Private Group and log real reply gaps.
- 2026-12-18 evening: a reply is dropped when someone in the call has started
  talking again before it's spoken (it answered "um, my question is" with "Go
  ahead, Josh" after Josh carried on). A half-finished line put to it gets
  "Mm-hmm."; a reply to it that takes over 1.2 s gets a "Hmm." first (Josh's
  idea: fillers while it thinks). A bare "okay, great" no longer starts a reply.
- 2026-12-18 19:50 call: the "someone's talking again" drop fired on any addition
  ("That are mine.", "Yeah.") and the note after a drop said "don't repeat it",
  so it never answered "list my interests" and replied to the "Yeah." instead.
  The note now says to answer a still-open question again. Kokoro makes "Hmm" /
  "Mm" / "Mm-hmm" sound robotic: fillers are words now ("Let me think.", "Go
  on."), never once its reply has started, at most one per 15 s. Users prompt:
  lead one-to-one, connect people through shared interests in groups.
- 2026-12-18 20:13 call: silences of 15-75 s. A reply left out because of an
  "Mm." and then a PASS, after which "Are you there?" was outside the 30 s
  follow-up window. Now: left out only when someone has talked 1.5 s, the
  window reopens after a left-out reply, and one-to-one every line is for it.
  Kokoro's lone "hum" ends cleanly in the audio (checked); the glitch is how
  the model says the bare word, so fillers stay words.
- 2026-12-18 20:50 call: two replies back to back ("Let's play Twenty
  Questions… Ready?" then "Great, Josh, I'm thinking of…"). The call heard
  "Second." as the first ended, and Josh's mic heard nothing: its own voice
  coming back through his call tab's mic, which it answered (one-to-one, every
  line is for it). Now a line of 3 words or fewer starting while it plays, or
  within 1 s after, is left out ("Call (its own voice?)" in the call log).
- 2026-12-18: the notes missed the other side (Eapen) in a call while the
  call bot heard him. While ClaudeBot is in the call, the notes now take the
  other side from the call bot, named by who the call showed speaking most
  during the line ("Eapen:" instead of "Them:"). Josh's own are left out (Me
  has them), and this Mac's own Them audio is dropped meanwhile so nothing is
  written twice. The call log shows "Call (Eapen)".
- 2026-12-18: talked over, it paused and then carried on with a stale line
  ("Sorry… check your volume" after Josh said it was his volume), then played
  the queued next one. The tab gave up a line only after 3 s of talk in one
  pause, and short bursts never added up. Now 1.5 s (convose-web
  claudeYield abandonTalkMs). Pauses, carry-ons and cut-offs go in the call
  log, and a line given up is marked "(cut off)" in the notes.
- 2026-12-18 (McDonald's): noise kept the call's line open for 20 s and the
  tab waiting for a quiet that never came. Lines now end when Silero hears no
  speech for 0.8 s, and the tab's gate waits for quiet in speech, not level.
  It also answered one question twice: "…TV series?" then "Why do you think
  that is?" said while the answer was made. Lines said before its reply went
  out no longer start a look (unless by name, or the reply was cut off). Each
  look and dropped reply is in the call log as "Covo (thinking)".
  Still open: people's voices around the caller cut it off ("This is six").
- 2026-12-18, simplifying: removed the "Let me think" filler (it raced the
  real reply, which comes in ~1 s) and the forced re-answer after a cut-off
  (it fought the tab's "don't repeat" note). Replies are capped at 25 words:
  the long ones got talked over. Next, in a fresh session: a slim Claude-mode
  path in the tab (player + yield + one quiet wait), dropping the old
  ElevenLabs gate, stale budget and chat posting.
- 2026-12-18: ClaudeBot has its own slim path in the tab (convose-web
  src/bot/claudeRuntime.js + claudeTurn.js): a line waits for 0.8 s without
  speech, plays, gives way when talked over, and is dropped (never posted to
  chat) if it can't start within 10 s. runtime.js is the ElevenLabs bot only.
- 2026-12-19: first call on the slim path. Every line was cut off ~5 s in:
  its own voice came back from Josh's speakers (whole sentences, heard as
  his), and the tab gave way to it. The tab now compares the call's loudness
  with what it played (best delay up to 700 ms, 2.5 s window, correlation
  ≥ 0.75 = echo) and doesn't give way to its echo (convose-web claudeEcho.js).
- 2026-12-22 call: two replies back to back. "Sorry about that" was ready at
  17:53:01 but played at :05; what Josh said in between counted as an answer to
  it and got its own reply, played straight after. A reply now counts as said
  when it starts playing. Reply gaps were about 4 to 8 s
  (speech making took 1.2 and 3.4 s, normally under 0.6 s): cause still open.
- 2026-12-22: every call now gets a report (`call_events.py`): read it first.
- 2026-12-22: compared with LiveKit Agents and Pipecat (source read) and the
  docs of Vapi, Retell, OpenAI and ElevenLabs. Taken from LiveKit: a reply
  that is waiting or paused is held when someone speaks, taken back if it was
  words (they get one answer to all of it), and carries on after 2 s if not.
  Already alike: speech detection, giving way, a kept session. Not taken:
  speaking on the first sentence (replies are 25 words at most, so it saves
  about 0.3 s), guessing a reply early (unused guesses would stay in the
  session). Next, if the reports still show slow replies: Smart Turn (runs
  here in about 50 ms) in place of part of the 0.8 s end-of-line wait, and
  telling Claude which part of a cut-off reply was heard.
- 2026-12-22 18:08 call, first with the new rules: 23 replies, middle wait
  2.5 s, longest 3.7 s, no doubles, one stale (it was cut off).
- 2026-12-22: fillers are back, differently: ElevenLabs recordings (Will for
  Puck, Lauren for Heart) the tab plays quietly 0.35 s after someone stops,
  one-to-one only, cut the moment the reply starts. No "yes": it would answer
  a question it hasn't thought about.
- 2026-12-22: the dashboard's Claude voice log shows what is sent to Claude.
- 2026-12-22 19:55 call: Josh silent for a minute, thirteen lines "heard".
  Lines were cut by loudness alone and Parakeet makes a word of any noise, as
  sure of itself (0.8 to 0.9) as of real ones. Lines without 0.25 s of speech
  are now left out before transcribing. One-to-one, Claude is no longer told
  "Josh is speaking right now": the call says it for any noise. Still open:
  other people talking near the caller are real speech, and get through.
- 2026-12-22 20:10 call: 56 noises ignored, but "It's a good thing." from
  someone near Josh was answered. The tab now says with the audio whether the
  call shows anyone speaking, and lines said while it shows nobody are left
  out ("background" in the call's events). Watch for real lines from quiet
  speakers landing there: the call's speaking indicator goes by level.
- 2026-12-22 20:17 call: "Awesome." said over its line was skipped as its own
  voice: any 3 words or fewer were, even from before the line began. Now only
  words it is saying at that moment are. So its own voice misheard as another
  word ("Second." for "Ready?", 2026-12-18) can get through again.
- 2026-12-22 20:28 call (40 min, 2 to 5 people): Claude took 0.9 s (median) and
  made its voice in 0.6 s; the long waits were for a look to start, up to 45 s
  when it wasn't named. A silence never started one. See F18 to F20. Who is in
  the call was only read from the first list, so one-to-one stayed on after
  others joined; now joins and leaves count.
- 2026-12-22: English corrections (`corrections.py`), for everyone in the call,
  as Josh asked: every 20 s its own Claude (Sonnet) checks the new lines, and
  each mistake goes to the speaker as a private Convose message ("B1 mistake",
  the mistake, the correction). After 400 words from someone, their level is
  posted once in the group's chat. "Stop correcting me" ends both for that
  person. Only lines where the call showed almost only them speaking count. The
  tab sends private messages the way a wave from a profile goes; the backend
  refuses them from guests (`signup_required`), so the bot must be signed up.
  Known weak spots: misheard words can look like mistakes, and levels come out
  a bit low (the transcript loses fluency).
- 2026-12-22, later: corrections go in the group's chat, with the speaker's
  name when it's sure, not in private messages (Josh: so everyone sees them,
  "for now"). `Voice.message` and the tab's side of it are kept for that.
- 2026-12-22: ClaudeBot reads the group's chat (tab `setChat` → `/chat` →
  `CallBot.hear_chat`). What someone types is a line of theirs in the same
  talk, "Sam (typed)"; there plain "Claude" is name enough. The answer to
  something typed is only posted, never spoken. It is also told what corrections and
  levels were posted, so people can ask about them. Private chats aren't read.
- 2026-12-22 22:27 call: "Go on, I'm listening" talked over someone, so a
  half-finished line now gets silence, and a question only once they stop. With
  one person that is after 3 s of quiet, not 8. See F25 and F26.
- 2026-12-22, later still: the level is posted after 60 words, not 400: Josh
  wants a rough one soon, and it came out the same for 7 of 8 people.
- 2026-12-22 23:20 call: levels are judged on the CEFR's five aspects of speech,
  averaged, as in arXiv 2507.10200. Weak spots: accent isn't heard, only words
  and speed; lines wrongly given to someone count for them. See F29 and F30.
- 2026-12-22 23:28 call: someone with 3 interests or fewer on their profile,
  heard from 3 times, is told once in a silence why to add more (Josh's idea).
  Corrections show the name, the mistake and the correction, without a level.
- 2026-12-22 23:45 call: a faster model to answer first was considered and not
  built: a look took about 1 s; what felt slow was looks that chose silence
  though someone had called it. See F33 (`called`, `owes`).
- 2026-12-24: it keeps the group free of spam and abuse by itself
  (`moderation.py`, an experiment Josh watches): its own Claude (Sonnet) judges
  each typed message at once and what's said every 15 s; ads out of the blue are
  removed, abuse gets one warning first. The tab removes people with the group's
  block, never owners or staff. Decisions and reasons are in the voice log and
  the call's report. Design: convose-web-next
  `docs/superpowers/specs/2026-12-24-voice-bot-moderation-design.md`.
- 2026-12-24, later: it answers private 1:1 messages (`direct.py`), in a call or
  not, while ClaudeBot is switched on and its tab is open. The tab sends the
  chat's last 20 messages to `/direct` and gets the reply as the answer. Only
  messages from after the tab opened; text only. Kept simple on purpose (Josh:
  adjust by the problems we see).
- 2026-12-24, later still: it reads voice messages by their transcript, private
  and in the group's chat, marked "(voice message)". One without a transcript
  gets no reply (in private and other groups' chats it does since 2026-12-28). In moderation it counts as speech: a warning always comes first.
- 2026-12-25: one bot in two parts. ElevenLabs talks by default, since its turn-taking,
  pronunciation and voice are far better than what we built; Claude hears the same call and does
  all that's written or done (`ChatClaude` in `meeting_claude.py`: it never speaks and starts no
  look for silences or newcomers). Puck and Heart, where Claude does both, stay in the menu. The
  two may differ a little; each is told what the other said or posted. The tab does the ElevenLabs
  side (convose-web-next's `eleven-labs.ts`) while the answers to `/hear` and `/log` say `"elevenLabs": true`.
  Moderation warnings are only written now, never spoken; one counts after 20 s for someone talking.
  To people in the call its name is Claude, whichever voice is chosen, and "Claude" said to it now
  calls it in Team calls too ("Covo", its name for a few hours, still works). The tab tells
  ElevenLabs its name as each conversation opens (its dashboard prompt said Covo till 2026-12-26). In
  Transcriber the choices go by what runs them: ElevenLabs, Puck, Heart.
- 2026-12-25, evening: the bot's account is an admin now, and a level given in the call is
  also set on the person's profile (Josh): the rating of their English interest, A1 and A2 1
  point, B1 2, B2 3, C1 4, C2 5. At the first level (60 words), and again at the second (120
  words in all) if the points changed. The tab does it through the admin API
  (convose-web-next's `bot-level.ts`), which adds English if they don't list it and locks the
  level: they can't change it themselves after that.
- 2026-12-25, later: with ElevenLabs talking there is no chirp or hum: Josh took them for the
  old voice. "Auto create and join groups" in the window turns off both the group it opens when
  put in for Users and moving on after 5 minutes (`Voice.auto_groups`). Whatever changes in the
  voice bot goes for Users and Team alike (Josh); only what they're about differs: talk of the
  code, and new public groups, which stay off for Team because anyone can join them.
- 2026-12-25, night: private chats get the same corrections (❌ ✅, a message each, before the reply)
  and the same level at 60 and 120 of their words, also set on their profile (Josh). Typed and
  voice messages both count (`private_english.py`). The replying Claude no longer corrects by
  itself. What was said till the second level is kept in Application Support's
  `private-english.json`, so a restart judges nobody anew; "stop correcting me" lasts until
  "correct me". The level is a second request from the tab, as it takes too long for a reply.
  Level messages are about 16% shorter, in easier words (Josh), in the group too.
- Same night, messages left unanswered: a missed call right after a voice message hid it, and the
  phone app adds a transcript only after sending, which the tab didn't notice. Calls are now
  skipped, a transcript is waited for (up to about 80 s), and messages from the last week (24
  hours until 2026-12-31, when Josh saw day-old ones left unread) are answered when the bot is switched on.
- 2026-12-25, later that night: levels came far too late (Josh), and mostly not for want of words. A
  line counted only when one person was surely its speaker, by who the call showed speaking, and a
  noisy mic is shown all the time: 65 of one caller's 1178 words counted, none of another's 625. The tab
  now sends how loud each person's own sound is with the audio (`levels` on `/hear`), and who spoke
  goes by that; warnings still need one person shown alone. The first level comes at 40 words, not
  60 (`LEVEL_WORDS` says how well that does), in private chats too, and is judged at once in a
  thread of its own instead of at the next 15 s check. Judging itself takes about 4 s; Sonnet
  saves only 1 s and was less accurate, so it stays Opus.
- 2026-12-26, 02:58 call: called by name four times, ElevenLabs played nothing, and the log couldn't
  say why. The voice log and the report now show what it heard as it took someone to have finished,
  each turn it skipped, and each reply never played, with whose sound kept it waiting. Read these at
  the next miss. "Heard" lines need `user_transcript` among the agent's client events in its dashboard.
- 2026-12-26: the call report judges ElevenLabs too: who spoke to it and got no answer in 10 s, and why as
  far as the log tells, slow answers, replies nobody heard, lost connections. Before, it showed "0 problems"
  whatever happened. Only lines with its name count, or a question when there's one other person. In
  four of last night's calls it was spoken to 56 times and answered 33. Puck and Heart, and the 24 fixes in
  `fix-log.md` that only they use, stay until ElevenLabs answers reliably.
- 2026-12-26, 19:21 call: spoken to 19 times, ElevenLabs answered 6. Either its answer waited for 3 s of quiet
  and was dropped, as a noisy mic is shown speaking all the time, or it heard "Hey, Claude." and sent nothing
  (it chose to skip its turn, see the next entry). Now, when it's spoken to (its name; any question with one other person; "are you there?"
  soon after its name: `eleven-labs-called.ts` in the tab), its answer goes out at once, and it is asked again
  after 1.5 s without one, twice at most. Fake calls with computer voices: 15 of 15 answered in quiet (8 of 10
  before), but 4 of 10 with a TV behind (0 of 5 before), as it then can't tell when someone has finished. That
  TV was harsher than a real call: it skipped the noise suppression Convose runs on every mic by default. So
  no second filter in the tab (Josh: it could cut quiet voices); in this call ElevenLabs had the words right.
- 2026-12-26, 22:28 call: it ignored "what do you think are my biggest weak points here?", said without its name
  right after it had answered the same person. ElevenLabs heard it and chose to skip its turn: whenever nothing
  comes, `[skip_turn_wait_elapsed]` follows once the room is quiet. Now the first thing said after it answered
  someone counts as said to it, if that's a question with "you" and nobody else's name. Asking again works:
  once in this call, and 14 of 14 times in replays of it as text. Tried and left out: asking "was that for you?"
  after any question (it butted in on people), and leaving noisy mics out of the "is speaking" notes (no change).
- 2026-12-26, later: ElevenLabs' own records show it used its `skip_turn` tool at every silence looked at (19:40,
  22:28), out of habit after many skips in a row. Its prompt still called it Covo, and the tool had no
  description. Both now say when it may skip, and that it answers when any part of what it heard calls it
  (Claude). Replays of real moments, before and after: tonight's lines for it 75 of 90, then 43 of 45; messy ones from
  the night before 7 of 25, then 19 of 25 (two of those were used as examples in the prompt). With lines not for it
  it's as quiet as before, but it says more when people only talk about it. Changing only the name did nothing.
  Its skips are in the voice log now (`agent_tool_response` is on). To test a prompt: ElevenLabs' `run-tests` with
  `agent_config_override`, from real transcripts (at most 200 entries), before touching the live agent.
- 2026-12-27, 00:50 call: people behind Josh were written down as him, held Claude's replies back, and were
  judged as his English. Convose's leveling turns up whoever is left once someone goes quiet. Now the tab tells
  each person from people behind them by how loud they usually are (`usual-voice.ts`), for ElevenLabs, the wait
  for quiet and Transcriber (`behind` on `/hear`); `Loudness` here, which judged the mix, is gone. The leveling
  itself is changed on the branch `fix/leveling-background-voices` of convose-web-next, not released.
  Not solved: through Convose's real sound chain in a browser (real meeting recordings, people 15 dB behind),
  their own words all pass, but so do 96-100 % of the words behind them, and 24-64 % with the new leveling. Fake
  calls on that sound: 0 of 9 questions answered before, 1 with the tab's rule, 2 with both. Simulating only the
  leveling looked far better (7 of 9), as it left out the rest of the chain. Look at its compressor next.
- 2026-12-27, 01:18 call: 16 s without an answer to a follow-up question, as "that's" counted as naming someone
  called S, so ElevenLabs wasn't asked again. 4 of that call's 52 lines were hit by it; fixed in the tab.
- 2026-12-27: anyone can ask not to be corrected, or to be again, said or typed, in any words (Josh). Claude
  judges each line about it (`WISH_PROMPT`) and says in the chat what it did. It lasts for that call (Josh).
  Before, it matched words: it never caught a real request (Fareed,
  2026-12-23), and its one match silenced S, who had just said they like corrections. Private chats still
  match words.
- 2026-12-27, 04:25 call: Josh asked Claude something and ElevenLabs called him Nikhil, then zul too. It hears one
  mixed sound and only knew "Josh, Nikhil and zul are speaking", as the call shows noisy mics too. The tab now
  tells it the one person whose own sound is loudest over two seconds (`who-talks.ts`, log line "ElevenLabs
  told: ..."). Real meetings with a mic each: right person 93 % of the time, 84 % with one noisy mic. Four fake
  calls each way: Josh got the wrong name 4 of 4 before, 0 of 4 after. Transcriber's names go by the same
  sound, soft voices included.
- 2026-12-27: difficult words and phrases (C1, C2) said in the call, by anyone or by the voice, are explained in
  the group's chat ("📖 immersive: ..."), a user's idea (`definitions.py`). Its own Claude, so no reply waits
  for it. Two 40-minute calls gave 8 each; two of about 10 minutes gave 1 and none. Once a word per call.
- 2026-12-27: mistakes and difficult words are looked for every 10 seconds, not 15 (Josh). People waited 11
  seconds for a correction, half of the time. On one real call 10 found as many as 15 did (42 and 41), with a
  quarter more requests.
- 2026-12-27: people can invite Claude to their group's call (Josh): they send it the group's link in a private
  message (`bot-invite.ts` in the tab; what it says is `INVITES` in `direct.py`). It joins once that call is on
  and it has been alone in its own for 10 s; asked without a link, it asks for the link. A private group's owner
  has to invite it first. How calls are joined is going to change (Josh), so it uses the app's own join step and
  keeps the rest in that one file. Tried for real in the private group: in the call about 10 seconds after it began.
  Leaving another call for it is only covered by tests.
- 2026-12-27: a private message that landed just before Claude's reply to the one before it was never answered (0.2 s,
  seen while trying the invites). Fixed in `bot-direct.ts`.
- 2026-12-27, 05:45 call, the first with `who-talks.ts`: the voice named someone in 20 replies, one wrong. zulqarna
  asked, and before it answered 5 s later a "Hmm" and noise from others were announced as "is speaking right now",
  so it said Tooshar. Left as it is, see below.
- 2026-12-27: people's first level was often wrong (Josh). 18 of 46 changed at the second look, and all six
  callers first called C2 dropped to B2 or B1. The first level now comes at 80 words, not 40, and the second at
  160, not 120, in private chats too (`LEVEL_WORDS` has the numbers).
- 2026-12-27, 06:35 call: Mohammed left after 5 s, and ElevenLabs welcomed them three times after being told so.
  Replayed with the call's last minutes it did that in 18 of 36 tries, as it had welcomed others just before;
  plainer notes still gave 1 to 9 of 14. A replay with only the last 2 minutes showed nothing: use long ones. Now
  who joins a conversation is mentioned after 8 s, or once they talk; in a silent call at once, as before.
- 2026-12-27: whoever calls Claude in a private chat gets a message with the link of the call it's in (Josh), as it
  rings: the app writes "Missed call" only after a minute. With no public call on, it asks for their group's link.
- 2026-12-27: tried against wrong names, and left out: sending ElevenLabs Transcriber's lines ("zulqarna said: ...").
  In three calls 4 of 75 replies with a name had the wrong one, two of them though it had been told right. Asked "what is
  my name?" at 26 real moments it knew 92 of 104 times as it is, 93 with every line named, 88 with only those
  that differ from who is shown; at 20 moments, 91 of 100 as it is, 91 with only the lines said to it, 84 with no one else announced
  till it answers. It fixes the zulqarna moment and breaks others: 33 of 125 lines came after ElevenLabs had heard
  the words, and then it takes the name before.
- 2026-12-27: it sees pictures (Josh), in private chats and groups' chats: `pictures.py` fetches the last 3 of a
  chat for `direct.py`. In the call's chat Transcriber writes down what a picture shows, and both Claudes there get
  that as text.
- 2026-12-27: it answers in the chats of the groups it's in without being in their call (Josh): `bot-group-chat.ts`
  asks when it's named, replied to, or someone writes within 3 messages and 3 minutes of its own; `GROUP_PROMPT`
  decides whether it was meant. Seen while trying it: a group's first message opens its chat in the tab, and from
  then on new ones come only to that chat, not to the chat list, so it watches both.
- 2026-12-27: ElevenLabs heard "Hey Claude" as "Hey, Claire". Its list of words to listen for still had "Covo"; now
  it's "Claude" (on their dashboard). Spoken by 12 computer voices: 43 of 47 right before, 46 of 47 after.
- 2026-12-27: tried recognising each person by voice (CAM++ model, 29 MB, 14 ms per second of sound), and left out. On
  single clips it's good: from 1.5 s it catches 99 % of people behind someone and keeps 98 % of their own words. Run
  as in a call, on the leveled sound of the same 12 recordings, it isn't: with half of the long talk behind someone
  stopped, 3-5 % of their own turns were mostly lost; with next to none lost, over 80 % of that talk still came
  through. It has to hear a voice for a second first, and people take turns faster than that. For names it could
  fix few: in 2 of the 4 wrong ones ElevenLabs had been told the right person. Convose's leveling is the place to fix it.
- 2026-12-28: whoever calls Claude in a private chat while it's in no call gets a group opened for them, and its link
  (Josh was told "I can't take calls here, and I'm not in one now": "Auto create and join groups" was off). That
  switch doesn't stop this one. The tab asks `/direct` with `called`, Transcriber hands it a group as for **Users**,
  and Claude answers once it's in the call. The app counts a private call that rings as being in a call: `groupCallOf`
  in `bot-group.ts` leaves those out. Tried with a real ringing call: the link came 6 s after it began to ring.
- 2026-12-28: it sent someone its thoughts ("The last message is just "Okay" … PASS"; 2 of 278 replies). A reply now
  goes between `<message>` and `</message>` and only that is sent; without the marks it's asked once more, then nothing.
- 2026-12-28: voice messages without a transcript were never answered (Josh). The tab sends their address,
  `voice_notes.py` fetches the sound and the worker writes it down like a line of the call, after the call's own lines.
  A minute takes under 2 s. When it hears no words it says so, and how to turn on audio to text (`faq.md`).
- 2026-12-28: a link that "opens no group" was a breakout group made two minutes before, not a full page: the tab asks
  the server about a link and opens no chat for it. It now says what may be the matter. The tab does keep three
  places free on its page (Josh), by minimizing the chats quiet for longest: `keep-room.ts`.
- 2026-12-29: practising English with someone in a private chat, it said "I'm a teacher" and "I'm from Egypt" (Josh). Asked
  plainly it always said it's an AI; in an exercise it took the question as role-play. `WHO` in `direct.py`, for private and
  group chats, now says what it tells about itself is true there too. That chat replayed: made up 10 of 12 before, 0 of 12 after.
- 2026-12-30: "verbosity" was explained 15 s after its line (Josh: slow); half of 64 words took over 10 s. Claude needs
  about 2 s, the rest was mostly waiting for the next check. `definitions.py` now looks at each line as soon as it's
  written down, with the 4 before it. 15 minutes of that call replayed: 2-3 s, 92 requests instead of 59, and 12 words
  explained instead of 5, so look out for too many. Corrections still wait up to 10 s.
- 2026-12-30: ElevenLabs was connected from the moment the voice bot was switched on, and again after each call, and an open
  conversation costs credits by the minute (Josh asked): an hour with nobody there cost 48,000. The tab now connects when the
  first person is in the call, and hangs up 30 s after the last one left (`eleven-labs.ts`). The log says "Voice bot on",
  not "New call". Not yet seen in a real call: look there for how soon it hears the first person.
- 2027-01-01: it sends GIFs and drawings and runs a GIF game in the call's chat (Josh). Claude's answer only says
  what is wanted (`gif`, `draw`, `game`); `gifs.py`, `drawings.py` and `gif_game.py` do it, so its talk never waits.
  Rounds and score are plain code. The game's 217 GIFs (`game_gifs.json`) were each looked at by Claude and by eye:
  live search gave a bald man for "turtle". The tab tells ElevenLabs only that a GIF was sent, not of what.
- 2027-01-01, 01:35 call: the GIF game's first five games with people went well. M. kept calling answers out, which didn't
  count, and Josh asked for famous actors. Now what's said counts too, and `game_themes.py` finds GIFs for any theme:
  Claude names 14 answers and looks at each one's GIFs. 38 of 42 found for three themes, all clear. Spoken answers come 1-2 s
  after typed ones, as they're written down once the line ends.
- 2027-01-01: Josh wants no fixed list of games. `game_host.py`: a Claude of its own (Sonnet, about 1-2 s a turn) leads any game in the
  chat with writing, GIFs and drawings. While one is on it gets all that's typed and said, and the chat half gets nothing but what it passes
  on. First right answers and the score are plain code. Tried with made-up players: 20 questions, drawings to guess, emoji films, captions, a
  typed-only quiz, a word chain. It can't speak, so with ElevenLabs the voice only says "Game on, watch the chat!".
- 2027-01-01, flashcards (`flashcards.py`): kept by the person's id, which the tab sends (`/direct` with `person`, and `people` for a call), as two
  people can share a name. Mistakes from calls before that were only stored by name, so they aren't used. Moves to the backend when Covo is hosted.
- 2027-01-01 (Josh): its face on camera is off unless "Show expressions on camera" is ticked in the window (`Voice.face`, told to the tab with each
  `/hear` and `/log` answer, so it also counts mid-call). The buttons say "Start voice bot", as it isn't always in a call then. Asked who built it, it
  says "Josh, the founder of Convose", and who wants to reach Josh gets the profile link in the chat (`bot_name.py`, and ElevenLabs' own prompt). Asked who
  made Convose, it names both cofounders, Josh and Eapen. ElevenLabs skips its turn easily here: worded as "the link is coming in the chat" it
  skipped 10-30% of the time, as the plain answer "You can write to Josh on Convose, I'll put the link in the chat" 0 of 50. Try 25 times or more.
- 2027-01-03 (Josh): it is to get people talking with each other, not with it. Of 680 people who came and stayed 15 s in its calls, it had
  welcomed 182 by name, hardly anyone in a busy room. The tab (`newcomers.ts` there) now reminds ElevenLabs at a pause of who it missed, tells it to
  pass a newcomer's answer on to someone else (as a note just before its turn 14 of 14 tries, in its prompt 2 of 8), and in a silence names someone
  with the same interest, once. `recaps.py`: who left after 3 minutes and 30 words gets one private message a day at most: up to 3 of their mistakes and someone
  to say hi to. That one is put together without Claude. Not yet seen in a real call.
- 2027-01-03 (Josh): several messages for every answer were too much. In groups it's always one; privately mostly one, a second when there are two things to say.
  A Help tile that explained the call to one person was built and taken out the same day: asking it in the group's chat is enough (Josh).
