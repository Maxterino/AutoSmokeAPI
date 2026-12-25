import json

import pytest

import core
from conftest import SMOKE, X64, X86, make_pe, snapshot, valve
from core import Game, PatchError, patch_game, revert_game

pytestmark = pytest.mark.usefixtures("smoke")

HOOK, PROXY = core.METHOD_HOOK, core.METHOD_PROXY
NAME = "SmokeAPI.config.json"
EDITED = b'{"extra_dlcs": {"1": {"dlcs": {"2": "My DLC"}}}}'


@pytest.fixture
def root(make_game):
    return make_game({"Game.exe": make_pe(imports=["version.dll"]), "bin/steam_api64.dll": valve("1")})


@pytest.fixture
def game(root):
    return Game(path=str(root / "bin" / "steam_api64.dll"))


def test_deployed_config_has_logging_off(root, game):
    patch_game(game, deploy_config=True)
    data = json.loads((root / "bin" / NAME).read_text(encoding="utf-8"))
    template = json.loads(core.SMOKE_CONFIG.read_text(encoding="utf-8"))
    assert template["logging"] is True
    assert data == {**template, "logging": False}
    assert game.has_config()


def test_unmodified_config_is_removed(root, game):
    before = snapshot(root)
    patch_game(game, deploy_config=True)
    revert_game(game)
    assert snapshot(root) == before
    patch_game(game, deploy_config=True)
    patch_game(game, deploy_config=False)
    assert not (root / "bin" / NAME).exists()
    assert not game.has_config()


def test_config_from_v11_counts_as_unmodified(root, game):
    patch_game(game)
    (root / "bin" / NAME).write_bytes(core.SMOKE_CONFIG.read_bytes())
    revert_game(game)
    assert not list(root.rglob("SmokeAPI.config*"))


def test_unmodified_config_is_recognised_after_the_template_changes(root, game, tmp_path, monkeypatch):
    patch_game(game, deploy_config=True)
    newer = tmp_path / "newer.json"
    newer.write_text('{"$version": 5, "logging": true}', encoding="utf-8")
    monkeypatch.setattr(core, "SMOKE_CONFIG", newer)
    patch_game(game, deploy_config=True)
    assert json.loads((root / "bin" / NAME).read_text())["$version"] == 5


@pytest.mark.parametrize("deploy", [True, False])
def test_edited_config_survives_patching_again(root, game, deploy):
    patch_game(game, deploy_config=True)
    (root / "bin" / NAME).write_bytes(EDITED)
    patch_game(game, deploy_config=deploy)
    assert (root / "bin" / NAME).read_bytes() == EDITED


def test_edited_config_moves_along_when_switching_method(root, game):
    patch_game(game, deploy_config=True)
    (root / "bin" / NAME).write_bytes(EDITED)
    patch_game(game, method=HOOK, deploy_config=True)
    assert (root / NAME).read_bytes() == EDITED
    assert not (root / "bin" / NAME).exists()
    patch_game(game, method=PROXY)
    assert (root / "bin" / NAME).read_bytes() == EDITED
    assert not (root / NAME).exists()


def test_edited_config_is_set_aside_on_revert_and_restored(root, game):
    patch_game(game, deploy_config=True)
    (root / "bin" / NAME).write_bytes(EDITED)
    revert_game(game)
    assert not (root / "bin" / NAME).exists()
    assert (root / "bin" / f"{NAME}.bak").read_bytes() == EDITED
    patch_game(game, deploy_config=True)
    assert (root / "bin" / NAME).read_bytes() == EDITED
    assert not (root / "bin" / f"{NAME}.bak").exists()


def test_older_backup_is_not_overwritten(root, game):
    (root / "bin" / f"{NAME}.bak").write_bytes(b"older edits")
    patch_game(game)
    (root / "bin" / NAME).write_bytes(EDITED)
    revert_game(game)
    kept = {p.read_bytes() for p in (root / "bin").glob(f"{NAME}.bak*")}
    assert kept == {b"older edits", EDITED}


def test_failed_patch_leaves_the_config_alone(root, game):
    patch_game(game, deploy_config=True)
    before = snapshot(root)
    with open(root / "bin" / "steam_api64.dll", "rb"), pytest.raises(PatchError):
        patch_game(game)
    assert snapshot(root) == before


def test_config_stays_while_the_other_dll_still_uses_it(make_game):
    root = make_game({"steam_api64.dll": valve("1"), "steam_api.dll": valve("1", X86)})
    both = [Game(path=str(root / n)) for n in ("steam_api64.dll", "steam_api.dll")]
    for g in both:
        patch_game(g, deploy_config=True)
    revert_game(both[0])
    assert (root / NAME).exists()
    revert_game(both[1])
    assert snapshot(root) == {"steam_api64.dll": valve("1"), "steam_api.dll": valve("1", X86)}


def test_missing_template_fails_before_touching_the_game(root, game, tmp_path, monkeypatch):
    monkeypatch.setattr(core, "SMOKE_CONFIG", tmp_path / "gone.json")
    before = snapshot(root)
    with pytest.raises(PatchError, match="config"):
        patch_game(game, deploy_config=True)
    assert snapshot(root) == before
