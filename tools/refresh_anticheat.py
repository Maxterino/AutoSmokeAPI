"""Refresh data/anticheat.json from AreWeAntiCheatYet. Run before a release."""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import online  # noqa: E402

games = online.trim_anticheat_list(json.loads(online._get(online.LIST_URL, 30.0)))
if len(games) < 500:
    sys.exit(f"Only {len(games)} games in the download, not saving it.")
online.BUNDLED_LIST.write_text(json.dumps({
    "source": "https://github.com/AreWeAntiCheatYet/AreWeAntiCheatYet (MIT, see anticheat-LICENSE.txt)",
    "date": time.strftime("%Y-%m-%d"),
    "games": dict(sorted(games.items(), key=lambda item: int(item[0]))),
}, indent=0, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"Saved {len(games)} games to {online.BUNDLED_LIST}")
