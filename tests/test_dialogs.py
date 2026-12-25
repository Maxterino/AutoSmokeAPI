import pytest

from dialogs import warning_text
from online import OnlineInfo

EAC = OnlineInfo(("Easy Anti-Cheat",), True, True)
ONLINE = OnlineInfo((), True, True)
CUSTOM = OnlineInfo(("Unknown (Custom)",), True, True)
UNKNOWN = OnlineInfo((), False, False)


@pytest.mark.parametrize("info,reason", [
    (EAC, "anti-cheat (Easy Anti-Cheat)"), (ONLINE, "online features"), (CUSTOM, "its own anti-cheat")])
def test_one_game(info, reason):
    intro, lines = warning_text([("Apex", info)])
    assert intro == (f"You selected Apex. This game uses {reason}. "
                     "Patching could result in a ban. Patch at your own risk.")
    assert lines == []


def test_several_games_list_anticheat_first():
    intro, lines = warning_text([("Stardew", ONLINE), ("Apex", EAC)])
    assert intro == ("You selected 2 games that use anti-cheat or online features. "
                     "Patching could result in a ban. Patch at your own risk.")
    assert lines == ["Apex: anti-cheat (Easy Anti-Cheat)", "Stardew: online features"]


def test_unchecked_games_are_a_separate_group():
    intro, lines = warning_text([("Mystery", UNKNOWN), ("Apex", EAC)])
    assert intro.startswith("You selected Apex. This game uses")
    assert lines == ["Could not be checked, so they may be online too:", "Mystery"]


def test_only_unchecked_games():
    intro, lines = warning_text([("Mystery", UNKNOWN)])
    assert "could not be checked" in intro and "Patch at your own risk." in intro
    assert lines == ["Mystery"]
