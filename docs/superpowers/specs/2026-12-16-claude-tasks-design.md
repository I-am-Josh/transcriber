# Claude tasks: hold Ctrl+Fn to hand a job to Claude

Date: 2026-12-16. Repo: `~/Desktop/transcriber`. Short design: approved by
Josh in conversation.

## Why

Josh loves hold-Fn dictation. To get Claude to do something he currently has
to open a terminal, start Claude and type. He wants to say the job from
anywhere, without switching apps, and check the results later in one place.
Later this may grow into a manager; not now.

Standing rule: **add complexity only when we see the need for it.**

## What it does

- **Fn released alone:** types the text, as today.
- **Fn released while Control is held:** the text goes to Claude as a task
  instead of being typed. Control may be pressed at any time while Fn is held;
  only the keys held at the moment Fn comes up count. The box at the bottom
  says "Sent to Claude".
- Each task runs **in the background** as `claude -p`,
  with **full access** (`bypassPermissions`). Several can run at once.
- As well as its card, each task opens **somewhere to watch it** (added
  2026-12-24): a Claude chat in Convose Terminal (since 2026-12-25), or if it can't,
  a Terminal window, thin and as tall as the screen. It only reads the
  task's log (`task_terminal.py`), so closing it doesn't stop the task. When the
  task is over, its conversation carries on there. Not for a request that only
  starts or stops a dev server (`only_a_server`).
- Convose is asked over a socket only this user can reach (`convose_app.py`;
  the app's side is `public/agentRequests.js` in convose-web). Never by faked
  key presses: they could land in a chat with a real person.
- A task starts in the project it names (`folder_for`), else `~/Desktop`.
- It never stops to ask questions: when something is unclear it picks the
  sensible option and says what it chose in its summary.
- **Claude tasks window** (like the meeting notes window): opens when the app
  opens, when its Dock icon is clicked, and from the menu bar. It lists tasks
  newest first:
  - running tasks: "Working…" plus what Josh said;
  - finished tasks to check: where it ran (folder, plus branch for a git
    repo), time, what it did in 1–3 lines, choices it made, what Josh said;
  - a **Done** button on each moves it into a **Checked** section below.
  - **Open** resumes that conversation in Terminal (`claude --resume <id>`),
    to reply or fix something.
- The list is saved to
  `~/Library/Application Support/Transcriber/claude-tasks.json`, only the
  short cards, never transcripts. Tasks still running when the app quits show
  as stopped on the next launch.

## Approaches

- **Inside Transcriber (chosen).** It already owns the Fn key, the speech
  model, the overlay, a window pattern and a background `claude -p` runner.
- A separate app: would fight Transcriber for Fn and load the model twice.
- Claude cloud sessions: can't touch files on the Mac.
- Visible terminal per task: rejected by Josh at first (a window pops up every
  time), then asked for on 2026-12-24, in addition to the dashboard, not
  instead of it. Later that day: in the Convose app when it is open; since 2026-12-25 in Convose Terminal.

## Decisions (Josh)

Background with a Convose chat or Terminal window to watch (2026-12-24), full access, several at once, cards with folder + branch, choices
in the summary, no "Esc to cancel" step (add later if needed).

## Builder's calls

- Claude reports the folder it worked in and its summary through
  `--json-schema`; the branch is read from git in that folder, not trusted
  from Claude.
- User plugins and MCP servers are not loaded (`--setting-sources
  project,local`, `--strict-mcp-config`): a headless task must not start a
  brainstorming conversation it can't have. Default model.
- In a git repo it commits its work (one commit per change) so it can be
  checked and undone; it pushes only when asked.
- Timeout 30 minutes. No guard against another Claude session in the same
  repo, and no limit on tasks at once, until one is needed.
