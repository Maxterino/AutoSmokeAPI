import shutil

import pytest

import core
from conftest import SMOKE, X64, X86, make_pe, snapshot, valve
from core import Game, PatchError, patch_game, revert_game

pytestmark = pytest.mark.usefixtures("smoke")

DLL, BACKUP = "steam_api64.dll", "steam_api64_o.dll"
OTHER_MOD = make_pe(X64, tag=b"some other unlocker")


def game_with(make_game, files):
    root = make_game(files)
    return root, Game(path=str(root / DLL))


@pytest.mark.parametrize("name,arch", [("steam_api64.dll", X64), ("steam_api.dll", X86)])
def test_patch_and_revert_round_trip(make_game, name, arch):
    root = make_game({name: valve("1", arch)})
    before = snapshot(root)
    game = Game(path=str(root / name))
    assert game.status() == core.STATUS_UNPATCHED
    patch_game(game)
    assert (root / name).read_bytes() == SMOKE[arch]
    assert game.status() == core.STATUS_PATCHED
    revert_game(game)
    assert snapshot(root) == before
    assert game.status() == core.STATUS_UNPATCHED


def test_repatch_installs_newer_smokeapi_and_keeps_backup(make_game, smoke):
    root, game = game_with(make_game, {DLL: valve("1")})
    patch_game(game)
    newer = make_pe(X64, tag=b"SmokeAPI newer", size=5000)
    core.SMOKE_DLL_64.write_bytes(newer)
    patch_game(game)
    assert snapshot(root) == {DLL: newer, BACKUP: valve("1")}


def test_steam_update_keeps_new_dll(make_game):
    root, game = game_with(make_game, {DLL: valve("old")})
    patch_game(game)
    (root / DLL).write_bytes(valve("new"))
    assert game.status() == core.STATUS_UNPATCHED
    patch_game(game)
    assert snapshot(root) == {DLL: SMOKE[X64], BACKUP: valve("new")}
    revert_game(game)
    assert snapshot(root) == {DLL: valve("new")}


def test_steam_update_then_revert_only_removes_old_backup(make_game):
    root, game = game_with(make_game, {DLL: valve("new"), BACKUP: valve("old")})
    revert_game(game)
    assert snapshot(root) == {DLL: valve("new")}


def test_unsigned_dll_identical_to_backup_counts_as_restored(make_game):
    unsigned = make_pe(X64, tag=b"old unsigned steam dll")
    root, game = game_with(make_game, {DLL: unsigned, BACKUP: unsigned})
    assert game.status() == core.STATUS_UNPATCHED
    patch_game(game)
    revert_game(game)
    assert snapshot(root) == {DLL: unsigned}


def test_other_unlocker_is_never_touched(make_game):
    root, game = game_with(make_game, {DLL: OTHER_MOD, BACKUP: valve("1")})
    before = snapshot(root)
    assert game.status() == core.STATUS_FOREIGN
    for action in (patch_game, revert_game):
        with pytest.raises(PatchError, match="another"):
            action(game)
        assert snapshot(root) == before


def test_smokeapi_without_original_is_reported_not_backed_up(make_game):
    root, game = game_with(make_game, {DLL: SMOKE[X64]})
    before = snapshot(root)
    assert game.status() == core.STATUS_BROKEN
    for action in (patch_game, revert_game):
        with pytest.raises(PatchError, match="[Vv]erify"):
            action(game)
        assert snapshot(root) == before


def test_backup_that_is_smokeapi_is_not_an_original(make_game):
    root, game = game_with(make_game, {DLL: SMOKE[X64], BACKUP: SMOKE[X64]})
    assert game.status() == core.STATUS_BROKEN


@pytest.mark.parametrize("action,expected", [
    (patch_game, {DLL: SMOKE[X64], BACKUP: valve("1")}),
    (revert_game, {DLL: valve("1")}),
])
def test_missing_dll_with_backup_can_be_repaired(make_game, action, expected):
    root, game = game_with(make_game, {BACKUP: valve("1")})
    assert game.status() == core.STATUS_BROKEN
    action(game)
    assert snapshot(root) == expected


def test_missing_game(make_game):
    root, game = game_with(make_game, {})
    assert game.status() == core.STATUS_MISSING
    with pytest.raises(PatchError, match="not found"):
        patch_game(game)
    revert_game(game)


def test_failed_copy_restores_original(make_game, monkeypatch):
    root, game = game_with(make_game, {DLL: valve("1")})

    def half_copy(src, dst, **_):
        with open(dst, "wb") as f:
            f.write(b"half")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(shutil, "copyfile", half_copy)
    with pytest.raises(PatchError):
        patch_game(game)
    assert snapshot(root) == {DLL: valve("1")}


@pytest.mark.parametrize("patched_first", [False, True])
def test_dll_in_use_leaves_everything_as_it_was(make_game, patched_first):
    root, game = game_with(make_game, {DLL: valve("1")})
    if patched_first:
        patch_game(game)
    before = snapshot(root)
    with open(root / DLL, "rb"):  # Windows refuses to replace an open file
        with pytest.raises(PatchError, match="[Cc]lose the game"):
            (revert_game if patched_first else patch_game)(game)
    assert snapshot(root) == before


def test_truncated_dll_does_not_raise(make_game):
    root, game = game_with(make_game, {DLL: b"MZ" + b"\0" * 10})
    game.refresh()
    assert game.status() == core.STATUS_UNPATCHED
