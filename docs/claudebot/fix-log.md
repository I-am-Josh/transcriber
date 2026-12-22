# ClaudeBot fix log

One row per fix: what was wrong (the feedback), what was done, how to test it
without. Add a row whenever ClaudeBot is fixed; mark rows *removed*, don't
delete them. Feedback before 2026-12-18 is reconstructed from commit messages,
code comments and design docs, not from Josh's or Eapen's own words.

| Id | Feedback behind it | Fix (commit) | Experiment | Status |
|----|--------------------|--------------|------------|--------|
| F01 | Its name is misheard, so it didn't wake | Spellings in `meeting_claude.NAME` (d40b090, 8eba746) | offline, per spelling | kept |
| F02 | On speakers the other side was written twice | `meeting.is_echo` (1d67181, 33a71b9) | offline | kept |
| F03 | "Okay." replies vanished as echo | `ECHO_MIN_WORDS` (33a71b9) | offline | kept |
| F04 | Its own voice came back as "Them" | `meeting.is_claude_voice` (0314ddb) | offline | kept |
| F05 | A chatty reply lost everything but "say" | `_object_in` (53f12b1) | offline | kept |
| F06 | Broken JSON was read aloud | `_salvaged` (c1b456c) | offline | kept |
| F07 | File paths sound bad read out | `meeting_voice.speakable` | offline | kept |
| F08 | Replies went to the chat unheard | `CLAUDE_GATE` (web 8c5f095) | web self-check | kept |
| F09 | Same as F08 | 15 s deadline (web 8c5f095) | web self-check | kept |
| F10 | "Yeah" cut it off; people heard half a line | `yieldOnsetMs` 700 (web, give-way rule) | web self-check | kept |
| F11 | "Responding twice to one thing" (2026-12-22 call) | A reply counts as said when it plays, not when it is ready: `CallClaude.played` | offline, `test_what_is_said_while_a_reply_waits_to_play…` | kept |
| F12 | Stale replies played, or carried on, after Josh had said more (2026-12-22 call) | Real words take a waiting or paused reply back: `CallBot.withdraw`; the tab holds it 2 s for that (`verdictMs`, `resumeQuietMs`) | offline, `test_a_reply_still_waiting_is_withdrawn…` | kept |
| F13 | "Whenever there's a space in the voice, it should instantly fill it" (2026-12-22); Kokoro's own "Hmm" sounded robotic | Quiet recorded sounds from the tab, cut as the reply starts (convose-web `claudeFiller.js`) | live: `__bot.tune({fillerGain: 0})` turns them off | kept |
| F14 | "It is hearing things that I'm not saying" (2026-12-22): noises transcribed as "Yeah.", "Mm-hmm." | A line needs 0.25 s of speech (Silero) before it is transcribed: `CallBot.next_utterance`, `LineSpeech` | offline: noises 0 of 212 kept, real short words 144 of 144 | kept |
| F15 | "It's a good thing." answered while Josh was silent (2026-12-22 20:11): people near his mic | A line is left out when the call showed nobody speaking around it, unless it has ClaudeBot's name: `CallBot.background`, `/hear?speaking=` | unit tests only; not yet in a call | trying |
| F16 | "You mentioned German and juggling": they were only on his profile | `CALL_PROMPT` says nobody said the interests in the call | 6 of 6 replies to the same lines no longer say "mentioned" | kept |
| F17 | "Awesome." said over its line was skipped as its own voice (2026-12-22 20:20) | Only words it was saying at that moment are its own voice: `CallBot.own_voice`; "awesome" and "perfect" alone need no reply | replay of all calls: 51 of 52 skipped lines now heard, 4 would get a reply | trying |
| F18 | "It took too long… I didn't know if it heard me" (2026-12-22 21:07): "Lord Bot" wasn't its name, so the question waited 7 s for the 45 s look | `NAME` takes "…, <word> bot?"; a question unanswered for 2 s starts a look (`QUESTION_WAIT`); its name gets a hum at once (`Voice.hum`, convose-web `takeHum`) | unit tests; not yet in a call | trying |
| F19 | "A little bit too silent" with users, but should let people talk to each other | One look per 8 s silence (`LULL`), Users only; `USERS_PROMPT`: same thread first, then a new topic | Haiku: 8 of 8 silences revived on topic, 4 of 4 PASS while people talked | trying |
| F20 | "…will read it. Sarah, want to…" ran together | 0.75 s gap before it turns to someone (`TURN_GAP`), was 0.38 s | measured in the audio | kept |
| F21 | "I don't see any English corrections" (2026-12-22 21:41): the prompt was too wary, lines with an unsure speaker were left out | `corrections.PROMPT` no longer lets small mistakes pass; unsure lines count, without a name; all go in the group's chat | same call's lines: 7 corrections, was 0 | trying |
| F22 | Jamal's unclear line was passed over, then a new topic (2026-12-22 21:43) | Claude is told who said each line; it asks to repeat what made no sense (`CALL_PROMPT`, the `LULL` note) | Haiku: 5 of 6 asked Jamal, 3 of 3 PASS while people talked | trying |
| F23 | "Claude seems to think no one is talking even though someone is" (2026-12-22 21:54): 13 of 21 silence notes were false | Silence counts from the last speech Silero heard (`speech_at`), not the last line written down; the note goes with one look only | unit tests; not yet in a call | trying |
| F24 | Which user is talking? (2026-12-22): 66 of 186 lines sent to Claude had no name | The tab sends the names shown speaking with each 1/4 s of audio (`/hear?speaking=`), silences included; the room's notes left those out | unit tests; not yet in a call | trying |
| F25 | "Go on, I'm listening" said over someone still talking (2026-12-22 22:27) | The rule to say "Go on." to a half-finished line is gone: it stays quiet, and asks only after a silence | the same moment replayed with the real model; not yet in a call | trying |
| F26 | 10 s before it answered one person (2026-12-22 22:28): it chose silence in 1 s, then waited out the 8 s rule | Alone with one person, a silence is 3 s (`LULL_ALONE`) | unit tests, replay with the real model; not yet in a call | trying |
| F27 | 33 s of silence after a "Yeah." to its own question (2026-12-22 22:30) | A bare "yeah" didn't count as anyone talking, so its one try per silence stayed used up; it now counts when it answers what it said in the silence | unit test; not yet in a call | trying |
| F28 | "Italy and Morocco they are not bordering one another" was corrected, though it's fine in speech (2026-12-22) | The prompt corrects only what a teacher would clearly mark wrong, with that line as an example | replay: 0 of 5 (was 5 of 5), as many corrections as before over 160 other lines; not yet in a call | trying |
| F29 | "It rushes between them, even though there's a comma" (2026-12-22): 0 to 60 ms of quiet at a comma | 0.18 s more put in at each comma, found by Kokoro's own word times (`with_comma_gaps`) | measured on 7 lines, every word still transcribed; not yet in a call | trying |
| F30 | A native speaker's level came out B2 (2026-12-22) | Five aspects judged apart and averaged, evidence quoted first, speaking speed given, Opus for this one ask | replay of 13 people: the native speaker C1 or C2 in 4 of 5 calls (the fifth had another's lines in it), learners unmoved; not yet in a call | trying |
| F31 | Fine colloquial English still corrected: "suggest us some conversation topic" (2026-12-22 23:31) | Only what no native speaker would ever say; Claude checks each against that and those that fail are dropped. No level on a mistake any more | replay: 0 of 7 fine sentences, all 6 real mistakes, 16 corrections in 240 lines; not yet in a call | trying |
| F32 | F30 not enough: a native speaker was B2 again (2026-12-22 23:31) | It is asked outright whether this could be a native speaker (then C2), and one odd phrase proves nothing; a failed try is repeated | 19 stretches of a native speaker: 18 C2 (7 before), learners unmoved; not yet in a call | trying |
| F33 | "Taking ages to respond" (2026-12-22 23:55): called "Cloud", then "Hello?", it chose silence 3 times, 21 s. The looks themselves took 0.6 to 1.2 s | With users, plain "Claude" where a name is called counts, and "Hello?" after it; whoever called is owed an answer: each look says so until it speaks, and it looks again after 2 s of quiet | replay of those two moments: answered 8 of 8 (was 2 of 8); not yet in a call | trying |
| F34 | "Somebody was speaking with ClaudeBot in the chat, but it didn't respond" (2026-12-23 00:08) | Its reply was left out because two others were talking aloud. A typed question is now always answered in the chat, and aloud too only if nobody is talking; "clayd" counts as its name | unit tests; not yet in a call | trying |
| F35 | "No response from this just now?" (2026-12-23 00:32): its reply was held back for a noise from the mic, then lost | When what held it back turns out to have no words (`said_nothing`), the reply is said after all; such sounds are now in the events as "no words" | unit tests; not yet in a call | trying |
| F36 | The first 20 s of a call it didn't know who was there, so answers came late | The tab counted as connected only after its first long poll (20 s); now also once call audio gets through. "Claudot", "Claude Potter" count as its name | unit tests; not yet in a call | trying |
| F37 | "It's taking a long time to respond… I've got music playing" (2026-12-23 00:33): two replies were thrown away after 10 s of waiting for quiet, and lines ended late | Sung music passes the speech check. Speech over 12 dB quieter than that person usually talks no longer counts (`Loudness`, one level per person) | lyrics behind four voices: counted as talk 95-100 % of the time before, 0 % after at 15 dB or more below; not yet in a call | trying |
| F38 | A name in capitals was spelled out (2026-12-23) | Kokoro reads unknown words in capitals as letters. Four letters or more are now said as a word (`speakable`); up to three may be initials | the voice's own sounds, before and after | trying |
| F39 | Speech in another language counted towards someone's English level (2026-12-23) | Parakeet writes it down as English that makes no sense. The judge now names those lines; they're left out, and with too little English left it waits for more | real model on the call's lines | trying |
| F40 | A level from 60 words is rough (2026-12-23) | Judged once more at 120 words, from all of them; it posts whether the level stands or changed | unit tests; real model: one caller C2 at 60 words, B2 at 120 and 518 | trying |
| F41 | Music still held replies back, and its words were written down as the person's (2026-12-23 01:45) | F37's limit was too wide for singing that swells: 8 dB, not 12. Each line's loudness is now in the events | singing at -12 dB: 5 % passes, 27 % before; not yet in a call | trying |
| F42 | It answered "how we can improve Claudot", said to someone else by name (2026-12-23 01:57) | Any mention of its name counted as calling it, and it was told to answer now. Now only when it's spoken to, and not within 15 s of another person's name (`to_another`) | unit tests, real model | trying |
| F43 | A level counted "have uh conversation" as a missing article (2026-12-23) | Parakeet writes "a" as "uh"; the judge is told. The level itself hardly moved: about 60 words of short requests can't show more | real model, 8 callers | trying |
| F44 | An answer in the chat was read out too, which sounded odd (2026-12-23 02:06) | What's typed is answered in writing only | unit tests | trying |
| F45 | Two replies one straight after the other (2026-12-23 02:04): the second was made while the first was playing | No look till its own line is done and people had 1.5 s to react; called while speaking, it isn't told to say it's there | unit tests | trying |
| F46 | It kept drawing Josh in and passed over the others (2026-12-23) | With one guest and Josh it handed questions "on to the others", that is Josh, as an example in the prompt did. With Users, Josh is now left out while anyone else is there, unless Josh speaks to it | real model on 11 of those moments: Josh drawn in 9 before, 2 after | trying |
| P01 | It jumped to a new topic mid-debate | "Stay on the current thread" (3eb4527) | `self_check.py prompts` | kept |
| P02 | It said it couldn't make changes | "How you make changes" (d5f33eb) | `self_check.py prompts` | kept |
| S01 | Safety: only Josh starts tasks | addressed-and-"Me" check (a528f93) | never removed | keep |
| S02 | Safety: its edits mustn't mix with others' | `claudebot_guard.py`, hook | never removed | keep |

S rows protect other people's work: the self-check reports on them but never
proposes removing them.
