"""Find out whether a game has anti-cheat or online features, so we can warn first.

Three sources are combined:
1. anti-cheat files found in the game's folder (see game_files.py),
2. the AreWeAntiCheatYet list, bundled and refreshed once a day,
3. the game's categories in the Steam store, cached for 30 days.
"""
from __future__ import annotations

import http.client
import json
import os
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Sequence

from core import APP_DIR, USER_DIR

BUNDLED_LIST = APP_DIR / "data" / "anticheat.json"
CACHE_DIR = USER_DIR / ".online_cache"

LIST_URL = "https://raw.githubusercontent.com/AreWeAntiCheatYet/AreWeAntiCheatYet/master/games.json"
_STEAM_URL = "https://store.steampowered.com/api/appdetails?appids={appid}&filters=categories"

_DAY = 86400
_LIST_MAX_AGE = _DAY
_STEAM_MAX_AGE = 30 * _DAY
_LIST_MIN_GAMES = 100  # a shorter download is a mistake, not an update

# Steam reportedly allows about 200 store requests per 5 minutes.
_BUDGET, _BUDGET_WINDOW = 150, 300.0
_BACKGROUND_GAP = 1.6
_URGENT_GAP = 0.1
_BLOCKED_PAUSE = 60.0

# Steam store category ids.
_VAC = 8
_MULTIPLAYER = 1
_ONLINE = {20, 27, 36, 38}       # MMO, cross-platform, online PvP, online co-op
_LOCAL_PLAY = {24, 37, 39, 47, 48}  # shared screen and LAN variants

_REQUEST_ERRORS = (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, AttributeError)


@dataclass(frozen=True)
class OnlineInfo:
    anticheat: tuple[str, ...]
    online: bool
    checked: bool  # False if we could not find out

    def reason(self) -> str:
        """Fits after "This game uses …"; "" if there is nothing to warn about."""
        if self.anticheat:
            names = [name for name in self.anticheat if not name.startswith("Unknown")]
            return f"anti-cheat ({', '.join(names)})" if names else "its own anti-cheat"
        return "online features" if self.online else ""


def is_online(categories: set[int]) -> bool:
    if categories & _ONLINE:
        return True
    return _MULTIPLAYER in categories and not categories & _LOCAL_PLAY


def trim_anticheat_list(raw: list) -> dict[str, list[str]]:
    """Reduce the AreWeAntiCheatYet games.json to {steam appid: [anti-cheat names]}."""
    out: dict[str, list[str]] = {}
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        appid = (entry.get("storeIds") or {}).get("steam")
        if appid and entry.get("anticheats"):
            out[str(appid)] = [str(name) for name in entry["anticheats"]]
    return out


def _get(url: str, timeout: float) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "AutoSmokeAPI"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: dict) -> None:
    temp = path.with_suffix(".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        pass  # only a cache


class OnlineChecker:
    """Looks games up on one background thread, at a pace Steam accepts."""

    def __init__(
        self,
        cache_dir: Path = CACHE_DIR,
        bundled_list: Path = BUNDLED_LIST,
        get: Callable[[str, float], bytes] = _get,
        now: Callable[[], float] = time.time,
        background_gap: float = _BACKGROUND_GAP,
    ):
        self._steam_file = cache_dir / "steam.json"
        self._list_file = cache_dir / "anticheat.json"
        self._get, self._now, self._gap = get, now, background_gap

        self._steam: dict[str, dict] = _read_json(self._steam_file)
        saved_list = _read_json(self._list_file)
        self._list: dict = saved_list.get("games") or _read_json(bundled_list).get("games") or {}
        self._list_time = saved_list.get("at") or 0

        self._cond = threading.Condition()
        self._urgent: deque[str] = deque()
        self._background: deque[str] = deque()
        self._failed: set[str] = set()  # not tried again until the next start
        self._sent: deque[float] = deque()
        self._blocked_until = 0.0
        self._worker: threading.Thread | None = None
        self._list_thread: threading.Thread | None = None

    # ----- Public ------------------------------------------------------------

    def prefetch(self, appids: Iterable[str]) -> None:
        """Look these games up in the background so Patch doesn't have to wait."""
        self._enqueue(appids, self._background)
        if self._list_thread is None and self._now() - self._list_time > _LIST_MAX_AGE:
            self._list_thread = threading.Thread(target=self._refresh_list, daemon=True)
            self._list_thread.start()

    def check(self, games: Sequence[tuple[str, Iterable[str]]], timeout: float) -> list[OnlineInfo]:
        """Look up (appid, anti-cheat names found in its files) pairs, waiting at
        most `timeout` seconds for all of them together. Not for the UI thread.
        """
        appids = [appid for appid, _ in games if appid]
        self._enqueue(appids, self._urgent)
        with self._cond:
            self._cond.wait_for(
                lambda: time.monotonic() < self._blocked_until or all(map(self._settled, appids)),
                timeout,
            )
        return [self.cached(appid, files) for appid, files in games]

    def cached(self, appid: str, files: Iterable[str]) -> OnlineInfo:
        """What we know right now, without waiting."""
        with self._cond:
            categories = self._categories(appid)
            names = [*sorted(files), *self._list.get(appid, [])]
        if categories and _VAC in categories:
            names.append("VAC")
        return OnlineInfo(
            anticheat=tuple(dict.fromkeys(names)),
            online=is_online(categories or set()),
            checked=categories is not None or bool(names),
        )

    # ----- Internals; methods marked (locked) need self._cond held ------------

    def _categories(self, appid: str) -> set[int] | None:  # (locked)
        entry = self._steam.get(appid)
        try:
            if self._now() - entry["at"] < _STEAM_MAX_AGE:
                return set(entry["categories"])
        except (TypeError, KeyError):
            pass
        return None

    def _settled(self, appid: str) -> bool:  # (locked)
        return appid in self._failed or self._categories(appid) is not None

    def _enqueue(self, appids: Iterable[str], queue: deque[str]) -> None:
        with self._cond:
            for appid in dict.fromkeys(appids):
                if appid and appid not in queue and not self._settled(appid):
                    queue.append(appid)
            if queue and self._worker is None:
                self._worker = threading.Thread(target=self._work, daemon=True)
                self._worker.start()
            self._cond.notify_all()

    def _next_appid(self) -> str:  # (locked)
        """Wait until there is a game to look up and we may send a request."""
        while True:
            queue = self._urgent or self._background
            if not queue:
                self._cond.wait()
                continue
            if self._settled(queue[0]):
                queue.popleft()
                continue
            now = time.monotonic()
            while self._sent and now - self._sent[0] > _BUDGET_WINDOW:
                self._sent.popleft()
            gap = _URGENT_GAP if queue is self._urgent else self._gap
            ready = max(self._blocked_until, self._sent[-1] + gap if self._sent else 0.0)
            if len(self._sent) >= _BUDGET:
                ready = max(ready, self._sent[0] + _BUDGET_WINDOW)
            if now >= ready:
                self._sent.append(now)
                return queue.popleft()
            self._cond.wait(ready - now)

    def _work(self) -> None:
        while True:
            with self._cond:
                appid = self._next_appid()
            categories, blocked = None, False
            try:
                answer = json.loads(self._get(_STEAM_URL.format(appid=appid), 6.0))[appid]
                if answer["success"]:
                    categories = [int(c["id"]) for c in answer["data"]["categories"]]
            except urllib.error.HTTPError as e:
                blocked = e.code in (403, 429)
            except _REQUEST_ERRORS:
                pass
            with self._cond:
                if categories is not None:
                    self._steam[appid] = {"at": self._now(), "categories": categories}
                    _write_json(self._steam_file, self._steam)
                elif blocked:
                    self._blocked_until = time.monotonic() + _BLOCKED_PAUSE
                    self._background.append(appid)
                else:
                    self._failed.add(appid)
                self._cond.notify_all()

    def _refresh_list(self) -> None:
        try:
            games = trim_anticheat_list(json.loads(self._get(LIST_URL, 15.0)))
        except _REQUEST_ERRORS:
            return
        if len(games) < _LIST_MIN_GAMES:
            return
        with self._cond:
            self._list = games
        _write_json(self._list_file, {"at": self._now(), "games": games})
