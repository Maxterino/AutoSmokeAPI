"""The scrolling list of games, and the search, filters and sorting behind it.

The rows are drawn on one canvas, and only those in view. A row made of real
widgets is some 35 windows, which made long lists slow to build and to scroll.
"""
from __future__ import annotations

import re
import tkinter as tk
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from tkinter import font as tkfont
from typing import Callable, Iterable, NamedTuple

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageTk

import images
from core import (
    ARCH_32,
    ARCH_64,
    SORT_NAME,
    SORT_NEWEST,
    SORT_OLDEST,
    STATUS_BROKEN,
    STATUS_FOREIGN,
    STATUS_MISSING,
    STATUS_PATCHED,
    STATUS_UNPATCHED,
    Game,
)
from popups import Tooltip
from theme import (
    COLOR_ACCENT,
    COLOR_ACCENT_DARK,
    COLOR_ACCENT_DARKER,
    COLOR_BADGE_ARCH_X64,
    COLOR_BADGE_ARCH_X64_TEXT,
    COLOR_BADGE_ARCH_X86,
    COLOR_BADGE_ARCH_X86_TEXT,
    COLOR_BADGE_HOVER_DANGER,
    COLOR_BADGE_MISSING,
    COLOR_BADGE_UNPATCHED,
    COLOR_BADGE_UNPATCHED_TEXT,
    COLOR_BG_ALT,
    COLOR_BORDER,
    COLOR_CARD,
    COLOR_CARD_HOVER,
    COLOR_DANGER,
    COLOR_ON_ACCENT,
    COLOR_TEXT,
    COLOR_TEXT_DIM,
    COLOR_TEXT_FAINT,
    FONT_FAMILY,
)

# text, background, text colour
STATUS_BADGES = {
    STATUS_PATCHED: ("PATCHED", COLOR_ACCENT, COLOR_ON_ACCENT),
    STATUS_UNPATCHED: ("UNPATCHED", COLOR_BADGE_UNPATCHED, COLOR_BADGE_UNPATCHED_TEXT),
    STATUS_MISSING: ("MISSING", COLOR_BADGE_MISSING, COLOR_DANGER),
    STATUS_BROKEN: ("BROKEN", COLOR_BADGE_MISSING, COLOR_DANGER),
    STATUS_FOREIGN: ("OTHER MOD", COLOR_BADGE_ARCH_X86, COLOR_BADGE_ARCH_X86_TEXT),
}
ARCH_BADGES = {
    ARCH_64: ("x64", COLOR_BADGE_ARCH_X64, COLOR_BADGE_ARCH_X64_TEXT),
    ARCH_32: ("x86", COLOR_BADGE_ARCH_X86, COLOR_BADGE_ARCH_X86_TEXT),
}
UNKNOWN_ARCH = ("?", COLOR_BG_ALT, COLOR_TEXT_DIM)

# Sizes before display scaling.
CARD_HEIGHT = 96
ROW_HEIGHT = 104
THUMB_SIZE = (92, 43)  # keeps Steam's 460x215 aspect ratio
TEXT_LEFT = 165
RIGHT_SIDE = 180


def text_colours() -> list[tuple[str, tuple, tuple]]:
    """(what, text colour, background) of everything drawn here, for the contrast test."""
    pairs = [(text, colour, back) for text, back, colour in
             (*STATUS_BADGES.values(), *ARCH_BADGES.values(), UNKNOWN_ARCH)]
    pairs += [("name", COLOR_TEXT, COLOR_CARD), ("path", COLOR_TEXT_DIM, COLOR_CARD), ("chip", COLOR_TEXT_FAINT, COLOR_CARD)]
    pairs += [("button", COLOR_TEXT, COLOR_BG_ALT), ("button hover", COLOR_TEXT, COLOR_CARD_HOVER)]
    pairs += [("remove", COLOR_DANGER, COLOR_BG_ALT), ("remove hover", COLOR_DANGER, COLOR_BADGE_HOVER_DANGER)]
    pairs += [("empty", COLOR_TEXT_FAINT, COLOR_BG_ALT), ("empty link", COLOR_ACCENT_DARKER, COLOR_BG_ALT)]
    pairs += [("check mark", COLOR_ON_ACCENT, COLOR_ACCENT)]
    return pairs


# ----- Search, filter, sort ------------------------------------------------------

def _words(text: str) -> list[str]:
    """Lower-case words without accents or punctuation."""
    plain = unicodedata.normalize("NFKD", text.replace("'", "").replace("’", ""))
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    return re.findall(r"[^\W_]+", plain.casefold())


@dataclass
class GameFilter:
    """What the list shows. "" means no limit."""
    query: str = ""
    status: str = ""
    arch: str = ""
    sort: str = SORT_OLDEST

    @property
    def active(self) -> int:
        """How many choices in the Filter panel hide games."""
        return bool(self.status) + bool(self.arch)

    def apply(self, rows: Iterable["GameRow"]) -> list["GameRow"]:
        """The rows to show, in order. `rows` is in the order games were added."""
        wanted = _words(self.query)
        shown = [row for row in rows if self._matches(row, wanted)]
        if self.sort == SORT_NEWEST:
            shown.reverse()
        elif self.sort == SORT_NAME:
            shown.sort(key=lambda row: _words(row.game.name))
        return shown

    def _matches(self, row: "GameRow", wanted: list[str]) -> bool:
        if self.status and row.status != self.status or self.arch and row.game.arch != self.arch:
            return False
        name = _words(row.game.name)
        spaced, joined = " ".join(name), "".join(name)
        return all(word in spaced or word in joined for word in wanted)


# ----- Rows ------------------------------------------------------------------------

class GameRow:
    """One game in the list: its state on screen, but no widgets."""

    def __init__(self, view: "GameList", game: Game):
        self.game = game
        self.status = STATUS_UNPATCHED
        self.chip = ""  # how SmokeAPI is installed, only while patched
        self.thumbnail: ImageTk.PhotoImage | None = None
        self.selected = tk.BooleanVar(view, value=True)
        self._view = view
        self.selected.trace_add("write", lambda *_: view.redraw(self))
        self.refresh_status()
        self.load_thumbnail()

    def refresh_status(self):
        self.game.refresh()
        self.status = self.game.status()
        self.chip = ""
        if self.status == STATUS_PATCHED:
            self.chip = f"via {self.game.installed_as()}" + ("  +  config" if self.game.has_config() else "")
        self._view.redraw(self)

    def update_details(self, game: Game):
        """Take over what a new scan found out about this game."""
        if not self.game.exe_confirmed:
            self.game.exe_path = game.exe_path or self.game.exe_path
        self.game.hook_path = game.hook_path or self.game.hook_path
        self.game.anticheat = game.anticheat
        if game.appid and not self.game.appid:
            self.game.appid = game.appid
            self.load_thumbnail()
        self.refresh_status()

    def load_thumbnail(self):
        if self.game.appid:
            size = tuple(self._view.px(n) for n in THUMB_SIZE)
            images.fetch_async(self.game.appid, lambda path: self._decode(path, size))

    def _decode(self, path: Path | None, size: tuple[int, int]):  # on a worker thread
        if path is None:
            return
        with Image.open(path) as source:
            picture = source.convert("RGB")
        picture.thumbnail(size, Image.LANCZOS)
        self._view.post(lambda: self._show_thumbnail(picture))

    def _show_thumbnail(self, picture: Image.Image):
        self.thumbnail = ImageTk.PhotoImage(picture, master=self._view)
        self._view.redraw(self)


class Zone(NamedTuple):
    """A clickable part of a row, in canvas pixels."""
    left: int
    top: int
    right: int
    bottom: int

    def contains(self, x: float, y: float) -> bool:
        return self.left <= x < self.right and self.top <= y < self.bottom


class GameList(ctk.CTkFrame):
    """Callbacks get the GameRow, except `on_toggle` and `on_clear_filters`.
    `post` runs a function on the UI thread.
    """

    def __init__(
        self, master, *, post: Callable, empty_text: str, on_toggle: Callable, on_open_folder: Callable,
        on_settings: Callable, on_remove: Callable, on_clear_filters: Callable,
    ):
        super().__init__(
            master, fg_color=COLOR_BG_ALT, border_color=COLOR_BORDER, border_width=1, corner_radius=12,
        )
        self.post = post
        self.visible: list[GameRow] = []  # every row that passes the filter
        self.drawn: dict[GameRow, int] = {}  # rows on the canvas now -> index in `visible`
        self._any_games = False
        self._empty_text = empty_text
        self._on_toggle = on_toggle
        self._on_clear_filters = on_clear_filters
        self._actions = {"open": on_open_folder, "settings": on_settings, "remove": on_remove}
        self._enabled = True
        self._hover: tuple[GameRow, str] | None = None
        self._shapes: dict[tuple, ImageTk.PhotoImage] = {}
        self._target = 0.0  # where smooth scrolling is heading
        self._scroll_after: str | None = None

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0, width=1, height=1, yscrollincrement=1)
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=(self.px(14), 0), pady=self.px(10))
        self.scrollbar = ctk.CTkScrollbar(
            self, command=self._on_scrollbar,
            button_color=COLOR_ACCENT_DARK, button_hover_color=COLOR_ACCENT_DARKER,
        )
        self.scrollbar.grid(row=0, column=1, sticky="ns", padx=(2, 6), pady=10)
        self.grid_columnconfigure(1, minsize=self.px(24))  # keeps its room while hidden
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self._tooltip = Tooltip(
            self.canvas, "Choose this game's .exe and see what was detected", position=self._tooltip_position,
        )
        self.canvas.bind("<Configure>", lambda _e: self._rebuild())
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", lambda _e: self._set_hover(None))
        self.canvas.bind("<Button-1>", self._on_click)
        self._make_fonts()
        self._rebuild()

    # ----- What to show

    def show(self, rows: list[GameRow], any_games: bool):
        """Show these rows. `any_games` tells an empty list from one without matches."""
        if rows != self.visible:
            self._stop_scrolling()
        self.visible, self._any_games = rows, any_games
        self._rebuild()

    def set_enabled(self, enabled: bool):
        self._enabled = enabled
        self._rebuild()

    def redraw(self, row: GameRow):
        index = self.drawn.get(row)
        if index is not None:
            self._draw_row(row, index)

    # ----- Scaling and theme

    def px(self, size: float) -> int:
        return round(self._apply_widget_scaling(size))

    def _set_scaling(self, *args, **kwargs):
        super()._set_scaling(*args, **kwargs)
        self.canvas.grid_configure(padx=(self.px(14), 0), pady=self.px(10))
        self.grid_columnconfigure(1, minsize=self.px(24))
        self._make_fonts()
        self._shapes.clear()
        for row in self.visible:
            row.load_thumbnail()
        self._rebuild()

    def _set_appearance_mode(self, mode_string):
        super()._set_appearance_mode(mode_string)
        self._shapes.clear()
        self._rebuild()

    def _make_fonts(self):
        def make(size, *style):
            return tkfont.Font(
                self, family=FONT_FAMILY, size=-self.px(size),
                weight="bold" if "bold" in style else "normal",
                slant="italic" if "italic" in style else "roman", underline="underline" in style,
            )
        self._fonts = {
            "name": make(15, "bold"), "path": make(11), "small": make(10, "bold"), "icon": make(11, "bold"),
            "chip": make(9, "italic"), "empty": make(13), "link": make(13, "underline"),
        }

    # ----- Scrolling

    def _content_height(self) -> int:
        return len(self.visible) * self.px(ROW_HEIGHT)

    def scroll_to(self, y: float):
        room = max(0, self._content_height() - self.canvas.winfo_height())
        y = max(0, min(room, y))
        self.canvas.yview_moveto(y / max(1, self._scroll_height()))
        self._draw_visible()

    def _scroll_height(self) -> int:
        # Never less than the view, or a short list could be scrolled.
        return max(self._content_height(), self.canvas.winfo_height())

    def _on_scrollbar(self, *args):
        self._stop_scrolling()
        self.canvas.yview(*args)
        self._draw_visible()

    def _on_wheel(self, event):
        """One wheel step moves one game, gliding there."""
        position = self.canvas.canvasy(0)
        start = self._target if self._scroll_after else position
        room = max(0, self._content_height() - self.canvas.winfo_height())
        self._target = max(0, min(room, start - event.delta / 120 * self.px(ROW_HEIGHT)))
        self._set_hover(None)
        if self._scroll_after is None and self._target != position:
            self._glide()

    def _glide(self):
        self._scroll_after = None
        distance = self._target - self.canvas.canvasy(0)
        step = distance * 0.3
        if abs(step) < 1:
            step = max(-1, min(1, distance))
        self.scroll_to(self.canvas.canvasy(0) + step)
        if abs(self._target - self.canvas.canvasy(0)) >= 1:
            self._scroll_after = self.after(10, self._glide)

    def _stop_scrolling(self):
        if self._scroll_after is not None:
            self.after_cancel(self._scroll_after)
            self._scroll_after = None

    # ----- Mouse

    def zone(self, row: GameRow, name: str) -> Zone:
        """Where "card", "open", "settings" or "remove" of a row is."""
        return self._zones(self.visible.index(row))[name]

    def _zones(self, index: int) -> dict[str, Zone]:
        px, width = self.px, self.canvas.winfo_width()
        top = index * px(ROW_HEIGHT) + px(4)
        button_top = top + px(64)
        zones, right = {}, width - px(10)
        for name, size in (("remove", 30), ("settings", 28), ("open", 82)):
            zones[name] = Zone(right - px(size), button_top, right, button_top + px(24))
            right -= px(size + 6)
        zones["card"] = Zone(0, top, width, top + px(CARD_HEIGHT))
        return zones

    def _hit(self, event) -> tuple[GameRow, str] | None:
        x, y = event.x, self.canvas.canvasy(event.y)
        index = int(y // self.px(ROW_HEIGHT))
        if 0 <= index < len(self.visible):
            for name, zone in self._zones(index).items():  # the card comes last
                if zone.contains(x, y):
                    return self.visible[index], name
        return None

    def _usable(self, name: str) -> bool:
        return self._enabled or name == "open"

    def _on_motion(self, event):
        self._set_hover(self._hit(event))

    def _set_hover(self, hover: tuple[GameRow, str] | None):
        if hover and not self._usable(hover[1]):
            hover = None
        if hover == self._hover:
            return
        before, self._hover = self._hover, hover
        self._tooltip.hide()
        self.canvas.configure(cursor="hand2" if hover else "")
        for spot in (before, hover):
            if spot and spot[1] != "card":
                self.redraw(spot[0])
        if hover and hover[1] == "settings":
            self._tooltip.schedule()

    def _tooltip_position(self) -> tuple[int, int]:
        x, y = self.canvas.winfo_pointerxy()
        return x, y + self.px(20)

    def _on_click(self, event):
        hit = self._hit(event)
        if hit is None or not self._usable(hit[1]):
            return
        row, name = hit
        if name == "card":
            row.selected.set(not row.selected.get())
            self._on_toggle()
        else:
            self._actions[name](row)

    # ----- Drawing

    def _rebuild(self):
        """Draw everything again: other rows, another size or another theme."""
        self.canvas.delete("all")
        self.drawn.clear()
        if self._hover and self._hover[0] not in self.visible:
            self._hover = None
        self.canvas.configure(
            bg=self._apply_appearance_mode(COLOR_BG_ALT),
            scrollregion=(0, 0, self.canvas.winfo_width(), self._scroll_height()),
        )
        if self._content_height() > self.canvas.winfo_height():
            self.scrollbar.grid()
        else:
            self.scrollbar.grid_remove()
        if self.visible:
            self.scroll_to(self.canvas.canvasy(0))
        else:
            self._draw_empty()

    def _draw_visible(self):
        """Draw rows that came into view and drop those that left it."""
        height = self.px(ROW_HEIGHT)
        top = self.canvas.canvasy(0)
        first = max(0, int(top // height) - 1)
        last = min(len(self.visible), int((top + self.canvas.winfo_height()) // height) + 2)
        wanted = set(self.visible[first:last])
        for row in [row for row in self.drawn if row not in wanted]:
            self.canvas.delete(f"row{self.drawn.pop(row)}")
        for index in range(first, last):
            if self.visible[index] not in self.drawn:
                self._draw_row(self.visible[index], index)

    def _draw_empty(self):
        color, middle = self._apply_appearance_mode, self.canvas.winfo_width() // 2
        text = "No games match your search or filters." if self._any_games else self._empty_text
        item = self.canvas.create_text(
            middle, self.px(70), text=text, anchor="n", justify="center", tags="empty",
            font=self._fonts["empty"], fill=color(COLOR_TEXT_FAINT),
        )
        if self._any_games:
            link = self.canvas.create_text(
                middle, self.canvas.bbox(item)[3] + self.px(10), text="Clear search and filters", anchor="n",
                font=self._fonts["link"], fill=color(COLOR_ACCENT_DARKER), tags=("empty", "clear"),
            )
            self.canvas.tag_bind(link, "<Button-1>", lambda _e: self.after_idle(self._on_clear_filters))
            self.canvas.tag_bind(link, "<Enter>", lambda _e: self.canvas.configure(cursor="hand2"))
            self.canvas.tag_bind(link, "<Leave>", lambda _e: self.canvas.configure(cursor=""))

    def _draw_row(self, row: GameRow, index: int):
        canvas, px, color, tag = self.canvas, self.px, self._apply_appearance_mode, f"row{index}"
        canvas.delete(tag)
        self.drawn[row] = index
        zones = self._zones(index)
        card = zones["card"]

        def shape(left, top, width, height, radius, fill, border=None, border_width=0, behind=COLOR_CARD):
            picture = self._shape(width, height, radius, color(fill), color(border or fill), border_width, color(behind))
            canvas.create_image(left, top, image=picture, anchor="nw", tags=tag)

        def text(x, y, content, font, fill, anchor="center"):
            canvas.create_text(x, y, text=content, font=self._fonts[font], fill=color(fill), anchor=anchor, tags=tag)

        shape(card.left, card.top, card.right - card.left, px(CARD_HEIGHT), px(10),
              COLOR_CARD, COLOR_BORDER, px(1), behind=COLOR_BG_ALT)
        middle = card.top + px(CARD_HEIGHT) // 2

        box, left = px(22), px(14)
        if row.selected.get():
            shape(left, middle - box // 2, box, box, px(6), COLOR_ACCENT)
            points = [(0.25, 0.52), (0.43, 0.70), (0.76, 0.32)]
            canvas.create_line(
                *[n for x, y in points for n in (left + box * x, middle - box // 2 + box * y)],
                fill=color(COLOR_ON_ACCENT), width=px(2.4), capstyle="round", joinstyle="round", tags=tag,
            )
        else:
            shape(left, middle - box // 2, box, box, px(6), COLOR_CARD, COLOR_BORDER, px(2))

        thumb_w, thumb_h = px(THUMB_SIZE[0]), px(THUMB_SIZE[1])
        if row.thumbnail is None:
            shape(px(59), middle - thumb_h // 2, thumb_w, thumb_h, px(6), COLOR_BG_ALT)
        else:
            canvas.create_image(px(59) + thumb_w // 2, middle, image=row.thumbnail, tags=tag)

        room = card.right - px(RIGHT_SIDE + 12) - px(TEXT_LEFT)
        text(px(TEXT_LEFT), card.top + px(25), self._shorten(row.game.name or "Unknown game", "name", room),
             "name", COLOR_TEXT, "w")
        text(px(TEXT_LEFT), card.top + px(52), self._shorten(row.game.path, "path", room), "path", COLOR_TEXT_DIM, "w")

        right, badge_top, badge_h = card.right - px(10), card.top + px(8), px(22)
        for (label, back, fore), width in ((STATUS_BADGES[row.status], 100), (ARCH_BADGES.get(row.game.arch, UNKNOWN_ARCH), 44)):
            shape(right - px(width), badge_top, px(width), badge_h, badge_h // 2, back)
            text(right - px(width) // 2, badge_top + badge_h // 2, label, "small", fore)
            right -= px(width + 6)
        if row.chip:
            text(card.right - px(10), card.top + px(46), self._shorten(row.chip, "chip", px(RIGHT_SIDE)), "chip", COLOR_TEXT_FAINT, "e")

        for name, label, font, fore, hover_fill in (
            ("open", "Open folder", "small", COLOR_TEXT, COLOR_CARD_HOVER),
            ("settings", "⋯", "icon", COLOR_TEXT, COLOR_CARD_HOVER),
            ("remove", "✕", "icon", COLOR_DANGER, COLOR_BADGE_HOVER_DANGER),
        ):
            zone = zones[name]
            shape(zone.left, zone.top, zone.right - zone.left, zone.bottom - zone.top, px(8),
                  hover_fill if self._hover == (row, name) else COLOR_BG_ALT, COLOR_BORDER, px(1))
            text((zone.left + zone.right) // 2, (zone.top + zone.bottom) // 2, label, font,
                 fore if self._usable(name) else COLOR_TEXT_FAINT)

    def _shorten(self, content: str, font: str, room: int) -> str:
        """Cut text that doesn't fit and end it with "…"."""
        measure = self._fonts[font].measure
        if measure(content) <= room:
            return content
        fits, too_long = 0, len(content)
        while too_long - fits > 1:
            middle = (fits + too_long) // 2
            if measure(content[:middle] + "…") <= room:
                fits = middle
            else:
                too_long = middle
        return content[:fits].rstrip() + "…"

    def _shape(self, width: int, height: int, radius: int, fill: str, border: str, border_width: int, behind: str):
        """A rounded rectangle with smooth corners. Equal ones share one image."""
        key = (width, height, radius, fill, border, border_width, behind)
        if key not in self._shapes:
            if len(self._shapes) > 200:  # resizing the window makes new sizes all the time
                self._shapes.clear()
                self.after_idle(self._rebuild)
            self._shapes[key] = ImageTk.PhotoImage(rounded_rectangle(*key), master=self)
        return self._shapes[key]


def rounded_rectangle(
    width: int, height: int, radius: int, fill: str, border: str, border_width: int, behind: str,
) -> Image.Image:
    picture = Image.new("RGB", (max(1, width), max(1, height)), fill)
    draw = ImageDraw.Draw(picture)
    if border_width:
        draw.rectangle((0, 0, width - 1, height - 1), outline=border, width=border_width)
    # Only the corners need smoothing: draw them large and shrink them.
    zoom, side = 4, 2 * radius
    corners = Image.new("RGB", (side * zoom, side * zoom), behind)
    ImageDraw.Draw(corners).ellipse(
        (0, 0, side * zoom - 1, side * zoom - 1), fill=fill, outline=border, width=border_width * zoom,
    )
    corners = corners.resize((side, side), Image.LANCZOS)
    for x, left in ((0, 0), (radius, width - radius)):
        for y, top in ((0, 0), (radius, height - radius)):
            picture.paste(corners.crop((x, y, x + radius, y + radius)), (left, top))
    return picture
