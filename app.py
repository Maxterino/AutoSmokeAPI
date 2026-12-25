"""AutoSmokeAPI - a GUI to apply SmokeAPI to many Steam games at once."""
from __future__ import annotations

import ctypes
import os
import queue
import sys
import threading
import tkinter as tk
import webbrowser
from ctypes import wintypes
from datetime import datetime
from enum import Enum, auto
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Callable, NamedTuple

import customtkinter as ctk

from PIL import Image

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    DND_AVAILABLE = True
except ImportError:
    DND_AVAILABLE = False

import images
from core import (
    APP_DIR,
    ARCH_32,
    ARCH_64,
    METHOD_HOOK,
    METHOD_PROXY,
    SMOKE_DLL_64,
    SMOKEAPI_DIR,
    STATUS_BROKEN,
    STATUS_FOREIGN,
    STATUS_MISSING,
    STATUS_PATCHED,
    STATUS_UNPATCHED,
    Game,
    PatchError,
    ScanHit,
    detect_game_name,
    find_all_steamapps,
    game_root_for,
    hook_conflict,
    load_state,
    locate_game_files,
    patch_game,
    revert_game,
    save_state,
    scan_for_steam_apis,
    steam_dll_for,
)
from dialogs import ask_game_settings, ask_online_warning
from game_files import HOOK_VALID_NAMES, GameFiles, walk_game
from online import OnlineChecker, OnlineInfo
from pe import file_version
from theme import (
    COLOR_BG,
    COLOR_BG_ALT,
    COLOR_CARD,
    COLOR_CARD_HOVER,
    COLOR_BORDER,
    COLOR_ON_ACCENT,
    COLOR_TEXT,
    COLOR_TEXT_DIM,
    COLOR_TEXT_FAINT,
    COLOR_ACCENT,
    COLOR_ACCENT_DARK,
    COLOR_ACCENT_DARKER,
    COLOR_DANGER,
    COLOR_BADGE_ARCH_X64,
    COLOR_BADGE_ARCH_X64_TEXT,
    COLOR_BADGE_ARCH_X86,
    COLOR_BADGE_ARCH_X86_TEXT,
    COLOR_BADGE_UNPATCHED,
    COLOR_BADGE_UNPATCHED_TEXT,
    COLOR_BADGE_MISSING,
    COLOR_BADGE_HOVER_DANGER,
    FONT_FAMILY,
    plain_button,
)
from updates import (
    APP_REPO,
    SMOKEAPI_REPO,
    ReleaseInfo,
    install_release,
    is_outdated,
    latest_release,
)
from version import APP_VERSION

LOGO_DIR = APP_DIR / "logo"
LOGO_ICO = LOGO_DIR / "smokeapilogotransparanticon.ico"

GUI_REPO_URL = f"https://github.com/{APP_REPO}"
SMOKEAPI_REPO_URL = f"https://github.com/{SMOKEAPI_REPO}"

if DND_AVAILABLE:
    class _DndCTk(ctk.CTk, TkinterDnD.DnDWrapper):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.TkdndVersion = TkinterDnD._require(self)
    RootCls = _DndCTk
else:
    RootCls = ctk.CTk


HOOK_FILE_AUTO = "Auto"
# How long Patch waits for anti-cheat lookups that aren't cached yet.
ONLINE_CHECK_SECONDS = 15.0


class Job(Enum):
    """What the app is busy with. Only one job runs at a time."""
    NONE = auto()
    SCAN = auto()
    PATCH = auto()  # patching or reverting
    UPDATE = auto()


class Tooltip:
    """Hover tooltip that appears after `delay_ms`, fading in/out smoothly."""

    # ~60 FPS animation steps (16 ms apart) totalling ~200 ms each way.
    _FADE_DURATION_MS = 200
    _FRAME_MS = 16
    _STEPS = max(1, _FADE_DURATION_MS // _FRAME_MS)

    def __init__(self, widget, text: str, delay_ms: int = 500, wraplength: int = 280):
        self.widget = widget
        self.text = text
        self.delay_ms = delay_ms
        self.wraplength = wraplength
        self._after_id: str | None = None
        self._fade_after: str | None = None
        self._tip: tk.Toplevel | None = None
        self._closing = False
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _event=None):
        self._cancel_open()
        self._after_id = self.widget.after(self.delay_ms, self._show)

    def _cancel_open(self):
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _cancel_fade(self):
        if self._fade_after is not None:
            try:
                self.widget.after_cancel(self._fade_after)
            except tk.TclError:
                pass
            self._fade_after = None

    def _show(self):
        if self._tip is not None or not self.widget.winfo_exists():
            return
        self._closing = False
        x = self.widget.winfo_rootx() + 24
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        self._tip = tip = tk.Toplevel(self.widget)
        tip.wm_overrideredirect(True)
        tip.wm_geometry(f"+{x}+{y}")
        tip.configure(bg="#2A332C")
        try:
            tip.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        inner = tk.Frame(tip, bg="#1F2A22", padx=10, pady=8)
        inner.pack(padx=1, pady=1)
        tk.Label(
            inner, text=self.text, bg="#1F2A22", fg="#FFFFFF",
            font=(FONT_FAMILY, 10), wraplength=self.wraplength,
            justify="left",
        ).pack()
        self._fade(step=0, direction=1)

    def _fade(self, *, step: int, direction: int):
        """direction=1 fades in, direction=-1 fades out then destroys."""
        if self._tip is None:
            return
        alpha = step / self._STEPS if direction > 0 else 1.0 - step / self._STEPS
        alpha = max(0.0, min(1.0, alpha))
        try:
            self._tip.attributes("-alpha", alpha)
        except tk.TclError:
            return
        if step < self._STEPS:
            self._fade_after = self.widget.after(
                self._FRAME_MS,
                lambda: self._fade(step=step + 1, direction=direction),
            )
        else:
            self._fade_after = None
            if direction < 0:
                # Fade-out finished, destroy the toplevel.
                try:
                    self._tip.destroy()
                except tk.TclError:
                    pass
                self._tip = None
                self._closing = False

    def _hide(self, _event=None):
        self._cancel_open()
        if self._tip is None or self._closing:
            return
        self._closing = True
        self._cancel_fade()
        self._fade(step=0, direction=-1)


class GameRow(ctk.CTkFrame):
    """One row in the games list."""

    def __init__(self, master, game: Game, on_remove, on_toggle, on_open_folder, on_settings, post):
        super().__init__(
            master,
            fg_color=COLOR_CARD,
            border_color=COLOR_BORDER,
            border_width=1,
            corner_radius=10,
            height=96,
        )
        self.game = game
        self._on_remove = on_remove
        self._on_toggle = on_toggle
        self._on_open_folder = on_open_folder
        self._on_settings = on_settings
        self._post = post  # runs a function on the UI thread
        self._enabled = True
        self.selected = tk.BooleanVar(value=True)
        self._thumb_image = None  # holds CTkImage to prevent GC
        self.pack_propagate(False)

        self._build()
        self._wire_card_click()
        self.refresh_status()
        self._load_thumbnail_async()

    def controls(self) -> list:
        return [self.checkbox, self.settings_btn, self.remove_btn]

    def set_enabled(self, enabled: bool):
        self._enabled = enabled
        for widget in self.controls():
            widget.configure(state="normal" if enabled else "disabled")

    def _toggle_selected(self, _event=None):
        if not self._enabled:
            return
        self.selected.set(not self.selected.get())
        self._on_toggle()

    def _wire_card_click(self):
        """Make the whole card act as a click-to-toggle area, except for the
        interactive controls (checkbox / open-folder / remove buttons).
        """
        targets = [
            self, self.thumb_label,
            self.name_label, self.path_label,
            self.arch_badge, self.status_badge, self.method_chip,
        ]
        for w in targets:
            try:
                w.bind("<Button-1>", self._toggle_selected)
                w.configure(cursor="hand2")
            except (tk.TclError, ValueError):
                pass

    def _build(self):
        # Pack the fixed-width sides FIRST so the expanding middle doesn't
        # claim their requested width.
        self.checkbox = ctk.CTkCheckBox(
            self,
            text="",
            variable=self.selected,
            command=self._on_toggle,
            width=26,
            checkbox_width=22,
            checkbox_height=22,
            corner_radius=6,
            border_width=2,
            fg_color=COLOR_ACCENT,
            hover_color=COLOR_ACCENT_DARK,
            border_color=COLOR_BORDER,
            checkmark_color=COLOR_ON_ACCENT,
        )
        self.checkbox.pack(side="left", padx=(14, 6), pady=10)

        self.thumb_label = ctk.CTkLabel(
            self,
            text="",
            width=92,
            height=43,  # 92x43 keeps Steam's 460x215 aspect ratio
            fg_color=COLOR_BG_ALT,
            corner_radius=6,
        )
        self.thumb_label.pack(side="left", padx=(4, 4), pady=10)

        right = ctk.CTkFrame(self, fg_color="transparent", width=170)
        right.pack(side="right", padx=(4, 10), pady=8, fill="y")
        right.pack_propagate(False)

        text_frame = ctk.CTkFrame(self, fg_color="transparent")
        text_frame.pack(side="left", fill="both", expand=True, padx=(4, 8), pady=10)

        self.name_label = ctk.CTkLabel(
            text_frame,
            text=self.game.name or "Unknown game",
            anchor="w",
            font=(FONT_FAMILY, 15, "bold"),
            text_color=COLOR_TEXT,
            justify="left",
        )
        self.name_label.pack(anchor="w", fill="x")

        self.path_label = ctk.CTkLabel(
            text_frame,
            text=self.game.path,
            anchor="w",
            font=(FONT_FAMILY, 11),
            text_color=COLOR_TEXT_DIM,
            justify="left",
        )
        self.path_label.pack(anchor="w", fill="x")

        badge_row = ctk.CTkFrame(right, fg_color="transparent")
        badge_row.pack(anchor="e")

        self.arch_badge = ctk.CTkLabel(
            badge_row,
            text="-",
            width=44,
            height=22,
            font=(FONT_FAMILY, 10, "bold"),
            text_color=COLOR_TEXT,
            fg_color=COLOR_BG_ALT,
            corner_radius=11,
        )
        self.arch_badge.pack(side="left", padx=(0, 6))

        self.status_badge = ctk.CTkLabel(
            badge_row,
            text="…",
            width=100,
            height=22,
            font=(FONT_FAMILY, 10, "bold"),
            text_color=COLOR_TEXT,
            fg_color=COLOR_BG_ALT,
            corner_radius=11,
        )
        self.status_badge.pack(side="left")

        # Small secondary line under the badges showing patch method + whether
        # SmokeAPI.config.json was deployed. Hidden when the game isn't patched.
        self.method_chip = ctk.CTkLabel(
            right,
            text="",
            font=(FONT_FAMILY, 9, "italic"),
            text_color=COLOR_TEXT_FAINT,
            anchor="e",
        )
        self.method_chip.pack(anchor="e", pady=(2, 0))

        actions = ctk.CTkFrame(right, fg_color="transparent")
        actions.pack(anchor="e", pady=(4, 0))

        open_btn = ctk.CTkButton(
            actions,
            text="Open folder",
            width=82,
            height=24,
            font=(FONT_FAMILY, 10, "bold"),
            text_color=COLOR_TEXT,
            fg_color=COLOR_BG_ALT,
            hover_color=COLOR_CARD_HOVER,
            border_color=COLOR_BORDER,
            border_width=1,
            corner_radius=8,
            command=self._on_open_folder,
        )
        open_btn.pack(side="left", padx=(0, 6))

        self.settings_btn = ctk.CTkButton(
            actions,
            text="⋯",
            width=24,
            height=24,
            font=(FONT_FAMILY, 11, "bold"),
            text_color=COLOR_TEXT,
            fg_color=COLOR_BG_ALT,
            hover_color=COLOR_CARD_HOVER,
            border_color=COLOR_BORDER,
            border_width=1,
            corner_radius=8,
            command=self._on_settings,
        )
        self.settings_btn.pack(side="left", padx=(0, 6))
        Tooltip(self.settings_btn, "Choose this game's .exe and see what was detected")

        self.remove_btn = ctk.CTkButton(
            actions,
            text="✕",
            width=24,
            height=24,
            font=(FONT_FAMILY, 11, "bold"),
            text_color=COLOR_DANGER,
            fg_color=COLOR_BG_ALT,
            hover_color=COLOR_BADGE_HOVER_DANGER,
            border_color=COLOR_BORDER,
            border_width=1,
            corner_radius=8,
            command=self._on_remove,
        )
        self.remove_btn.pack(side="left")

    def _load_thumbnail_async(self):
        if self.game.appid:
            images.fetch_async(
                self.game.appid, lambda path: self._post(lambda: self._apply_thumbnail(path))
            )

    def update_details(self, game: Game):
        """Take over what a new scan found out about this game."""
        if not self.game.exe_confirmed:
            self.game.exe_path = game.exe_path or self.game.exe_path
        self.game.hook_path = game.hook_path or self.game.hook_path
        self.game.anticheat = game.anticheat
        if game.appid and not self.game.appid:
            self.game.appid = game.appid
            self._load_thumbnail_async()
        self.refresh_status()

    def _apply_thumbnail(self, path: Path | None):
        if path is None or not self.winfo_exists():
            return
        try:
            img = Image.open(path).convert("RGB")
            img.thumbnail((92, 43), Image.LANCZOS)
            ctk_img = ctk.CTkImage(light_image=img, dark_image=img, size=img.size)
            self._thumb_image = ctk_img
            self.thumb_label.configure(image=ctk_img, text="")
        except (OSError, ValueError):
            pass

    def refresh_status(self):
        self.game.refresh()
        if self.game.arch == ARCH_64:
            self.arch_badge.configure(text="x64", fg_color=COLOR_BADGE_ARCH_X64, text_color=COLOR_BADGE_ARCH_X64_TEXT)
        elif self.game.arch == ARCH_32:
            self.arch_badge.configure(text="x86", fg_color=COLOR_BADGE_ARCH_X86, text_color=COLOR_BADGE_ARCH_X86_TEXT)
        else:
            self.arch_badge.configure(text="?", fg_color=COLOR_BG_ALT, text_color=COLOR_TEXT_DIM)

        status = self.game.status()
        if status == STATUS_PATCHED:
            self.status_badge.configure(text="PATCHED", fg_color=COLOR_ACCENT, text_color=COLOR_ON_ACCENT)
        elif status == STATUS_UNPATCHED:
            self.status_badge.configure(text="UNPATCHED", fg_color=COLOR_BADGE_UNPATCHED, text_color=COLOR_BADGE_UNPATCHED_TEXT)
        elif status == STATUS_MISSING:
            self.status_badge.configure(text="MISSING", fg_color=COLOR_BADGE_MISSING, text_color=COLOR_DANGER)
        elif status == STATUS_BROKEN:
            self.status_badge.configure(text="BROKEN", fg_color=COLOR_BADGE_MISSING, text_color=COLOR_DANGER)
        elif status == STATUS_FOREIGN:
            self.status_badge.configure(text="OTHER MOD", fg_color=COLOR_BADGE_ARCH_X86, text_color=COLOR_BADGE_ARCH_X86_TEXT)

        # Method + config chip: only meaningful while patched.
        if status == STATUS_PATCHED:
            chip = f"via {self.game.installed_as()}"
            if self.game.has_config():
                chip += "  +  config"
            self.method_chip.configure(text=chip)
        else:
            self.method_chip.configure(text="")

        self.name_label.configure(text=self.game.name or "Unknown game")
        self.path_label.configure(text=self.game.path)


class WindowFit(NamedTuple):
    # Sizes are in CustomTkinter units (before display scaling), x/y in pixels.
    width: int
    height: int
    min_width: int
    min_height: int
    x: int
    y: int


def work_area(window) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) of the main screen without the taskbar, in pixels."""
    if sys.platform == "win32":
        rect = wintypes.RECT()
        spi_getworkarea = 0x30
        if ctypes.windll.user32.SystemParametersInfoW(spi_getworkarea, 0, ctypes.byref(rect), 0):
            return rect.left, rect.top, rect.right, rect.bottom
    return 0, 0, window.winfo_screenwidth(), window.winfo_screenheight()


def fit_window(area: tuple[int, int, int, int], scaling: float) -> WindowFit:
    """Size and centre the window so it fits the screen at any display scaling."""
    left, top, right, bottom = area
    border, title_bar = 16, 40
    room_w = int((right - left) / scaling) - border
    room_h = int((bottom - top) / scaling) - title_bar
    width, height = min(720, room_w), min(900, room_h)
    return WindowFit(
        width, height, min(640, room_w), min(560, room_h),
        x=left + int(((right - left) - width * scaling) / 2),
        y=top + int(((bottom - top) - (height + title_bar) * scaling) / 2),
    )


class App(RootCls):
    def __init__(self):
        super().__init__()

        ctk.set_widget_scaling(1.0)
        ctk.set_window_scaling(1.0)

        self.state_obj, self._state_warning = load_state()
        ctk.set_appearance_mode(self.state_obj.appearance_mode)

        self.title("AutoSmokeAPI")
        self.configure(fg_color=COLOR_BG)
        self._fit = fit_window(work_area(self), ctk.ScalingTracker.get_window_scaling(self))
        self.minsize(self._fit.min_width, self._fit.min_height)
        self.geometry(f"{self._fit.width}x{self._fit.height}+{self._fit.x}+{self._fit.y}")

        self._apply_window_icon()

        self.rows: dict[str, GameRow] = {}
        self.deploy_config_var = tk.BooleanVar(value=self.state_obj.deploy_config)
        self._job = Job.NONE
        self._cancel = threading.Event()  # asks the running job to stop early
        self._closing = False
        self._destroyed = False
        self._save_error_shown = False
        # Worker threads must not touch widgets, not even through after(). They
        # put functions here and the UI thread runs them.
        self._ui_queue: queue.SimpleQueue = queue.SimpleQueue()

        self._online = OnlineChecker()

        self._build_ui()

        for g in self.state_obj.games:
            self._add_game(g, persist=False)
        self._look_up_online(self.state_obj.games)
        if self._state_warning:
            self.log(self._state_warning)
            self._set_status("The saved game list was damaged - see Activity log.")
        self._run_ui_queue()

        if DND_AVAILABLE:
            self.drop_target_register(DND_FILES)  # type: ignore[attr-defined]
            self.dnd_bind("<<Drop>>", self._on_drop)  # type: ignore[attr-defined]

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(400, self._check_updates_async)

        # Some Windows shells leave the window minimized when launched from a
        # non-foreground process; force it forward.
        self.after(50, self._raise_window)

    def _raise_window(self):
        try:
            self.deiconify()
            self.lift()
            self.focus_force()
            # Topmost flip pops the window above others without pinning it.
            self.attributes("-topmost", True)
            self.after(150, lambda: self.attributes("-topmost", False))
        except tk.TclError:
            pass

    def _apply_window_icon(self):
        # AppUserModelID makes the taskbar group the window under our own
        # icon instead of Python's.
        if sys.platform == "win32":
            try:
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                    "Maxterino.AutoSmokeAPI.1"
                )
            except (OSError, AttributeError):
                pass

        if LOGO_ICO.exists():
            try:
                self.iconbitmap(str(LOGO_ICO))
            except tk.TclError:
                pass

    def _build_ui(self):
        self._build_header()
        underline = ctk.CTkFrame(self, height=2, fg_color=COLOR_ACCENT)
        underline.pack(side="top", fill="x", padx=24, pady=(8, 0))
        self._build_action_bar()
        self._build_options_row()
        # Footer + log first (side=bottom) so they reserve their height;
        # games then fills the middle via expand=True.
        self._build_footer()
        self._build_log_panel()
        self._build_games_section()

    def _build_header(self):
        header = ctk.CTkFrame(self, fg_color="transparent", height=84)
        header.pack(side="top", fill="x", padx=24, pady=(20, 0))
        header.pack_propagate(False)
        header.grid_columnconfigure(0, weight=1)

        title_row = ctk.CTkFrame(header, fg_color="transparent")
        title_row.grid(row=0, column=0, sticky="ew")
        title_row.grid_columnconfigure(2, weight=1)

        dot = ctk.CTkFrame(title_row, width=14, height=14, corner_radius=7, fg_color=COLOR_ACCENT)
        dot.grid(row=0, column=0, padx=(0, 10), pady=(6, 0))

        ctk.CTkLabel(
            title_row,
            text="AutoSmokeAPI",
            font=(FONT_FAMILY, 26, "bold"),
            text_color=COLOR_TEXT,
        ).grid(row=0, column=1, sticky="w")

        version_box = ctk.CTkFrame(header, fg_color="transparent")
        version_box.grid(row=0, column=1, rowspan=2, sticky="ne", pady=(4, 0))

        self.version_label = ctk.CTkLabel(
            version_box,
            text="",
            height=18,
            font=(FONT_FAMILY, 11),
            text_color=COLOR_TEXT_FAINT,
            anchor="e",
        )
        self.version_label.pack(side="top", anchor="e")

        # Both stay hidden until the check at startup finds something newer.
        self.app_update_link = ctk.CTkLabel(
            version_box,
            text="",
            height=18,
            font=(FONT_FAMILY, 11, "bold", "underline"),
            text_color=COLOR_ACCENT_DARKER,
            cursor="hand2",
        )
        self.app_update_link.bind("<Button-1>", self._open_app_release)
        Tooltip(self.app_update_link, "Opens the AutoSmokeAPI download page in your browser")

        self.update_btn = ctk.CTkButton(
            version_box,
            text="Update SmokeAPI",
            command=self._on_update_smokeapi,
            height=22,
            corner_radius=11,
            font=(FONT_FAMILY, 10, "bold"),
            text_color=COLOR_ON_ACCENT,
            fg_color=COLOR_ACCENT,
            hover_color=COLOR_ACCENT_DARK,
            border_width=0,
        )
        self._smokeapi_release: ReleaseInfo | None = None

        ctk.CTkLabel(
            header,
            text="Apply SmokeAPI to many Steam games at once.",
            font=(FONT_FAMILY, 12),
            text_color=COLOR_TEXT_DIM,
            anchor="w",
            justify="left",
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))

    def _build_action_bar(self):
        # Layout: select | scan | <spacer> | patch | revert
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(side="top", fill="x", padx=24, pady=(14, 6))
        bar.grid_columnconfigure(2, weight=1)

        self.select_btn = plain_button(
            bar, "+  Select game", self._on_select_game,
            width=140, height=44, corner_radius=10, font=(FONT_FAMILY, 12, "bold"),
        )
        self.select_btn.grid(row=0, column=0, padx=(0, 8), sticky="w")

        self.scan_btn = plain_button(
            bar, "Auto-scan Steam", self._on_scan_steam,
            width=150, height=44, corner_radius=10, font=(FONT_FAMILY, 12, "bold"),
        )
        self.scan_btn.grid(row=0, column=1, padx=(0, 8), sticky="w")

        self.patch_btn = ctk.CTkButton(
            bar,
            text="Patch",
            command=self._on_patch,
            width=170,
            height=44,
            corner_radius=10,
            font=(FONT_FAMILY, 16, "bold"),
            text_color=COLOR_ON_ACCENT,
            fg_color=COLOR_ACCENT,
            hover_color=COLOR_ACCENT_DARK,
            border_width=0,
        )
        self.patch_btn.grid(row=0, column=3, padx=(0, 8), sticky="e")

        self.revert_btn = ctk.CTkButton(
            bar,
            text="Revert",
            command=self._on_revert,
            width=120,
            height=44,
            corner_radius=10,
            font=(FONT_FAMILY, 13, "bold"),
            text_color=COLOR_DANGER,
            fg_color=COLOR_BG,
            hover_color=COLOR_BADGE_HOVER_DANGER,
            border_color=COLOR_DANGER,
            border_width=2,
        )
        self.revert_btn.grid(row=0, column=4, sticky="e")

    def _build_options_row(self):
        # Row 1: list-selection helpers on the left, deploy-config on the right.
        row1 = ctk.CTkFrame(self, fg_color="transparent")
        row1.pack(side="top", fill="x", padx=24, pady=(0, 4))
        row1.grid_columnconfigure(4, weight=1)

        self.select_all_btn = ctk.CTkButton(
            row1, text="Select all", width=82, height=28,
            command=lambda: self._set_all_selected(True),
            corner_radius=8, font=(FONT_FAMILY, 11, "bold"),
            text_color=COLOR_TEXT_DIM,
            fg_color=COLOR_BG, hover_color=COLOR_CARD_HOVER,
            border_color=COLOR_BORDER, border_width=1,
        )
        self.select_all_btn.grid(row=0, column=0, padx=(0, 6))

        self.select_none_btn = ctk.CTkButton(
            row1, text="Deselect all", width=92, height=28,
            command=lambda: self._set_all_selected(False),
            corner_radius=8, font=(FONT_FAMILY, 11, "bold"),
            text_color=COLOR_TEXT_DIM,
            fg_color=COLOR_BG, hover_color=COLOR_CARD_HOVER,
            border_color=COLOR_BORDER, border_width=1,
        )
        self.select_none_btn.grid(row=0, column=1, padx=(0, 6))

        self.refresh_btn = ctk.CTkButton(
            row1, text="Refresh", width=82, height=28,
            command=self._refresh_all,
            corner_radius=8, font=(FONT_FAMILY, 11, "bold"),
            text_color=COLOR_TEXT_DIM,
            fg_color=COLOR_BG, hover_color=COLOR_CARD_HOVER,
            border_color=COLOR_BORDER, border_width=1,
        )
        self.refresh_btn.grid(row=0, column=2, padx=(0, 6))

        self.remove_all_btn = ctk.CTkButton(
            row1, text="Remove all", width=92, height=28,
            command=self._on_remove_all,
            corner_radius=8, font=(FONT_FAMILY, 11, "bold"),
            text_color=COLOR_DANGER,
            fg_color=COLOR_BG, hover_color=COLOR_BADGE_HOVER_DANGER,
            border_color=COLOR_BORDER, border_width=1,
        )
        self.remove_all_btn.grid(row=0, column=3, sticky="w")

        # Row 2: patch method + deploy-config (both affect the next Patch click).
        row2 = ctk.CTkFrame(self, fg_color="transparent")
        row2.pack(side="top", fill="x", padx=24, pady=(0, 8))
        row2.grid_columnconfigure(3, weight=1)

        ctk.CTkLabel(
            row2, text="Method:",
            font=(FONT_FAMILY, 11, "bold"),
            text_color=COLOR_TEXT_DIM,
        ).grid(row=0, column=0, padx=(0, 6))

        self.method_var = tk.StringVar(value=self.state_obj.patch_method.capitalize() or "Proxy")
        self.method_menu = ctk.CTkOptionMenu(
            row2,
            values=["Proxy", "Hook"],
            variable=self.method_var,
            command=self._on_method_change,
            width=100, height=28,
            corner_radius=8,
            font=(FONT_FAMILY, 11, "bold"),
            text_color=COLOR_TEXT,
            fg_color=COLOR_BG,
            button_color=COLOR_BG_ALT,
            button_hover_color=COLOR_CARD_HOVER,
            dropdown_fg_color=COLOR_BG,
            dropdown_hover_color=COLOR_CARD_HOVER,
            dropdown_text_color=COLOR_TEXT,
        )
        self.method_menu.grid(row=0, column=1, padx=(0, 8))

        # Only shown in Hook mode, see _show_method_options.
        self.hook_file_box = ctk.CTkFrame(row2, fg_color="transparent")
        ctk.CTkLabel(
            self.hook_file_box, text="Hook file:",
            font=(FONT_FAMILY, 11, "bold"),
            text_color=COLOR_TEXT_DIM,
        ).pack(side="left", padx=(0, 6))
        self.hook_file_var = tk.StringVar(value=self.state_obj.hook_file or HOOK_FILE_AUTO)
        self.hook_file_menu = ctk.CTkOptionMenu(
            self.hook_file_box,
            values=[HOOK_FILE_AUTO, *HOOK_VALID_NAMES],
            variable=self.hook_file_var,
            command=self._on_hook_file_change,
            width=120, height=28,
            corner_radius=8,
            font=(FONT_FAMILY, 11, "bold"),
            text_color=COLOR_TEXT,
            fg_color=COLOR_BG,
            button_color=COLOR_BG_ALT,
            button_hover_color=COLOR_CARD_HOVER,
            dropdown_fg_color=COLOR_BG,
            dropdown_hover_color=COLOR_CARD_HOVER,
            dropdown_text_color=COLOR_TEXT,
        )
        self.hook_file_menu.pack(side="left")
        Tooltip(
            self.hook_file_menu,
            "The name SmokeAPI gets next to the game's .exe. Auto picks one the game "
            "loads and that isn't taken. If DLCs stay locked, try another name.",
            wraplength=320,
        )

        self.method_hint = ctk.CTkLabel(
            row2,
            text="",
            height=16,
            font=(FONT_FAMILY, 10, "italic"),
            text_color=COLOR_TEXT_FAINT,
        )
        self.method_hint.grid(row=1, column=0, columnspan=4, sticky="w")

        method_tooltip = (
            "Proxy mode (default): SmokeAPI replaces steam_api(64).dll directly.\n"
            "Works for most games whose steam_api lives next to the game .exe.\n\n"
            "Hook mode (Self-Hook): adds SmokeAPI next to the game's main .exe as\n"
            "version.dll, winhttp.dll or winmm.dll. Try this if proxy mode doesn't\n"
            "unlock DLCs - common when steam_api.dll is in a deep subfolder.\n\n"
            "You can switch methods anytime. Patching again installs the new one\n"
            "and removes the old one."
        )
        Tooltip(self.method_menu, method_tooltip, delay_ms=500, wraplength=340)
        Tooltip(self.method_hint, method_tooltip, delay_ms=500, wraplength=340)

        cfg_holder = ctk.CTkFrame(row2, fg_color="transparent")
        cfg_holder.grid(row=0, column=4, sticky="e")

        self.config_cb = ctk.CTkCheckBox(
            cfg_holder,
            text="Deploy SmokeAPI.config.json",
            variable=self.deploy_config_var,
            command=self._on_toggle_config,
            checkbox_width=18, checkbox_height=18,
            corner_radius=4, border_width=2,
            font=(FONT_FAMILY, 11),
            text_color=COLOR_TEXT_DIM,
            fg_color=COLOR_ACCENT, hover_color=COLOR_ACCENT_DARK,
            border_color=COLOR_BORDER, checkmark_color=COLOR_ON_ACCENT,
        )
        self.config_cb.pack(side="left")

        self._show_method_options()

        config_tooltip = (
            "SmokeAPI.config.json controls how SmokeAPI behaves:\n\n"
            "• logging - writes debug logs. Off unless you turn it on: it slows games down.\n"
            "• default_app_status - 'unlocked' (default), 'locked', or 'original'.\n"
            "• override_app_status / override_dlc_status - opt specific DLCs in or out.\n"
            "• auto_inject_inventory - injects inventory items the game queries for.\n"
            "• extra_dlcs - manually add DLC IDs for games whose API capped the response.\n\n"
            "Most users do NOT need this file. Only enable if you have a specific reason "
            "(e.g. troubleshooting, or a game with a hardcoded DLC list)."
        )
        Tooltip(self.config_cb, config_tooltip, delay_ms=500, wraplength=320)

    def _build_games_section(self):
        self.games_section = wrap = ctk.CTkFrame(self, fg_color="transparent")
        wrap.pack(side="top", fill="both", expand=True, padx=24, pady=(8, 6))
        wrap.grid_columnconfigure(0, weight=1)
        wrap.grid_rowconfigure(1, weight=1)

        title_row = ctk.CTkFrame(wrap, fg_color="transparent")
        title_row.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        title_row.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            title_row,
            text="Games",
            font=(FONT_FAMILY, 14, "bold"),
            text_color=COLOR_TEXT,
        ).grid(row=0, column=0, sticky="w")

        self.count_label = ctk.CTkLabel(
            title_row,
            text="0 added",
            font=(FONT_FAMILY, 11),
            text_color=COLOR_TEXT_FAINT,
        )
        self.count_label.grid(row=0, column=2, sticky="e")

        outer = ctk.CTkFrame(
            wrap,
            fg_color=COLOR_BG_ALT,
            border_color=COLOR_BORDER,
            border_width=1,
            corner_radius=12,
        )
        outer.grid(row=1, column=0, sticky="nsew")
        outer.grid_columnconfigure(0, weight=1)
        outer.grid_rowconfigure(0, weight=1)

        self.list_frame = ctk.CTkScrollableFrame(
            outer,
            fg_color="transparent",
            scrollbar_button_color=COLOR_ACCENT_DARK,
            scrollbar_button_hover_color=COLOR_ACCENT_DARKER,
        )
        self.list_frame.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)

        self.empty_label = ctk.CTkLabel(
            self.list_frame,
            text=(
                "No games added yet.\n\n"
                "Click  +  Select game  or  Auto-scan Steam\n"
                + ("…or drag a game folder or steam_api(64).dll onto this window."
                   if DND_AVAILABLE else "")
            ),
            font=(FONT_FAMILY, 13),
            text_color=COLOR_TEXT_FAINT,
            justify="center",
        )
        self.empty_label.pack(pady=80)

    def _build_log_panel(self):
        wrap = ctk.CTkFrame(self, fg_color="transparent")
        wrap.pack(side="bottom", fill="x", padx=24, pady=(6, 4))
        wrap.grid_columnconfigure(0, weight=1)

        head = ctk.CTkFrame(wrap, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew")
        head.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            head, text="Activity",
            font=(FONT_FAMILY, 13, "bold"),
            text_color=COLOR_TEXT,
        ).grid(row=0, column=0, sticky="w")

        clear_btn = ctk.CTkButton(
            head, text="Clear", width=56, height=22,
            command=self._clear_log,
            corner_radius=6,
            font=(FONT_FAMILY, 10, "bold"),
            text_color=COLOR_TEXT_DIM,
            fg_color=COLOR_BG, hover_color=COLOR_CARD_HOVER,
            border_color=COLOR_BORDER, border_width=1,
        )
        clear_btn.grid(row=0, column=1, sticky="e")

        log_outer = ctk.CTkFrame(
            wrap, fg_color=COLOR_BG_ALT,
            border_color=COLOR_BORDER, border_width=1,
            corner_radius=10,
            height=160 if self._fit.height >= 800 else 80,
        )
        log_outer.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        log_outer.grid_propagate(False)
        log_outer.grid_columnconfigure(0, weight=1)
        log_outer.grid_rowconfigure(0, weight=1)

        self.log_text = ctk.CTkTextbox(
            log_outer,
            fg_color=COLOR_BG_ALT,
            text_color=COLOR_TEXT,
            font=("Consolas", 10),
            wrap="word",
            border_width=0,
            scrollbar_button_color=COLOR_ACCENT_DARK,
            scrollbar_button_hover_color=COLOR_ACCENT_DARKER,
        )
        self.log_text.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
        self.log_text.configure(state="disabled")

    def _build_footer(self):
        footer = ctk.CTkFrame(self, fg_color="transparent", height=36)
        footer.pack(side="bottom", fill="x", padx=24, pady=(2, 14))
        footer.pack_propagate(False)
        footer.grid_columnconfigure(2, weight=1)

        # Left side: sun / moon theme toggles, then the status text.
        self.theme_box = ctk.CTkFrame(footer, fg_color="transparent")
        self.theme_box.grid(row=0, column=0, sticky="w", padx=(0, 10))

        self.sun_btn = ctk.CTkButton(
            self.theme_box,
            text="☀",
            width=26, height=26, corner_radius=6,
            font=(FONT_FAMILY, 14),
            text_color=COLOR_TEXT,
            fg_color="transparent",
            hover_color=COLOR_CARD_HOVER,
            border_width=0,
            command=lambda: self._set_appearance("light"),
        )
        self.sun_btn.pack(side="left")

        self.moon_btn = ctk.CTkButton(
            self.theme_box,
            text="🌙",
            width=26, height=26, corner_radius=6,
            font=(FONT_FAMILY, 13),
            text_color=COLOR_TEXT,
            fg_color="transparent",
            hover_color=COLOR_CARD_HOVER,
            border_width=0,
            command=lambda: self._set_appearance("dark"),
        )
        self.moon_btn.pack(side="left", padx=(2, 0))

        self.status_label = ctk.CTkLabel(
            footer,
            text="Ready",
            anchor="w",
            font=(FONT_FAMILY, 11),
            text_color=COLOR_TEXT_DIM,
        )
        self.status_label.grid(row=0, column=1, sticky="w")

        links_box = ctk.CTkFrame(footer, fg_color="transparent")
        links_box.grid(row=0, column=3, sticky="e")

        gui_link = ctk.CTkLabel(
            links_box,
            text="GUI by Maxterino",
            font=(FONT_FAMILY, 11, "underline"),
            text_color=COLOR_ACCENT_DARKER,
            cursor="hand2",
        )
        gui_link.pack(side="left", padx=(0, 12))
        gui_link.bind("<Button-1>", lambda _e: webbrowser.open(GUI_REPO_URL))

        smoke_link = ctk.CTkLabel(
            links_box,
            text="SmokeAPI by acidicoala",
            font=(FONT_FAMILY, 11, "underline"),
            text_color=COLOR_ACCENT_DARKER,
            cursor="hand2",
        )
        smoke_link.pack(side="left")
        smoke_link.bind("<Button-1>", lambda _e: webbrowser.open(SMOKEAPI_REPO_URL))

        self._refresh_theme_toggle()

    def _hide_empty(self):
        if self.empty_label is not None and self.empty_label.winfo_exists():
            self.empty_label.pack_forget()

    def _show_empty(self):
        if not self.rows:
            self.empty_label.pack(pady=80)

    # ----- Jobs and threads ----------------------------------------------------

    def _post(self, fn: Callable[[], None]):
        """Run `fn` on the UI thread soon. The only UI call workers may make."""
        self._ui_queue.put(fn)

    def _run_ui_queue(self):
        # Schedule first: a function that opens a dialog blocks this one.
        self.after(50, self._run_ui_queue)
        while not self._destroyed:
            try:
                fn = self._ui_queue.get_nowait()
            except queue.Empty:
                return
            fn()

    def job_controls(self) -> list:
        """Everything that must not be used while a job is running."""
        controls = [
            self.patch_btn, self.revert_btn, self.select_btn, self.scan_btn, self.refresh_btn,
            self.remove_all_btn, self.select_all_btn, self.select_none_btn,
            self.method_menu, self.hook_file_menu, self.config_cb, self.update_btn,
        ]
        for row in self.rows.values():
            controls += row.controls()
        return controls

    def _set_job(self, job: Job):
        self._job = job
        idle = job == Job.NONE
        for widget in self.job_controls():
            widget.configure(state="normal" if idle else "disabled")
        for row in self.rows.values():
            row.set_enabled(idle)
        if job == Job.SCAN:
            self.scan_btn.configure(state="normal", text="Cancel scan")
        else:
            self.scan_btn.configure(text="Auto-scan Steam")

    def _start_job(self, job: Job, status: str, work: Callable, done: Callable):
        """Run `work()` on a thread, then `done(result)` on the UI thread. The
        controls always come back, even if `work` raises.
        """
        self._cancel.clear()
        self._set_job(job)
        self._set_status(status)

        def run():
            try:
                result = work()
            except Exception as e:  # noqa: BLE001 - shown to the user
                message = f"UNEXPECTED {type(e).__name__}: {e}"
                self._post(lambda: self._finish_job(lambda: self._job_failed(message)))
            else:
                self._post(lambda: self._finish_job(lambda: done(result)))

        threading.Thread(target=run, daemon=True).start()

    def _finish_job(self, done: Callable[[], None]):
        self._set_job(Job.NONE)
        if self._closing:
            self._destroy_now()
        else:
            done()

    def _job_failed(self, message: str):
        self.log(message)
        self._set_status("Something went wrong - see Activity log.")

    def _is_busy(self) -> bool:
        if self._job == Job.NONE:
            return False
        self.log("Busy - wait until the current task is finished.")
        return True

    # ----- Game list -------------------------------------------------------------

    @staticmethod
    def _row_key(path: str) -> str:
        return os.path.normcase(os.path.abspath(path))

    def _add_game(self, game: Game, *, persist: bool = True) -> bool:
        """Add a game to the list. Returns False if it is already there."""
        key = self._row_key(game.path)
        if key in self.rows:
            return False
        if not game.name:
            game.name = detect_game_name(game.dll_path)

        self._hide_empty()
        row = GameRow(
            self.list_frame,
            game,
            on_remove=lambda: self._remove_game(key),
            on_toggle=self._update_count,
            on_open_folder=lambda: self._open_folder(game),
            on_settings=lambda: self._open_settings(row),
            post=self._post,
        )
        row.pack(fill="x", padx=2, pady=4)
        self.rows[key] = row

        if persist:
            self.state_obj.games.append(game)
            self._save()
        self._update_count()
        return True

    def _remove_game(self, key: str):
        if self._is_busy():
            return
        row = self.rows.pop(key, None)
        if row is None:
            return
        row.destroy()
        self.state_obj.games = [g for g in self.state_obj.games if g is not row.game]
        self._save()
        self._update_count()
        self._show_empty()
        self.log(f"Removed: {row.game.path}")

    def _update_count(self):
        total = len(self.rows)
        selected = sum(1 for r in self.rows.values() if r.selected.get())
        self.count_label.configure(text=f"{selected} selected · {total} added")

    def _set_all_selected(self, value: bool):
        for r in self.rows.values():
            r.selected.set(value)
        self._update_count()

    def _on_remove_all(self):
        if self._is_busy() or not self.rows:
            return
        n = len(self.rows)
        if not messagebox.askyesno(
            "Remove all games?",
            f"Remove all {n} game(s) from the list?\n\n"
            "This only clears them from this list - it does NOT revert any patches.\n"
            "Use 'Revert' first if you want to undo SmokeAPI on patched games.",
            parent=self,
        ):
            return
        for key in list(self.rows.keys()):
            row = self.rows.pop(key)
            row.destroy()
        self.state_obj.games.clear()
        self._save()
        self._update_count()
        self._show_empty()
        self.log(f"Removed all {n} game(s) from list.")

    def _refresh_all(self):
        for r in self.rows.values():
            r.refresh_status()
        self.log("Status refreshed for all games.")

    def _open_folder(self, game: Game):
        folder = game.folder
        if folder.exists():
            os.startfile(str(folder))  # type: ignore[attr-defined]
        else:
            self.log(f"Folder not found: {folder}")

    def _on_select_game(self):
        paths = filedialog.askopenfilenames(
            title="Select steam_api.dll or steam_api64.dll",
            filetypes=[("Steamworks DLL", "steam_api*.dll"), ("DLL files", "*.dll"), ("All files", "*.*")],
        )
        if paths:
            self._add_paths(paths)

    def _on_drop(self, event):
        # Tcl list: paths with spaces are wrapped in {braces}.
        self._add_paths(self.tk.splitlist(event.data))

    def _add_paths(self, paths):
        """Add steam_api DLLs, or every one found inside the given folders."""
        if self._is_busy():
            return
        known = set(self.rows)

        def work():
            games: dict[str, Game] = {}
            skipped: list[str] = []
            walks: dict[Path, GameFiles] = {}
            for path in map(Path, paths):
                dlls, problem = self._steam_dlls_at(path)
                if problem:
                    skipped.append(f"{path.name}: {problem}")
                for dll in dlls:
                    key = self._row_key(str(dll))
                    if key in known or key in games:
                        skipped.append(f"{dll.name}: already added")
                        continue
                    game = Game(path=str(dll))
                    root = game_root_for(dll)
                    walks[root] = locate_game_files(game, walks.get(root))
                    games[key] = game
            return list(games.values()), skipped

        def done(result):
            games, skipped = result
            added = sum(self._add_game(game) for game in games)
            self._look_up_online(games)
            if added:
                self.log(f"Added {added} game(s).")
            for line in skipped:
                self.log(f"Skipped - {line}")
            self._set_status(f"{added} game(s) added.")

        self._start_job(Job.SCAN, "Reading game folders…", work, done)

    def _look_up_online(self, games):
        """Check for anti-cheat in the background, so Patch doesn't have to wait."""
        self._online.prefetch([game.appid for game in games if game.appid])

    def _steam_dlls_at(self, path: Path) -> tuple[list[Path], str | None]:
        """Returns (DLLs to add, reason if there are none)."""
        if path.is_dir():
            dlls = walk_game(path, self._cancel.is_set).steam_dlls
            return dlls, None if dlls else "no steam_api DLL inside"
        if not path.exists():
            return [], "file not found"
        dll = steam_dll_for(path)
        return ([dll], None) if dll else ([], "not a steam_api DLL")

    def _on_scan_steam(self):
        if self._job == Job.SCAN:
            # Second click on the button cancels the running scan.
            self._cancel.set()
            self.scan_btn.configure(text="Cancelling…", state="disabled")
            return
        if self._is_busy():
            return
        self.log("Starting auto-scan…")

        def work():
            libraries = find_all_steamapps()
            if not libraries:
                return None
            self._log_async(f"Found {len(libraries)} library folder(s).")
            return scan_for_steam_apis(
                libraries, on_progress=self._log_async, cancel_check=self._cancel.is_set,
            )

        self._start_job(Job.SCAN, "Scanning Steam libraries…", work, self._scan_finished)

    def _scan_finished(self, hits: list[ScanHit] | None):
        if hits is None:
            self._set_status("No Steam libraries found.")
            messagebox.showwarning(
                "Steam not found",
                "Couldn't locate any Steam library folders. Add games manually via\n"
                "'+ Select game' or drag-and-drop instead.",
                parent=self,
            )
            return

        added = 0
        for hit in hits:
            game = hit.to_game()
            if self._add_game(game):
                added += 1
            else:
                self.rows[self._row_key(game.path)].update_details(game)
        self._save()
        self._look_up_online(hits)
        outcome = "Scan cancelled" if self._cancel.is_set() else "Scan complete"
        self._set_status(f"{outcome} - {added} new game(s) added, {len(hits)} total found.")
        self.log(f"Auto-scan: {added} added, {len(hits)} discovered.")

    # ----- Patch and revert --------------------------------------------------------

    def _selected_rows(self, action: str) -> list[GameRow]:
        if self._is_busy():
            return []
        rows = [r for r in self.rows.values() if r.selected.get()]
        if not rows:
            messagebox.showinfo("Nothing selected", f"Tick at least one game to {action}.", parent=self)
        return rows

    @staticmethod
    def _name_list(rows: list[GameRow]) -> str:
        names = "\n".join(f"  • {r.game.name}" for r in rows[:6])
        return names + (f"\n  …and {len(rows) - 6} more" if len(rows) > 6 else "")

    def _method_summary(self) -> str:
        if self._current_method() == METHOD_PROXY:
            return "The original Steamworks DLL will be renamed to *_o.dll."
        name = self._chosen_hook_file()
        how = f"as {name}" if name else "under a name the game loads"
        return f"SmokeAPI will be added next to each game's .exe {how}."

    def _on_patch(self):
        rows = self._selected_rows("patch")
        if not rows or not messagebox.askyesno(
            "Confirm patch",
            f"Apply SmokeAPI to {len(rows)} game(s)?\n\n{self._name_list(rows)}\n\n"
            f"{self._method_summary()}",
            parent=self,
        ):
            return
        method = self._current_method()

        def work():
            """Everything slow that has to happen before we can ask questions."""
            walks: dict[GameRow, GameFiles] = {}
            for row in rows:
                if self._cancel.is_set():
                    break
                game = row.game
                if method == METHOD_HOOK:
                    known = game.exe_confirmed and Path(game.exe_path).is_file()
                else:
                    known = bool(game.exe_path or game.hook_path)
                if not known:
                    walks[row] = locate_game_files(game)
            infos = self._online.check(
                [(row.game.appid, row.game.anticheat) for row in rows], ONLINE_CHECK_SECONDS,
            )
            return walks, dict(zip(rows, infos))

        self._start_job(
            Job.PATCH, "Checking the selected games…", work,
            lambda found: self._patch_checked(rows, method, *found),
        )

    def _patch_checked(
        self, rows: list[GameRow], method: str,
        walks: dict[GameRow, GameFiles], infos: dict[GameRow, OnlineInfo],
    ):
        rows = self._warn_about_online(rows, infos)
        hook_file = self._chosen_hook_file()
        if method == METHOD_HOOK:
            rows = self._ask_missing_exes(rows)
            if hook_file:
                rows = self._ask_to_replace(rows, hook_file)
        if not rows:
            self.log("Nothing left to patch.")
            self._set_status("Nothing patched.")
            return
        deploy_config = self.deploy_config_var.get()

        def patch(row: GameRow):
            patch_game(
                row.game, method=method, deploy_config=deploy_config,
                hook_dll_name=hook_file, files=walks.get(row),
            )
            self._log_async(f"Patched: {row.game.name} via {row.game.installed_as()}")

        self._run_bulk(rows, "Patch", patch)

    def _warn_about_online(self, rows: list[GameRow], infos: dict[GameRow, OnlineInfo]) -> list[GameRow]:
        """Returns the rows the user still wants to patch."""
        flagged = [row for row in rows if infos[row].reason() or not infos[row].checked]
        if not flagged:
            return rows
        answer = ask_online_warning(self, [(row.game.name, infos[row]) for row in flagged])
        if answer == "patch":
            return rows
        if answer == "skip":
            self.log(f"Skipped {len(flagged)} game(s) because of the online warning.")
            return [row for row in rows if row not in flagged]
        return []

    def _ask_missing_exes(self, rows: list[GameRow]) -> list[GameRow]:
        """Ask for each .exe we could not find. Returns the rows to continue with."""
        kept: list[GameRow] = []
        for row in rows:
            game = row.game
            if not Path(game.exe_path or "?").is_file():
                picked = filedialog.askopenfilename(
                    title=f"Pick the main .exe for: {game.name}",
                    initialdir=str(game_root_for(game.dll_path)),
                    filetypes=[("Executable", "*.exe"), ("All files", "*.*")],
                    parent=self,
                )
                if not picked:
                    self.log(f"Skipped (no .exe selected): {game.name}")
                    continue
                game.exe_path, game.exe_confirmed = str(Path(picked)), True
            kept.append(row)
        self._save()
        return kept

    def _ask_to_replace(self, rows: list[GameRow], hook_file: str) -> list[GameRow]:
        """The user picked this name themselves, so say so if a game already uses it."""
        taken = [row for row in rows if hook_conflict(row.game, hook_file)]
        if not taken or messagebox.askyesno(
            f"Replace {hook_file}?",
            f"These games already have their own {hook_file}:\n\n{self._name_list(taken)}\n\n"
            "Yes: use that name anyway. The existing file is backed up and put back when you revert.\n"
            "No: skip these games.",
            parent=self,
        ):
            return rows
        for row in taken:
            self.log(f"Skipped (already has a {hook_file}): {row.game.name}")
        return [row for row in rows if row not in taken]

    def _on_revert(self):
        rows = self._selected_rows("revert")
        if not rows or not messagebox.askyesno(
            "Confirm revert",
            f"Revert SmokeAPI on {len(rows)} game(s)?\n\n{self._name_list(rows)}\n\n"
            "The game's original files will be restored.",
            parent=self,
        ):
            return

        def revert(row: GameRow):
            revert_game(row.game)
            self._log_async(f"Reverted: {row.game.name}")

        self._run_bulk(rows, "Revert", revert)

    def _run_bulk(self, rows: list[GameRow], verb: str, action: Callable[[GameRow], None]):
        def work():
            ok = failed = 0
            for row in rows:
                if self._cancel.is_set():
                    break
                try:
                    action(row)
                    ok += 1
                except PatchError as e:
                    failed += 1
                    self._log_async(f"ERROR ({row.game.name}): {e}")
                except Exception as e:  # noqa: BLE001 - keep going with the other games
                    failed += 1
                    self._log_async(f"UNEXPECTED ({row.game.name}): {type(e).__name__}: {e}")
                # Save after every game, so a crash can't lose track of a patch.
                self._post(self._save)
                self._post(row.refresh_status)
            return ok, failed

        def done(result):
            ok, failed = result
            # Two rows can belong to one game, so one patch can change both.
            roots = {game_root_for(row.game.dll_path) for row in rows}
            for row in self.rows.values():
                if row not in rows and game_root_for(row.game.dll_path) in roots:
                    row.refresh_status()
            past = {"Patch": "Patched", "Revert": "Reverted"}[verb]
            self._set_status(f"{past} {ok} game(s)" + (f" - {failed} failed (see log)" if failed else ""))

        self._start_job(Job.PATCH, f"{verb}ing {len(rows)} game(s)…", work, done)

    def _current_method(self) -> str:
        return METHOD_HOOK if self.method_var.get().lower() == "hook" else METHOD_PROXY

    def _chosen_hook_file(self) -> str | None:
        name = self.hook_file_var.get()
        return None if name == HOOK_FILE_AUTO else name

    def _open_settings(self, row: GameRow):
        if self._is_busy():
            return
        game = row.game
        info = self._online.cached(game.appid, game.anticheat)
        if info.reason():
            online_text = f"Uses {info.reason()}"
        else:
            online_text = "No anti-cheat or online features found" if info.checked else "Not checked yet"
        choice = ask_game_settings(self, game, online_text)
        if choice is None:
            return
        if choice:
            game.exe_path, game.exe_confirmed = choice, True
            self.log(f"{game.name}: .exe set to {choice}")
            self._save()
            row.refresh_status()
            return

        def done(_files):
            self.log(f"{game.name}: detected .exe = {game.exe_path or 'none found'}")
            self._save()
            row.refresh_status()
            self._set_status("Ready")

        game.exe_confirmed = False
        self._start_job(Job.SCAN, f"Looking through {game.name}…", lambda: locate_game_files(game), done)

    def _on_toggle_config(self):
        self.state_obj.deploy_config = self.deploy_config_var.get()
        self._save()

    def _on_method_change(self, _choice: str = ""):
        self.state_obj.patch_method = self._current_method()
        self._save()
        self._show_method_options()

    def _on_hook_file_change(self, _choice: str = ""):
        self.state_obj.hook_file = self._chosen_hook_file() or ""
        self._save()

    def _show_method_options(self):
        """Show what belongs to the chosen method, and hint at what to try next."""
        if self._current_method() == METHOD_HOOK:
            self.hook_file_box.grid(row=0, column=2, sticky="w")
            self.method_hint.configure(text="Didn't work? Try another hook file, or Proxy mode")
        else:
            self.hook_file_box.grid_forget()
            self.method_hint.configure(text="Didn't work? Try Hook mode")

    def _set_appearance(self, mode: str):
        if mode not in ("light", "dark"):
            return
        ctk.set_appearance_mode(mode)
        self.state_obj.appearance_mode = mode
        self._save()
        self._refresh_theme_toggle()

    def _refresh_theme_toggle(self):
        """Highlight the active theme button with a lime-green outline."""
        active_lime = COLOR_ACCENT
        empty = ("#E1E6E1", "#2A332C")  # subtle outline for the inactive button
        if self.state_obj.appearance_mode == "dark":
            self.sun_btn.configure(border_width=1, border_color=empty)
            self.moon_btn.configure(border_width=2, border_color=active_lime)
        else:
            self.sun_btn.configure(border_width=2, border_color=active_lime)
            self.moon_btn.configure(border_width=1, border_color=empty)

    def log(self, message: str):
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{ts}] {message}\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _log_async(self, message: str):
        self._post(lambda: self.log(message))

    def _clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _set_status(self, text: str):
        self.status_label.configure(text=text)

    # ----- Updates -------------------------------------------------------------------

    def _check_updates_async(self):
        """Look for a newer AutoSmokeAPI and SmokeAPI. Runs at every start."""
        self._show_versions()

        def work():
            for repo, done in ((APP_REPO, self._app_checked), (SMOKEAPI_REPO, self._smokeapi_checked)):
                release = latest_release(repo)
                if release is not None:
                    self._post(lambda done=done, release=release: done(release))

        threading.Thread(target=work, daemon=True).start()

    def _show_versions(self, smokeapi_is_latest: bool = False):
        self._smokeapi_version = version = file_version(SMOKE_DLL_64)
        if version is None:
            smokeapi = "SmokeAPI version unknown"
        else:
            smokeapi = f"SmokeAPI {version.removesuffix('.0') if version.count('.') == 3 else version}"
            smokeapi += " (latest)" if smokeapi_is_latest else ""
        self.version_label.configure(text=f"AutoSmokeAPI {APP_VERSION}  ·  {smokeapi}")

    def _app_checked(self, release: ReleaseInfo):
        if is_outdated(APP_VERSION, release.tag):
            self.app_update_link.configure(text=f"Update available! {release.tag}")
            self.app_update_link.pack(side="top", anchor="e", after=self.version_label)
            self.log(f"AutoSmokeAPI {release.tag} is available (you have {APP_VERSION}).")

    def _open_app_release(self, _event=None):
        webbrowser.open(f"{GUI_REPO_URL}/releases/latest")

    def _smokeapi_checked(self, release: ReleaseInfo):
        if self._smokeapi_version is None:
            return
        if not is_outdated(self._smokeapi_version, release.tag):
            self._show_versions(smokeapi_is_latest=True)
        elif release.zip_url:
            self._smokeapi_release = release
            self.update_btn.configure(text=f"Update SmokeAPI to {release.tag}")
            self.update_btn.pack(side="top", anchor="e", pady=(2, 0))
            self.log(f"SmokeAPI {release.tag} is available (bundled: {self._smokeapi_version}).")

    def _on_update_smokeapi(self):
        release = self._smokeapi_release
        if release is None or self._is_busy():
            return
        tag = release.tag
        if not messagebox.askyesno(
            "Update SmokeAPI?",
            f"Download SmokeAPI {tag} and replace the bundled DLLs?\n\n"
            "Games you already patched keep working. Patch them again if you\n"
            "want them on the newer SmokeAPI too.\n\n"
            "The previous DLLs are backed up as smoke_api*.dll.bak so you can\n"
            "roll back manually if needed.",
            parent=self,
        ):
            return

        self.log(f"Updating SmokeAPI to {tag}")
        self._start_job(
            Job.UPDATE, f"Downloading SmokeAPI {tag}…",
            lambda: install_release(release, SMOKEAPI_DIR, on_progress=self._log_async),
            lambda result: self._update_finished(*result, tag),
        )

    def _update_finished(self, ok: bool, msg: str, tag: str):
        if not ok:
            self.log(f"Update FAILED: {msg}")
            self._set_status("Update failed - see Activity log.")
            messagebox.showerror(
                "Update failed",
                f"Couldn't update SmokeAPI:\n\n{msg}\n\nYour existing SmokeAPI files were not changed.",
                parent=self,
            )
            return
        self.log(f"Update OK: {msg}")
        self._set_status(f"SmokeAPI updated to {tag}.")
        self._smokeapi_release = None
        self.update_btn.pack_forget()
        self._show_versions(smokeapi_is_latest=True)
        messagebox.showinfo(
            "Update complete",
            f"SmokeAPI updated to {tag}.\n\n"
            "Newly patched games use it automatically. Games you already patched\n"
            "keep their current version until you patch them again.",
            parent=self,
        )

    def _save(self):
        error = save_state(self.state_obj)
        if error and not self._save_error_shown:
            self.log(f"{error}. Move AutoSmokeAPI to a folder you can write to, such as your Desktop.")
            self._set_status("The game list can't be saved - see Activity log.")
        self._save_error_shown = error is not None

    def _on_close(self):
        if self._job == Job.PATCH:
            # Never stop halfway through a game; _finish_job closes the window.
            self._closing = True
            self._cancel.set()
            self._set_status("Finishing current game…")
            return
        self._cancel.set()
        self._destroy_now()

    def _destroy_now(self):
        self._save()
        self._destroyed = True
        self.destroy()


def main():
    if not SMOKEAPI_DIR.exists():
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(
            "Missing SmokeAPI folder",
            f"Could not find SmokeAPI files at:\n{SMOKEAPI_DIR}\n\n"
            "The 'SmokeAPI' folder must sit next to AutoSmokeAPI.exe / app.py "
            "with smoke_api32.dll and smoke_api64.dll inside.",
        )
        return
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
