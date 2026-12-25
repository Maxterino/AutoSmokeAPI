"""Look through a game's folder: Steamworks DLLs, the main .exe, hooks, anti-cheat."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from pe import ARCH_UNKNOWN, detect_pe_arch, is_smokeapi_dll, pe_imports

STEAM_DLL_NAMES = ("steam_api.dll", "steam_api64.dll")

# Windows DLL names SmokeAPI can stand in for in hook mode.
HOOK_VALID_NAMES = ("version.dll", "winhttp.dll", "winmm.dll")
# Unity games are reported to work with winhttp.dll where version.dll doesn't
# (https://github.com/Maxterino/AutoSmokeAPI/issues/1).
_UNITY_HOOK_ORDER = ("winhttp.dll", "version.dll", "winmm.dll")

# File or folder names (as prefixes) that give away an anti-cheat.
_ANTICHEAT_PREFIXES = {
    "easyanticheat": "Easy Anti-Cheat",
    "start_protected_game.exe": "Easy Anti-Cheat",
    "battleye": "BattlEye",
    "beservice": "BattlEye",
    "eaanticheat": "EA anticheat",
    "gameguard": "nProtect GameGuard",
    "xigncode": "XIGNCODE3",
    "anticheatexpert": "Anti-Cheat Expert",
}

# Subfolders that never hold anything we look for but can be huge.
_SKIP_SUBFOLDERS = frozenset([
    "saves", "savedata", "savegames", "saved", "logs", "cache", "caches",
    "tmp", "temp", "crashes", "crashreports", "crashdumps",
    "redist", "_commonredist", "directx", "vcredist",
    "thumbnails", "screenshots", "movies", "music", "soundtracks", "soundtrack",
    "videos", "wallpapers",
    ".git", ".svn", "node_modules", "__pycache__",
])
_MAX_DEPTH = 7

# Words in a filename that almost certainly mean "not the game itself".
_NOT_THE_GAME = (
    "launcher", "setup", "install", "unins", "redist", "directx", "prereq",
    "patcher", "updater", "selfupdate", "crash", "report", "cleanup", "touchup",
    "easyanticheat", "battleye", "beservice", "be_service", "start_protected",
    "dotnet", "server", "editor", "helper",
)


@dataclass
class GameFiles:
    steam_dlls: list[Path] = field(default_factory=list)
    exes: list[tuple[Path, int]] = field(default_factory=list)  # (path, size)
    hook_dlls: list[Path] = field(default_factory=list)  # SmokeAPI under a hook name
    anticheat: set[str] = field(default_factory=set)


def walk_game(root: Path, cancel_check: Callable[[], bool] | None = None) -> GameFiles:
    """Walk one game folder once and collect everything we need from it."""
    files = GameFiles()
    pending = [(str(root), 0)]
    while pending:
        if cancel_check and cancel_check():
            break
        folder, depth = pending.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    try:
                        _collect(entry, depth, files, pending)
                    except OSError:
                        continue
        except OSError:
            continue
    return files


def _collect(entry: os.DirEntry, depth: int, files: GameFiles, pending: list) -> None:
    name = entry.name.lower()
    for prefix, label in _ANTICHEAT_PREFIXES.items():
        if name.startswith(prefix):
            files.anticheat.add(label)
    if entry.is_dir(follow_symlinks=False):
        if depth < _MAX_DEPTH and name not in _SKIP_SUBFOLDERS:
            pending.append((entry.path, depth + 1))
    elif name in STEAM_DLL_NAMES:
        files.steam_dlls.append(Path(entry.path))
    elif name.endswith(".exe"):
        files.exes.append((Path(entry.path), entry.stat().st_size))
    elif name in HOOK_VALID_NAMES and is_smokeapi_dll(Path(entry.path)):
        files.hook_dlls.append(Path(entry.path))


def find_main_exe(files: GameFiles, root: Path) -> Path | None:
    """Best guess at the .exe that actually runs the game."""
    wanted = {detect_pe_arch(dll) for dll in files.steam_dlls} - {ARCH_UNKNOWN}

    def rank(item: tuple[Path, int]) -> tuple[bool, int, int]:
        path, size = item
        folders = [part.lower() for part in path.relative_to(root).parts[:-1]]
        score = -3 * len(folders)
        if path.stem.lower().endswith("-shipping"):
            score += 100  # Unreal Engine release build
        if (path.parent / f"{path.stem}_Data").is_dir():
            score += 80  # Unity
        if "binaries" in folders:
            score += 40
        return (not wanted or detect_pe_arch(path) in wanted), score, size

    candidates = [
        item for item in files.exes
        if not any(word in item[0].stem.lower() for word in _NOT_THE_GAME)
    ]
    return max(candidates, key=rank)[0] if candidates else None


def _loaded_dll_names(exe: Path) -> set[str]:
    """DLLs the .exe imports, directly or through DLLs shipped next to it."""
    names: set[str] = set()
    pending, seen = [exe], set()
    while pending:
        current = pending.pop()
        if current.name.lower() in seen:
            continue
        seen.add(current.name.lower())
        imported = pe_imports(current)
        names |= imported
        pending += [
            exe.parent / name for name in imported
            if name not in HOOK_VALID_NAMES and (exe.parent / name).is_file()
        ]
    return names


def choose_hook_name(exe: Path) -> str | None:
    """Pick the hook DLL name this game is most likely to load.

    Never picks a name the game or another mod already uses. Returns None if
    that leaves nothing.
    """
    is_unity = (exe.parent / "UnityPlayer.dll").exists()
    order = _UNITY_HOOK_ORDER if is_unity else HOOK_VALID_NAMES
    loaded = _loaded_dll_names(exe).intersection(order)
    for name in order:
        target = exe.parent / name
        if loaded and name not in loaded:
            continue
        if not target.exists() or is_smokeapi_dll(target):
            return name
    return None
