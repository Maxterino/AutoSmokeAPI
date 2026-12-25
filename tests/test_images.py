import io
import threading
import time
import urllib.error

import pytest
from PIL import Image

import images


NOT_FOUND = urllib.error.HTTPError("u", 404, "Not Found", None, None)


def jpeg():
    buf = io.BytesIO()
    Image.new("RGB", (460, 215), "green").save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(images, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(images, "_failed", set())
    monkeypatch.setattr(images, "_RETRY_SECONDS", 0.02)


@pytest.fixture
def serve(monkeypatch):
    calls = []

    def install(body):
        def get(url, _timeout):
            calls.append(url)
            if isinstance(body, Exception):
                raise body
            return body
        monkeypatch.setattr(images, "_get", get)
        return calls
    return install


def test_downloads_once_then_uses_the_cache(serve):
    calls = serve(jpeg())
    first = images.download_header("1")
    assert first.read_bytes() == jpeg()
    assert images.download_header("1") == first
    assert len(calls) == 1


@pytest.mark.parametrize("body", [b"<html>no</html>", b"", jpeg()[:200], NOT_FOUND])
def test_bad_response_is_not_cached(serve, body):
    calls = serve(body)
    assert images.download_header("1") is None
    assert not list(images.CACHE_DIR.glob("*"))
    assert len(calls) == 3
    assert images.download_header("1") is None  # not retried in the same session
    assert len(calls) == 3


def test_damaged_cache_file_is_downloaded_again(serve):
    serve(jpeg())
    images.CACHE_DIR.mkdir()
    images.cache_path_for("1").write_bytes(b"half a jpeg")
    assert images.get_cached("1") is None
    assert images.download_header("1").read_bytes() == jpeg()


def test_unwritable_cache_folder_means_no_image(serve, tmp_path, monkeypatch):
    serve(jpeg())
    (tmp_path / "file").write_text("x")
    monkeypatch.setattr(images, "CACHE_DIR", tmp_path / "file" / "cache")
    assert images.download_header("1") is None


def test_at_most_six_downloads_at_once(monkeypatch):
    running, peak, lock, done = [0], [0], threading.Lock(), []

    def slow(_url, _timeout):
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        time.sleep(0.01)
        with lock:
            running[0] -= 1
        return jpeg()

    monkeypatch.setattr(images, "_get", slow)
    finished = threading.Event()

    def ready(path):
        with lock:
            done.append(path)
            if len(done) == 60:
                finished.set()

    for i in range(60):
        images.fetch_async(str(i), ready)
    assert finished.wait(10)
    assert all(done)
    assert 1 < peak[0] <= 6


def fetch(appid, count=1):
    """What `count` rows of the same game get."""
    results, finished = [], threading.Event()

    def ready(path):
        results.append(path)
        if len(results) == count:
            finished.set()

    for _ in range(count):
        images.fetch_async(appid, ready)
    assert finished.wait(5)
    return results


def test_rows_of_one_game_share_a_download(monkeypatch):
    calls = []
    monkeypatch.setattr(images, "_get", lambda url, _t: calls.append(url) or time.sleep(0.05) or jpeg())
    assert fetch("1", 5) == [images.cache_path_for("1")] * 5
    assert len(calls) == 1


def test_connection_problem_is_tried_again(monkeypatch):
    answers = [OSError("reset")] * 3 + [jpeg()]

    def get(_url, _timeout):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(images, "_get", get)
    assert fetch("1") == [images.cache_path_for("1")]


def test_gives_up_after_a_few_tries(serve):
    calls = serve(OSError("offline"))
    assert fetch("1") == [None]
    assert len(calls) == 9


def test_missing_image_is_not_tried_again(serve):
    calls = serve(NOT_FOUND)
    assert fetch("1") == [None]
    assert len(calls) == 3
