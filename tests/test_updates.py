import hashlib
import http.client
import io
import json
import zipfile

import pytest

import updates
from conftest import SMOKE, X64, X86, make_pe, snapshot
from updates import ReleaseInfo, install_release, is_outdated, latest_release

NEW = {
    "smoke_api32.dll": make_pe(X86, tag=b"SmokeAPI v9", size=5000),
    "smoke_api64.dll": make_pe(X64, tag=b"SmokeAPI v9", size=5000),
}
OLD = {"smoke_api32.dll": SMOKE[X86], "smoke_api64.dll": SMOKE[X64], "SmokeAPI.config.json": b"{}"}


class Response:
    status = 200

    def __init__(self, body):
        self.body = body

    def read(self, *_):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass


@pytest.fixture
def web(monkeypatch):
    """web(body) makes every request return body, or raise it."""
    def serve(body):
        def urlopen(*_, **__):
            if isinstance(body, OSError):
                raise body
            return Response(body)
        monkeypatch.setattr(updates.urllib.request, "urlopen", urlopen)
    return serve


@pytest.fixture
def folder(tmp_path):
    d = tmp_path / "SmokeAPI"
    d.mkdir()
    for name, data in OLD.items():
        (d / name).write_bytes(data)
    return d


def make_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def release(data=b"", sha256=None):
    return ReleaseInfo("v9", "https://example.invalid/x.zip", "https://example.invalid", sha256)


def current(folder):
    return {n: (folder / n).read_bytes() for n in OLD}


@pytest.mark.parametrize("with_hash", [True, False])
def test_update_replaces_both_dlls_and_keeps_backups(web, folder, with_hash):
    data = make_zip({**NEW, "SmokeAPI.config.json": b'{"new": 1}', "README.txt": b"x"})
    web(data)
    ok, message = install_release(release(sha256=hashlib.sha256(data).hexdigest() if with_hash else None), folder)
    assert ok, message
    assert snapshot(folder) == {
        **NEW, "SmokeAPI.config.json": b'{"new": 1}', **{f"{n}.bak": d for n, d in OLD.items()}}


def corrupt_zip():
    data = bytearray(make_zip(NEW))
    data[data.rindex(b"SmokeAPI v9")] ^= 0xFF
    return bytes(data)


@pytest.mark.parametrize("body,reason", [
    (corrupt_zip(), "zip"),
    (b"<html>not a zip</html>", "zip"),
    (http.client.IncompleteRead(b"x"), "Download failed"),
    (OSError("no network"), "Download failed"),
    (make_zip({"smoke_api64.dll": NEW["smoke_api64.dll"]}), "smoke_api32.dll"),
    (make_zip({**NEW, "smoke_api32.dll": make_pe(X86, tag=b"something else")}), "smoke_api32.dll"),
    (make_zip({**NEW, "smoke_api32.dll": NEW["smoke_api64.dll"]}), "smoke_api32.dll"),
])
def test_bad_download_changes_nothing(web, folder, body, reason):
    web(body)
    before = snapshot(folder)
    ok, message = install_release(release(), folder)
    assert not ok
    assert reason in message
    assert snapshot(folder) == before


def test_wrong_hash_changes_nothing(web, folder):
    web(make_zip(NEW))
    before = snapshot(folder)
    ok, message = install_release(release(sha256="0" * 64), folder)
    assert not ok and "checksum" in message
    assert snapshot(folder) == before


@pytest.mark.parametrize("locked", ["smoke_api32.dll", "smoke_api64.dll"])
def test_one_locked_dll_means_neither_changes(web, folder, locked):
    web(make_zip(NEW))
    with open(folder / locked, "rb"):
        ok, _ = install_release(release(), folder)
    assert not ok
    assert current(folder) == OLD
    assert not list(folder.glob("*.new"))


def test_disk_full_changes_nothing(web, folder, monkeypatch):
    web(make_zip(NEW))
    real = updates.Path.write_bytes

    def full(self, data):
        real(self, data[:10])
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(updates.Path, "write_bytes", full)
    before = snapshot(folder)
    ok, message = install_release(release(), folder)
    assert not ok and "No space" in message
    assert snapshot(folder) == before


def api(**changes):
    return json.dumps({
        "tag_name": "v9.0.0", "html_url": "https://github.com/x/releases/tag/v9.0.0",
        "assets": [
            {"name": "source.txt", "browser_download_url": "https://example.invalid/s.txt"},
            {"name": "SmokeAPI-v9.0.0.zip", "browser_download_url": "https://example.invalid/a.zip",
             "digest": "sha256:ABC"},
        ], **changes}).encode()


def test_latest_release(web):
    web(api())
    assert latest_release("x/y") == ReleaseInfo(
        "v9.0.0", "https://example.invalid/a.zip", "https://github.com/x/releases/tag/v9.0.0", "abc")
    web(api(assets=[]))
    assert latest_release("x/y").zip_url == ""


@pytest.mark.parametrize("body", [
    OSError("offline"), http.client.IncompleteRead(b""), b"not json", b"[]", b"{}", b"\xff\xfe", api(tag_name=None),
])
def test_latest_release_is_none_when_the_check_fails(web, body):
    web(body)
    assert latest_release("x/y") is None


@pytest.mark.parametrize("installed,latest,outdated", [
    ("4.1.3.0", "v4.1.3", False), ("4.1.3.0", "v4.1.4", True), ("4.1.3.0", "v4.0.9", False),
    ("1.2.0", "v1.10.0", True), ("1.2", "v1.2.0", False), ("1.2.0", "v1.3.0-beta", True),
    ("1.2.0", "nightly", False), (None, "v1", False), ("1.2.0", None, False),
])
def test_is_outdated(installed, latest, outdated):
    assert is_outdated(installed, latest) is outdated
