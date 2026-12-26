"""Core logic for AutoSmokeAPI: PE detection, patching, scanning, persistence."""
from __future__ import annotations

import filecmp
import hashlib
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, asdict, field
from enum import Enum, auto
from pathlib import Path
from typing import Callable, Iterable

from game_files import (
    HOOK_VALID_NAMES,
    STEAM_DLL_NAMES,
    GameFiles,
    choose_hook_name,
    find_main_exe,
    walk_game,
)
from pe import (
    ARCH_32,
    ARCH_64,
    ARCH_UNKNOWN,
    detect_pe_arch,
    is_smokeapi_dll,
    is_valve_signed,
)

# APP_DIR: bundled read-only data (lives in PyInstaller's _MEIPASS when frozen).
# USER_DIR: writable state next to the .exe; survives across runs.
APP_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
if getattr(sys, "frozen", False):
    USER_DIR = Path(sys.executable).resolve().parent
else:
    USER_DIR = Path(__file__).resolve().parent

SMOKEAPI_DIR = APP_DIR / "SmokeAPI"
SMOKE_DLL_32 = SMOKEAPI_DIR / "smoke_api32.dll"
SMOKE_DLL_64 = SMOKEAPI_DIR / "smoke_api64.dll"
CONFIG_NAME = "SmokeAPI.config.json"
SMOKE_CONFIG = SMOKEAPI_DIR / CONFIG_NAME

STATE_FILE = USER_DIR / "autosmokeapi_state.json"

STATUS_PATCHED = "patched"
STATUS_UNPATCHED = "unpatched"
STATUS_MISSING = "missing"
STATUS_BROKEN = "broken"    # half a patch: SmokeAPI or the original is gone
STATUS_FOREIGN = "foreign"  # someone else's DLL sits on top of a backup

METHOD_PROXY = "proxy"
METHOD_HOOK = "hook"

# Where a game's own version.dll etc. goes while SmokeAPI uses that name.
HOOK_BACKUP_SUFFIX = ".autosmokeapi-backup"


def steam_dll_kind(path: Path) -> str | None:
    """Return '64' if path is steam_api64.dll, '32' if steam_api.dll, else None."""
    n = path.name.lower()
    if n == "steam_api64.dll":
        return "64"
    if n == "steam_api.dll":
        return "32"
    return None


def steam_dll_for(path: Path) -> Path | None:
    """The steam_api DLL a path stands for: itself, or the one a *_o.dll backs up."""
    name = path.name.lower()
    if name in ("steam_api_o.dll", "steam_api64_o.dll"):
        return path.with_name(name.replace("_o.dll", ".dll"))
    return path if steam_dll_kind(path) else None


def backup_path_for(steam_dll: Path) -> Path:
    """The _o (original) backup path that proxy mode uses."""
    kind = steam_dll_kind(steam_dll)
    if kind == "64":
        return steam_dll.with_name("steam_api64_o.dll")
    if kind == "32":
        return steam_dll.with_name("steam_api_o.dll")
    raise ValueError(f"Not a recognized Steamworks DLL: {steam_dll.name}")


def _smoke_dll_or_error(arch: str) -> Path:
    source = {ARCH_32: SMOKE_DLL_32, ARCH_64: SMOKE_DLL_64}[arch]
    if not source.exists():
        raise PatchError(f"Missing SmokeAPI DLL: {source}")
    return source


@dataclass
class Game:
    """A tracked steam_api.dll / steam_api64.dll location."""
    path: str
    name: str = ""
    arch: str = ARCH_UNKNOWN
    appid: str = ""  # Steam app ID, used for the header image lookup
    # The game's main .exe. A guess unless exe_confirmed says the user chose it.
    exe_path: str = ""
    exe_confirmed: bool = False
    # The SmokeAPI DLL installed for hook mode, "" if none.
    hook_path: str = ""
    # Hash of the SmokeAPI.config.json we last wrote, to tell it from an edited one.
    config_sha256: str = ""
    # Anti-cheat names recognised from files in the game folder.
    anticheat: list[str] = field(default_factory=list)

    @property
    def dll_path(self) -> Path:
        return Path(self.path)

    @property
    def folder(self) -> Path:
        return self.dll_path.parent

    @property
    def backup_path(self) -> Path:
        return backup_path_for(self.dll_path)

    def refresh(self) -> None:
        if self.dll_path.exists():
            self.arch = detect_pe_arch(self.dll_path)
        elif self.backup_path.exists():
            self.arch = detect_pe_arch(self.backup_path)
        if not self.name:
            self.name = detect_game_name(self.dll_path)
        hooks = find_hook_installs(self)
        self.hook_path = str(hooks[0]) if hooks else ""

    def installed_as(self) -> str:
        """How SmokeAPI is installed right now, e.g. "hook (winhttp.dll)", or ""."""
        found = ["proxy"] if proxy_state(self) == _Proxy.PATCHED else []
        found += [f"hook ({hook.name})" for hook in find_hook_installs(self)]
        return " + ".join(found)

    def has_config(self) -> bool:
        """True if an installed SmokeAPI DLL has a config file next to it."""
        folders = {hook.parent for hook in find_hook_installs(self)}
        if proxy_state(self) == _Proxy.PATCHED:
            folders.add(self.folder)
        return any((folder / CONFIG_NAME).is_file() for folder in folders)

    def status(self) -> str:
        state = proxy_state(self)
        if state == _Proxy.FOREIGN:
            return STATUS_FOREIGN
        if state in (_Proxy.NO_ORIGINAL, _Proxy.NO_DLL):
            return STATUS_BROKEN
        if state == _Proxy.PATCHED or find_hook_installs(self):
            return STATUS_PATCHED
        return STATUS_MISSING if state == _Proxy.MISSING else STATUS_UNPATCHED


class _Proxy(Enum):
    """What the game's steam_api DLL and its *_o.dll backup look like right now."""
    CLEAN = auto()        # game's own DLL, no backup
    PATCHED = auto()      # SmokeAPI on top of a backed-up original
    RESTORED = auto()     # Steam put a genuine DLL back; the backup is outdated
    FOREIGN = auto()      # unknown DLL on top of a backup, e.g. another unlocker
    NO_ORIGINAL = auto()  # SmokeAPI, but the original is nowhere to be found
    NO_DLL = auto()       # only the backup is left
    MISSING = auto()      # nothing here


def proxy_state(game: Game) -> _Proxy:
    """Look at the files themselves. A backup alone proves nothing: Steam or
    another tool may have replaced the DLL since we patched it.
    """
    dll, backup = game.dll_path, game.backup_path
    has_backup = backup.exists() and not is_smokeapi_dll(backup)
    if not dll.exists():
        return _Proxy.NO_DLL if has_backup else _Proxy.MISSING
    if is_smokeapi_dll(dll):
        return _Proxy.PATCHED if has_backup else _Proxy.NO_ORIGINAL
    if not has_backup:
        return _Proxy.CLEAN
    if _same_content(dll, backup) or is_valve_signed(dll):
        return _Proxy.RESTORED
    return _Proxy.FOREIGN


def _same_content(a: Path, b: Path) -> bool:
    try:
        return filecmp.cmp(a, b, shallow=False)
    except OSError:
        return False


def _steam_location(path: Path) -> tuple[Path, str] | None:
    """Split "...\\steamapps\\common\\<game>\\..." into (steamapps folder, game folder name)."""
    parts = path.parts
    for i in range(1, len(parts) - 1):
        if parts[i].lower() == "common" and parts[i - 1].lower() == "steamapps":
            return Path(*parts[:i]), parts[i + 1]
    return None


def detect_game_name(dll_path: Path) -> str:
    """The folder name under steamapps/common, or the nearest meaningful parent folder."""
    location = _steam_location(dll_path)
    if location:
        return location[1]
    for parent in dll_path.parents:
        n = parent.name.lower()
        if n and n not in {"bin", "binaries", "x64", "x86", "win64", "win32", "redist"}:
            return parent.name
    return dll_path.parent.name or "Unknown game"


def game_root_for(dll_path: Path) -> Path:
    """The game's own folder under steamapps/common, or the DLL's folder if unknown."""
    location = _steam_location(dll_path)
    return location[0] / "common" / location[1] if location else dll_path.parent


class PatchError(Exception):
    pass


# ----- File helpers ---------------------------------------------------------

_TEMP_SUFFIX = ".autosmokeapi-tmp"


def _file_error(action: str, error: OSError) -> PatchError:
    hint = ""
    if isinstance(error, PermissionError):
        hint = (" Close the game and try again. If it isn't running, "
                "run AutoSmokeAPI as administrator.")
    return PatchError(f"Could not {action}: {error}.{hint}")


def _remove_quietly(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _move_quietly(source: Path, target: Path) -> None:
    try:
        os.replace(source, target)
    except OSError:
        pass  # the caller already reports the original error


def _copy_beside(source: Path, target: Path) -> Path:
    """Copy `source` to a temporary file next to `target`, ready for os.replace."""
    temp = target.with_name(target.name + _TEMP_SUFFIX)
    try:
        shutil.copyfile(source, temp)
    except OSError as e:
        _remove_quietly(temp)
        raise _file_error(f"copy SmokeAPI to {target.parent}", e) from e
    return temp


# ----- Proxy mode -----------------------------------------------------------

_VERIFY_HINT = (
    "In Steam, open the game's Properties > Installed Files and choose "
    "'Verify integrity of game files', then try again."
)


def _refuse_foreign(game: Game) -> PatchError:
    return PatchError(
        f"{game.dll_path.name} belongs to another unlocker or mod, so it was left alone. "
        f"Remove that first. {_VERIFY_HINT}"
    )


def _refuse_no_original(game: Game) -> PatchError:
    return PatchError(f"SmokeAPI is installed but the original {game.dll_path.name} is gone. {_VERIFY_HINT}")


def _patch_proxy(game: Game) -> None:
    dll, backup = game.dll_path, game.backup_path
    state = proxy_state(game)
    if state == _Proxy.MISSING:
        raise PatchError(f"DLL not found: {dll}")
    if state == _Proxy.FOREIGN:
        raise _refuse_foreign(game)
    if state == _Proxy.NO_ORIGINAL:
        raise _refuse_no_original(game)

    dll_is_original = state in (_Proxy.CLEAN, _Proxy.RESTORED)
    arch = detect_pe_arch(dll if dll_is_original else backup)
    if arch == ARCH_UNKNOWN:
        raise PatchError(f"Could not determine architecture of {dll.name}")
    game.arch = arch

    temp = _copy_beside(_smoke_dll_or_error(arch), dll)
    moved = False
    try:
        if dll_is_original:
            os.replace(dll, backup)
            moved = True
        os.replace(temp, dll)
    except OSError as e:
        if moved:
            _move_quietly(backup, dll)
        _remove_quietly(temp)
        raise _file_error(f"replace {dll.name}", e) from e


def _revert_proxy(game: Game) -> bool:
    """Undo proxy mode. Returns False if there was nothing to undo."""
    dll, backup = game.dll_path, game.backup_path
    state = proxy_state(game)
    if state == _Proxy.FOREIGN:
        raise _refuse_foreign(game)
    if state == _Proxy.NO_ORIGINAL:
        raise _refuse_no_original(game)
    try:
        if state in (_Proxy.PATCHED, _Proxy.NO_DLL):
            os.replace(backup, dll)
        elif state == _Proxy.RESTORED:
            backup.unlink()
        else:
            return False
    except OSError as e:
        raise _file_error(f"restore {dll.name}", e) from e
    return True


# ----- Hook mode ------------------------------------------------------------

def _hook_folders(game: Game) -> list[Path]:
    """Folders where a hook DLL for this game can be."""
    folders = [Path(p).parent for p in (game.hook_path, game.exe_path) if p]
    folders += [game_root_for(game.dll_path), game.folder]
    return list(dict.fromkeys(folders))


def find_hook_installs(game: Game) -> list[Path]:
    """SmokeAPI DLLs installed under a hook name, found by looking at the files."""
    paths = (folder / name for folder in _hook_folders(game) for name in HOOK_VALID_NAMES)
    return [p for p in paths if p.is_file() and is_smokeapi_dll(p)]


def locate_game_files(game: Game, files: GameFiles | None = None) -> GameFiles:
    """Fill in everything that can be learned from the game's folder: .exe,
    installed hook, anti-cheat and app ID. Walks the whole folder unless
    `files` is given, so don't call this on the UI thread.
    """
    root = game_root_for(game.dll_path)
    if files is None:
        files = walk_game(root)
    if not game.exe_confirmed:
        exe = find_main_exe(files, root)
        if exe is not None:
            game.exe_path = str(exe)
        elif not Path(game.exe_path).is_file():
            game.exe_path = ""
    hooks = find_hook_installs(game) or files.hook_dlls
    game.hook_path = str(hooks[0]) if hooks else ""
    game.anticheat = sorted(files.anticheat)
    game.appid = game.appid or detect_appid_for_dll(game.dll_path, game.exe_path) or ""
    return files


def hook_conflict(game: Game, name: str) -> Path | None:
    """The game's or another mod's own file that hooking as `name` would replace."""
    target = Path(game.exe_path).with_name(name) if game.exe_path else None
    return target if target and target.exists() and not is_smokeapi_dll(target) else None


def _hook_backup(hook: Path) -> Path:
    return hook.with_name(hook.name + HOOK_BACKUP_SUFFIX)


def _install_hook(game: Game, hook_dll_name: str | None) -> tuple[Path, bool]:
    """Put SmokeAPI next to the .exe. Returns (path, whether it was newly added)."""
    if not game.exe_path:
        raise PatchError("Hook mode needs the game's main .exe, and it could not be found")
    exe = Path(game.exe_path)
    if not exe.is_file():
        raise PatchError(f"Game .exe not found: {exe}")
    # The .exe is what loads the hook, so only its architecture matters. The
    # game may ship both steam_api.dll and steam_api64.dll.
    arch = detect_pe_arch(exe)
    if arch == ARCH_UNKNOWN:
        raise PatchError(f"Could not determine architecture of {exe.name}")

    name = hook_dll_name or choose_hook_name(exe)
    if name is None:
        raise PatchError(
            "Every hook file this game loads is already used by the game or another mod. "
            "Pick one yourself under 'Hook file' to replace it (a backup is kept)."
        )
    if name not in HOOK_VALID_NAMES:
        raise PatchError(f"Invalid hook DLL name: {name}")

    target = exe.parent / name
    backup = _hook_backup(target)
    is_new = not (target.exists() and is_smokeapi_dll(target))
    needs_backup = is_new and target.exists()
    if needs_backup and backup.exists():
        raise PatchError(f"There is already a backup of {name}: {backup}. Move it away first.")

    temp = _copy_beside(_smoke_dll_or_error(arch), target)
    moved = False
    try:
        if needs_backup:
            os.replace(target, backup)
            moved = True
        os.replace(temp, target)
    except OSError as e:
        if moved:
            _move_quietly(backup, target)
        _remove_quietly(temp)
        raise _file_error(f"write {target}", e) from e
    return target, is_new


def _remove_hook(hook: Path) -> None:
    """Delete our hook DLL, putting back the file it replaced, if any."""
    if not is_smokeapi_dll(hook):
        return
    backup = _hook_backup(hook)
    try:
        if backup.exists():
            os.replace(backup, hook)
        else:
            hook.unlink()
    except OSError as e:
        raise _file_error(f"remove {hook.name}", e) from e


def _tidy_hook_backups(game: Game) -> None:
    """Clear backups that Steam made pointless by restoring the original itself."""
    for folder in _hook_folders(game):
        for name in HOOK_VALID_NAMES:
            hook = folder / name
            backup = _hook_backup(hook)
            if not backup.exists():
                continue
            if not hook.exists():
                _move_quietly(backup, hook)
            elif _same_content(hook, backup):
                _remove_quietly(backup)


# ----- SmokeAPI.config.json -------------------------------------------------

def render_config() -> bytes:
    """The bundled config, but with logging off because it slows games down."""
    try:
        config = json.loads(SMOKE_CONFIG.read_text(encoding="utf-8"))
        config["logging"] = False
    except (OSError, ValueError, TypeError) as e:
        raise PatchError(f"Could not read the bundled config {SMOKE_CONFIG}: {e}") from e
    return (json.dumps(config, indent=2) + "\n").encode("utf-8")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_edited(game: Game, config: Path) -> bool:
    """True unless the file is exactly something this app put there."""
    try:
        current = config.read_bytes()
        if _sha256(current) == game.config_sha256:
            return False
        return current not in (SMOKE_CONFIG.read_bytes(), render_config())
    except (OSError, PatchError):
        return True


def _smokeapi_uses(folder: Path) -> bool:
    names = STEAM_DLL_NAMES + HOOK_VALID_NAMES
    return any((folder / n).is_file() and is_smokeapi_dll(folder / n) for n in names)


def _config_backups(folder: Path) -> list[Path]:
    """Set-aside configs, newest first."""
    return sorted(folder.glob(f"{CONFIG_NAME}.bak*"), key=lambda p: p.stat().st_mtime, reverse=True)


def _update_configs(game: Game, folders: list[Path], target: Path, new_config: bytes | None) -> None:
    """Make `target` the only config this game uses.

    An edited config always wins and moves along if the install moved. Files
    we wrote ourselves are replaced by `new_config`, or removed if it is None.
    """
    for folder in folders:
        config = folder / CONFIG_NAME
        if config == target or not config.is_file() or _smokeapi_uses(folder):
            continue
        if not _is_edited(game, config):
            config.unlink()
        elif not target.exists() or not _is_edited(game, target):
            os.replace(config, target)

    if target.exists() and _is_edited(game, target):
        return
    if new_config is None:
        target.unlink(missing_ok=True)
        return
    backups = _config_backups(target.parent)
    if backups:
        os.replace(backups[0], target)
        return
    temp = target.with_name(target.name + _TEMP_SUFFIX)
    temp.write_bytes(new_config)
    os.replace(temp, target)
    game.config_sha256 = _sha256(new_config)


def _retire_configs(game: Game, folders: list[Path]) -> None:
    """After a revert: remove our configs and set edited ones aside as .bak."""
    for folder in folders:
        config = folder / CONFIG_NAME
        if not config.is_file() or _smokeapi_uses(folder):
            continue
        if not _is_edited(game, config):
            config.unlink()
            continue
        backup, n = folder / f"{CONFIG_NAME}.bak", 2
        while backup.exists():
            backup, n = folder / f"{CONFIG_NAME}.bak{n}", n + 1
        os.replace(config, backup)


# ----- High-level patch/revert ---------------------------------------------

def _undo(action, argument) -> None:
    try:
        action(argument)
    except PatchError:
        pass  # the caller already reports the original error


def _locate_hooks(game: Game, *, need_exe: bool, files: GameFiles | None = None) -> list[Path]:
    """Every hook DLL to clean up. Walks the game folder only when needed."""
    known = game.exe_confirmed or (not need_exe and (game.exe_path or game.hook_path))
    # Look before locating too: that can change exe_path to a better guess.
    hooks = find_hook_installs(game)
    if not known:
        hooks += locate_game_files(game, files).hook_dlls + find_hook_installs(game)
    return list(dict.fromkeys(hooks))


def _check_proxy_can_be_removed(game: Game) -> None:
    state = proxy_state(game)
    if state == _Proxy.MISSING:
        raise PatchError(f"DLL not found: {game.dll_path}")
    if state == _Proxy.FOREIGN:
        raise _refuse_foreign(game)
    if state == _Proxy.NO_ORIGINAL:
        raise _refuse_no_original(game)


def patch_game(
    game: Game,
    *,
    method: str = METHOD_PROXY,
    deploy_config: bool = False,
    hook_dll_name: str | None = None,
    files: GameFiles | None = None,
) -> None:
    """Install SmokeAPI in `method` mode and remove it from the other mode.

    The new install goes in before the old one comes out, and is undone if
    that fails, so a game never loses a working patch. `hook_dll_name=None`
    picks a name automatically. Pass `files` to reuse an earlier walk.
    """
    if method not in (METHOD_PROXY, METHOD_HOOK):
        raise PatchError(f"Unknown patch method: {method}")

    new_config = render_config() if deploy_config else None
    old_hooks = _locate_hooks(game, need_exe=method == METHOD_HOOK, files=files)
    folders = list(dict.fromkeys([game.folder] + [hook.parent for hook in old_hooks]))

    if method == METHOD_PROXY:
        is_new = proxy_state(game) != _Proxy.PATCHED
        _patch_proxy(game)
        try:
            for hook in old_hooks:
                _remove_hook(hook)
        except PatchError:
            if is_new:
                _undo(_revert_proxy, game)
            raise
        game.hook_path = ""
    else:
        _check_proxy_can_be_removed(game)
        target, is_new = _install_hook(game, hook_dll_name)
        try:
            for hook in old_hooks:
                if hook != target:
                    _remove_hook(hook)
            _revert_proxy(game)
        except PatchError:
            if is_new:
                _undo(_remove_hook, target)
            raise
        game.hook_path = str(target)

    installed_in = Path(game.hook_path).parent if method == METHOD_HOOK else game.folder
    try:
        _update_configs(game, folders, installed_in / CONFIG_NAME, new_config)
    except OSError as e:
        raise PatchError(f"Patched, but could not update {CONFIG_NAME}: {e}") from e


def revert_game(game: Game) -> None:
    """Revert whichever patch is currently installed (or recorded). Cleans up
    any deployed SmokeAPI.config.json too.
    """
    # Hooks first: they can be removed even if the proxy side has to refuse.
    hooks = _locate_hooks(game, need_exe=False)
    folders = list(dict.fromkeys([game.folder] + [hook.parent for hook in hooks]))
    for hook in hooks:
        _remove_hook(hook)
    _tidy_hook_backups(game)
    game.hook_path = ""

    _revert_proxy(game)
    try:
        _retire_configs(game, folders)
    except OSError as e:
        raise PatchError(f"Reverted, but could not clean up {CONFIG_NAME}: {e}") from e


_VDF_PATH_RE = re.compile(r'"path"\s*"([^"]+)"', re.IGNORECASE)
_APPID_FILE_RE = re.compile(r'^appmanifest_(\d+)\.acf$', re.IGNORECASE)
_INSTALLDIR_RE = re.compile(r'"installdir"\s*"([^"]+)"', re.IGNORECASE)
_NAME_KV_RE = re.compile(r'"name"\s*"([^"]+)"', re.IGNORECASE)


def find_steam_install() -> Path | None:
    """Locate the Steam install directory via registry then common paths."""
    candidates: list[Path] = []
    try:
        import winreg  # type: ignore
        for hive, sub in (
            (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam"),
        ):
            try:
                with winreg.OpenKey(hive, sub) as k:
                    for value_name in ("SteamPath", "InstallPath"):
                        try:
                            v, _ = winreg.QueryValueEx(k, value_name)
                            if v:
                                candidates.append(Path(v))
                        except OSError:
                            pass
            except OSError:
                continue
    except ImportError:
        pass

    candidates.extend([
        Path(r"C:\Program Files (x86)\Steam"),
        Path(r"C:\Program Files\Steam"),
    ])
    for c in candidates:
        if (c / "steamapps").exists():
            return c
    return None


def steam_library_folders(steam_root: Path) -> list[Path]:
    """Read libraryfolders.vdf and return all library steamapps paths."""
    libs: list[Path] = [steam_root / "steamapps"]
    vdf = steam_root / "steamapps" / "libraryfolders.vdf"
    if not vdf.exists():
        return libs
    try:
        text = vdf.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return libs
    for match in _VDF_PATH_RE.finditer(text):
        raw = match.group(1).replace("\\\\", "\\")
        p = Path(raw) / "steamapps"
        if p.exists() and p not in libs:
            libs.append(p)
    return libs


def _candidate_drives() -> list[Path]:
    """Return all accessible drive roots on Windows (or '/' elsewhere)."""
    if os.name != "nt":
        return [Path("/")]
    import string
    drives: list[Path] = []
    for letter in string.ascii_uppercase:
        d = Path(f"{letter}:\\")
        try:
            if d.exists():
                drives.append(d)
        except OSError:
            continue
    return drives


def find_all_steamapps() -> list[Path]:
    """Find every steamapps folder we can: registry, VDF, and drive scan.

    Drive scan only checks a handful of well-known folder patterns (no deep
    walk), so it stays fast even on systems with many drives.
    """
    found: list[Path] = []
    seen: set[str] = set()

    def add(p: Path) -> None:
        if not p.exists() or not (p / "common").exists():
            return
        try:
            key = str(p.resolve()).lower()
        except OSError:
            key = str(p).lower()
        if key in seen:
            return
        seen.add(key)
        found.append(p)

    # Source 1: registry-detected Steam install + libraryfolders.vdf.
    steam = find_steam_install()
    if steam:
        for lib in steam_library_folders(steam):
            add(lib)

    # Source 2: common per-drive folder patterns, in case the user installed
    # Steam somewhere unusual (or has an extra library Steam doesn't know about).
    patterns = [
        ("Steam", "steamapps"),
        ("SteamLibrary", "steamapps"),
        ("Games", "Steam", "steamapps"),
        ("Games", "SteamLibrary", "steamapps"),
        ("Program Files (x86)", "Steam", "steamapps"),
        ("Program Files", "Steam", "steamapps"),
        ("steamapps",),
    ]
    for drive in _candidate_drives():
        for parts in patterns:
            add(drive.joinpath(*parts))

    return found


def parse_appmanifest(acf: Path) -> tuple[str, str, str] | None:
    """Read an appmanifest_*.acf file. Returns (appid, name, installdir) or None."""
    m = _APPID_FILE_RE.match(acf.name)
    if not m:
        return None
    appid = m.group(1)
    try:
        text = acf.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    inst_match = _INSTALLDIR_RE.search(text)
    name_match = _NAME_KV_RE.search(text)
    if not inst_match:
        return None
    return appid, (name_match.group(1) if name_match else ""), inst_match.group(1)


def build_appid_map(steamapps: Path) -> dict[str, tuple[str, str]]:
    """Map installdir.lower() -> (appid, game_name) from appmanifest files."""
    out: dict[str, tuple[str, str]] = {}
    try:
        for entry in steamapps.iterdir():
            if not entry.is_file():
                continue
            parsed = parse_appmanifest(entry)
            if parsed:
                appid, name, installdir = parsed
                out[installdir.lower()] = (appid, name)
    except OSError:
        pass
    return out


def detect_appid_for_dll(dll_path: Path, exe_path: str = "") -> str | None:
    """Look up the game's folder in Steam's appmanifest files, or else read a
    steam_appid.txt from the game's own folders.
    """
    location = _steam_location(dll_path)
    if location:
        steamapps, installdir = location
        info = build_appid_map(steamapps).get(installdir.lower())
        if info:
            return info[0]
    return _appid_from_file(dll_path, exe_path)


def _appid_from_file(dll_path: Path, exe_path: str = "") -> str | None:
    root = game_root_for(dll_path)
    folders = [dll_path.parent / "steam_settings"]
    for start in (dll_path, Path(exe_path)) if exe_path else (dll_path,):
        if start.is_relative_to(root):
            folders += [folder for folder in start.parents if folder.is_relative_to(root)]
    for folder in folders:
        try:
            with open(folder / "steam_appid.txt", encoding="ascii") as file:
                appid = file.read(32).strip()
        except (OSError, ValueError):
            continue
        # 480 is Valve's example game, which developers use as a stand-in.
        if appid.isdigit() and len(appid) <= 10 and appid != "480":
            return appid
    return None


@dataclass(frozen=True)
class ScanHit:
    """One Steamworks DLL found by a scan, plus what the walk learned about its game."""
    dll: Path
    appid: str  # "" if no appmanifest matches the game folder
    name: str
    exe_path: str = ""
    hook_path: str = ""
    anticheat: frozenset[str] = frozenset()

    def to_game(self) -> Game:
        return Game(path=str(self.dll), name=self.name, appid=self.appid,
                    exe_path=self.exe_path, hook_path=self.hook_path,
                    anticheat=sorted(self.anticheat))


def scan_for_steam_apis(
    libraries: Iterable[Path],
    on_progress: Callable[[str], None] = lambda _msg: None,
    cancel_check: Callable[[], bool] = lambda: False,
) -> list[ScanHit]:
    """Scan Steam libraries for games with Steamworks DLLs.

    `cancel_check()` returning True stops the scan and returns what was found
    so far, without the game that was being read at that moment.
    """
    hits: dict[str, ScanHit] = {}
    libraries = list(libraries)
    for number, lib in enumerate(libraries, 1):
        try:
            game_dirs = sorted(d for d in (lib / "common").iterdir() if d.is_dir())
        except OSError:
            continue
        appids = build_appid_map(lib)
        on_progress(f"[{number}/{len(libraries)}] Scanning {lib.parent} - {len(game_dirs)} games…")
        before = len(hits)
        for game_dir in game_dirs:
            files = walk_game(game_dir, cancel_check)
            if cancel_check():
                on_progress(f"Scan cancelled: {len(hits)} Steamworks DLL(s) found so far.")
                return list(hits.values())
            if not files.steam_dlls:
                continue
            appid, name = appids.get(game_dir.name.lower(), ("", ""))
            exe = find_main_exe(files, game_dir)
            for dll in files.steam_dlls:
                appid = appid or _appid_from_file(dll, str(exe or "")) or ""
                hits.setdefault(str(dll).lower(), ScanHit(
                    dll=dll, appid=appid, name=name or game_dir.name,
                    exe_path=str(exe) if exe else "",
                    hook_path=str(files.hook_dlls[0]) if files.hook_dlls else "",
                    anticheat=frozenset(files.anticheat),
                ))
        on_progress(f"  └─ {lib.parent.name}: {len(hits) - before} DLL(s) found")

    on_progress(f"Scan complete: {len(hits)} Steamworks DLL(s) across {len(libraries)} libraries.")
    return list(hits.values())


def _v11_hook_path(raw: dict) -> str:
    """v1.1 stored the .exe path and the hook's filename separately."""
    exe, name = _text(raw, "exe_path"), _text(raw, "hook_dll_name")
    return str(Path(exe).parent / name) if exe and name in HOOK_VALID_NAMES else ""


def _text(raw: dict, key: str) -> str:
    value = raw.get(key)
    return value if isinstance(value, str) else ""


def _game_from_dict(raw) -> Game | None:
    """Rebuild one saved game, or None if the entry is unusable."""
    if not isinstance(raw, dict):
        return None
    path = _text(raw, "path")
    if not path or steam_dll_kind(Path(path)) is None:
        return None
    return Game(
        path=path,
        name=_text(raw, "name"),
        arch=_text(raw, "arch") or ARCH_UNKNOWN,
        appid=_text(raw, "appid"),
        exe_path=_text(raw, "exe_path"),
        exe_confirmed=raw.get("exe_confirmed") is True,
        hook_path=_text(raw, "hook_path") or _v11_hook_path(raw),
        config_sha256=_text(raw, "config_sha256"),
        anticheat=[n for n in raw["anticheat"] if isinstance(n, str)]
        if isinstance(raw.get("anticheat"), list) else [],
    )


# How the game list can be sorted. Games are saved in the order they were added.
SORT_OLDEST = "oldest"
SORT_NEWEST = "newest"
SORT_NAME = "name"


@dataclass
class AppState:
    games: list[Game] = field(default_factory=list)
    deploy_config: bool = False
    patch_method: str = METHOD_PROXY
    hook_file: str = ""  # hook DLL name chosen by the user, "" = automatic
    appearance_mode: str = "light"  # "light" or "dark"
    sort_by: str = SORT_OLDEST

    def to_dict(self) -> dict:
        return {
            "deploy_config": self.deploy_config,
            "patch_method": self.patch_method,
            "hook_file": self.hook_file,
            "appearance_mode": self.appearance_mode,
            "sort_by": self.sort_by,
            "games": [asdict(g) for g in self.games],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "AppState":
        raw_games = data.get("games")
        games = [_game_from_dict(g) for g in raw_games] if isinstance(raw_games, list) else []
        method, mode = data.get("patch_method"), data.get("appearance_mode")
        hook_file, sort_by = data.get("hook_file"), data.get("sort_by")
        return cls(
            games=[g for g in games if g is not None],
            deploy_config=data.get("deploy_config") is True,
            patch_method=method if method in (METHOD_PROXY, METHOD_HOOK) else METHOD_PROXY,
            hook_file=hook_file if hook_file in HOOK_VALID_NAMES else "",
            appearance_mode=mode if mode in ("light", "dark") else "light",
            sort_by=sort_by if sort_by in (SORT_OLDEST, SORT_NEWEST, SORT_NAME) else SORT_OLDEST,
        )


def _read_state(path: Path) -> AppState | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return AppState.from_dict(data) if isinstance(data, dict) else None


def _state_backup() -> Path:
    return STATE_FILE.with_name(STATE_FILE.name + ".bak")


def load_state() -> tuple[AppState, str | None]:
    """Load the saved list. Returns (state, warning to show the user or None)."""
    if not STATE_FILE.exists():
        return AppState(), None
    state = _read_state(STATE_FILE)
    if state is not None:
        return state, None

    corrupt = STATE_FILE.with_name(f"{STATE_FILE.stem}.corrupt{STATE_FILE.suffix}")
    _move_quietly(STATE_FILE, corrupt)
    previous = _read_state(_state_backup())
    outcome = "the previous save was loaded" if previous else "the game list starts empty"
    return previous or AppState(), (
        f"The saved game list was damaged, so {outcome}. The damaged file was kept as {corrupt.name}."
    )


def save_state(state: AppState) -> str | None:
    """Save the list, keeping the previous save as .bak. Returns an error message or None."""
    temp = STATE_FILE.with_name(STATE_FILE.name + _TEMP_SUFFIX)
    try:
        temp.write_text(json.dumps(state.to_dict(), indent=2), encoding="utf-8")
        if STATE_FILE.exists():
            shutil.copyfile(STATE_FILE, _state_backup())
        os.replace(temp, STATE_FILE)
    except OSError as e:
        _remove_quietly(temp)
        return f"Could not save the game list to {STATE_FILE}: {e}"
    return None
