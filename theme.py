"""Colours, fonts and the two button styles used everywhere."""
from __future__ import annotations

import customtkinter as ctk

# Each color is (light_mode, dark_mode). CustomTkinter widgets that accept
# a tuple here will auto-switch when ctk.set_appearance_mode() changes.
COLOR_BG = ("#FFFFFF", "#0F1411")
COLOR_BG_ALT = ("#F5F7F5", "#1A201C")
COLOR_CARD = ("#FFFFFF", "#171E1A")
COLOR_CARD_HOVER = ("#F5FBEA", "#232B1F")
COLOR_BORDER = ("#E1E6E1", "#2A332C")
COLOR_TEXT = ("#0F1B12", "#E8EFE9")
COLOR_TEXT_DIM = ("#5B6B5F", "#9CA89F")
COLOR_TEXT_FAINT = ("#66726A", "#8A968C")
# The bright green is only for the Patch button and the "patched" badge, so
# they stand out. Everything else that needs a colour is lime.
COLOR_ACCENT = ("#00FF64", "#00FF64")
COLOR_ACCENT_DARK = ("#00C24C", "#00C24C")
COLOR_LIME = ("#C6F27E", "#B4DE73")
COLOR_LIME_DARK = ("#A3D94F", "#93BD54")
COLOR_LIME_TEXT = ("#4B7300", "#C3EC86")
# Text on top of either green. Both stay bright in dark mode.
COLOR_ON_ACCENT = ("#0F1B12", "#0F1B12")
COLOR_DANGER = ("#C4262C", "#FF6B70")

# Soft tints used for status badges (dark variants stay readable but distinct).
COLOR_BADGE_ARCH_X64 = ("#F0FADD", "#232E14")
COLOR_BADGE_ARCH_X64_TEXT = ("#4B7300", "#C3EC86")
COLOR_BADGE_ARCH_X86 = ("#FFF5DC", "#3A2F12")
COLOR_BADGE_ARCH_X86_TEXT = ("#8A6A0F", "#F5B454")
COLOR_BADGE_UNPATCHED = ("#E8ECEA", "#22282A")
COLOR_BADGE_UNPATCHED_TEXT = ("#3D4A40", "#A0AAA3")
COLOR_BADGE_MISSING = ("#FCE7E7", "#3A1E20")
COLOR_BADGE_HOVER_DANGER = ("#FCE7E7", "#3A1E20")

FONT_FAMILY = "Segoe UI"


def plain_button(parent, text: str, command, **options) -> ctk.CTkButton:
    style = dict(
        height=32, corner_radius=8, font=(FONT_FAMILY, 11, "bold"), text_color=COLOR_TEXT,
        fg_color=COLOR_BG, hover_color=COLOR_CARD_HOVER, border_color=COLOR_BORDER, border_width=1,
    )
    return ctk.CTkButton(parent, text=text, command=command, **{**style, **options})


def accent_button(parent, text: str, command, **options) -> ctk.CTkButton:
    style = dict(
        height=32, corner_radius=8, font=(FONT_FAMILY, 11, "bold"), text_color=COLOR_ON_ACCENT,
        fg_color=COLOR_LIME, hover_color=COLOR_LIME_DARK, border_width=0,
    )
    return ctk.CTkButton(parent, text=text, command=command, **{**style, **options})
