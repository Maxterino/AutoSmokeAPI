import re
from pathlib import Path

from version import APP_VERSION

ROOT = Path(__file__).resolve().parent.parent


def test_exe_version_matches_the_app_version():
    info = (ROOT / "version_info.txt").read_text(encoding="utf-8")
    numbers = tuple(int(n) for n in APP_VERSION.split(".")) + (0,)
    assert re.findall(r"(?:filevers|prodvers)=\(([^)]*)\)", info) == [", ".join(map(str, numbers))] * 2
    assert re.findall(r"u'(?:File|Product)Version', u'([^']*)'", info) == [f"{APP_VERSION}.0"] * 2
