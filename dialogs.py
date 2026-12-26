"""Pop-up windows that need more than a standard message box."""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog

import customtkinter as ctk

from core import Game, game_root_for
from online import OnlineInfo
from theme import (
    COLOR_BG,
    COLOR_BG_ALT,
    COLOR_DANGER,
    COLOR_TEXT,
    COLOR_TEXT_DIM,
    FONT_FAMILY,
    LOGO_ICO,
    accent_button,
    plain_button,
)


class _Dialog(ctk.CTkToplevel):
    """A modal window. Closing it any other way than a button means `result = None`."""

    def __init__(self, parent, title: str):
        super().__init__(parent, fg_color=COLOR_BG)
        self.title(title)
        self.iconbitmap()
        self.resizable(False, False)
        self.result: str | None = None
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.bind("<Escape>", lambda _e: self.destroy())
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=20, pady=(18, 10))
        self.buttons = ctk.CTkFrame(self, fg_color="transparent")
        self.buttons.pack(fill="x", padx=20, pady=(4, 18))

    def iconbitmap(self, *_args, **_options):
        """Always our logo. CustomTkinter sets its own icon shortly after a window opens."""
        try:
            super().iconbitmap(str(LOGO_ICO))
        except tk.TclError:
            pass  # the file is missing

    def _close(self, result: str | None):
        self.result = result
        self.destroy()

    def _text(self, text: str, *, dim: bool = False, bold: bool = False) -> ctk.CTkLabel:
        label = ctk.CTkLabel(
            self.body, text=text, justify="left", anchor="w", wraplength=440,
            font=(FONT_FAMILY, 12, "bold" if bold else "normal"),
            text_color=COLOR_TEXT_DIM if dim else COLOR_TEXT,
        )
        label.pack(anchor="w", fill="x", pady=(0, 8))
        return label

    def ask(self) -> str | None:
        """Show the window in front of its parent and wait for an answer."""
        parent = self.master.winfo_toplevel()
        if parent.winfo_viewable():
            self.transient(parent)
        self.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width() - self.winfo_reqwidth()) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - self.winfo_reqheight()) // 3
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.after(20, self._take_focus)
        parent.wait_window(self)
        return self.result

    def _take_focus(self):
        try:
            self.lift()
            self.grab_set()
            self.focus_set()
        except tk.TclError:
            self.after(50, self._take_focus)  # not on screen yet


class GameSettingsDialog(_Dialog):
    """Shows what was detected for one game and lets the user pick the .exe.

    `result` is None for no change, "" for automatic, or the chosen path.
    """

    def __init__(self, parent, game: Game, online_text: str):
        super().__init__(parent, game.name or "Game settings")
        self._game = game
        self._choice: str | None = None

        self._text("Main .exe (used by Hook mode)", bold=True)
        self._exe_label = self._text("", dim=True)
        row = ctk.CTkFrame(self.body, fg_color="transparent")
        row.pack(anchor="w", pady=(0, 14))
        self.change_btn = plain_button(row, "Change…", self._change, width=90, height=28)
        self.change_btn.pack(side="left", padx=(0, 8))
        self.auto_btn = plain_button(row, "Detect automatically", self._automatic, width=150, height=28)
        self.auto_btn.pack(side="left")

        self._text("SmokeAPI", bold=True)
        installed = game.installed_as()
        self._text(f"Installed via {installed}" if installed else "Not installed", dim=True)
        self._text("Online", bold=True)
        self._text(online_text, dim=True)

        self.save_btn = accent_button(self.buttons, "Save", lambda: self._close(self._choice), width=90)
        self.save_btn.pack(side="right")
        self.cancel_btn = plain_button(self.buttons, "Cancel", self.destroy, width=90)
        self.cancel_btn.pack(side="right", padx=(0, 8))
        self._show_exe(game.exe_path, game.exe_confirmed)

    def _show_exe(self, path: str, chosen: bool):
        how = "chosen by you" if chosen else "detected automatically"
        self._exe_label.configure(text=f"{path}\n({how})" if path else "Not found yet")

    def _change(self):
        picked = filedialog.askopenfilename(
            title=f"Pick the main .exe for: {self._game.name}",
            initialdir=str(Path(self._game.exe_path).parent if self._game.exe_path
                           else game_root_for(self._game.dll_path)),
            filetypes=[("Executable", "*.exe"), ("All files", "*.*")],
            parent=self,
        )
        if picked:
            self._choice = str(Path(picked))
            self._show_exe(self._choice, True)

    def _automatic(self):
        self._choice = ""
        self._exe_label.configure(text="Will be detected automatically")


def ask_game_settings(parent, game: Game, online_text: str) -> str | None:
    return GameSettingsDialog(parent, game, online_text).ask()


def warning_text(flagged: list[tuple[str, OnlineInfo]]) -> tuple[str, list[str]]:
    """The warning and the list below it, for (name, info) of each flagged game."""
    risky = sorted((g for g in flagged if g[1].reason()), key=lambda g: not g[1].anticheat)
    unchecked = [name for name, info in flagged if not info.reason()]
    risk = "Patching could result in a ban. Patch at your own risk."
    if not risky:
        return (f"These games could not be checked for anti-cheat or online features. "
                f"If they have any: {risk[0].lower()}{risk[1:]}"), unchecked

    if len(risky) == 1:
        name, info = risky[0]
        intro, lines = f"You selected {name}. This game uses {info.reason()}. {risk}", []
    else:
        intro = f"You selected {len(risky)} games that use anti-cheat or online features. {risk}"
        lines = [f"{name}: {info.reason()}" for name, info in risky]
    if unchecked:
        lines += ["Could not be checked, so they may be online too:", *unchecked]
    return intro, lines


class OnlineWarningDialog(_Dialog):
    """`result` is "patch", "skip" (leave these games out) or None for cancel."""

    def __init__(self, parent, flagged: list[tuple[str, OnlineInfo]]):
        super().__init__(parent, "Online game warning")
        intro, lines = warning_text(flagged)
        self._text(intro, bold=True)
        if lines:
            box = ctk.CTkTextbox(
                self.body, width=440, height=min(220, 24 + 18 * len(lines)),
                font=(FONT_FAMILY, 11), text_color=COLOR_TEXT, fg_color=COLOR_BG_ALT, wrap="word",
            )
            box.insert("1.0", "\n".join(lines))
            box.configure(state="disabled")
            box.pack(fill="x", pady=(0, 4))

        self.cancel_btn = plain_button(self.buttons, "Cancel", self.destroy, width=90)
        self.cancel_btn.pack(side="left")
        self.skip_btn = accent_button(self.buttons, "Skip these games", lambda: self._close("skip"), width=140)
        self.skip_btn.pack(side="right")
        self.patch_btn = plain_button(
            self.buttons, "Patch anyway", lambda: self._close("patch"), width=120,
            text_color=COLOR_DANGER, border_color=COLOR_DANGER,
        )
        self.patch_btn.pack(side="right", padx=(0, 8))
        self.bind("<Return>", lambda _e: self._close("skip"))


def ask_online_warning(parent, flagged: list[tuple[str, OnlineInfo]]) -> str | None:
    return OnlineWarningDialog(parent, flagged).ask()
