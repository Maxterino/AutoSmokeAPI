"""Pop-up windows that need more than a standard message box."""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog

import customtkinter as ctk

from core import Game, game_root_for
from theme import (
    COLOR_BG,
    COLOR_BORDER,
    COLOR_CARD_HOVER,
    COLOR_TEXT,
    COLOR_TEXT_DIM,
    FONT_FAMILY,
    accent_button,
    plain_button,
)


class _Dialog(ctk.CTkToplevel):
    """A modal window. Closing it any other way than a button means `result = None`."""

    def __init__(self, parent, title: str):
        super().__init__(parent, fg_color=COLOR_BG)
        self.title(title)
        self.resizable(False, False)
        self.result: str | None = None
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.bind("<Escape>", lambda _e: self.destroy())
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=20, pady=(18, 10))
        self.buttons = ctk.CTkFrame(self, fg_color="transparent")
        self.buttons.pack(fill="x", padx=20, pady=(4, 18))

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
