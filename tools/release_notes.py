"""Write the text of a GitHub release: the changelog and how to verify the zip.

Usage: python tools/release_notes.py 1.3.0 AutoSmokeAPI-v1.3.0.zip notes.md
"""
from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

REPO = "Maxterino/AutoSmokeAPI"


def section(version: str, changelog: str) -> str:
    """What CHANGELOG.md says about this version, without its heading."""
    found = re.search(rf"^## {re.escape(version)}\s*$(.*?)(?=^## |\Z)", changelog, re.MULTILINE | re.DOTALL)
    if not found or not found[1].strip():
        raise SystemExit(f"CHANGELOG.md has nothing about {version}.")
    return found[1].strip()


def build(version: str, archive: Path, changelog: str) -> str:
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    return f"""{section(version, changelog)}

### Verify your download

- **SHA-256:** `{digest}`
- **Virus scan:** [VirusTotal report](https://www.virustotal.com/gui/file/{digest})
- **Built by GitHub** from the source code of this tag: `gh attestation verify {archive.name} --repo {REPO}`

[How to check these](https://github.com/{REPO}#verify-your-download)
"""


if __name__ == "__main__":
    number, zip_file, output = sys.argv[1:]
    log = (Path(__file__).resolve().parent.parent / "CHANGELOG.md").read_text(encoding="utf-8")
    Path(output).write_text(build(number, Path(zip_file), log), encoding="utf-8")
