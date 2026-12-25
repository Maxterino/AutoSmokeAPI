"""Drives the real window, hidden, with dialogs and the network replaced."""
import threading
import time
import tkinter
from types import SimpleNamespace

import pytest
from PIL import Image

import app as app_module
import core
import images
from app import App, Job
from conftest import SMOKE, X64, make_pe, valve

pytestmark = [pytest.mark.usefixtures("smoke"), pytest.mark.ui]

EXE = make_pe(X64, imports=["version.dll", "winhttp.dll", "winmm.dll"])


class Dialogs:
    """Records message boxes and answers yes unless told otherwise."""

    def __init__(self, monkeypatch):
        self.shown, self.answer = [], True
        for kind in ("askyesno", "showinfo", "showwarning", "showerror"):
            monkeypatch.setattr(app_module.messagebox, kind, self._record)

    def _record(self, title, message, **_):
        self.shown.append((title, message))
        return self.answer


@pytest.fixture
def dialogs(monkeypatch):
    return Dialogs(monkeypatch)


@pytest.fixture
def open_app(tmp_path, monkeypatch, dialogs):
    monkeypatch.setattr(core, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(images, "CACHE_DIR", tmp_path / "images")
    monkeypatch.setattr(images, "download_header", lambda appid: None)
    monkeypatch.setattr(app_module, "latest_release", lambda repo: None)
    monkeypatch.setattr(App, "_raise_window", lambda self: None)
    windows = []

    def build(games=(), **settings):
        if games or settings:
            core.save_state(core.AppState(games=list(games), **settings))
        window = App()
        window.withdraw()
        windows.append(window)
        return window

    yield build
    for window in windows:
        if exists(window):
            window.destroy()


def exists(window):
    try:
        return bool(window.winfo_exists())
    except Exception:
        return False


def pump(window, until, timeout=8.0):
    end = time.monotonic() + timeout
    while not until():
        assert time.monotonic() < end, "timed out"
        try:
            window.update()
        except tkinter.TclError:
            assert not exists(window)  # it closed itself
        time.sleep(0.005)


def idle(window):
    pump(window, lambda: window._job == Job.NONE)


def log_of(window):
    return window.log_text.get("1.0", "end")


@pytest.fixture
def games(make_game):
    def build(count=2, **extra):
        out = []
        for i in range(count):
            root = make_game({"Game.exe": EXE, "steam_api64.dll": valve("1"), **extra}, name=f"G{i}")
            out.append(core.Game(path=str(root / "steam_api64.dll"), name=f"G{i}", exe_path=str(root / "Game.exe")))
        return out
    return build


@pytest.fixture
def paused_patch(monkeypatch):
    """patch_game waits for .go before each game; .started counts games begun."""
    real, control = app_module.patch_game, SimpleNamespace(go=threading.Semaphore(0), started=[])

    def patch(game, **kw):
        control.started.append(game.name)
        assert control.go.acquire(timeout=8)
        real(game, **kw)

    monkeypatch.setattr(app_module, "patch_game", patch)
    return control


def test_every_control_is_disabled_while_patching(open_app, games, paused_patch):
    window = open_app(games(2))
    window._on_patch()
    pump(window, lambda: paused_patch.started)
    controls = window.job_controls()
    assert {"disabled"} == {str(w.cget("state")) for w in controls}
    assert window.scan_btn in controls and window.update_btn in controls and window.remove_all_btn in controls

    window._remove_game(next(iter(window.rows)))
    window._on_remove_all()
    window._on_patch()
    row = next(iter(window.rows.values()))
    row._toggle_selected()
    assert row.selected.get() is True
    window._add_paths([games(3)[2].path])
    assert len(window.rows) == 2
    assert "busy" in log_of(window).lower()

    paused_patch.go.release(2)
    idle(window)
    assert paused_patch.started == ["G0", "G1"]
    assert {"normal"} == {str(w.cget("state")) for w in controls}


def test_only_cancel_works_during_a_scan(open_app, games, monkeypatch):
    window = open_app(games(1))
    release = threading.Event()

    def scan(libraries, on_progress, cancel_check):
        while not cancel_check():
            assert not release.wait(0.01)
        return [core.ScanHit(dll=core.Path(g.path), appid="", name=g.name) for g in games(3)[1:]]

    monkeypatch.setattr(app_module, "find_all_steamapps", lambda: [core.Path("x")])
    monkeypatch.setattr(app_module, "scan_for_steam_apis", scan)
    window._on_scan_steam()
    assert window._job == Job.SCAN
    assert (window.scan_btn.cget("text"), str(window.scan_btn.cget("state"))) == ("Cancel scan", "normal")
    assert str(window.patch_btn.cget("state")) == "disabled"
    window._on_scan_steam()
    idle(window)
    assert window.scan_btn.cget("text") == "Auto-scan Steam"
    assert [r.game.name for r in window.rows.values()] == ["G0", "G1", "G2"]


def test_closing_finishes_the_current_game_and_saves(open_app, games, paused_patch):
    batch = games(3)
    window = open_app(batch)
    window._on_patch()
    pump(window, lambda: paused_patch.started)
    window._on_close()
    window.update()
    assert exists(window)
    assert "Finishing" in window.status_label.cget("text")
    paused_patch.go.release(3)
    pump(window, lambda: not exists(window))
    assert paused_patch.started == ["G0"]
    assert [g.status() for g in batch] == [core.STATUS_PATCHED, core.STATUS_UNPATCHED, core.STATUS_UNPATCHED]
    assert len(core.load_state()[0].games) == 3


def test_state_is_saved_after_every_game(open_app, games, paused_patch):
    window = open_app(games(2), patch_method="hook")
    window._on_patch()
    paused_patch.go.release()
    pump(window, lambda: len(paused_patch.started) == 2)
    pump(window, lambda: core.load_state()[0].games[0].hook_path.endswith("version.dll"))
    assert core.load_state()[0].games[1].hook_path == ""
    paused_patch.go.release()
    idle(window)


def test_failed_worker_never_leaves_controls_stuck(open_app, monkeypatch):
    window = open_app()

    def boom(*_, **__):
        raise RuntimeError("surprise")

    monkeypatch.setattr(app_module, "install_release", boom)
    window._smokeapi_release = app_module.ReleaseInfo("v9", "u", "h", None)
    window._on_update_smokeapi()
    idle(window)
    assert {"normal"} == {str(w.cget("state")) for w in window.job_controls()}
    assert "Updating" not in window.update_btn.cget("text")
    assert "surprise" in log_of(window)


def test_one_failing_game_does_not_stop_the_others(open_app, games, dialogs):
    batch = games(2)
    core.Path(batch[0].path).unlink()
    window = open_app(batch)
    window._on_patch()
    idle(window)
    assert batch[1].status() == core.STATUS_PATCHED
    assert "ERROR (G0)" in log_of(window)
    assert "1 failed" in window.status_label.cget("text")


def test_all_images_appear_at_launch(open_app, games, tmp_path, monkeypatch):
    picture = tmp_path / "x.jpg"
    Image.new("RGB", (460, 215)).save(picture)
    monkeypatch.setattr(images, "download_header", lambda appid: time.sleep(0.02) or picture)
    batch = games(60)
    for i, game in enumerate(batch):
        game.appid = str(i + 1)
    window = open_app(batch)
    pump(window, lambda: all(r._thumb_image for r in window.rows.values()))


def test_dropped_folder_is_searched_and_rejections_are_explained(open_app, make_game, tmp_path):
    window = open_app()
    root = make_game({"Game.exe": EXE, "bin/steam_api64.dll": valve("1")}, name="My Game")
    (tmp_path / "note.txt").write_text("x")
    (tmp_path / "empty dir").mkdir()
    window._on_drop(SimpleNamespace(data="{%s} {%s} %s {%s}" % (
        root, tmp_path / "empty dir", (tmp_path / "note.txt").as_posix(), root / "bin" / "steam_api64.dll")))
    idle(window)
    assert [r.game.name for r in window.rows.values()] == ["My Game"]
    assert next(iter(window.rows.values())).game.exe_path.endswith("Game.exe")
    text = log_of(window)
    assert "note.txt" in text and "empty dir" in text and "Added 1 game" in text


def test_backup_file_is_added_under_its_real_name(open_app, make_game):
    window = open_app()
    root = make_game({"steam_api64.dll": SMOKE[X64], "steam_api64_o.dll": valve("1")})
    window._add_paths([str(root / "steam_api64_o.dll"), str(root / "steam_api64.dll")])
    idle(window)
    assert [core.Path(r.game.path).name for r in window.rows.values()] == ["steam_api64.dll"]


def test_state_problems_are_shown(open_app, tmp_path, monkeypatch):
    (tmp_path / "state.json").write_bytes(b"{half")
    window = open_app()
    assert "damaged" in log_of(window)
    monkeypatch.setattr(app_module, "save_state", lambda _s: "Could not save: read-only")
    window._save()
    window._save()
    assert log_of(window).count("read-only") == 1
