"""Fetch and cache Steam header images by app ID."""
from __future__ import annotations

import http.client
import io
import os
import queue
import threading
import urllib.request
from pathlib import Path
from typing import Callable

from PIL import Image

from core import USER_DIR

CACHE_DIR = USER_DIR / ".image_cache"

# Places Steam serves the 460x215 header image from, tried in order.
_URLS = (
    "https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg",
    "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{appid}/header.jpg",
    "https://steamcdn-a.akamaihd.net/steam/apps/{appid}/header.jpg",
)
_TIMEOUT = 6.0
_MAX_WORKERS = 6

_lock = threading.Lock()
# AppIDs without a usable image. Not tried again until the next start.
_failed: set[str] = set()
_jobs: queue.SimpleQueue = queue.SimpleQueue()
_workers: list[threading.Thread] = []


def cache_path_for(appid: str) -> Path:
    return CACHE_DIR / f"{appid}.jpg"


def _get(url: str, timeout: float) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "AutoSmokeAPI"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def _is_image(data: bytes) -> bool:
    try:
        with Image.open(io.BytesIO(data)) as img:
            img.load()
        return True
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return False


def get_cached(appid: str) -> Path | None:
    """The cached image, or None if there is none or the file is damaged."""
    path = cache_path_for(appid)
    try:
        return path if _is_image(path.read_bytes()) else None
    except OSError:
        return None


def download_header(appid: str) -> Path | None:
    """Return the header image for `appid`, downloading it if needed."""
    cached = get_cached(appid)
    if cached:
        return cached
    with _lock:
        if appid in _failed:
            return None

    for url in _URLS:
        try:
            data = _get(url.format(appid=appid), _TIMEOUT)
        except (OSError, http.client.HTTPException, ValueError):
            continue
        if _is_image(data):
            saved = _save(appid, data)
            if saved:
                return saved
            break

    with _lock:
        _failed.add(appid)
    return None


def _save(appid: str, data: bytes) -> Path | None:
    path = cache_path_for(appid)
    temp = path.with_suffix(".tmp")
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        temp.write_bytes(data)
        os.replace(temp, path)
        return path
    except OSError:
        return None


def _work() -> None:
    while True:
        appid, on_ready = _jobs.get()
        try:
            on_ready(download_header(appid))
        except Exception:  # noqa: BLE001 - one bad image must not stop the worker
            pass


def fetch_async(appid: str, on_ready: Callable[[Path | None], None]) -> None:
    """Get the image in the background, then call `on_ready(path or None)`
    from a worker thread.
    """
    _jobs.put((appid, on_ready))
    with _lock:
        if len(_workers) < _MAX_WORKERS:
            # Daemon threads: closing the app must not wait for downloads.
            worker = threading.Thread(target=_work, daemon=True, name=f"image-{len(_workers)}")
            _workers.append(worker)
            worker.start()
