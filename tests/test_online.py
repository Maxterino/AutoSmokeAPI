import json
import threading
import time
import urllib.error

import pytest

import online
from online import OnlineChecker, OnlineInfo, is_online, trim_anticheat_list

# Category ids recorded from the Steam store in December 2026.
CATEGORIES = {
    "730": [1, 27, 29, 51, 30, 35, 64, 8, 15],                 # Counter-Strike 2
    "1172470": [1, 49, 36, 9, 38, 22, 28, 29, 35],             # Apex Legends
    "413150": [2, 1, 9, 38, 48, 39, 24, 22, 28, 44],           # Stardew Valley
    "1091500": [2, 22, 28, 29, 23, 61, 62],                    # Cyberpunk 2077
    "1217060": [2, 1, 9, 38, 22, 28, 29, 23],                  # Gunfire Reborn
}
LIST = {"1172470": ["Easy Anti-Cheat", "Hyperion"], "730": ["VAC"], "1217060": ["Unknown (Custom)"]}


def steam(appid):
    return json.dumps({appid: {"success": True, "data": {
        "categories": [{"id": i, "description": "x"} for i in CATEGORIES[appid]]}}}).encode()


class Web:
    def __init__(self, fail=None, list_body=None):
        self.calls, self.fail, self.list_body = [], fail, list_body

    def __call__(self, url, timeout):
        self.calls.append(url)
        if self.fail:
            raise self.fail
        if "appdetails" not in url:
            if self.list_body is None:
                raise OSError("offline")
            return self.list_body
        return steam(url.split("appids=")[1].split("&")[0])

    def steam_calls(self):
        return [c for c in self.calls if "appdetails" in c]


@pytest.fixture
def checker(tmp_path):
    bundled = tmp_path / "bundled.json"
    bundled.write_text(json.dumps({"games": LIST}), encoding="utf-8")

    def build(web, **kw):
        return OnlineChecker(tmp_path / "cache", bundled, get=web, background_gap=0, **kw)
    return build


@pytest.mark.parametrize("appid,expected", [
    ("730", OnlineInfo(("VAC",), True, True)),
    ("1172470", OnlineInfo(("Easy Anti-Cheat", "Hyperion"), True, True)),
    ("413150", OnlineInfo((), True, True)),
    ("1091500", OnlineInfo((), False, True)),
    ("1217060", OnlineInfo(("Unknown (Custom)",), True, True)),
])
def test_known_games(checker, appid, expected):
    assert checker(Web()).check([(appid, ())], timeout=5) == [expected]


def test_files_in_the_game_folder_count_without_an_appid(checker):
    c = checker(Web())
    assert c.check([("", ["BattlEye"]), ("", [])], timeout=1) == [
        OnlineInfo(("BattlEye",), False, True), OnlineInfo((), False, False)]


def test_all_sources_are_combined_without_duplicates(checker):
    info = checker(Web()).check([("1172470", ["Easy Anti-Cheat", "BattlEye"])], timeout=5)[0]
    assert info.anticheat == ("BattlEye", "Easy Anti-Cheat", "Hyperion")


def test_offline_uses_the_bundled_list_and_returns_quickly(checker):
    start = time.monotonic()
    infos = checker(Web(fail=OSError("offline"))).check([("730", ()), ("413150", ())], timeout=10)
    assert infos == [OnlineInfo(("VAC",), False, True), OnlineInfo((), False, False)]
    assert time.monotonic() - start < 3


def test_slow_answers_do_not_block_longer_than_the_timeout(checker):
    release = threading.Event()

    def slow(url, timeout):
        release.wait(5)
        raise OSError

    start = time.monotonic()
    assert checker(slow).check([("413150", ())], timeout=0.3) == [OnlineInfo((), False, False)]
    assert time.monotonic() - start < 2
    release.set()


def test_answers_are_cached_across_restarts_for_30_days(checker):
    now = [1_000_000.0]
    web = Web()
    checker(web, now=lambda: now[0]).check([("413150", ())], timeout=5)
    assert len(web.steam_calls()) == 1
    now[0] += 29 * 86400
    assert checker(web, now=lambda: now[0]).check([("413150", ())], timeout=5)[0].online
    assert len(web.steam_calls()) == 1
    now[0] += 2 * 86400
    checker(web, now=lambda: now[0]).check([("413150", ())], timeout=5)
    assert len(web.steam_calls()) == 2


def test_rate_limit_pauses_all_requests(checker):
    web = Web(fail=urllib.error.HTTPError("u", 429, "Too Many Requests", None, None))
    c = checker(web)
    assert not c.check([("413150", ())], timeout=0.5)[0].checked
    count = len(web.steam_calls())
    assert not c.check([("1091500", ())], timeout=0.5)[0].checked
    assert len(web.steam_calls()) == count == 1


@pytest.mark.parametrize("body", [b"null", b"[]", b"nope", b'{"5": {"success": false}}', b'{"5": {"success": true, "data": []}}'])
def test_unusable_steam_answer_is_unknown(checker, body):
    assert checker(lambda url, timeout: body).check([("5", ())], timeout=3) == [OnlineInfo((), False, False)]


def test_prefetch_fills_the_cache_and_newer_list_replaces_the_bundled_one(checker, tmp_path):
    fresh = [{"storeIds": {"steam": str(i)}, "anticheats": ["X"]} for i in range(500)]
    fresh.append({"storeIds": {"steam": "413150"}, "anticheats": ["NewGuard"]})
    web = Web(list_body=json.dumps(fresh).encode())
    c = checker(web)
    c.prefetch(["413150", "", "413150"])
    c._list_thread.join(5)  # the list and the Steam answer arrive in any order
    deadline = time.monotonic() + 5
    while not (web.steam_calls() and c.cached("413150", ()).online) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert c.cached("413150", ()) == OnlineInfo(("NewGuard",), True, True)
    assert len(web.steam_calls()) == 1
    assert checker(Web(fail=OSError())).cached("413150", ()).anticheat == ("NewGuard",)


@pytest.mark.parametrize("body", [b"[]", b"{}", b"<html>", json.dumps([{"storeIds": {"steam": "1"}, "anticheats": ["X"]}]).encode()])
def test_suspicious_list_download_is_ignored(checker, body):
    web = Web(list_body=body)
    c = checker(web)
    c.prefetch([])
    c._list_thread.join(5)
    assert web.calls == [online.LIST_URL]
    assert c.cached("730", ()).anticheat == ("VAC",)


def test_damaged_cache_files_are_ignored(checker, tmp_path):
    (tmp_path / "cache").mkdir()
    for name in ("steam.json", "anticheat.json"):
        (tmp_path / "cache" / name).write_bytes(b"\xff{")
    assert checker(Web()).check([("730", ())], timeout=5)[0].anticheat == ("VAC",)


@pytest.mark.parametrize("ids,expected", [
    ({1}, True), ({1, 24}, False), ({1, 39}, False), ({1, 48}, False), ({1, 24, 38}, True),
    ({20}, True), ({27}, True), ({36}, True), ({2}, False), (set(), False),
])
def test_online_categories(ids, expected):
    assert is_online(ids) is expected


def test_trim_keeps_only_steam_games_with_an_anticheat():
    raw = [{"storeIds": {"steam": "1"}, "anticheats": ["A"]}, {"storeIds": {}, "anticheats": ["B"]},
           {"storeIds": {"steam": "2"}, "anticheats": []}, {"anticheats": ["C"]}, "junk"]
    assert trim_anticheat_list(raw) == {"1": ["A"]}


@pytest.mark.parametrize("info,text", [
    (OnlineInfo(("Easy Anti-Cheat", "Hyperion"), True, True), "anti-cheat (Easy Anti-Cheat, Hyperion)"),
    (OnlineInfo(("Unknown (Custom)",), True, True), "its own anti-cheat"),
    (OnlineInfo((), True, True), "online features"),
    (OnlineInfo((), False, True), ""),
])
def test_reason_text(info, text):
    assert info.reason() == text


def test_bundled_list_is_usable():
    games = json.loads(online.BUNDLED_LIST.read_text(encoding="utf-8"))["games"]
    assert len(games) > 500
    assert games["1172470"] == ["Easy Anti-Cheat", "Hyperion"]
    assert "1217060" in games
