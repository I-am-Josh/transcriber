"""The button over a transcript that goes to its newest line. It shows only
while you're scrolled up; at the bottom, new lines are followed by themselves.

Main thread only.
"""
from typing import Callable

import AppKit

from flat import flat_button

TITLE = "↓ Jump to bottom"
TIP = "Goes to the newest line, and follows new ones as they come"
FOLLOW_SLACK = 20  # pt from the end that still counts as "at the bottom"
GAP = 18  # pt from the transcript's bottom right corner
WIDTH, HEIGHT = 150, 34


class JumpDelegate(AppKit.NSObject):
    def clicked_(self, sender):
        self.owner.on_jump()

    def moved_(self, notification):
        self.owner.update()


class JumpButton:
    def __init__(self, scroll, on_jump: Callable[[], None]):
        """Over `scroll`, a scroll view already in its pane. `on_jump` goes to the end."""
        self.scroll, self.on_jump = scroll, on_jump
        self.delegate = JumpDelegate.alloc().init()
        self.delegate.owner = self
        button = self.button = flat_button(TITLE, self.delegate, "clicked:", 13)
        button.setToolTip_(TIP)
        button.setTranslatesAutoresizingMaskIntoConstraints_(False)
        scroll.superview().addSubview_positioned_relativeTo_(button, AppKit.NSWindowAbove, scroll)
        for constraint in (
            button.widthAnchor().constraintEqualToConstant_(WIDTH),
            button.heightAnchor().constraintEqualToConstant_(HEIGHT),
            button.trailingAnchor().constraintEqualToAnchor_constant_(scroll.trailingAnchor(), -GAP),
            button.bottomAnchor().constraintEqualToAnchor_constant_(scroll.bottomAnchor(), -GAP),
        ):
            constraint.setActive_(True)
        # Scrolled or resized, or the text grew.
        clip, text = scroll.contentView(), scroll.documentView()
        clip.setPostsBoundsChangedNotifications_(True)
        clip.setPostsFrameChangedNotifications_(True)
        text.setPostsFrameChangedNotifications_(True)
        for name, view in ((AppKit.NSViewBoundsDidChangeNotification, clip),
                           (AppKit.NSViewFrameDidChangeNotification, clip),
                           (AppKit.NSViewFrameDidChangeNotification, text)):
            AppKit.NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(
                self.delegate, "moved:", name, view)
        self.update()

    def at_bottom(self) -> bool:
        """By the text as laid out so far."""
        visible = self.scroll.contentView().documentVisibleRect()
        return AppKit.NSMaxY(visible) >= self.scroll.documentView().frame().size.height - FOLLOW_SLACK

    def update(self) -> None:
        self.button.setHidden_(self.at_bottom())
