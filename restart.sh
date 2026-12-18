#!/bin/sh
# Quit Transcriber and open it again, to pick up Python changes.
# Running meeting notes are dropped without asking (the call log keeps their lines).
touch "$HOME/.transcriber-restarting"  # drop running notes, keep the dev server (dictate.py)
osascript -e 'tell application "Transcriber" to quit' >/dev/null 2>&1
for _ in $(seq 1 120); do
    pgrep -f "Transcriber.app/Contents/MacOS/Transcriber" >/dev/null || break
    sleep 1
done
if pgrep -f "Transcriber.app/Contents/MacOS/Transcriber" >/dev/null; then
    echo "Transcriber is still open (a question waiting?)"; exit 1
fi
open -a Transcriber && echo "Transcriber restarted"
