"""The window's voice bot log: what Claude hears in the call, as it hears it.

Fed by call_events, so it shows what really went to Claude, not the meeting
notes: Josh's words here come through the Convose call, transcribed apart from
his microphone. Dim: heard, or skipped, or what became of a reply. White: the
text sent to Claude, word for word. Yellow: what the bot said, also where the
call so far is sent to it again.

Main thread only.
"""
import re
from datetime import datetime

import AppKit
import Quartz

import call_events
from jump import JumpButton

PAD = 18
EMPTY = "What Claude hears, and what the voice bot says and writes, shows here once it's on."
FATES = {"too late": "Not played: it was too late", "replaced": "Not played: a newer reply took its place"}


def entry(event: dict) -> tuple[str, str] | None:
    """How an event shows: (style, text), or None for one that doesn't."""
    kind, text = event["kind"], event.get("text", "")
    if kind == "start":
        return "sent", f"Voice bot on, {datetime.fromtimestamp(event['at']):%d %b %H:%M}"
    if kind == "voice":
        return "sent", text
    if kind == "heard":
        if event.get("own"):
            return "dim", f"Skipped, may be its own voice: {text}"
        return "dim", f"Heard {event.get('name') or 'someone'}: {text}"
    if kind == "chat":
        return "dim", f"{event['name']} typed: {text}"
    if kind == "background":
        return "dim", f"Ignored, the call showed nobody speaking: {text}"
    if kind == "noise":
        return "dim", "Ignored a noise, no speech in it"
    if kind == "look" and event.get("input"):
        return "sent", f"Sent to Claude:\n{event['input']}"
    if kind == "silent":
        if not event.get("aloud", True):
            return "dim", "Claude wrote nothing in the chat (ElevenLabs does the talking)"
        return "dim", "Claude chose to say nothing"
    if kind == "said":
        return "claude", f"Claude: {text}"
    if kind == "message":
        return "claude", f"Message to {event['to']}:\n{text}"
    if kind == "direct":
        return "claude", f"{event['name']} wrote privately: {text}\nReply: {event['reply'] or '(none)'}"
    if kind == "group":
        return ("claude" if event["reply"] else "dim",
                f"{event.get('sender') or 'Someone'} wrote in {event['name']}: {text}\nReply: {event['reply'] or '(none)'}")
    if kind == "moderated":
        what = {"leave": "Left alone", "warn": "Warning"}.get(event["action"], "Removing")
        return ("dim" if event["action"] == "leave" else "claude",
                f"{what}: {event.get('name') or 'someone'} ({event['reason']}): {text}")
    if kind == "post":
        return "claude", f"Message to the group chat:\n{text}"
    if kind == "left out":
        return "dim", f"Left out, they had said more: {text}"
    if kind == "withdrawn":
        return "dim", "Reply taken back, they said more"
    if kind == "tab":
        if text.startswith("[bot] filler: "):
            return "dim", f"Filler sound: {text[len('[bot] filler: '):]}"
        if text.startswith(call_events.ELEVENLABS):
            return "claude", f"ElevenLabs: {text[len(call_events.ELEVENLABS):]}"
        if "giving the line up" in text:
            return "dim", "Stopped, someone talked over it"
        if text.startswith(("[bot] message not sent", "[bot] removed ", "[bot] not removed", "[bot] English level ", "[bot] not pinned", "[bot] opened a group", "[bot] left the call", "[bot] joined the call", "[bot] couldn't ",
                            "[bot] group not opened", "[bot] no sound yet", *call_events.ELEVENLABS_SILENT)):
            said = text[len("[bot] "):]
            return "dim", said[0].upper() + said[1:]
        found = re.match(r"\[bot\] line \d+ (too late|replaced)", text)
        if found:
            return "dim", FATES[found[1]]
    return None


class VoiceLog:
    def __init__(self, pane, bottom_space: float = 0):
        """Fills `pane`, an NSView; `bottom_space` pt stay clear at its bottom."""
        pane.setWantsLayer_(True)
        pane.layer().setBackgroundColor_(Quartz.CGColorCreateGenericGray(0.08, 1))
        scroll = self.scroll = AppKit.NSTextView.scrollableTextView()
        scroll.setDrawsBackground_(False)
        scroll.setTranslatesAutoresizingMaskIntoConstraints_(False)
        text = self.text = scroll.documentView()
        text.setEditable_(False)
        text.setUsesFindBar_(True)  # Cmd+F
        text.setIncrementalSearchingEnabled_(True)
        text.setDrawsBackground_(False)
        text.setTextContainerInset_((PAD, PAD))
        pane.addSubview_(scroll)
        for constraint in (
            scroll.topAnchor().constraintEqualToAnchor_(pane.topAnchor()),
            scroll.leadingAnchor().constraintEqualToAnchor_(pane.leadingAnchor()),
            scroll.trailingAnchor().constraintEqualToAnchor_(pane.trailingAnchor()),
            scroll.bottomAnchor().constraintEqualToAnchor_constant_(pane.bottomAnchor(), -bottom_space),
        ):
            constraint.setActive_(True)
        self.jump = JumpButton(scroll, self.to_end)
        paragraph = AppKit.NSMutableParagraphStyle.alloc().init()
        paragraph.setParagraphSpacing_(6)
        white = AppKit.NSColor.whiteColor()
        self.styles = {
            style: {
                AppKit.NSFontAttributeName: AppKit.NSFont.monospacedDigitSystemFontOfSize_weight_(
                    size, AppKit.NSFontWeightRegular),
                AppKit.NSForegroundColorAttributeName: color,
                AppKit.NSParagraphStyleAttributeName: paragraph,
            }
            for style, size, color in (("dim", 13, white.colorWithAlphaComponent_(0.5)), ("sent", 15, white),
                                       ("claude", 15, AppKit.NSColor.systemYellowColor()))
        }
        self.empty = True
        self.write("dim", EMPTY)

    def write(self, style: str, text: str) -> None:
        for line in text.split("\n"):
            own = style == "sent" and line.startswith("Claude (you")
            self.text.textStorage().appendAttributedString_(
                AppKit.NSAttributedString.alloc().initWithString_attributes_(
                    line + "\n", self.styles["claude" if own else style]))

    def add(self, event: dict) -> None:
        """Show an event; the view follows only while it's at the bottom."""
        shown = entry(event)
        if shown is None:
            return
        following = self.at_bottom()
        if self.empty:
            self.empty = False
            self.text.setString_("")
        style, text = shown
        self.write(style, f"[{datetime.fromtimestamp(event['at']):%H:%M:%S}] {text}")
        if following:
            self.to_end()

    def at_bottom(self) -> bool:
        self.text.layoutManager().ensureLayoutForTextContainer_(self.text.textContainer())
        return self.jump.at_bottom()

    def to_end(self) -> None:
        self.text.scrollRangeToVisible_((self.text.textStorage().length(), 0))
