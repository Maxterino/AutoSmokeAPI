"""Check GitHub for new releases, and update the bundled SmokeAPI files."""
from __future__ import annotations

import hashlib
import http.client
import io
import json
import os
import shutil
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from pe import ARCH_32, ARCH_64, detect_pe_arch, is_smokeapi_dll

SMOKEAPI_REPO = "acidicoala/SmokeAPI"
APP_REPO = "Maxterino/AutoSmokeAPI"

_USER_AGENT = {"User-Agent": "AutoSmokeAPI"}
_DLL_ARCH = {"smoke_api32.dll": ARCH_32, "smoke_api64.dll": ARCH_64}
_OPTIONAL_FILES = ("SmokeAPI.config.json",)

# http.client errors (e.g. a dropped connection) are not OSErrors.
_DOWNLOAD_ERRORS = (OSError, http.client.HTTPException, ValueError)


@dataclass(frozen=True)
class ReleaseInfo:
    tag: str
    zip_url: str  # "" if the release has no .zip
    html_url: str
    sha256: str | None  # of the .zip; None if GitHub doesn't list one


def _download(url: str, timeout: float) -> bytes:
    request = urllib.request.Request(url, headers=_USER_AGENT)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def latest_release(repo: str, timeout: float = 6.0) -> ReleaseInfo | None:
    """The newest published release of a GitHub repo, or None if the check fails."""
    try:
        data = json.loads(_download(f"https://api.github.com/repos/{repo}/releases/latest", timeout))
        tag = data["tag_name"]
        if not isinstance(tag, str):
            return None
        asset = next((a for a in data.get("assets", []) if a["name"].lower().endswith(".zip")), {})
        kind, _, digest = (asset.get("digest") or "").partition(":")
        return ReleaseInfo(
            tag=tag,
            zip_url=asset.get("browser_download_url") or "",
            html_url=data.get("html_url") or f"https://github.com/{repo}/releases",
            sha256=digest.lower() if kind == "sha256" and digest else None,
        )
    except (*_DOWNLOAD_ERRORS, KeyError, TypeError, AttributeError):
        return None


class _UpdateError(Exception):
    pass


def install_release(
    release: ReleaseInfo,
    target_dir: Path,
    on_progress: Callable[[str], None] = lambda _msg: None,
    timeout: float = 30.0,
) -> tuple[bool, str]:
    """Replace the bundled SmokeAPI files with those from `release`.

    Returns (success, message). It is all or nothing: on failure the current
    files are exactly as they were. The replaced files are kept as *.bak.
    """
    target_dir = Path(target_dir)
    staged: dict[str, Path] = {}
    try:
        on_progress(f"Downloading {release.zip_url} …")
        try:
            data = _download(release.zip_url, timeout)
        except _DOWNLOAD_ERRORS as e:
            raise _UpdateError(f"Download failed: {e}") from e
        _check_hash(data, release.sha256, on_progress)

        for name, content in _read_files(data).items():
            staged[name] = target_dir / f"{name}.new"
            staged[name].write_bytes(content)
        for name, arch in _DLL_ARCH.items():
            if not is_smokeapi_dll(staged[name]) or detect_pe_arch(staged[name]) != arch:
                raise _UpdateError(f"{name} in the download is not a valid {arch} SmokeAPI DLL.")
        _swap_in(staged, target_dir)
    except _UpdateError as e:
        return False, str(e)
    except OSError as e:
        return False, f"Could not write to {target_dir}: {e}"
    finally:
        for path in staged.values():
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
    return True, f"Updated {', '.join(staged)}"


def _check_hash(data: bytes, expected: str | None, on_progress: Callable[[str], None]) -> None:
    if expected is None:
        on_progress("GitHub lists no checksum for this file, so it was not compared.")
    elif hashlib.sha256(data).hexdigest() != expected:
        raise _UpdateError("The download doesn't match GitHub's checksum.")
    else:
        on_progress(f"Downloaded {len(data):,} bytes, checksum OK.")


def _read_files(data: bytes) -> dict[str, bytes]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            found = {Path(info.filename).name: info for info in archive.infolist() if not info.is_dir()}
            missing = [name for name in _DLL_ARCH if name not in found]
            if missing:
                raise _UpdateError(f"The download doesn't contain {', '.join(missing)}.")
            wanted = [name for name in (*_DLL_ARCH, *_OPTIONAL_FILES) if name in found]
            return {name: archive.read(found[name]) for name in wanted}  # also checks each CRC
    except (zipfile.BadZipFile, zipfile.zlib.error, EOFError, NotImplementedError, RuntimeError) as e:
        raise _UpdateError(f"The downloaded zip is damaged: {e}") from e


def _swap_in(staged: dict[str, Path], target_dir: Path) -> None:
    # Copy all backups first: once files start changing, undoing only takes
    # renames, which work even on a full disk.
    backups: dict[str, Path] = {}
    for name in staged:
        current = target_dir / name
        if current.exists():
            backups[name] = target_dir / f"{name}.bak"
            shutil.copyfile(current, backups[name])
    replaced: list[str] = []
    try:
        for name, new in staged.items():
            os.replace(new, target_dir / name)
            replaced.append(name)
    except OSError:
        for name in replaced:
            if name in backups:
                os.replace(backups[name], target_dir / name)
        raise


def _version_tuple(version: str) -> tuple[int, ...]:
    parts: list[int] = []
    for chunk in version.lstrip("vV").split("-")[0].split("."):
        if not chunk.isdigit():
            break
        parts.append(int(chunk))
    while parts and parts[-1] == 0:
        parts.pop()  # 1.2 and 1.2.0 are the same version
    return tuple(parts)


def is_outdated(installed: str | None, latest: str | None) -> bool:
    if not installed or not latest:
        return False
    return _version_tuple(installed) < _version_tuple(latest)
