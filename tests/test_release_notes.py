import hashlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import release_notes  # noqa: E402
from version import APP_VERSION  # noqa: E402

CHANGELOG = "# Changelog\n\n## 1.10.0\n\n- ten\n\n## 1.1.0\n\n### New\n- one\n\n## 1.0.0\n\n- zero\n"


def test_notes_hold_this_version_and_how_to_verify_it(tmp_path):
    archive = tmp_path / "AutoSmokeAPI-v1.1.0.zip"
    archive.write_bytes(b"zip")
    digest = hashlib.sha256(b"zip").hexdigest()
    notes = release_notes.build("1.1.0", archive, CHANGELOG)
    assert "- one" in notes and "- ten" not in notes and "- zero" not in notes
    assert f"`{digest}`" in notes
    assert f"https://www.virustotal.com/gui/file/{digest}" in notes
    assert "gh attestation verify AutoSmokeAPI-v1.1.0.zip --repo Maxterino/AutoSmokeAPI" in notes


@pytest.mark.parametrize("version", ["1.2.0", "1.1", "10.0"])
def test_missing_changelog_section_stops_the_release(version):
    with pytest.raises(SystemExit, match="CHANGELOG"):
        release_notes.section(version, CHANGELOG)


def test_the_current_version_is_in_the_changelog():
    assert release_notes.section(APP_VERSION, (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
