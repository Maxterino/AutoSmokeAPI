import json
import os

import pytest

import core
from core import AppState, Game, load_state, save_state

V11 = {
    "deploy_config": True, "patch_method": "hook", "appearance_mode": "dark",
    "games": [
        {"path": r"C:\G\steam_api64.dll", "name": "G", "arch": "x64", "appid": "7", "patch_method": "hook",
         "exe_path": r"C:\G\bin\G.exe", "hook_dll_name": "version.dll", "config_deployed": True},
        {"path": r"C:\H\steam_api.dll", "name": "H", "arch": "x86", "appid": "", "patch_method": "",
         "exe_path": "", "hook_dll_name": "", "config_deployed": False},
    ],
}


@pytest.fixture(autouse=True)
def state_file(tmp_path, monkeypatch):
    p = tmp_path / "autosmokeapi_state.json"
    monkeypatch.setattr(core, "STATE_FILE", p)
    return p


def test_first_start_has_no_warning(state_file):
    assert load_state() == (AppState(), None)


def test_round_trip(state_file):
    state = AppState(games=[Game(path=r"C:\G\steam_api64.dll", name="Gäme", exe_confirmed=True)],
                     patch_method="hook", hook_file="winmm.dll", appearance_mode="dark", deploy_config=True)
    assert save_state(state) is None
    assert load_state() == (state, None)


def test_v11_file_loads(state_file):
    state_file.write_text(json.dumps(V11), encoding="utf-8")
    state, warning = load_state()
    assert warning is None
    assert (state.deploy_config, state.patch_method, state.appearance_mode) == (True, "hook", "dark")
    assert [(g.name, g.appid, g.hook_path) for g in state.games] == [
        ("G", "7", r"C:\G\bin\version.dll"), ("H", "", "")]


@pytest.mark.parametrize("content", [
    b"", b"[]", b"null", b'"x"', b"\xff\xfe{", b'{"games":[{"pa', b"{" * 5000,
])
def test_damaged_file_starts_empty_with_a_warning(state_file, content):
    state_file.write_bytes(content)
    state, warning = load_state()
    assert state == AppState()
    assert "autosmokeapi_state.corrupt.json" in warning
    assert state_file.with_name("autosmokeapi_state.corrupt.json").read_bytes() == content


@pytest.mark.parametrize("games", [
    None, "x", {"a": 1}, ["x"], [None], [{}], [{"path": ""}], [{"path": r"C:\x\foo.dll"}], [{"path": 5}],
])
def test_invalid_games_are_skipped_one_by_one(state_file, games):
    good = {"path": r"C:\G\steam_api64.dll", "name": "G"}
    entries = games + [good] if isinstance(games, list) else games
    state_file.write_text(json.dumps({"games": entries, "appearance_mode": "dark"}), encoding="utf-8")
    state, _ = load_state()
    assert state.appearance_mode == "dark"
    assert [g.name for g in state.games] == (["G"] if isinstance(games, list) else [])


def test_wrong_field_types_fall_back(state_file):
    state_file.write_text(json.dumps({
        "patch_method": ["x"], "appearance_mode": 3, "hook_file": "evil.dll",
        "games": [{"path": r"C:\G\steam_api64.dll", "name": None, "exe_path": 7, "hook_path": []}],
    }), encoding="utf-8")
    state, _ = load_state()
    assert (state.patch_method, state.appearance_mode) == ("proxy", "light")
    assert state.hook_file == ""
    game = state.games[0]
    assert (game.name, game.exe_path, game.hook_path) == ("", "", "")
    game.status()


def test_previous_save_is_used_when_the_file_is_damaged(state_file):
    first = AppState(games=[Game(path=r"C:\G\steam_api64.dll", name="G")])
    save_state(first)
    save_state(AppState(appearance_mode="dark"))
    state_file.write_bytes(b"{half")
    state, warning = load_state()
    assert state == first
    assert "previous" in warning
    save_state(state)
    assert load_state() == (first, None)


def test_failed_save_keeps_the_old_file_and_reports_it(state_file, monkeypatch):
    old = AppState(appearance_mode="dark")
    save_state(old)

    def refuse(*_):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(os, "replace", refuse)
    assert "Access is denied" in save_state(AppState())
    monkeypatch.undo()
    assert json.loads(state_file.read_text(encoding="utf-8"))["appearance_mode"] == "dark"
    assert not list(state_file.parent.glob("*tmp"))


def test_unwritable_folder_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "STATE_FILE", tmp_path / "missing" / "autosmokeapi_state.json")
    assert save_state(AppState())


@pytest.mark.parametrize("exe,name", [
    (r"C:\G\G.exe", "a/b.dll"), (r"C:\G\G.exe", ".."), (r"C:\G\G.exe", "steam_api.dll"),
    (".", "version.dll"), ("C:\\", "version.dll"),
])
def test_nonsense_v11_hook_details_do_not_stop_the_app(state_file, exe, name):
    state_file.write_text(json.dumps({"games": [
        {"path": r"C:\G\steam_api64.dll", "exe_path": exe, "hook_dll_name": name}]}), encoding="utf-8")
    state, _ = load_state()
    assert len(state.games) == 1
    assert core.Path(state.games[0].hook_path or "version.dll").name == "version.dll"
    state.games[0].status()
