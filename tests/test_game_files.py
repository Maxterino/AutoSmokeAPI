from pathlib import Path

import pytest

import core
import game_files
from conftest import SMOKE, X64, X86, make_pe
from game_files import choose_hook_name, find_main_exe, walk_game

DLL64 = {"steam_api64.dll": make_pe(X64)}


def exe(size=3000, arch=X64, **kw):
    return make_pe(arch, size=size, **kw)


def picked(root: Path) -> str | None:
    found = find_main_exe(walk_game(root), root)
    return found.relative_to(root).as_posix() if found else None


@pytest.mark.parametrize("files,expected", [
    # Unreal: the root .exe only starts the real one.
    ({"Game.exe": exe(9000), "Proj/Binaries/Win64/Game-Win64-Shipping.exe": exe(),
      "Engine/Binaries/ThirdParty/Steamworks/Steamv153/Win64/steam_api64.dll": make_pe()},
     "Proj/Binaries/Win64/Game-Win64-Shipping.exe"),
    # Satisfactory keeps the real one under Engine.
    ({"FactoryGame.exe": exe(9000), "Engine/Binaries/Win64/FactoryGame-Win64-Shipping.exe": exe(),
      "Engine/Binaries/Win64/CrashReportClient.exe": exe(9000), **DLL64},
     "Engine/Binaries/Win64/FactoryGame-Win64-Shipping.exe"),
    # Arc Raiders: same name in both places, no -Shipping suffix.
    ({"Pioneer.exe": exe(9000), "Pioneer/Binaries/Win64/Pioneer.exe": exe(), **DLL64},
     "Pioneer/Binaries/Win64/Pioneer.exe"),
    # Unity: a bigger helper tool sits next to the game.
    ({"songe-converter.exe": exe(9000), "Beat Saber.exe": exe(),
      "Beat Saber_Data/Plugins/x86_64/steam_api64.dll": make_pe()}, "Beat Saber.exe"),
    ({"bin/x64/Game.exe": exe(), "bin/x64/steam_api64.dll": make_pe(), "REDlauncher.exe": exe(9000)},
     "bin/x64/Game.exe"),
    # Only the 64-bit .exe can load a 64-bit steam_api.
    ({"old.exe": exe(9000, X86), "new.exe": exe(), **DLL64}, "new.exe"),
    ({"small.exe": exe(3000), "big.exe": exe(9000), **DLL64}, "big.exe"),
    ({"setup.exe": exe(), "UnityCrashHandler64.exe": exe(), **DLL64}, None),
    (DLL64, None),
])
def test_finds_the_real_game_executable(make_game, files, expected):
    assert picked(make_game(files)) == expected


def test_walk_collects_everything_in_one_pass(make_game):
    root = make_game({
        "bin/steam_api.dll": make_pe(X86), "steam_api64.dll": make_pe(),
        "winhttp.dll": SMOKE[X64], "bin/version.dll": make_pe(tag=b"the game's own"),
        "Game.exe": exe(), "saves/steam_api.dll": make_pe(X86),
        "EasyAntiCheat/x.txt": b"", "start_protected_game.exe": exe(), "BattlEye/BEService.exe": exe(),
    })
    files = walk_game(root)
    assert {p.relative_to(root).as_posix() for p in files.steam_dlls} == {"bin/steam_api.dll", "steam_api64.dll"}
    assert files.hook_dlls == [root / "winhttp.dll"]
    assert files.anticheat == {"Easy Anti-Cheat", "BattlEye"}


def test_walk_can_be_cancelled(make_game):
    root = make_game({"a/steam_api64.dll": make_pe(), "b/steam_api64.dll": make_pe()})
    assert walk_game(root, cancel_check=lambda: True).steam_dlls == []


def test_walk_of_missing_folder_is_empty(tmp_path):
    assert walk_game(tmp_path / "nope").steam_dlls == []


@pytest.mark.parametrize("path,name,root", [
    (r"D:\Common\Lib\steamapps\common\Real Game\bin\steam_api64.dll", "Real Game",
     r"D:\Common\Lib\steamapps\common\Real Game"),
    (r"C:\SteamLibrary\SteamApps\Common\X\steam_api.dll", "X", r"C:\SteamLibrary\SteamApps\Common\X"),
    (r"D:\Games\Solo\bin\x64\steam_api64.dll", "Solo", r"D:\Games\Solo\bin\x64"),
])
def test_game_name_and_root(path, name, root):
    assert core.detect_game_name(Path(path)) == name
    assert core.game_root_for(Path(path)) == Path(root)


ALL = ["VERSION.dll", "WINHTTP.dll", "WINMM.dll"]


@pytest.mark.parametrize("files,expected", [
    ({"Game.exe": exe(imports=ALL)}, "version.dll"),
    ({"Game.exe": exe(imports=["WINMM.dll"])}, "winmm.dll"),
    ({"Game.exe": exe(delay_imports=["WINHTTP.dll"])}, "winhttp.dll"),
    # Issue #1: Unity games go for winhttp.dll first.
    ({"Game.exe": exe(imports=["UnityPlayer.dll"]), "UnityPlayer.dll": make_pe(imports=ALL)}, "winhttp.dll"),
    ({"Game.exe": exe(imports=["UnityPlayer.dll"]), "UnityPlayer.dll": make_pe(imports=ALL),
      "winhttp.dll": make_pe(tag=b"mod loader")}, "version.dll"),
    # Found through a DLL that ships with the game.
    ({"Game.exe": exe(imports=["engine.dll"]), "engine.dll": make_pe(imports=["WINMM.dll", "Game.exe"])}, "winmm.dll"),
    # Protected or unreadable .exe: fall back to the usual order.
    ({"Game.exe": exe()}, "version.dll"),
    ({"Game.exe": exe(imports=ALL), "version.dll": SMOKE[X64]}, "version.dll"),
    ({"Game.exe": exe(imports=["WINMM.dll"]), "winmm.dll": make_pe()}, None),
    ({"Game.exe": exe(imports=ALL), **{n.lower(): make_pe() for n in ALL}}, None),
])
def test_chooses_a_hook_name_the_game_loads(make_game, files, expected):
    assert choose_hook_name(make_game(files) / "Game.exe") == expected
