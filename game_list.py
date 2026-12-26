"""The scrolling list of games, and the search, filters and sorting behind it.

The rows are drawn on one canvas, and only those in view. A row made of real
widgets is some 35 windows, which made long lists slow to build and to scroll.
"""
from __future__ import annotations

import re
import tkinter as tk
import unicodedata
from bisect import bisect_right
from collections import Counter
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
    game_root_for,
)
from popups import ICON_FONT, ICON_SETTINGS, Tooltip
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
FILE_HEIGHT = 52  # one DLL of an opened game
FILE_LEFT = 45
GAP = 8
THUMB_SIZE = (92, 43)  # keeps Steam's 460x215 aspect ratio
TEXT_LEFT = 165
PATH_TOOLTIP_MS = 700
RIGHT_SIDE = 180


def text_colours() -> list[tuple[str, tuple, tuple]]:
    """(what, text colour, background) of everything drawn here, for the contrast test."""
    pairs = [(text, colour, back) for text, back, colour in
             (*STATUS_BADGES.values(), *ARCH_BADGES.values(), UNKNOWN_ARCH)]
    pairs += [("name", COLOR_TEXT, COLOR_CARD), ("path", COLOR_TEXT_DIM, COLOR_CARD), ("chip", COLOR_TEXT_FAINT, COLOR_CARD)]
    pairs += [("button", COLOR_TEXT, COLOR_BG_ALT), ("button hover", COLOR_TEXT, COLOR_CARD_HOVER)]
    pairs += [("remove", COLOR_DANGER, COLOR_BG_ALT), ("remove hover", COLOR_DANGER, COLOR_BADGE_HOVER_DANGER)]
    pairs += [("empty", COLOR_TEXT_FAINT, COLOR_BG_ALT), ("empty link", COLOR_ACCENT_DARKER, COLOR_BG_ALT)]
    pairs += [("check mark", COLOR_ON_ACCENT, COLOR_ACCENT), ("files", COLOR_ACCENT_DARKER, COLOR_CARD)]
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
    """One steam_api DLL in the list: its state on screen, but no widgets."""

    def __init__(self, view: "GameList", game: Game):
        self.game = game
        self.root = game_root_for(game.dll_path)
        self.status = STATUS_UNPATCHED
        self.chip = ""  # how SmokeAPI is installed, only while patched
        self.thumbnail: ImageTk.PhotoImage | None = None
        self.no_image = False  # True once we know there is none, so it isn't still loading
        self.selected = tk.BooleanVar(view, value=False)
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
        self.no_image = not self.game.appid
        if self.game.appid:
            size = tuple(self._view.px(n) for n in THUMB_SIZE)
            images.fetch_async(self.game.appid, lambda path: self._decode(path, size))

    def _decode(self, path: Path | None, size: tuple[int, int]):  # on a worker thread
        if path is None:
            self._view.post(self._show_no_image)
            return
        with Image.open(path) as source:
            picture = source.convert("RGB")
        picture.thumbnail(size, Image.LANCZOS)
        self._view.post(lambda: self._show_thumbnail(picture))

    def _show_no_image(self):
        self.no_image = True
        self._view.redraw(self)

    def _show_thumbnail(self, picture: Image.Image):
        self.thumbnail = ImageTk.PhotoImage(picture, master=self._view)
        self._view.redraw(self)


    @property
    def ticked(self) -> bool:
        return self.selected.get()

    @property
    def rows(self) -> list["GameRow"]:
        return [self]

    @property
    def badge(self) -> tuple:
        return STATUS_BADGES[self.status]

    @property
    def arch_badge(self) -> tuple:
        return ARCH_BADGES.get(self.game.arch, UNKNOWN_ARCH)

    @property
    def path_text(self) -> str:
        """The path inside the game's folder, for the opened list of files."""
        try:
            return str(self.game.dll_path.relative_to(self.root))
        except ValueError:
            return self.game.path


class GameGroup:
    """All steam_api DLLs of one game, shown as one card. Most games have one."""

    def __init__(self, root: Path):
        self.root = root
        self.rows: list[GameRow] = []  # those that pass the filter
        self.total = 0  # including those that don't
        self.expanded = False

    @property
    def name(self) -> str:
        return self.rows[0].game.name

    @property
    def has_files(self) -> bool:
        return self.total > 1

    @property
    def files_text(self) -> str:
        count = f"{len(self.rows)} of {self.total}" if len(self.rows) < self.total else str(self.total)
        return f"{'Hide' if self.expanded else 'Show'} {count} steam_api files"

    @property
    def ticked(self) -> bool | None:
        """None if only some of the files are."""
        states = {row.ticked for row in self.rows}
        return states.pop() if len(states) == 1 else None

    @property
    def badge(self) -> tuple:
        states = [row.status for row in self.rows]
        for problem in (STATUS_BROKEN, STATUS_FOREIGN, STATUS_MISSING):
            if problem in states:
                return STATUS_BADGES[problem]
        patched = states.count(STATUS_PATCHED)
        if 0 < patched < len(states):
            return f"{patched}/{len(states)} PATCHED", COLOR_BADGE_ARCH_X64, COLOR_BADGE_ARCH_X64_TEXT
        return STATUS_BADGES[states[0]]

    @property
    def arch_badge(self) -> tuple:
        badges = list(dict.fromkeys(row.arch_badge for row in self.rows))
        if len(badges) == 1:
            return badges[0]
        return " + ".join(sorted((b[0] for b in badges), reverse=True)), COLOR_BADGE_UNPATCHED, COLOR_BADGE_UNPATCHED_TEXT

    @property
    def chip(self) -> str:
        chips = {row.chip for row in self.rows if row.chip}
        return chips.pop() if len(chips) == 1 else ""

    @property
    def thumbnail(self) -> ImageTk.PhotoImage | None:
        return next((row.thumbnail for row in self.rows if row.thumbnail), None)

    @property
    def no_image(self) -> bool:
        return all(row.no_image for row in self.rows)


class Entry(NamedTuple):
    """A card on the canvas. `owner` is a GameGroup if the game has several
    files, or else a GameRow. Pixels, before scrolling.
    """
    owner: "GameRow | GameGroup"
    group: GameGroup
    is_file: bool  # one of the files below an opened game
    top: int
    height: int


class Zone(NamedTuple):
    """A clickable part of a card, in canvas pixels."""
    left: int
    top: int
    right: int
    bottom: int

    def contains(self, x: float, y: float) -> bool:
        return self.left <= x < self.right and self.top <= y < self.bottom


class GameList(ctk.CTkFrame):
    """`on_open_folder`, `on_settings` and `on_remove` get the GameRows they are for.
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
        self.groups: list[GameGroup] = []  # the same rows, per game
        self.drawn: dict[GameRow | GameGroup, int] = {}  # on the canvas now -> index in _entries
        self._known_groups: dict[Path, GameGroup] = {}  # remembers which ones are open
        self._entries: list[Entry] = []
        self._tops: list[int] = []
        self._any_games = False
        self._empty_text = empty_text
        self._on_toggle = on_toggle
        self._on_clear_filters = on_clear_filters
        self._actions = {"open": on_open_folder, "settings": on_settings, "remove": on_remove}
        self._enabled = True
        self._hover: tuple[GameRow | GameGroup, str] | None = None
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
        self._tooltips = {
            "settings": Tooltip(
                self.canvas, "Choose this game's .exe and see what was detected", position=self._tooltip_position,
            ),
            "path": Tooltip(
                self.canvas, lambda: self._hovered_path, delay_ms=PATH_TOOLTIP_MS, wraplength=460,
                position=self._tooltip_position,
            ),
        }
        self._hovered_path = ""
        self.canvas.bind("<Configure>", lambda _e: self._rebuild())
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", lambda _e: self._set_hover(None))
        self.canvas.bind("<Button-1>", self._on_click)
        self._make_fonts()
        self._rebuild()

    # ----- What to show

    def show(self, rows: list[GameRow], all_rows: Iterable[GameRow]):
        """Show these rows. `all_rows` also has the ones that are filtered out."""
        if rows != self.visible:
            self._stop_scrolling()
        totals = Counter(row.root for row in all_rows)
        self.visible, self._any_games = rows, bool(totals)
        self._known_groups = {root: self._known_groups.get(root) or GameGroup(root) for root in totals}
        by_root: dict[Path, list[GameRow]] = {}
        for row in rows:
            by_root.setdefault(row.root, []).append(row)
        self.groups = []
        for root, members in by_root.items():
            group = self._known_groups[root]
            group.rows, group.total = members, totals[root]
            self.groups.append(group)
        self._place()

    def _place(self):
        """Work out where every card goes."""
        self._entries, top = [], self.px(GAP) // 2

        def add(owner, group, is_file, size):
            nonlocal top
            self._entries.append(Entry(owner, group, is_file, top, self.px(size)))
            top += self.px(size) + self.px(GAP)

        for group in self.groups:
            add(group if group.has_files else group.rows[0], group, False, CARD_HEIGHT)
            if group.has_files and group.expanded:
                for row in group.rows:
                    add(row, group, True, FILE_HEIGHT)
        self._tops = [entry.top for entry in self._entries]
        self._rebuild()

    def set_enabled(self, enabled: bool):
        self._enabled = enabled
        self._rebuild()

    def redraw(self, row: GameRow):
        """Draw a row again, and the card of the game it belongs to."""
        for owner in (row, self._known_groups.get(row.root)):
            index = self.drawn.get(owner)
            if index is not None:
                self._draw_entry(self._entries[index], index)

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
        self._place()

    def _set_appearance_mode(self, mode_string):
        super()._set_appearance_mode(mode_string)
        self._shapes.clear()
        self._rebuild()

    def _make_fonts(self):
        def make(size, *style, family=FONT_FAMILY):
            return tkfont.Font(
                self, family=family, size=-self.px(size),
                weight="bold" if "bold" in style else "normal",
                slant="italic" if "italic" in style else "roman", underline="underline" in style,
            )
        self._fonts = {
            "name": make(15, "bold"), "path": make(11), "files": make(11, "underline"), "small": make(10, "bold"), "icon": make(11, "bold"), "gear": make(13, family=ICON_FONT),
            "chip": make(9, "italic"), "empty": make(13), "link": make(13, "underline"),
        }

    # ----- Scrolling

    def _content_height(self) -> int:
        if not self._entries:
            return 0
        return self._entries[-1].top + self._entries[-1].height + self.px(GAP) // 2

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
        self._target = max(0, min(room, start - event.delta / 120 * self.px(CARD_HEIGHT + GAP)))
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

    def zone(self, owner: GameRow | GameGroup, name: str) -> Zone:
        """Where a part of a card is: "card", "path", "expand", "open", "settings" or "remove"."""
        return self._zones(next(entry for entry in self._entries if entry.owner is owner))[name]

    def _zones(self, entry: Entry) -> dict[str, Zone]:
        """Parts on top of others come first. "card" is everything else."""
        px, width, top = self.px, self.canvas.winfo_width(), entry.top
        button_top = top + (px(14) if entry.is_file else px(64))
        buttons = [("remove", 30), ("open", 82)] if entry.is_file else [("remove", 30), ("settings", 28), ("open", 82)]
        zones, right = {}, width - px(10)
        for name, size in buttons:
            zones[name] = Zone(right - px(size), button_top, right, button_top + px(24))
            right -= px(size + 6)
        if entry.is_file:
            left = px(FILE_LEFT + 50)
            zones["path"] = Zone(left, top + px(6), right - px(44 + 6 + 100 + 14), top + entry.height - px(6))
            zones["card"] = Zone(px(FILE_LEFT), top, width, top + entry.height)
        else:
            line = Zone(px(TEXT_LEFT), top + px(40), width - px(RIGHT_SIDE + 12), top + px(64))
            if isinstance(entry.owner, GameGroup):
                text_width = self._fonts["files"].measure(entry.owner.files_text)
                zones["expand"] = line._replace(right=min(line.right, line.left + text_width))
            else:
                zones["path"] = line
            zones["card"] = Zone(0, top, width, top + entry.height)
        return zones

    def _hit(self, event) -> tuple[GameRow | GameGroup, str] | None:
        x, y = event.x, self.canvas.canvasy(event.y)
        index = bisect_right(self._tops, y) - 1
        if index >= 0:
            for name, zone in self._zones(self._entries[index]).items():
                if zone.contains(x, y):
                    return self._entries[index].owner, name
        return None

    def _usable(self, name: str) -> bool:
        """Looking is always fine, changing something only while no job runs."""
        return self._enabled or name in ("open", "expand", "path")

    def _on_motion(self, event):
        self._set_hover(self._hit(event))

    def _set_hover(self, hover: tuple[GameRow | GameGroup, str] | None):
        if hover and not self._usable(hover[1]):
            hover = None
        if hover == self._hover:
            return
        before, self._hover = self._hover, hover
        for tooltip in self._tooltips.values():
            tooltip.hide()
        self.canvas.configure(cursor="hand2" if hover and (self._enabled or hover[1] != "path") else "")
        for spot in (before, hover):
            if spot and spot[1] in self._actions and spot[0] in self.drawn:
                index = self.drawn[spot[0]]
                self._draw_entry(self._entries[index], index)
        if hover and hover[1] in self._tooltips:
            if hover[1] == "path":
                self._hovered_path = hover[0].game.path
            self._tooltips[hover[1]].schedule()

    def _tooltip_position(self) -> tuple[int, int]:
        x, y = self.canvas.winfo_pointerxy()
        return x, y + self.px(20)

    def _on_click(self, event):
        hit = self._hit(event)
        if hit is None or not self._usable(hit[1]):
            return
        owner, name = hit
        if name == "expand":
            owner.expanded = not owner.expanded
            self._stop_scrolling()
            self._place()
        elif name in self._actions:
            self._actions[name](list(owner.rows))
        elif self._enabled:
            tick = owner.ticked is not True
            for row in owner.rows:
                row.selected.set(tick)
            self._on_toggle()

    # ----- Drawing

    def _rebuild(self):
        """Draw everything again: other rows, another size or another theme."""
        self.canvas.delete("all")
        self.drawn.clear()
        if self._hover and not any(entry.owner is self._hover[0] for entry in self._entries):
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
        """Draw cards that came into view and drop those that left it."""
        top = self.canvas.canvasy(0)
        first = max(0, bisect_right(self._tops, top) - 2)
        last = min(len(self._entries), bisect_right(self._tops, top + self.canvas.winfo_height()) + 1)
        wanted = {entry.owner for entry in self._entries[first:last]}
        for owner in [owner for owner in self.drawn if owner not in wanted]:
            self.canvas.delete(f"card{self.drawn.pop(owner)}")
        for index in range(first, last):
            if self._entries[index].owner not in self.drawn:
                self._draw_entry(self._entries[index], index)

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

    def _draw_entry(self, entry: Entry, index: int):
        canvas, px, color, tag = self.canvas, self.px, self._apply_appearance_mode, f"card{index}"
        canvas.delete(tag)
        owner, group = entry.owner, entry.group
        self.drawn[owner] = index
        zones = self._zones(entry)
        card = zones["card"]
        middle = card.top + entry.height // 2

        def shape(left, top, width, height, radius, fill, border=None, border_width=0, behind=COLOR_CARD):
            picture = self._shape(width, height, radius, color(fill), color(border or fill), border_width, color(behind))
            canvas.create_image(left, top, image=picture, anchor="nw", tags=tag)

        def text(x, y, content, font, fill, anchor="center"):
            canvas.create_text(x, y, text=content, font=self._fonts[font], fill=color(fill), anchor=anchor, tags=tag)

        def badge(right, top, width, content):
            label, back, fore = content
            shape(right - px(width), top, px(width), px(22), px(11), back)
            text(right - px(width) // 2, top + px(11), label, "small", fore)
            return right - px(width + 6)

        shape(card.left, card.top, card.right - card.left, entry.height, px(10),
              COLOR_CARD, COLOR_BORDER, px(1), behind=COLOR_BG_ALT)
        self._draw_checkbox(shape, card.left + px(14), middle, owner.ticked, tag)

        if entry.is_file:
            left, room = zones["path"].left, zones["path"].right - zones["path"].left
            text(left, middle - (px(8) if owner.chip else 0), self._shorten(owner.path_text, "path", room), "path", COLOR_TEXT, "w")
            if owner.chip:
                text(left, middle + px(10), self._shorten(owner.chip, "chip", room), "chip", COLOR_TEXT_FAINT, "w")
            badge(badge(zones["open"].left - px(10), middle - px(11), 100, owner.badge), middle - px(11), 44, owner.arch_badge)
        else:
            thumb_w, thumb_h = px(THUMB_SIZE[0]), px(THUMB_SIZE[1])
            if owner.thumbnail is None:
                shape(px(59), middle - thumb_h // 2, thumb_w, thumb_h, px(6), COLOR_BG_ALT)
                if owner.no_image:
                    text(px(59) + thumb_w // 2, middle, "No image", "path", COLOR_TEXT_FAINT)
            else:
                canvas.create_image(px(59) + thumb_w // 2, middle, image=owner.thumbnail, tags=tag)
            left, room = px(TEXT_LEFT), card.right - px(RIGHT_SIDE + 12) - px(TEXT_LEFT)
            text(left, card.top + px(25), self._shorten(group.name or "Unknown game", "name", room), "name", COLOR_TEXT, "w")
            if owner is group:
                text(left, card.top + px(52), group.files_text, "files", COLOR_ACCENT_DARKER, "w")
            else:
                text(left, card.top + px(52), self._shorten(owner.game.path, "path", room), "path", COLOR_TEXT_DIM, "w")
            arch_width = 80 if "+" in owner.arch_badge[0] else 44
            badge(badge(card.right - px(10), card.top + px(8), 100, owner.badge), card.top + px(8), arch_width, owner.arch_badge)
            if owner.chip:
                text(card.right - px(10), card.top + px(46), self._shorten(owner.chip, "chip", px(RIGHT_SIDE)),
                     "chip", COLOR_TEXT_FAINT, "e")

        for name, label, font, fore, hover_fill in (
            ("open", "Open folder", "small", COLOR_TEXT, COLOR_CARD_HOVER),
            ("settings", ICON_SETTINGS, "gear", COLOR_TEXT, COLOR_CARD_HOVER),
            ("remove", "✕", "icon", COLOR_DANGER, COLOR_BADGE_HOVER_DANGER),
        ):
            zone = zones.get(name)
            if zone:
                shape(zone.left, zone.top, zone.right - zone.left, zone.bottom - zone.top, px(8),
                      hover_fill if self._hover == (owner, name) else COLOR_BG_ALT, COLOR_BORDER, px(1))
                text((zone.left + zone.right) // 2, (zone.top + zone.bottom) // 2, label, font,
                     fore if self._usable(name) else COLOR_TEXT_FAINT)

    def _draw_checkbox(self, shape: Callable, left: int, middle: int, ticked: bool | None, tag: str):
        """`ticked` is None when only some files of a game are: that is a dash."""
        px, box = self.px, self.px(22)
        top = middle - box // 2
        if ticked is False:
            shape(left, top, box, box, px(6), COLOR_CARD, COLOR_BORDER, px(2))
            return
        shape(left, top, box, box, px(6), COLOR_ACCENT)
        points = [(0.25, 0.52), (0.43, 0.70), (0.76, 0.32)] if ticked else [(0.27, 0.5), (0.73, 0.5)]
        self.canvas.create_line(
            *[n for x, y in points for n in (left + box * x, top + box * y)], tags=tag, width=px(2.4),
            fill=self._apply_appearance_mode(COLOR_ON_ACCENT), capstyle="round", joinstyle="round",
        )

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
