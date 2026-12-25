import core
from conftest import SMOKE, X64, make_pe, valve
from core import ScanHit, scan_for_steam_apis


def library(make_game, tmp_path, names):
    for i, name in enumerate(names):
        make_game({"Game.exe": make_pe(), "steam_api64.dll": valve("1")}, name=name)
        (tmp_path / "steamapps" / f"appmanifest_{i + 1}.acf").write_text(
            f'"AppState"\n{{\n"appid" "{i + 1}"\n"name" "{name} Full"\n"installdir" "{name}"\n}}', encoding="utf-8")
    return tmp_path / "steamapps"


def test_scan_reports_everything_found_in_one_walk(make_game, tmp_path):
    lib = library(make_game, tmp_path, ["A"])
    root = make_game({"winhttp.dll": SMOKE[X64], "EasyAntiCheat/x": b""}, name="A")
    assert scan_for_steam_apis([lib]) == [ScanHit(
        dll=root / "steam_api64.dll", appid="1", name="A Full", exe_path=str(root / "Game.exe"),
        hook_path=str(root / "winhttp.dll"), anticheat=frozenset({"Easy Anti-Cheat"}))]


def test_games_without_steamworks_are_ignored(make_game, tmp_path):
    lib = library(make_game, tmp_path, ["A"])
    make_game({"Tool.exe": make_pe()}, name="B")
    assert [h.name for h in scan_for_steam_apis([lib, lib])] == ["A Full"]


def test_cancelled_scan_keeps_what_was_found(make_game, tmp_path, monkeypatch):
    lib = library(make_game, tmp_path, ["A", "B", "C"])
    walked = []
    real = core.walk_game

    def counting(root, cancel_check=None):
        walked.append(root)
        return real(root)

    monkeypatch.setattr(core, "walk_game", counting)
    # Cancelled during B: A is complete, B may be half-read, C was never started.
    hits = scan_for_steam_apis([lib], cancel_check=lambda: len(walked) >= 2)
    assert [h.name for h in hits] == ["A Full"]


def test_game_from_a_scan_hit(make_game, tmp_path):
    lib = library(make_game, tmp_path, ["A"])
    game = scan_for_steam_apis([lib])[0].to_game()
    assert (game.name, game.appid, game.exe_confirmed) == ("A Full", "1", False)
    assert game.exe_path.endswith("Game.exe")
