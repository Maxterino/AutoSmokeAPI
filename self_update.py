"""Update AutoSmokeAPI itself: download the new version, swap it in, restart.

A program can't replace its own files while it runs. So prepare() puts two
copies of the new version in <install folder>/.update: "ready", and "helper",
which is started and waits for the app to close. It then moves "ready" into
place, starts it and quits. The new version removes .update.

Only the program files are replaced. The game list, caches and anything else
in the folder stay as they are.
"""
from __future__ import annotations

import ctypes
import hashlib
import http.client
import os
import shutil
import subprocess
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

from pe import file_version
from updates import APP_REPO, ReleaseInfo, is_outdated

EXE = "AutoSmokeAPI.exe"
PROGRAM_FILES = ("_internal", EXE)
_WORK_FOLDER = ".update"
_FLAG = "--finish-update"
_DOWNLOADS = f"https://github.com/{APP_REPO}/releases/download/"
_RETRY_SECONDS = 10.0  # virus scanners can hold new files for a moment
_CLOSE_SECONDS = 60.0


class UpdateError(Exception):
    pass


def _open(url: str):
    request = urllib.request.Request(url, headers={"User-Agent": "AutoSmokeAPI"})
    return urllib.request.urlopen(request, timeout=30.0)


# ----- In the running app -----------------------------------------------------------

def prepare(release: ReleaseInfo, install: Path, on_percent: Callable[[int], None] = lambda _p: None) -> None:
    """Download and unpack `release`. Raises UpdateError; the app itself is not
    changed either way.
    """
    if not release.zip_url.startswith(_DOWNLOADS):
        raise UpdateError("The release has no download, or it is at an unexpected address.")
    if not release.sha256:
        raise UpdateError("GitHub lists no checksum for the download, so it can't be verified.")
    work = install / _WORK_FOLDER
    try:
        _remove(work)
        work.mkdir()
        archive = work / "download.zip"
        if _download(release.zip_url, archive, on_percent) != release.sha256:
            raise UpdateError("The download doesn't match GitHub's checksum.")
        ready = _unpack(archive, work)
        archive.unlink()
        version = file_version(ready / EXE)
        if is_outdated(version, release.tag) or is_outdated(release.tag, version) or not version:
            raise UpdateError(f"The download holds version {version}, not {release.tag}.")
        _keep_newer_smokeapi(install, ready)
        shutil.copytree(ready, work / "helper")
    except (UpdateError, OSError, http.client.HTTPException, ValueError) as e:
        _remove(work)
        if isinstance(e, UpdateError):
            raise
        raise UpdateError(str(e)) from e


def _download(url: str, target: Path, on_percent: Callable[[int], None]) -> str:
    """Returns the SHA-256 of what was downloaded."""
    digest, done, shown = hashlib.sha256(), 0, -1
    with _open(url) as response, open(target, "wb") as file:
        size = int(getattr(response, "headers", {}).get("Content-Length") or 0)
        while chunk := response.read(256 * 1024):
            file.write(chunk)
            digest.update(chunk)
            done += len(chunk)
            percent = min(99, done * 100 // size) if size else 0
            if percent != shown:
                shown = percent
                on_percent(percent)
    on_percent(100)
    return digest.hexdigest()


def _unpack(archive: Path, work: Path) -> Path:
    """Returns the folder with the new program files."""
    try:
        with zipfile.ZipFile(archive) as z:
            z.extractall(work / "unpacked")  # never writes outside this folder
    except (zipfile.BadZipFile, zipfile.zlib.error, EOFError, NotImplementedError, RuntimeError) as e:
        raise UpdateError(f"The downloaded zip is damaged: {e}") from e
    found = next((p for p in (work / "unpacked" / EXE, *(work / "unpacked").glob(f"*/{EXE}")) if p.is_file()), None)
    if found is None:
        raise UpdateError(f"The download doesn't contain {EXE}.")
    ready = work / "ready"
    ready.mkdir()
    for name in PROGRAM_FILES:
        if not (found.parent / name).exists():
            raise UpdateError(f"The download doesn't contain {name}.")
        _rename(found.parent / name, ready / name)
    return ready


def _keep_newer_smokeapi(install: Path, ready: Path) -> None:
    """SmokeAPI can be updated separately. Don't go back to an older one."""
    own, new = (folder / "_internal" / "SmokeAPI" for folder in (install, ready))
    dll = "smoke_api64.dll"
    if (own / dll).is_file() and (new / dll).is_file() and is_outdated(file_version(new / dll), file_version(own / dll)):
        for source in own.glob("smoke_api*.dll"):
            shutil.copyfile(source, new / source.name)


def start_helper(install: Path) -> None:
    """Start the helper. The app has to close now, the helper waits for it."""
    _start([install / _WORK_FOLDER / "helper" / EXE, _FLAG, install, os.getpid()], install)


def _start(command: list, folder: Path) -> None:
    # Without this a PyInstaller program started by another one uses its files.
    environment = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    subprocess.Popen([str(part) for part in command], cwd=folder, env=environment, close_fds=True)


def clean_up(install: Path) -> None:
    """Remove what an update left behind. The helper may still be closing."""
    work = install / _WORK_FOLDER
    for _ in range(20):
        _remove(work)
        if not work.exists():
            return
        time.sleep(0.5)


# ----- In the helper ------------------------------------------------------------------

def run_helper(arguments: list[str]) -> bool:
    """Finish an update if this process was started for that. Returns False if not."""
    if len(arguments) != 3 or arguments[0] != _FLAG:
        return False
    install = Path(arguments[1])
    try:
        _wait_for_exit(int(arguments[2]))
        swap(install)
    except (OSError, ValueError) as e:
        _show_error(
            "AutoSmokeAPI could not be updated, so your current version was kept.\n\n"
            "Another program may be using its files. Close any other AutoSmokeAPI windows "
            f"and try again.\n\n{e}"
        )
    _start([install / EXE], install)
    return True


def _wait_for_exit(pid: int) -> None:
    synchronize, timed_out = 0x00100000, 0x102
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    handle = kernel32.OpenProcess(synchronize, False, pid)
    if not handle:
        return  # it has already ended
    try:
        if kernel32.WaitForSingleObject(handle, int(_CLOSE_SECONDS * 1000)) == timed_out:
            raise OSError("AutoSmokeAPI is still running.")
    finally:
        kernel32.CloseHandle(handle)


def swap(install: Path) -> None:
    """Put the new program files in place, or on any error the old ones back."""
    ready, old = install / _WORK_FOLDER / "ready", install / _WORK_FOLDER / "old"
    old.mkdir(exist_ok=True)
    moves = [move for name in PROGRAM_FILES
             for move in ((install / name, old / name), (ready / name, install / name))]
    done: list[tuple[Path, Path]] = []
    try:
        for source, target in moves:
            _rename(source, target)
            done.append((source, target))
    except OSError:
        for source, target in reversed(done):
            _rename(target, source)
        raise


def _rename(source: Path, target: Path) -> None:
    deadline = time.monotonic() + _RETRY_SECONDS
    while True:
        try:
            os.rename(source, target)
            return
        except PermissionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.1)


def _remove(folder: Path) -> None:
    shutil.rmtree(folder, ignore_errors=True)


def _show_error(message: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, message, "AutoSmokeAPI", 0x10)
