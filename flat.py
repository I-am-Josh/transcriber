"""Flat buttons and menus, all one colour, that answer the pointer: hover, press, and back."""
import AppKit
import objc
import Quartz

BUTTON_RADIUS = 6
FADE = 0.15  # s a button takes to come back after a press
FILL = (0.25, 0.25, 0.28)
TEXT = (0.97, 0.97, 0.97)


class Flat:
    """What a flat button and the menu share: its fill lightens under the
    pointer and darkens while pressed."""

    @objc.python_method
    def set_fill(self, fill: tuple):
        self.fill, self.hovered, self.pressed = fill, False, False
        self.setWantsLayer_(True)
        self.layer().setCornerRadius_(BUTTON_RADIUS)
        self.addTrackingArea_(AppKit.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            ((0, 0), (0, 0)), AppKit.NSTrackingMouseEnteredAndExited | AppKit.NSTrackingActiveAlways
            | AppKit.NSTrackingInVisibleRect, self, None))
        self.paint()

    @objc.python_method
    def paint(self, fade=False):
        r, g, b = self.fill
        if self.pressed:
            r, g, b = (c * 0.7 for c in self.fill)
        elif self.hovered:
            r, g, b = (c + (1 - c) * 0.15 for c in self.fill)
        layer = self.layer()
        before = layer.backgroundColor()
        layer.removeAnimationForKey_("fade")
        layer.setBackgroundColor_(Quartz.CGColorCreateGenericRGB(r, g, b, 1))
        if fade:
            animation = Quartz.CABasicAnimation.animationWithKeyPath_("backgroundColor")
            animation.setFromValue_(before)
            animation.setDuration_(FADE)
            layer.addAnimation_forKey_(animation, "fade")

    @objc.python_method
    def under_pointer(self) -> bool:
        if self.window() is None:
            return False
        point = self.convertPoint_fromView_(self.window().mouseLocationOutsideOfEventStream(), None)
        return self.mouse_inRect_(point, self.visibleRect())

    @objc.python_method
    def press(self, down: bool):
        released = self.pressed and not down
        self.pressed = down
        if not down:
            self.hovered = self.under_pointer()  # exits can go missing while the mouse is held
        self.paint(fade=released)
        if down:
            Quartz.CATransaction.flush()  # shown even if the click's action redraws at once

    @objc.python_method
    def hover(self, over: bool):
        self.hovered = over
        self.paint()


class FlatCell(AppKit.NSButtonCell):
    def highlight_withFrame_inView_(self, down, frame, view):
        """Called on press and release, and on dragging off and back on."""
        objc.super(FlatCell, self).highlight_withFrame_inView_(down, frame, view)
        view.press(bool(down))


class FlatButton(AppKit.NSButton, Flat):
    @classmethod
    def cellClass(cls):
        return FlatCell

    def updateTrackingAreas(self):
        """Laid out: a new button under a still pointer gets no enter."""
        objc.super(FlatButton, self).updateTrackingAreas()
        self.hover(self.under_pointer())

    def mouseEntered_(self, event):
        self.hover(True)

    def mouseExited_(self, event):
        self.hover(False)

    def mouseDown_(self, event):
        objc.super(FlatButton, self).mouseDown_(event)  # returns on release
        self.press(False)


class FlatMenu(AppKit.NSPopUpButton, Flat):
    def updateTrackingAreas(self):
        objc.super(FlatMenu, self).updateTrackingAreas()
        self.hover(self.under_pointer())

    def mouseEntered_(self, event):
        self.hover(True)

    def mouseExited_(self, event):
        self.hover(False)

    def mouseDown_(self, event):
        self.press(True)
        objc.super(FlatMenu, self).mouseDown_(event)  # returns when the menu closes
        self.press(False)


def flat_button(title: str, target, action: str, size: float) -> FlatButton:
    button = FlatButton.buttonWithTitle_target_action_(title, target, action)
    button.setBordered_(False)
    button.set_fill(FILL)
    button.setAttributedTitle_(AppKit.NSAttributedString.alloc().initWithString_attributes_(title, {
        AppKit.NSFontAttributeName: AppKit.NSFont.systemFontOfSize_weight_(size, AppKit.NSFontWeightSemibold),
        AppKit.NSForegroundColorAttributeName: AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(*TEXT, 1),
    }))
    return button
