"""Fetch and cache Steam header images by app ID."""
from __future__ import annotations

import http.client
import io
import os
import queue
import threading
import urllib.error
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
_ATTEMPTS = 3  # for connection problems, not for images that don't exist
_RETRY_SECONDS = 4.0

_lock = threading.Lock()
# AppIDs without a usable image. Not tried again until the next start.
_failed: set[str] = set()
_jobs: queue.SimpleQueue = queue.SimpleQueue()
_workers: list[threading.Thread] = []
# Who to tell about each image being fetched. A game with several DLLs asks for
# the same one several times, which must not become several downloads.
_waiting: dict[str, list[Callable[[Path | None], None]]] = {}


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

    offline = False
    for url in _URLS:
        try:
            data = _get(url.format(appid=appid), _TIMEOUT)
        except urllib.error.HTTPError as e:
            offline |= e.code != 404
            continue
        except (OSError, http.client.HTTPException, ValueError):
            offline = True
            continue
        if _is_image(data):
            saved = _save(appid, data)
            if saved:
                return saved
            break

    if not offline:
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
        appid, attempt = _jobs.get()
        try:
            path = download_header(appid)
        except Exception:  # noqa: BLE001 - one bad image must not stop the worker
            path = None
        with _lock:
            retry = path is None and appid not in _failed and attempt < _ATTEMPTS
            callbacks = [] if retry else _waiting.pop(appid, [])
        if retry:
            timer = threading.Timer(_RETRY_SECONDS, _jobs.put, ((appid, attempt + 1),))
            timer.daemon = True
            timer.start()
        for on_ready in callbacks:
            try:
                on_ready(path)
            except Exception:  # noqa: BLE001
                pass


def fetch_async(appid: str, on_ready: Callable[[Path | None], None]) -> None:
    """Get the image in the background, then call `on_ready(path or None)`
    from a worker thread.
    """
    with _lock:
        callbacks = _waiting.setdefault(appid, [])
        callbacks.append(on_ready)
        if len(callbacks) == 1:
            _jobs.put((appid, 1))
        if len(_workers) < _MAX_WORKERS:
            # Daemon threads: closing the app must not wait for downloads.
            worker = threading.Thread(target=_work, daemon=True, name=f"image-{len(_workers)}")
            _workers.append(worker)
            worker.start()
