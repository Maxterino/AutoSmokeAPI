"""Things that open on top of the window: tooltips, info pop-ups and dropdowns."""
from __future__ import annotations

import time
import tkinter as tk
from typing import Callable

import customtkinter as ctk

from theme import COLOR_CARD_HOVER, COLOR_TEXT_DIM, FONT_FAMILY

ICON_FONT = "Segoe MDL2 Assets"  # part of Windows 10 and 11
ICON_INFO = "\uE946"
ICON_SEARCH = "\uE721"
ICON_CLEAR = "\uE711"
ICON_DOWNLOAD = "\uE896"
ICON_SETTINGS = "\uE713"


class Popup:
    """A borderless window that fades in and out."""

    _FRAME_MS = 16
    _STEP = _FRAME_MS / 200  # 200 ms each way

    def __init__(self, owner, build: Callable[[tk.Toplevel], None]):
        self.owner = owner
        self.window: tk.Toplevel | None = None
        self.alpha = 0.0
        self._build = build
        self._direction = 1
        self._after_id: str | None = None

    @property
    def is_open(self) -> bool:
        return self.window is not None and self._direction > 0

    def open(self, left: int, top: int, *, above: int | None = None):
        """Show it at a screen position, moved if needed to stay inside the app
        window's width. `above` is where its bottom goes if there is no room below.
        """
        if self.window is None:
            root = self.owner.winfo_toplevel()
            self.window = window = tk.Toplevel(self.owner)
            window.withdraw()
            window.overrideredirect(True)
            window.attributes("-alpha", 0.0)
            self._build(window)
            window.update_idletasks()
            width, height = window.winfo_reqwidth(), window.winfo_reqheight()
            left = max(root.winfo_rootx() + 8, min(left, root.winfo_rootx() + root.winfo_width() - width - 8))
            if above is not None and top + height > root.winfo_vrooty() + root.winfo_vrootheight():
                top = above - height
            window.geometry(f"+{left}+{top}")
            if root.winfo_viewable():
                window.transient(root)  # keeps it above the app window
            window.deiconify()
        self._fade(1)

    def close(self, _event=None):
        if self.is_open:
            self._fade(-1)

    def _fade(self, direction: int):
        self._direction = direction
        if self._after_id is None:
            self._step()

    def _step(self):
        self._after_id = None
        if self.window is None or not self.window.winfo_exists():
            self.window, self.alpha = None, 0.0
            return
        self.alpha = max(0.0, min(1.0, self.alpha + self._direction * self._STEP))
        self.window.attributes("-alpha", self.alpha)
        if self._direction < 0 and self.alpha == 0:
            self.window.destroy()
            self.window = None
        elif self.alpha != (1 if self._direction > 0 else 0):
            self._after_id = self.owner.after(self._FRAME_MS, self._step)


def text_popup(owner, text: str | Callable[[], str], wraplength: int = 280) -> Popup:
    def build(window: tk.Toplevel):
        scale = ctk.ScalingTracker.get_widget_scaling(owner)
        window.configure(bg="#2A332C")
        inner = tk.Frame(window, bg="#1F2A22", padx=10, pady=8)
        inner.pack(padx=1, pady=1)
        tk.Label(
            inner, text=text if isinstance(text, str) else text(), bg="#1F2A22", fg="#FFFFFF", font=(FONT_FAMILY, 10),
            wraplength=round(wraplength * scale), justify="left",
        ).pack()
    return Popup(owner, build)


class Tooltip:
    """A short explanation that appears while the mouse rests on a widget.

    With `position`, it belongs to just a part of the widget: the owner calls
    schedule() and hide(), and `position()` says where on the screen it goes.
    """

    def __init__(
        self, widget, text: str | Callable[[], str], delay_ms: int = 500, wraplength: int = 280,
        position: Callable[[], tuple[int, int]] | None = None,
    ):
        self.widget = widget
        self.delay_ms = delay_ms
        self._position = position or self._below_widget
        self._popup = text_popup(widget, text, wraplength)
        self._after_id: str | None = None
        if position is None:
            widget.bind("<Enter>", lambda _e: self.schedule(), add="+")
        widget.bind("<Leave>", lambda _e: self.hide(), add="+")
        widget.bind("<ButtonPress>", lambda _e: self.hide(), add="+")

    def _below_widget(self) -> tuple[int, int]:
        return self.widget.winfo_rootx() + 24, self.widget.winfo_rooty() + self.widget.winfo_height() + 6

    def schedule(self):
        self._cancel()
        self._after_id = self.widget.after(self.delay_ms, self._show)

    def _show(self):
        self._after_id = None
        self._popup.open(*self._position())

    def _cancel(self):
        if self._after_id is not None:
            self.widget.after_cancel(self._after_id)
            self._after_id = None

    def hide(self):
        self._cancel()
        self._popup.close()


def attach_popup(button: ctk.CTkButton, popup: Popup):
    """Make `button` open and close `popup`. A click anywhere else, Esc, moving
    the window or going to another program closes it too.
    """
    root = button.winfo_toplevel()
    root_position = None

    def toggle():
        nonlocal root_position
        if popup.is_open:
            popup.close()
            return
        root_position = root.winfo_x(), root.winfo_y()
        top = button.winfo_rooty()
        popup.open(button.winfo_rootx(), top + button.winfo_height() + 6, above=top - 6)

    def clicked(event):
        # The button's own click is handled by toggle().
        if not str(event.widget).startswith(str(button)):
            popup.close()

    def moved(event):
        if event.widget is root and popup.is_open and (root.winfo_x(), root.winfo_y()) != root_position:
            popup.close()

    def left_program(_event):
        if popup.is_open:
            root.after(50, lambda: popup.is_open and root.focus_displayof() is None and popup.close())

    button.configure(command=toggle)
    root.bind("<Button>", clicked, add="+")
    root.bind("<Configure>", moved, add="+")
    root.bind("<FocusOut>", left_program, add="+")
    root.bind("<Escape>", popup.close, add="+")


def info_button(parent, text: str, wraplength: int = 340) -> tuple[ctk.CTkButton, Popup]:
    """An "i" icon that explains the option next to it when clicked."""
    button = ctk.CTkButton(
        parent, text=ICON_INFO, width=26, height=26, corner_radius=6, font=(ICON_FONT, 16),
        text_color=COLOR_TEXT_DIM, fg_color="transparent", hover_color=COLOR_CARD_HOVER,
    )
    popup = text_popup(button, text, wraplength)
    attach_popup(button, popup)
    return button, popup


class RoundButton(ctk.CTkButton):
    """A circle with an icon."""

    def __init__(self, parent, icon: str, size: int, **options):
        super().__init__(
            parent, text=icon, width=size, height=size, corner_radius=size // 2, border_width=0,
            font=(ICON_FONT, size // 2), **options,
        )

    def _create_grid(self):
        super()._create_grid()
        # It keeps the text out of rounded corners, which would make this an oval.
        self.grid_columnconfigure((0, 4), minsize=0)


class Dropdown(ctk.CTkOptionMenu):
    """An option menu that closes when its button is clicked again."""

    # Windows closes an open menu on any click, and then still delivers that
    # click. If it lands on this button, it must not open the menu again.
    _SAME_CLICK_SECONDS = 0.2

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self._closed_at = 0.0

    def _clicked(self, event=None):
        if time.monotonic() - self._closed_at > self._SAME_CLICK_SECONDS:
            # Not right away: the menu blocks until it closes, and open pop-ups
            # still have to hear about this click.
            self.after(1, super()._clicked)

    def _open_dropdown_menu(self):
        super()._open_dropdown_menu()  # returns once the menu is closed
        self._closed_at = time.monotonic()
