"""Searching, filtering and sorting the game list (no window needed)."""
import pytest

from core import (
    ARCH_32, ARCH_64, SORT_NAME, SORT_NEWEST, SORT_OLDEST, STATUS_BROKEN, STATUS_PATCHED,
    STATUS_UNPATCHED, AppState, Game,
)
from game_list import GameFilter


class Row:
    def __init__(self, name, arch=ARCH_64, status=STATUS_UNPATCHED):
        self.game, self.status = Game(path="x", name=name, arch=arch), status


ROWS = [
    Row("Satisfactory", status=STATUS_PATCHED),
    Row("balatro"),
    Row("Cities_Skylines", ARCH_32),
    Row("Marvel's Spider-Man Remastered", status=STATUS_BROKEN),
    Row("Pokémon Café", ARCH_32, STATUS_PATCHED),
]


def names(**options):
    return [row.game.name for row in GameFilter(**options).apply(ROWS)]


@pytest.mark.parametrize("query,expected", [
    ("", 5), ("   ", 5),
    ("BALA", ["balatro"]),
    ("skylines cities", ["Cities_Skylines"]),
    ("spiderman", ["Marvel's Spider-Man Remastered"]),
    ("spider man", ["Marvel's Spider-Man Remastered"]),
    ("marvels", ["Marvel's Spider-Man Remastered"]),
    ("pokemon", ["Pokémon Café"]),
    ("balatro skylines", []),
    ("[.*", 5),  # nothing to search for, and never a pattern
])
def test_search(query, expected):
    found = names(query=query)
    assert (len(found) if isinstance(expected, int) else found) == expected


@pytest.mark.parametrize("options,expected", [
    (dict(status=STATUS_PATCHED), ["Satisfactory", "Pokémon Café"]),
    (dict(status=STATUS_UNPATCHED), ["balatro", "Cities_Skylines"]),
    (dict(arch=ARCH_32), ["Cities_Skylines", "Pokémon Café"]),
    (dict(arch=ARCH_32, status=STATUS_PATCHED), ["Pokémon Café"]),
    (dict(arch=ARCH_32, status=STATUS_PATCHED, query="city"), []),
])
def test_filters_combine(options, expected):
    assert names(**options) == expected


def test_sorting():
    added = [row.game.name for row in ROWS]
    assert names(sort=SORT_OLDEST) == added
    assert names(sort=SORT_NEWEST) == added[::-1]
    assert names(sort=SORT_NAME) == [
        "balatro", "Cities_Skylines", "Marvel's Spider-Man Remastered", "Pokémon Café", "Satisfactory"]


def test_number_of_active_filters_ignores_search_and_sorting():
    assert GameFilter(query="x", sort=SORT_NAME).active == 0
    assert GameFilter(status=STATUS_PATCHED, arch=ARCH_32).active == 2


@pytest.mark.parametrize("saved,loaded", [(SORT_NAME, SORT_NAME), ("nonsense", SORT_OLDEST), (3, SORT_OLDEST), ([], SORT_OLDEST)])
def test_sort_order_is_saved(saved, loaded):
    assert AppState.from_dict({"sort_by": saved}).sort_by == loaded
    assert AppState.from_dict(AppState(sort_by=loaded).to_dict()).sort_by == loaded
