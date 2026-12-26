import hashlib
import io
import os
import subprocess
import sys
import zipfile

import pytest

import self_update
from conftest import snapshot
from updates import ReleaseInfo

URL = "https://github.com/Maxterino/AutoSmokeAPI/releases/download/v9.0.0/AutoSmokeAPI-v9.0.0.zip"
NEW = {"AutoSmokeAPI/AutoSmokeAPI.exe": b"new exe", "AutoSmokeAPI/_internal/a.dll": b"new a",
       "AutoSmokeAPI/_internal/SmokeAPI/smoke_api64.dll": b"new smoke"}
OLD = {"AutoSmokeAPI.exe": b"old exe", "_internal/a.dll": b"old a", "_internal/gone.dll": b"old only",
       "autosmokeapi_state.json": b"my games", ".image_cache/1.jpg": b"img", "my notes.txt": b"mine"}


def make_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


@pytest.fixture
def install(tmp_path):
    root = tmp_path / "My Apps" / "AutoSmokeAPI"
    for name, data in OLD.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return root


@pytest.fixture
def offer(monkeypatch):
    """offer(files) -> the release to install, whose download holds these files."""
    versions = {b"new exe": "9.0.0.0", b"other exe": "8.0.0.0"}
    monkeypatch.setattr(self_update, "file_version", lambda p: versions.get(p.read_bytes()))

    def build(files=NEW, *, url=URL, sha256="right", data=None):
        body = make_zip(files) if data is None else data
        monkeypatch.setattr(self_update, "_open", lambda _url: io.BytesIO(body))
        return ReleaseInfo("v9.0.0", url, "", hashlib.sha256(body).hexdigest() if sha256 == "right" else sha256)
    return build


def files_of(root):
    return {name.replace("\\", "/"): data for name, data in snapshot(root).items() if not name.startswith(".update")}


def test_update_replaces_the_program_and_keeps_everything_else(install, offer):
    progress = []
    self_update.prepare(offer(), install, progress.append)
    assert files_of(install) == OLD  # nothing changes while the app still runs
    assert progress[-1] == 100
    self_update.swap(install)
    assert files_of(install) == {
        "AutoSmokeAPI.exe": b"new exe", "_internal/a.dll": b"new a", "_internal/SmokeAPI/smoke_api64.dll": b"new smoke",
        "autosmokeapi_state.json": b"my games", ".image_cache/1.jpg": b"img", "my notes.txt": b"mine"}
    self_update.clean_up(install)
    assert not (install / ".update").exists()


@pytest.mark.parametrize("options,message", [
    (dict(sha256="0" * 64), "checksum"),
    (dict(sha256=None), "checksum"),
    (dict(url="https://evil.example/AutoSmokeAPI.zip"), "address"),
    (dict(url=""), "address"),
    (dict(data=b"not a zip"), "damaged"),
    (dict(files={"readme.txt": b""}), "AutoSmokeAPI.exe"),
    (dict(files={"AutoSmokeAPI/AutoSmokeAPI.exe": b"new exe"}), "_internal"),
    (dict(files={**NEW, "AutoSmokeAPI/AutoSmokeAPI.exe": b"other exe"}), "8.0.0"),
])
def test_bad_download_changes_nothing(install, offer, options, message):
    with pytest.raises(self_update.UpdateError, match=message):
        self_update.prepare(offer(**options), install)
    assert files_of(install) == OLD
    assert not (install / ".update").exists()


def test_files_cannot_escape_the_update_folder(install, offer):
    self_update.prepare(offer({**NEW, "AutoSmokeAPI/../../../evil.txt": b"x"}), install)
    self_update.swap(install)
    assert not list(install.parent.parent.rglob("evil.txt")) or all(
        install in p.parents for p in install.parent.parent.rglob("evil.txt"))


@pytest.mark.parametrize("fail_at", [1, 2, 3, 4])
def test_failed_swap_puts_the_old_version_back(install, offer, monkeypatch, fail_at):
    self_update.prepare(offer(), install)
    monkeypatch.setattr(self_update, "_RETRY_SECONDS", 0.05)
    real, seen, broken = os.rename, [], []

    def rename(source, target):
        key = (str(source), str(target))
        if key not in seen:
            seen.append(key)
            if len(seen) == fail_at and not broken:
                broken.append(key)
        if key in broken:
            raise PermissionError("in use")
        real(source, target)

    monkeypatch.setattr(self_update.os, "rename", rename)
    with pytest.raises(OSError):
        self_update.swap(install)
    assert files_of(install) == OLD


def test_short_lock_is_waited_out(install, offer, monkeypatch):
    self_update.prepare(offer(), install)
    real, failures = os.rename, [1, 1]

    def rename(source, target):
        if failures:
            failures.pop()
            raise PermissionError("virus scanner")
        real(source, target)

    monkeypatch.setattr(self_update.os, "rename", rename)
    self_update.swap(install)
    assert files_of(install)["AutoSmokeAPI.exe"] == b"new exe"


def test_leftovers_of_an_earlier_try_are_no_problem(install, offer):
    (install / ".update" / "ready").mkdir(parents=True)
    (install / ".update" / "ready" / "junk").write_bytes(b"x")
    self_update.prepare(offer(), install)
    self_update.swap(install)
    assert "junk" not in files_of(install)


@pytest.fixture
def started(monkeypatch):
    commands = []
    monkeypatch.setattr(self_update.subprocess, "Popen", lambda command, **_: commands.append([str(c) for c in command]))
    return commands


@pytest.fixture
def ended_process():
    child = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True)
    return child.stdout.strip()


def test_the_helper_swaps_and_starts_the_new_version(install, offer, ended_process, started):
    self_update.prepare(offer(), install)
    self_update.start_helper(install)
    helper, *arguments = started.pop()
    assert helper == str(install / ".update" / "helper" / "AutoSmokeAPI.exe")

    assert arguments == ["--finish-update", str(install), str(os.getpid())]
    arguments[-1] = ended_process
    assert self_update.run_helper(arguments) is True
    assert files_of(install)["AutoSmokeAPI.exe"] == b"new exe"
    assert started == [[str(install / "AutoSmokeAPI.exe")]]


def test_the_helper_waits_until_the_app_has_closed():
    app = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1)"])
    self_update._wait_for_exit(app.pid)
    assert app.poll() is not None


def test_failed_update_is_explained_and_the_old_version_starts(install, offer, started, monkeypatch):
    messages = []
    monkeypatch.setattr(self_update, "_show_error", messages.append)
    self_update.prepare(offer(), install)

    def swap(_install):
        raise PermissionError("in use")

    monkeypatch.setattr(self_update, "swap", swap)
    assert self_update.run_helper(["--finish-update", str(install), "0"]) is True
    assert "in use" in messages[0]
    assert started == [[str(install / "AutoSmokeAPI.exe")]]


def test_normal_start_is_not_a_helper(started):
    assert self_update.run_helper([]) is False
    assert self_update.run_helper(["--finish-update"]) is False
    assert started == []


def test_newer_smokeapi_is_kept(install, offer, monkeypatch):
    own = install / "_internal" / "SmokeAPI" / "smoke_api64.dll"
    own.parent.mkdir()
    own.write_bytes(b"own smoke")
    release = offer()
    versions = {b"new exe": "9.0.0.0", b"own smoke": "5.0.0.0", b"new smoke": "4.0.0.0"}
    monkeypatch.setattr(self_update, "file_version", lambda p: versions.get(p.read_bytes()))
    self_update.prepare(release, install)
    self_update.swap(install)
    assert own.read_bytes() == b"own smoke"
