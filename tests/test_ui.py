"""Drives the real window, hidden, with dialogs and the network replaced."""
import threading
import time
import tkinter
from types import SimpleNamespace

import pytest
from PIL import Image

import customtkinter as ctk

import app as app_module
import core
import images
from app import App, Job, fit_window
from conftest import SMOKE, X64, make_pe, valve
from online import OnlineInfo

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


class FakeOnline:
    """Knows every game by app ID; unlisted ones are plain single-player games."""

    def __init__(self):
        self.infos, self.prefetched = {}, []

    def prefetch(self, appids):
        self.prefetched += appids

    def cached(self, appid, files):
        return self.infos.get(appid, OnlineInfo(tuple(files), False, True))

    def check(self, games, timeout):
        return [self.cached(*game) for game in games]


@pytest.fixture
def online_info(monkeypatch):
    fake = FakeOnline()
    monkeypatch.setattr(app_module, "OnlineChecker", lambda: fake)
    return fake


@pytest.fixture
def open_app(tmp_path, monkeypatch, dialogs, online_info):
    monkeypatch.setattr(core, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(images, "CACHE_DIR", tmp_path / "images")
    monkeypatch.setattr(images, "download_header", lambda appid: None)
    monkeypatch.setattr(app_module, "latest_release", lambda repo: None)
    monkeypatch.setattr(App, "_raise_window", lambda self: None)
    windows = []

    def build(games=(), ticked=True, **settings):
        if games or settings:
            core.save_state(core.AppState(games=list(games), **settings))
        window = App()
        window.withdraw()
        windows.append(window)
        if ticked:  # nothing is at startup, but most tests want to patch right away
            window._set_all_selected(True)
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


def reveal(window):
    """Tk ignores mouse events on hidden windows, so show it far off the screen.
    Without a title bar it doesn't take the focus from other programs.
    """
    window.overrideredirect(True)
    window.geometry("720x800-5000+0")
    window.deiconify()
    pump(window, lambda: window.game_list.canvas.winfo_viewable() and window.game_list.canvas.winfo_height() > 100)
    window.update()


def click(window, row, zone):
    """Click the middle of a part of a game's row, as the mouse would."""
    assert window.game_list.canvas.winfo_viewable(), "reveal() the window first"
    window.update()
    game_list = window.game_list
    left, top, right, bottom = game_list.zone(row, zone)
    x, y = (left + right) // 2, (top + bottom) // 2 - int(game_list.canvas.canvasy(0))
    game_list.canvas.event_generate("<Button-1>", x=x, y=y)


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
    reveal(window)
    window._on_patch()
    pump(window, lambda: paused_patch.started)
    controls = window.job_controls()
    assert {"disabled"} == {str(w.cget("state")) for w in controls}
    assert window.scan_btn in controls and window.update_btn in controls and window.remove_all_btn in controls

    window._remove_rows(list(window.rows.values()))
    window._on_remove_all()
    window._on_patch()
    row = next(iter(window.rows.values()))
    for zone in ("card", "settings", "remove"):
        click(window, row, zone)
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
    pump(window, lambda: all(r.thumbnail for r in window.rows.values()))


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


# ----- Hook file and .exe choice (issue #1) ------------------------------------

@pytest.mark.parametrize("method,visible,hint", [("proxy", False, "Hook mode"), ("hook", True, "hook file")])
def test_method_row_matches_the_saved_method_at_startup(open_app, method, visible, hint):
    window = open_app(patch_method=method)
    assert bool(window.hook_file_box.grid_info()) is visible
    assert hint in window.method_hint.cget("text")


def test_switching_method_shows_the_hook_file_menu(open_app):
    window = open_app()
    window.method_var.set("Hook")
    window._on_method_change()
    assert window.hook_file_box.grid_info()
    window.method_var.set("Proxy")
    window._on_method_change()
    assert not window.hook_file_box.grid_info()


@pytest.mark.parametrize("choice,installed", [("Auto", "version.dll"), ("winhttp.dll", "winhttp.dll")])
def test_chosen_hook_file_is_used_and_remembered(open_app, games, choice, installed):
    batch = games(1)
    window = open_app(batch, patch_method="hook")
    window.hook_file_var.set(choice)
    window._on_hook_file_change()
    window._on_patch()
    idle(window)
    root = core.Path(batch[0].path).parent
    assert (root / installed).read_bytes() == SMOKE[X64]
    row = next(iter(window.rows.values()))
    assert f"hook ({installed})" in row.chip
    window._on_close()
    assert open_app().hook_file_var.get() == choice


@pytest.mark.parametrize("method,hook_file,expected,unexpected", [
    ("proxy", "", "_o.dll", ".exe"),
    ("hook", "", ".exe", "_o.dll"),
    ("hook", "winmm.dll", "winmm.dll", "version.dll"),
])
def test_confirmation_describes_the_chosen_method(open_app, games, dialogs, method, hook_file, expected, unexpected):
    window = open_app(games(1), patch_method=method, hook_file=hook_file)
    dialogs.answer = False
    window._on_patch()
    assert window._job == Job.NONE
    message = dialogs.shown[-1][1]
    assert expected in message and unexpected not in message


@pytest.mark.parametrize("replace", [True, False])
def test_existing_file_is_named_before_it_is_replaced(open_app, games, dialogs, monkeypatch, replace):
    own = make_pe(tag=b"own")
    batch = games(1, **{"version.dll": own}) + games(2)[1:]
    window = open_app(batch, patch_method="hook", hook_file="version.dll")
    monkeypatch.setattr(app_module.messagebox, "askyesno",
                        lambda title, message, **_: dialogs.shown.append((title, message)) or
                        (replace if "backed up" in message else True))
    window._on_patch()
    idle(window)
    question = next(m for _, m in dialogs.shown if "backed up" in m)
    assert "G0" in question and "version.dll" in question and "G1" not in question
    first, second = (core.Path(g.path).parent / "version.dll" for g in batch)
    assert first.read_bytes() == (SMOKE[X64] if replace else own)
    assert second.read_bytes() == SMOKE[X64]


def test_chosen_exe_survives_a_restart(open_app, games, monkeypatch):
    batch = games(1, **{"tools/other.exe": EXE})
    window = open_app(batch)
    other = str(core.Path(batch[0].path).parent / "tools" / "other.exe")
    monkeypatch.setattr(app_module, "ask_game_settings", lambda *_: other)
    window._open_settings(list(window.rows.values()))
    idle(window)
    window._on_close()
    game = core.load_state()[0].games[0]
    assert (game.exe_path, game.exe_confirmed) == (other, True)


def test_going_back_to_the_automatic_exe(open_app, games, monkeypatch):
    batch = games(1, **{"tools/other.exe": EXE})
    batch[0].exe_path, batch[0].exe_confirmed = "x", True
    window = open_app(batch)
    monkeypatch.setattr(app_module, "ask_game_settings", lambda *_: "")
    row = next(iter(window.rows.values()))
    window._open_settings([row])
    idle(window)
    assert (core.Path(row.game.exe_path).name, row.game.exe_confirmed) == ("Game.exe", False)


def test_settings_dialog_buttons(open_app, games, monkeypatch, tmp_path):
    import dialogs as dialogs_module
    window = open_app(games(1))
    game = next(iter(window.rows.values())).game

    def open_and(*presses):
        dialog = dialogs_module.GameSettingsDialog(window, game, "online features")
        for name in presses:
            getattr(dialog, name).invoke()
        return dialog.result

    monkeypatch.setattr(dialogs_module.filedialog, "askopenfilename", lambda **_: str(tmp_path / "picked.exe"))
    assert open_and("cancel_btn") is None
    assert open_and("change_btn", "save_btn") == str(tmp_path / "picked.exe")
    assert open_and("change_btn", "auto_btn", "save_btn") == ""
    assert open_and("save_btn") is None  # nothing changed


# ----- Online game warning --------------------------------------------------------

EAC = OnlineInfo(("Easy Anti-Cheat",), True, True)
ONLINE = OnlineInfo((), True, True)
UNKNOWN = OnlineInfo((), False, False)


@pytest.fixture
def mixed_games(games, online_info):
    """G0 single-player, G1 anti-cheat, G2 could not be checked."""
    batch = games(3)
    for i, game in enumerate(batch):
        game.appid = str(i)
    online_info.infos = {"1": EAC, "2": UNKNOWN}
    return batch


@pytest.mark.parametrize("answer,patched", [
    ("patch", [True, True, True]), ("skip", [True, False, False]), (None, [False] * 3)])
def test_warning_answer_decides_what_is_patched(open_app, mixed_games, monkeypatch, answer, patched):
    asked = []
    monkeypatch.setattr(app_module, "ask_online_warning", lambda _p, flagged: asked.append(flagged) or answer)
    window = open_app(mixed_games)
    window._on_patch()
    idle(window)
    assert asked == [[("G1", EAC), ("G2", UNKNOWN)]]
    assert [g.status() == core.STATUS_PATCHED for g in mixed_games] == patched


def test_no_warning_for_single_player_games_or_revert(open_app, mixed_games, monkeypatch):
    monkeypatch.setattr(app_module, "ask_online_warning", lambda *_: pytest.fail("should not ask"))
    window = open_app(mixed_games[:1])
    window._on_patch()
    idle(window)
    window._on_revert()
    idle(window)
    assert mixed_games[0].status() == core.STATUS_UNPATCHED


def test_files_in_the_game_folder_trigger_the_warning(open_app, games, monkeypatch):
    asked = []
    monkeypatch.setattr(app_module, "ask_online_warning", lambda _p, flagged: asked.append(flagged))
    batch = games(1, **{"EasyAntiCheat/x": b""})
    batch[0].exe_path = ""  # never scanned, e.g. saved by v1.1
    window = open_app(batch)
    window._on_patch()
    idle(window)
    assert asked[0][0][1].anticheat == ("Easy Anti-Cheat",)


def test_games_are_looked_up_ahead_of_time(open_app, games, online_info, monkeypatch):
    batch = games(1)
    batch[0].appid = "5"
    window = open_app(batch)
    assert online_info.prefetched == ["5"]
    hit = core.ScanHit(dll=core.Path(games(2)[1].path), appid="6", name="G1")
    window._scan_finished([hit])
    assert online_info.prefetched == ["5", "6"]


@pytest.mark.parametrize("press,answer", [
    ("patch_btn", "patch"), ("skip_btn", "skip"), ("cancel_btn", None), (None, None)])
def test_warning_dialog_buttons(open_app, press, answer):
    from dialogs import OnlineWarningDialog
    window = open_app()
    dialog = OnlineWarningDialog(window, [("Apex", EAC), ("Mystery", UNKNOWN)])

    def act():
        getattr(dialog, press).invoke() if press else dialog.destroy()

    window.after(100, act)
    assert dialog.ask() == answer


def test_settings_show_the_online_details(open_app, games, online_info, monkeypatch):
    batch = games(1)
    batch[0].appid = "1"
    online_info.infos = {"1": EAC}
    seen = []
    monkeypatch.setattr(app_module, "ask_game_settings", lambda _p, _g, text: seen.append(text))
    window = open_app(batch)
    window._open_settings(list(window.rows.values()))
    assert seen == ["Uses anti-cheat (Easy Anti-Cheat)"]


# ----- Display scaling and colours -------------------------------------------------

SCREENS = [((0, 0, 1920, 1032), s) for s in (1.0, 1.25, 1.5, 1.75, 2.0)]
SCREENS += [((0, 0, 1366, 728), s) for s in (1.0, 1.25, 1.5)]
SCREENS += [((80, 40, 2560, 1440), 1.0)]  # taskbar on the left and top


@pytest.mark.parametrize("work_area,scaling", SCREENS)
def test_window_fits_the_work_area(work_area, scaling):
    left, top, right, bottom = work_area
    fit = fit_window(work_area, scaling)
    assert fit.min_width <= fit.width and fit.min_height <= fit.height
    assert fit.x >= left and fit.y >= top
    assert fit.x + fit.width * scaling <= right
    assert fit.y + (fit.height + 32) * scaling <= bottom  # 32: title bar


def test_window_keeps_its_normal_size_when_there_is_room():
    fit = fit_window((0, 0, 1920, 1032), 1.0)
    assert (fit.width, fit.height, fit.min_width, fit.min_height) == (720, 900, 640, 560)
    assert fit.x == 600


@pytest.mark.parametrize("scaling", [1.0, 1.5])
def test_everything_has_room_at_the_requested_size(open_app, monkeypatch, scaling):
    monkeypatch.setattr(ctk.ScalingTracker, "get_window_dpi_scaling", classmethod(lambda cls, w: scaling))
    monkeypatch.setattr(app_module, "work_area", lambda _w: (0, 0, 1920, 1032))
    requested = []
    real = App.geometry
    monkeypatch.setattr(App, "geometry", lambda self, g=None: requested.append(g) or real(self, g))
    window = open_app(patch_method="hook")
    window.update_idletasks()
    fit = fit_window((0, 0, 1920, 1032), scaling)
    assert f"{fit.width}x{fit.height}+{fit.x}+{fit.y}" in requested
    sections = [w for w in window.pack_slaves() if w is not window.games_section]
    fixed = sum(w.winfo_reqheight() + sum(_pad(w)) for w in sections) / scaling
    assert fit.height - fixed >= 120  # at least one game stays visible


def _pad(widget):
    pady = widget.pack_info()["pady"]
    return pady if isinstance(pady, tuple) else (pady, pady)


def _luminance(rgb):
    channels = [c / 65535 for c in rgb]
    r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(window, a, b):
    hi, lo = sorted((_luminance(window.winfo_rgb(c)) for c in (a, b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _all_widgets(widget):
    for child in widget.winfo_children():
        yield child
        yield from _all_widgets(child)


@pytest.mark.parametrize("mode,index", [("light", 0), ("dark", 1)])
def test_all_text_is_readable(open_app, games, online_info, mode, index):
    from dialogs import GameSettingsDialog, OnlineWarningDialog
    batch = games(4)
    core.patch_game(batch[1])
    core.Path(batch[2].path).unlink()
    core.backup_path_for(core.Path(batch[3].path)).write_bytes(valve("2"))
    core.Path(batch[3].path).write_bytes(make_pe(tag=b"other"))
    window = open_app(batch, appearance_mode=mode, patch_method="hook")
    window.app_update_line.pack()
    window.smokeapi_update_line.pack()
    dialogs_open = [GameSettingsDialog(window, batch[0], "x"), OnlineWarningDialog(window, [("A", EAC), ("B", ONLINE)])]

    def pick(color):
        return color[index] if isinstance(color, (list, tuple)) else color

    checked, bad = 0, []
    for widget in [w for top in (window, *dialogs_open) for w in _all_widgets(top)]:
        if not isinstance(widget, (ctk.CTkLabel, ctk.CTkButton, ctk.CTkCheckBox, ctk.CTkOptionMenu, ctk.CTkTextbox)):
            continue
        behind = pick(widget.cget("bg_color"))
        surface = pick(widget.cget("fg_color"))
        if surface == "transparent" or isinstance(widget, ctk.CTkCheckBox):
            surface = behind
        pairs = [(pick(widget.cget("text_color")), surface)]
        if isinstance(widget, ctk.CTkCheckBox):
            pairs.append((pick(widget.cget("checkmark_color")), pick(widget.cget("fg_color"))))
        if isinstance(widget, ctk.CTkOptionMenu):  # its arrow is drawn in the text colour
            pairs.append((pick(widget.cget("text_color")), pick(widget.cget("button_color"))))
        for text, background in pairs:
            checked += 1
            ratio = _contrast(window, text, background)
            if ratio < 4.5:
                label = widget.cget("text") if not isinstance(widget, (ctk.CTkTextbox, ctk.CTkOptionMenu)) else ""
                bad.append((type(widget).__name__, label, text, background, round(ratio, 2)))
    from game_list import text_colours
    for name, text, background in text_colours():
        checked += 1
        ratio = _contrast(window, pick(text), pick(background))
        if ratio < 4.5:
            bad.append(("game list", name, pick(text), pick(background), round(ratio, 2)))
    assert checked > 40
    assert not bad


# ----- Update checks ------------------------------------------------------------------

@pytest.fixture
def releases(monkeypatch):
    """releases[repo] = tag, or missing if the check fails. Waits until both were asked."""
    tags, asked = {}, []

    def latest(repo):
        asked.append(repo)
        return app_module.ReleaseInfo(tags[repo], "https://z", "https://evil.example", None) if repo in tags else None

    def install(window):
        monkeypatch.setattr(app_module, "latest_release", latest)
        pump(window, lambda: len(asked) == 2 and window._ui_queue.empty())
        window.update()

    return SimpleNamespace(tags=tags, asked=asked, wait=install)


APP, SMOKEAPI = "Maxterino/AutoSmokeAPI", "acidicoala/SmokeAPI"


def shown(widget):
    return bool(widget.winfo_manager())


@pytest.mark.parametrize("tag,visible", [
    ("v99.0.0", True), (f"v{app_module.APP_VERSION}", False), ("v0.1.0", False), (None, False)])
def test_app_update_notice(open_app, releases, monkeypatch, tag, visible):
    if tag:
        releases.tags[APP] = tag
    window = open_app()
    releases.wait(window)
    assert set(releases.asked) == {APP, SMOKEAPI}
    assert shown(window.app_update_line) is visible
    if visible:
        assert window.app_update_label.cget("text") == "Update available! v99.0.0"


@pytest.fixture
def updatable(open_app, monkeypatch):
    """A built app that knows about a new version. .calls lists what the update did."""
    window, calls = open_app(), []
    monkeypatch.setattr(app_module, "IS_BUILT", True)
    monkeypatch.setattr(app_module.self_update, "prepare", lambda *_: calls.append("prepare"))
    monkeypatch.setattr(app_module.self_update, "start_helper", lambda *_: calls.append("helper"))
    monkeypatch.setattr(app_module.webbrowser, "open", calls.append)
    window._app_checked(app_module.ReleaseInfo("v99.0.0", "u", "h", "s"))
    return SimpleNamespace(window=window, calls=calls)


def test_update_button_installs_and_closes_the_app(updatable):
    updatable.window.app_update_btn.invoke()
    pump(updatable.window, lambda: not exists(updatable.window))
    assert updatable.calls == ["prepare", "helper"]


def test_failed_app_update_is_explained_and_the_app_stays_open(updatable, monkeypatch, dialogs):
    def fail(*_):
        raise app_module.self_update.UpdateError("no internet")

    monkeypatch.setattr(app_module.self_update, "prepare", fail)
    updatable.window.app_update_btn.invoke()
    idle(updatable.window)
    assert exists(updatable.window) and updatable.calls == []
    assert "no internet" in dialogs.shown[-1][1]
    assert str(updatable.window.app_update_btn.cget("state")) == "normal"


def test_source_code_copy_opens_the_download_page(updatable, monkeypatch):
    monkeypatch.setattr(app_module, "IS_BUILT", False)
    updatable.window.app_update_btn.invoke()
    assert updatable.calls == ["https://github.com/Maxterino/AutoSmokeAPI/releases/latest"]
    assert exists(updatable.window)


def test_both_updates_can_be_shown_and_told_apart(open_app, releases, monkeypatch):
    monkeypatch.setattr(app_module, "file_version", lambda _p: "4.1.3.0")
    releases.tags.update({APP: "v99.0.0", SMOKEAPI: "v98.0.0"})
    window = open_app()
    releases.wait(window)
    assert shown(window.app_update_line) and shown(window.smokeapi_update_line)
    assert window.smokeapi_update_label.cget("text") == "SmokeAPI update! v98.0.0"
    assert "latest" not in window.version_label.cget("text")


@pytest.mark.parametrize("installed,tag,text", [
    ("4.1.3.0", "v4.1.3", "SmokeAPI 4.1.3 (latest)"), ("4.1.3.0", None, "SmokeAPI 4.1.3"),
    (None, "v4.1.3", "SmokeAPI version unknown")])
def test_version_line(open_app, releases, monkeypatch, installed, tag, text):
    monkeypatch.setattr(app_module, "file_version", lambda _p: installed)
    if tag:
        releases.tags[SMOKEAPI] = tag
    window = open_app()
    releases.wait(window)
    assert window.version_label.cget("text") == f"AutoSmokeAPI {app_module.APP_VERSION}  ·  {text}"
    assert not shown(window.smokeapi_update_line)


def test_successful_smokeapi_update_hides_the_button(open_app, releases, monkeypatch, dialogs):
    versions = iter(["4.1.3.0", "98.0.0.0"])
    monkeypatch.setattr(app_module, "file_version", lambda _p: next(versions))
    monkeypatch.setattr(app_module, "install_release", lambda *_, **__: (True, "Updated"))
    releases.tags[SMOKEAPI] = "v98.0.0"
    window = open_app()
    releases.wait(window)
    window._on_update_smokeapi()
    idle(window)
    assert not shown(window.smokeapi_update_line)
    assert "SmokeAPI 98.0.0 (latest)" in window.version_label.cget("text")
    assert "Revert then Patch" not in dialogs.shown[-1][1]


# ----- Game list: search, filter, sort, scrolling ----------------------------------------

def shown_names(window):
    return [row.game.name for row in window.game_list.visible]


def search(window, text):
    window.search_entry.delete(0, "end")
    window.search_entry.insert(0, text)
    window._on_search()


def test_search_box_filters_and_can_be_cleared(open_app, games):
    window = open_app(games(12))
    search(window, "g1")
    assert shown_names(window) == ["G1", "G10", "G11"]
    assert window.count_label.cget("text") == "3 selected · 3 of 12 shown"
    assert shown(window.search_clear_btn)
    window.search_clear_btn.invoke()
    assert len(shown_names(window)) == 12 and window.search_entry.get() == ""
    assert window.count_label.cget("text") == "12 selected · 12 added"
    assert not shown(window.search_clear_btn)


def test_no_match_is_explained_and_can_be_undone(open_app, games):
    window = open_app(games(2))
    search(window, "zzz")
    window._set_filter(arch=core.ARCH_32)
    window.update()
    texts = " ".join(window.game_list.canvas.itemcget(i, "text") for i in window.game_list.canvas.find_withtag("empty"))
    assert "No games match" in texts
    window._clear_filters()
    assert shown_names(window) == ["G0", "G1"]


def test_patch_only_touches_the_games_that_are_shown(open_app, games):
    batch = games(3)
    window = open_app(batch)
    search(window, "G1")
    window._on_patch()
    idle(window)
    assert [g.status() == core.STATUS_PATCHED for g in batch] == [False, True, False]


def test_select_buttons_only_change_the_games_that_are_shown(open_app, games):
    window = open_app(games(3))
    search(window, "G1")
    window.select_none_btn.invoke()
    search(window, "")
    assert [r.selected.get() for r in window.rows.values()] == [True, False, True]


def test_remove_all_only_removes_the_games_that_are_shown(open_app, games, dialogs):
    window = open_app(games(3))
    search(window, "G1")
    window._on_remove_all()
    assert "1 game" in dialogs.shown[-1][1] and "shown" in dialogs.shown[-1][1]
    search(window, "")
    assert shown_names(window) == ["G0", "G2"]
    assert [g.name for g in core.load_state()[0].games] == ["G0", "G2"]


def test_patched_games_leave_the_unpatched_filter_when_done(open_app, games):
    batch = games(3)
    window = open_app(batch)
    window._set_filter(status=core.STATUS_UNPATCHED)
    list(window.rows.values())[0].selected.set(False)
    window._on_patch()
    idle(window)
    assert shown_names(window) == ["G0"]
    assert window.filter_btn.cget("text") == "Filter (1)"


def test_sort_order_is_remembered_but_filters_are_not(open_app, games):
    window = open_app(games(3))
    window._set_filter(sort=core.SORT_NEWEST, status=core.STATUS_UNPATCHED)
    assert shown_names(window) == ["G2", "G1", "G0"]
    window._on_close()
    window = open_app()
    assert shown_names(window) == ["G2", "G1", "G0"]
    assert window.filter_btn.cget("text") == "Filter"


def test_filter_panel_choices(open_app, games):
    window = open_app(games(2))
    window.filter_btn.invoke()
    choices = {w.cget("text"): w for w in _all_widgets(window.filter_popup.window) if isinstance(w, ctk.CTkRadioButton)}
    assert {"Patched", "Unpatched", "32-bit (x86)", "64-bit (x64)", "Name (A to Z)"} <= set(choices)
    choices["Patched"].invoke()
    assert shown_names(window) == []
    choices["Unpatched"].invoke()
    choices["Date added (newest first)"].invoke()
    assert shown_names(window) == ["G1", "G0"]


def test_only_rows_in_view_are_drawn(open_app, games):
    window = open_app(games(60))
    reveal(window)
    game_list = window.game_list
    assert 0 < len(game_list.drawn) < 20
    game_list.scroll_to(10 ** 9)
    last = list(window.rows.values())[-1]
    assert last in game_list.drawn and len(game_list.drawn) < 20
    click(window, last, "card")
    assert last.selected.get() is False
    assert window.count_label.cget("text").startswith("59 selected")
    click(window, last, "remove")
    assert "G59" not in shown_names(window)


def test_mouse_wheel_scrolls_about_one_game(open_app, games):
    window = open_app(games(30))
    reveal(window)
    game_list = window.game_list
    game_list.canvas.event_generate("<MouseWheel>", delta=-120, x=5, y=5)
    pump(window, lambda: game_list.canvas.canvasy(0) >= 80)
    game_list.canvas.event_generate("<MouseWheel>", delta=1200, x=5, y=5)
    pump(window, lambda: game_list.canvas.canvasy(0) == 0)


def test_short_list_does_not_scroll(open_app, games):
    window = open_app(games(1))
    reveal(window)
    window.game_list.canvas.event_generate("<MouseWheel>", delta=-120, x=5, y=5)
    window.update()
    assert window.game_list.canvas.canvasy(0) == 0
    assert not shown(window.game_list.scrollbar)


def test_scrollbar_comes_and_goes_with_the_search(open_app, games):
    window = open_app(games(30))
    reveal(window)
    assert shown(window.game_list.scrollbar)
    width = window.game_list.canvas.winfo_width()
    search(window, "G11")
    window.update()
    assert not shown(window.game_list.scrollbar)
    assert window.game_list.canvas.winfo_width() == width  # rows stay where they are
    search(window, "")
    window.update()
    assert shown(window.game_list.scrollbar)


# ----- Info icons and dropdowns ---------------------------------------------------------

@pytest.mark.parametrize("name,expected", [("method", "Hook file"), ("config", "logging")])
def test_info_icon_opens_and_closes_its_popup(open_app, name, expected):
    window = open_app()
    reveal(window)
    button, popup = getattr(window, f"{name}_info_btn"), getattr(window, f"{name}_info")
    button.invoke()
    pump(window, lambda: popup.alpha == 1)
    assert expected in " ".join(w.cget("text") for w in _all_widgets(popup.window) if isinstance(w, tkinter.Label))
    window.count_label._label.event_generate("<Button-1>")  # anywhere else in the window
    assert popup.window is not None  # fading, not gone at once
    pump(window, lambda: popup.window is None)
    button.invoke()
    button.invoke()
    pump(window, lambda: popup.window is None)


def test_clicking_inside_a_popup_keeps_it_open(open_app):
    window = open_app()
    reveal(window)
    window.method_info_btn.invoke()
    pump(window, lambda: window.method_info.alpha == 1)
    for widget in _all_widgets(window.method_info.window):
        widget.event_generate("<Button-1>")
    pump_for(window, 0.3)
    assert window.method_info.alpha == 1


def test_only_the_icons_open_the_explanations(open_app):
    window = open_app(patch_method="hook")
    reveal(window)
    for widget in (window.method_menu, window.hook_file_menu, window.method_hint, window.config_cb):
        for part in (widget, *_all_widgets(widget)):
            part.event_generate("<Enter>")
    pump_for(window, 0.8)
    assert not [w for w in _all_widgets(window) if isinstance(w, tkinter.Toplevel)]


def pump_for(window, seconds):
    end = time.monotonic() + seconds
    pump(window, lambda: time.monotonic() > end)


def test_click_that_closes_a_dropdown_does_not_reopen_it(open_app, monkeypatch):
    window = open_app()
    reveal(window)
    opened = []
    menu = window.method_menu
    monkeypatch.setattr(menu._dropdown_menu, "open", lambda x, y: opened.append(1))
    menu._canvas.event_generate("<Button-1>")
    pump(window, lambda: opened)
    menu._canvas.event_generate("<Button-1>")  # Windows closed the menu, then delivers the click
    pump_for(window, 0.3)
    assert len(opened) == 1
    menu._canvas.event_generate("<Button-1>")
    pump(window, lambda: len(opened) == 2)


def test_a_new_search_starts_at_the_top(open_app, games):
    window = open_app(games(30))
    reveal(window)
    window.game_list.scroll_to(2000)
    search(window, "G")  # matches everything
    assert window.game_list.canvas.canvasy(0) == 0


# ----- Games with several steam_api DLLs -------------------------------------------------

@pytest.fixture
def grouped(make_game):
    """"Multi" with three DLLs and "Single" with one, as the scan would find them."""
    files = {"Game.exe": EXE, "steam_api64.dll": valve("1"), "tools/steam_api64.dll": valve("2"),
             "old/steam_api.dll": valve("3", "x86")}
    multi, single = make_game(files, name="Multi"), make_game({"Game.exe": EXE, "steam_api64.dll": valve("1")}, name="Single")
    paths = [multi / "steam_api64.dll", multi / "tools" / "steam_api64.dll", single / "steam_api64.dll",
             multi / "old" / "steam_api.dll"]
    return [core.Game(path=str(p), name=core.detect_game_name(p), exe_path=str(core.game_root_for(p) / "Game.exe")) for p in paths]


def group_of(window, name="Multi"):
    return next(g for g in window.game_list.groups if g.name == name)


def test_nothing_is_ticked_at_startup(open_app, games, dialogs):
    window = open_app(games(3), ticked=False)
    assert window.count_label.cget("text") == "0 selected · 3 added"
    window._on_patch()
    assert dialogs.shown[-1][0] == "Nothing selected"


def test_dlls_of_one_game_share_a_card(open_app, grouped):
    window = open_app(grouped, ticked=False)
    assert [(g.name, len(g.rows)) for g in window.game_list.groups] == [("Multi", 3), ("Single", 1)]
    assert window.count_label.cget("text") == "0 selected · 2 added"


def test_ticking_a_game_ticks_all_its_files(open_app, grouped):
    window = open_app(grouped, ticked=False)
    reveal(window)
    multi = group_of(window)
    click(window, multi, "card")
    assert [r.selected.get() for r in window.rows.values()] == [True, True, False, True]
    assert window.count_label.cget("text") == "1 selected · 2 added"
    click(window, multi, "expand")
    click(window, multi.rows[1], "card")
    assert [r.selected.get() for r in multi.rows] == [True, False, True]
    assert multi.ticked is None  # some
    click(window, multi, "card")
    assert multi.ticked is True
    click(window, multi, "card")
    assert multi.ticked is False


def test_one_file_of_a_game_can_be_patched(open_app, grouped, dialogs):
    window = open_app(grouped, ticked=False)
    reveal(window)
    multi = group_of(window)
    click(window, multi, "expand")
    click(window, multi.rows[1], "card")
    window._on_patch()
    idle(window)
    assert [g.status() == core.STATUS_PATCHED for g in grouped] == [False, True, False, False]
    assert multi.badge[0] == "1/3 PATCHED"
    assert "Patched 1 game" in window.status_label.cget("text")


def test_a_game_is_named_and_counted_once(open_app, grouped, dialogs):
    window = open_app(grouped)
    window._on_patch()
    idle(window)
    message = dialogs.shown[-1][1]
    assert "2 game(s)" in message and message.count("Multi") == 1 and "3 files" in message
    assert "Patched 2 game" in window.status_label.cget("text")
    assert group_of(window).badge[0] == "PATCHED"


def test_online_warning_names_a_game_once(open_app, grouped, online_info, monkeypatch):
    asked = []
    for game in grouped[:2] + grouped[3:]:
        game.appid = "1"
    online_info.infos = {"1": EAC}
    monkeypatch.setattr(app_module, "ask_online_warning", lambda _p, flagged: asked.append(flagged) or "skip")
    window = open_app(grouped)
    window._on_patch()
    idle(window)
    assert asked == [[("Multi", EAC)]]
    assert [g.status() == core.STATUS_PATCHED for g in grouped] == [False, False, True, False]


def test_missing_exe_is_asked_once_per_game(open_app, grouped, monkeypatch, tmp_path):
    for game in grouped:
        core.Path(game.exe_path).unlink(missing_ok=True)
    picked = tmp_path / "steamapps" / "common" / "Multi" / "Run.dat"
    picked.write_bytes(EXE)
    asked = []
    monkeypatch.setattr(app_module.filedialog, "askopenfilename", lambda **o: asked.append(o["title"]) or
                        (str(picked) if "Multi" in o["title"] else ""))
    window = open_app(grouped, patch_method="hook")
    window._on_patch()
    idle(window)
    assert len(asked) == 2
    assert {r.game.exe_path for r in window.rows.values() if r.game.name == "Multi"} == {str(picked)}


def test_filter_shows_only_the_matching_files_of_a_game(open_app, grouped):
    window = open_app(grouped)
    window._set_filter(arch=core.ARCH_32)
    [multi] = window.game_list.groups
    assert (len(multi.rows), multi.total) == (1, 3)
    assert "1 of 3" in multi.files_text
    window._on_patch()
    idle(window)
    assert [g.status() == core.STATUS_PATCHED for g in grouped] == [False, False, False, True]


def test_removing_a_game_removes_all_its_files(open_app, grouped):
    window = open_app(grouped)
    reveal(window)
    click(window, group_of(window), "remove")
    assert shown_names(window) == ["Single"]
    assert [g.name for g in core.load_state()[0].games] == ["Single"]


def test_chosen_exe_applies_to_every_file_of_the_game(open_app, grouped, monkeypatch):
    window = open_app(grouped)
    monkeypatch.setattr(app_module, "ask_game_settings", lambda *_: "C:/x/Other.exe")
    window._open_settings(group_of(window).rows)
    assert [r.game.exe_path == "C:/x/Other.exe" for r in window.rows.values()] == [True, True, False, True]


def test_open_folder_of_a_game(open_app, grouped, monkeypatch):
    opened = []
    monkeypatch.setattr(app_module.os, "startfile", opened.append, raising=False)
    window = open_app(grouped)
    window._open_folder(group_of(window).rows)
    window._open_folder(group_of(window).rows[1:2])
    root = core.game_root_for(core.Path(grouped[0].path))
    assert opened == [str(root), str(root / "tools")]


# ----- Full path on hover, logo, wording ------------------------------------------------------

def hover(window, row, zone):
    left, top, right, bottom = window.game_list.zone(row, zone)
    window.game_list.canvas.event_generate(
        "<Motion>", x=left + 5, y=(top + bottom) // 2 - int(window.game_list.canvas.canvasy(0)))


def open_tips(window):
    return [w.cget("text") for top in _all_widgets(window) if isinstance(top, tkinter.Toplevel)
            for w in _all_widgets(top) if isinstance(w, tkinter.Label)]


def test_full_path_appears_after_a_short_wait(open_app, games):
    batch = games(2)
    window = open_app(batch)
    reveal(window)
    row = next(iter(window.rows.values()))
    hover(window, row, "path")
    pump_for(window, 0.5)
    assert open_tips(window) == []
    pump(window, lambda: open_tips(window) == [batch[0].path], timeout=2)
    hover(window, row, "card")
    pump(window, lambda: open_tips(window) == [], timeout=2)


def test_clicking_the_path_still_ticks_the_game(open_app, games):
    window = open_app(games(1), ticked=False)
    reveal(window)
    row = next(iter(window.rows.values()))
    click(window, row, "path")
    assert row.selected.get() is True


def test_header_shows_the_logo_and_the_row_says_mode(open_app):
    window = open_app()
    assert window.logo_label.cget("image") is not None
    texts = [w.cget("text") for w in _all_widgets(window) if isinstance(w, ctk.CTkLabel)]
    assert "Mode:" in texts and "Method:" not in texts


# ----- Game images ----------------------------------------------------------------------------

def test_missing_app_ids_are_looked_up_at_startup(open_app, games, online_info, tmp_path, monkeypatch):
    picture = tmp_path / "x.jpg"
    Image.new("RGB", (460, 215)).save(picture)
    monkeypatch.setattr(images, "download_header", lambda appid: picture if appid == "77" else None)
    batch = games(2)
    core.Path(batch[0].path).with_name("steam_appid.txt").write_text("77")
    window = open_app(batch)
    first, second = window.rows.values()
    pump(window, lambda: first.thumbnail and second.no_image)
    assert (first.game.appid, second.game.appid) == ("77", "")
    assert online_info.prefetched == ["77"]
    assert core.load_state()[0].games[0].appid == "77"


def test_game_without_an_image_says_so(open_app, games):
    window = open_app(games(1))
    reveal(window)
    canvas = window.game_list.canvas
    pump(window, lambda: "No image" in [canvas.itemcget(i, "text") for i in canvas.find_all() if canvas.type(i) == "text"])


def test_update_buttons_are_round_and_push_nothing_down(open_app):
    window = open_app()
    reveal(window)
    before = window.patch_btn.winfo_rooty()
    window._smokeapi_version = "1.0"
    window._app_checked(app_module.ReleaseInfo("v99.0.0", "u", "h", "s"))
    window._smokeapi_checked(app_module.ReleaseInfo("v99.0.0", "u", "h", "s"))
    window.update()
    for button in (window.app_update_btn, window.update_btn):
        assert button.winfo_width() == button.winfo_height()
        button.configure(state="disabled")
        window.update()
        assert button.winfo_width() == button.winfo_height()
    assert window.patch_btn.winfo_rooty() == before


@pytest.mark.parametrize("kind", ["settings", "warning"])
def test_dialogs_show_the_logo_in_their_title_bar(open_app, games, monkeypatch, kind):
    import dialogs as dialogs_module
    icons = []
    monkeypatch.setattr(tkinter.Wm, "wm_iconbitmap", lambda _self, bitmap=None, default=None: icons.append(bitmap))
    monkeypatch.setattr(tkinter.Wm, "iconbitmap", tkinter.Wm.wm_iconbitmap)
    window = open_app(games(1))
    icons.clear()
    if kind == "settings":
        dialogs_module.GameSettingsDialog(window, next(iter(window.rows.values())).game, "x")
    else:
        dialogs_module.OnlineWarningDialog(window, [("Apex", EAC)])
    pump_for(window, 0.5)  # CustomTkinter sets its own icon after 0.2 seconds
    assert icons and set(icons) == {str(dialogs_module.LOGO_ICO)}
    assert dialogs_module.LOGO_ICO.is_file()
