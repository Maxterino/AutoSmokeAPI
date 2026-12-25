import os
from dataclasses import asdict

import pytest

import core
from conftest import SMOKE, X64, X86, make_pe, snapshot, valve
from core import AppState, Game, PatchError, patch_game, revert_game

pytestmark = pytest.mark.usefixtures("smoke")

HOOK, PROXY = core.METHOD_HOOK, core.METHOD_PROXY
ALL = ["version.dll", "winhttp.dll", "winmm.dll"]
EXE = make_pe(X64, imports=ALL)
OWN = make_pe(X64, tag=b"the game's own version.dll")
BACKUP = "version.dll.autosmokeapi-backup"


def game_with(make_game, files=None, dll="steam_api64.dll"):
    root = make_game({"Game.exe": EXE, "steam_api64.dll": valve("1"), **(files or {})})
    return root, Game(path=str(root / dll))


def test_hook_round_trip(make_game):
    root, game = game_with(make_game)
    before = snapshot(root)
    patch_game(game, method=HOOK)
    assert snapshot(root) == {**before, "version.dll": SMOKE[X64]}
    assert game.status() == core.STATUS_PATCHED
    assert game.installed_as() == "hook (version.dll)"
    revert_game(game)
    assert snapshot(root) == before
    assert game.hook_path == ""
    assert game.status() == core.STATUS_UNPATCHED


def test_auto_leaves_the_games_own_dll_alone(make_game):
    root, game = game_with(make_game, {"version.dll": OWN})
    before = snapshot(root)
    patch_game(game, method=HOOK)
    assert snapshot(root) == {**before, "winhttp.dll": SMOKE[X64]}
    revert_game(game)
    assert snapshot(root) == before


def test_chosen_name_backs_up_and_restores_the_games_own_dll(make_game):
    root, game = game_with(make_game, {"version.dll": OWN})
    before = snapshot(root)
    patch_game(game, method=HOOK, hook_dll_name="version.dll")
    assert snapshot(root) == {**before, "version.dll": SMOKE[X64], BACKUP: OWN}
    patch_game(game, method=HOOK, hook_dll_name="version.dll")  # again: backup stays the original
    assert snapshot(root)[BACKUP] == OWN
    revert_game(game)
    assert snapshot(root) == before


def test_existing_hook_backup_is_never_overwritten(make_game):
    root, game = game_with(make_game, {"version.dll": OWN, BACKUP: b"older original"})
    before = snapshot(root)
    with pytest.raises(PatchError, match="backup"):
        patch_game(game, method=HOOK, hook_dll_name="version.dll")
    assert snapshot(root) == before


def test_no_free_name_is_an_error(make_game):
    root, game = game_with(make_game, {n: OWN for n in ALL})
    before = snapshot(root)
    with pytest.raises(PatchError, match="already"):
        patch_game(game, method=HOOK)
    assert snapshot(root) == before


@pytest.mark.parametrize("order", [("steam_api64.dll", "steam_api.dll"), ("steam_api.dll", "steam_api64.dll")])
def test_hook_architecture_comes_from_the_exe(make_game, order):
    root = make_game({"Game.exe": EXE, "steam_api64.dll": valve("1"), "steam_api.dll": valve("1", X86)})
    before = snapshot(root)
    games = [Game(path=str(root / name)) for name in order]
    for game in games:
        patch_game(game, method=HOOK)
    assert snapshot(root) == {**before, "version.dll": SMOKE[X64]}
    assert [g.status() for g in games] == [core.STATUS_PATCHED] * 2
    for game in games:
        revert_game(game)
    assert snapshot(root) == before


@pytest.mark.parametrize("dll_folder", ["", "Engine/Binaries/ThirdParty/Steamworks/"])
def test_readded_game_is_recognised_and_reverts_fully(make_game, dll_folder):
    root = make_game({"Proj/Binaries/Win64/G-Win64-Shipping.exe": EXE, f"{dll_folder}steam_api64.dll": valve("1")})
    before = snapshot(root)
    path = str(root / f"{dll_folder}steam_api64.dll")
    patch_game(Game(path=path), method=HOOK)
    assert "Proj\\Binaries\\Win64\\version.dll" in snapshot(root)

    again = Game(path=path)
    core.locate_game_files(again)
    assert again.status() == core.STATUS_PATCHED
    revert_game(Game(path=path))  # even without locating it first
    assert snapshot(root) == before


def test_switching_methods_leaves_only_the_new_one(make_game):
    root, game = game_with(make_game)
    before = snapshot(root)
    patch_game(game, method=PROXY)
    patch_game(game, method=HOOK)
    assert snapshot(root) == {**before, "version.dll": SMOKE[X64]}
    patch_game(game, method=PROXY)
    assert snapshot(root) == {**before, "steam_api64.dll": SMOKE[X64], "steam_api64_o.dll": valve("1")}
    assert game.hook_path == ""
    assert game.installed_as() == "proxy"


def test_switching_hook_names_leaves_only_the_new_one(make_game):
    root, game = game_with(make_game)
    before = snapshot(root)
    patch_game(game, method=HOOK, hook_dll_name="winmm.dll")
    patch_game(game, method=HOOK, hook_dll_name="winhttp.dll")
    assert snapshot(root) == {**before, "winhttp.dll": SMOKE[X64]}


def test_failed_switch_keeps_the_working_patch(make_game):
    root, game = game_with(make_game)
    patch_game(game, method=PROXY)
    before = snapshot(root)
    game.exe_path, game.exe_confirmed = str(root / "gone.exe"), True
    with pytest.raises(PatchError, match="not found"):
        patch_game(game, method=HOOK)
    assert snapshot(root) == before
    assert game.status() == core.STATUS_PATCHED


def test_new_hook_is_undone_if_the_old_proxy_cannot_be_removed(make_game):
    root, game = game_with(make_game)
    patch_game(game, method=PROXY)
    before = snapshot(root)
    with open(root / "steam_api64.dll", "rb"):
        with pytest.raises(PatchError):
            patch_game(game, method=HOOK)
    assert snapshot(root) == before


def test_new_proxy_is_undone_if_the_old_hook_cannot_be_removed(make_game):
    root, game = game_with(make_game)
    patch_game(game, method=HOOK)
    before = snapshot(root)
    with open(root / "version.dll", "rb"):
        with pytest.raises(PatchError):
            patch_game(game, method=PROXY)
    assert snapshot(root) == before


def test_unrelated_dll_added_later_survives_revert(make_game):
    root, game = game_with(make_game)
    patch_game(game, method=HOOK)
    patch_game(game, method=PROXY)
    (root / "version.dll").write_bytes(OWN)
    revert_game(game)
    assert (root / "version.dll").read_bytes() == OWN


def test_game_update_replacing_our_hook_survives_revert(make_game):
    root, game = game_with(make_game, {"version.dll": OWN})
    patch_game(game, method=HOOK, hook_dll_name="version.dll")
    (root / "version.dll").write_bytes(OWN)  # Steam verified the files
    revert_game(game)
    assert snapshot(root) == {"Game.exe": EXE, "steam_api64.dll": valve("1"), "version.dll": OWN}


def test_other_unlocker_blocks_hook_mode_too(make_game):
    root, game = game_with(make_game, {"steam_api64.dll": make_pe(tag=b"other"), "steam_api64_o.dll": valve("1")})
    before = snapshot(root)
    with pytest.raises(PatchError, match="another"):
        patch_game(game, method=HOOK)
    assert snapshot(root) == before


def test_wrong_guess_is_corrected_but_user_choice_is_kept(make_game):
    root, game = game_with(make_game, {"tools/other.exe": EXE})
    game.exe_path = str(root / "tools" / "other.exe")  # v1.1 saved a bad guess
    patch_game(game, method=HOOK)
    assert game.exe_path == str(root / "Game.exe")
    revert_game(game)
    game.exe_path, game.exe_confirmed = str(root / "tools" / "other.exe"), True
    patch_game(game, method=HOOK)
    assert game.hook_path == str(root / "tools" / "version.dll")


def test_v11_state_with_hook_patch_still_reverts(make_game):
    """v1.1 stored exe_path + hook_dll_name, sometimes next to the wrong .exe."""
    root, _ = game_with(make_game, {"tools/other.exe": EXE, "tools/version.dll": SMOKE[X64]})
    state = AppState.from_dict({"games": [{
        "path": str(root / "steam_api64.dll"), "name": "Game", "arch": "x64", "appid": "1",
        "patch_method": "hook", "exe_path": str(root / "tools" / "other.exe"),
        "hook_dll_name": "version.dll", "config_deployed": False,
    }]})
    game = state.games[0]
    assert game.status() == core.STATUS_PATCHED
    revert_game(game)
    assert not (root / "tools" / "version.dll").exists()


def test_hook_details_survive_a_restart(make_game):
    root, game = game_with(make_game)
    game.exe_path, game.exe_confirmed = str(root / "Game.exe"), True
    patch_game(game, method=HOOK)
    loaded = AppState.from_dict(AppState(games=[game]).to_dict()).games[0]
    assert asdict(loaded) == asdict(game)
