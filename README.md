# AutoSmokeAPI

A simple Windows app that applies **[SmokeAPI](https://github.com/acidicoala/SmokeAPI)** - a Steam DLC unlocker - to many games at once.

Pick your games (or auto-scan), click **Patch**, done. Click **Revert** to undo.

<p align="center">
  <img src="logo/smokeapilogotransparant.png" width="220" alt="AutoSmokeAPI logo">
</p>

---

## How to run

**[Download the latest release →](https://github.com/Maxterino/AutoSmokeAPI/releases/latest)**

1. Download `AutoSmokeAPI-vX.Y.Z.zip`
2. Right-click → **Extract All…** (anywhere - your Desktop is fine)
3. Open the extracted folder and run **`AutoSmokeAPI.exe`**

No installation. No Python. No setup. Everything is bundled inside the zip.

### Windows Defender / Chrome may flag the file - this is a false positive

You can check the download yourself, see [Verify your download](#verify-your-download).

The .exe isn't signed (signing certificates cost ~$300/year), so Windows Defender and Chrome's download protection sometimes flag it on heuristics alone. **The source is open and auditable on this repo** - nothing is hidden. The flag means "unknown publisher", not "actually malicious".

If your browser blocks the download:
- **Chrome:** click the three-dot menu on the blocked download → **Keep** → **Keep anyway**.
- **Edge:** click **…** → **Keep** → **Show more** → **Keep anyway**.

If Defender quarantines the .exe after extraction:
1. Open **Windows Security** (Start menu → "Windows Security")
2. **Virus & threat protection** → **Protection history**
3. Find the AutoSmokeAPI entry → click it → **Actions** → **Allow**
4. Re-download or restore the file

To skip the warning entirely, you can build the .exe yourself - source code is on this repo and `build.bat` does it in one step (see [Build from source](#build-from-source) below).

### Verify your download

Each release lists three ways to check the zip. This applies to version 1.2.0 and newer.

**1. Is it the same file?** Open PowerShell in your download folder and run this with the name of your zip:

```powershell
Get-FileHash AutoSmokeAPI-v1.2.0.zip
```

The result must be the same as the **SHA-256** in the release notes. If it isn't, delete the file and download it again. AutoSmokeAPI's own updater does this check for you.

**2. What do virus scanners say?** Open the **VirusTotal report** in the release notes. A few of the roughly 70 scanners may warn: the program is unsigned, made with Python and replaces game DLLs, which looks suspicious to them.

**3. Was it really built from this source code?** GitHub builds the zip and signs a record of the exact code it used. With the [GitHub CLI](https://cli.github.com/) installed and signed in:

```
gh attestation verify AutoSmokeAPI-v1.2.0.zip --repo Maxterino/AutoSmokeAPI
```

None of these prove that a program is harmless. Together they show that you have the original file, built from code that anyone can read.

---

## How to use

### Adding games

You have three ways to add games to the list:

- **Auto-scan Steam** - click the button. AutoSmokeAPI looks up your Steam libraries, checks the usual library folders on every drive, and adds each game that uses Steamworks. Progress is shown in the Activity log at the bottom, and you can cancel at any time and keep what was found.
- **+ Select game** - opens a file dialog. Browse to your game's folder and pick `steam_api.dll` or `steam_api64.dll`. Most games keep it next to the .exe, but some bury it in subfolders like `bin\x64\` or `Game_Data\Plugins\`.
- **Drag & drop** - drag a game folder, or a `steam_api.dll` / `steam_api64.dll` file, from File Explorer onto the AutoSmokeAPI window.

Each game gets its Steam header image, an x86/x64 badge, and a status badge:

- **UNPATCHED** - original Steamworks DLL is there
- **PATCHED** - SmokeAPI is already in place
- **MISSING** - the DLL is gone (game was uninstalled or moved)
- **BROKEN** - only half of a patch is left. Click **Revert**, or verify the game's files in Steam if that doesn't help
- **OTHER MOD** - another unlocker or mod is installed. AutoSmokeAPI won't touch it; remove it first

Click the **gear** on a game to see what was detected, or to pick the right `.exe` yourself.

### Finding games in the list

Type in the search box (Ctrl+F) to find a game by name. **Filter** shows only patched or unpatched games, or only 64-bit (x64) or 32-bit (x86) ones, and sorts the list by name or date added.

A game with several steam_api files is one card. Click **Show ... steam_api files** on it to tick, patch or remove a single file. Rest the mouse on a path to see all of it.

**Patch**, **Revert**, **Select all**, **Deselect all** and **Remove all** only affect the games that are shown.

### Patching

Tick the games you want to patch, pick a **Mode** if needed, and click the green **Patch** button.

**Mode: Proxy (default)** - SmokeAPI replaces `steam_api(64).dll` directly. Works for most games where the DLL sits next to the game executable.

**Mode: Hook** - SmokeAPI is added next to the game's main `.exe`. Try this if proxy mode doesn't unlock DLCs - especially common for games where `steam_api.dll` lives in a deep subfolder (e.g. Unreal Engine games). AutoSmokeAPI finds the game's `.exe`; if it can't, it asks you to pick it.

In Hook mode you can also choose the **Hook file**: the name SmokeAPI gets, which has to be one the game loads.
- **Auto** picks `version.dll`, `winhttp.dll` or `winmm.dll` based on what the game loads, and skips names the game or another mod already uses.
- If DLCs stay locked, pick another name and patch again. If a game already has a file with that name, it is backed up and put back when you revert.

Once patched, each game shows how, for example `via proxy` or `via hook (winhttp.dll)`, with `+ config` if it has a SmokeAPI.config.json.

You can switch at any time - the new install goes in first, then the old one is removed.

### Online games and anti-cheat

**Patching a game with anti-cheat or online features can get you banned.** AutoSmokeAPI checks the games you selected and warns you first, so you can skip them, cancel, or patch at your own risk. The check can miss games, so no warning is no guarantee.

### Reverting

Tick the games you want to revert and click **Revert**. AutoSmokeAPI removes whichever patch is installed and restores the game's original files. If you edited `SmokeAPI.config.json`, it is kept as `SmokeAPI.config.json.bak` and used again the next time you patch with the config option on.

### New DLC released?

You don't need to re-patch. SmokeAPI talks to Steam at runtime and unlocks any new DLC the game queries about. Just launch the game.

(Edge case: a few games hardcode their DLC list and don't ask Steam. For those, you'd need to manually edit `SmokeAPI.config.json` and add the new DLC IDs.)

### Staying up to date

AutoSmokeAPI checks for updates every time it starts, and shows both versions in the top-right of the window.

- **Update available!** - there is a new AutoSmokeAPI. Click the yellow download button: AutoSmokeAPI downloads and verifies it, closes, installs it and opens again. Your game list is kept. If something goes wrong, your current version stays.
- **SmokeAPI update!** - there is a new SmokeAPI. Click its button → confirm → AutoSmokeAPI downloads it, verifies it, and replaces the bundled DLLs.

Your already-patched games keep working as-is. If you want them on the newer SmokeAPI, just **Patch** them again.

---

## Troubleshooting

**Windows says "Windows protected your PC" when I open the .exe**
SmartScreen warns about any unsigned program. Click **More info → Run anyway**. AutoSmokeAPI is open-source and you can read every line of the source on this repo.

**My antivirus quarantined `AutoSmokeAPI.exe`**
This is a false positive - PyInstaller-built executables trip generic heuristics. Either add an exception in your antivirus, or build the .exe yourself from source (see below).

**"Could not replace steam_api64.dll" or "Permission denied"**
The game is probably running. Close it completely (including the launcher) and try again. If it still fails, your game is in `Program Files` - right-click AutoSmokeAPI.exe → **Run as administrator**.

**A patched game crashes on launch**
Some games don't work in one of the modes. Click **Revert**, then try the other **Mode**, or another **Hook file** in Hook mode. If nothing works, see [SmokeAPI's docs](https://github.com/acidicoala/SmokeAPI#readme) for manual options such as Koaloader.

**The auto-scan didn't find a game**
Some games keep their `steam_api.dll` in unusual places. Find it manually with File Explorer (search the game folder for `steam_api*.dll`) and add it via **+ Select game** or drag-and-drop.

---

## Privacy

AutoSmokeAPI uses the internet for these things only:

- **Game cover art** - downloaded once per game from Steam's image servers (`cdn.cloudflare.steamstatic.com`, or `shared.fastly.steamstatic.com` and `steamcdn-a.akamaihd.net` if that fails), then kept in `.image_cache/`.
- **Online game check** - asks `store.steampowered.com` for the store categories of the games in your list, and downloads the [AreWeAntiCheatYet](https://github.com/AreWeAntiCheatYet/AreWeAntiCheatYet) anti-cheat list from `raw.githubusercontent.com`. Results are kept in `.online_cache/`.
- **Updates** - asks `api.github.com` at startup for the latest AutoSmokeAPI and SmokeAPI release. Updates are only downloaded from `github.com` when you click their download button.

No telemetry. No analytics. No accounts.

---

## Build from source

Want to build the .exe yourself instead of trusting the prebuilt one? You'll need [Python 3.10+](https://www.python.org/downloads/) (tick "Add Python to PATH" during install).

```
git clone https://github.com/Maxterino/AutoSmokeAPI.git
cd AutoSmokeAPI
build.bat
```

`build.bat` installs the dependencies and runs PyInstaller. Output: `dist\AutoSmokeAPI\AutoSmokeAPI.exe`.

To run the tests: `pip install -r requirements-dev.txt`, then `python -m pytest -n 4`.

---

## Credits

- **SmokeAPI** - the underlying DLC unlocker - by [acidicoala](https://github.com/acidicoala/SmokeAPI). All credit for the actual unlocking work goes to them.
- **GUI** - by [Maxterino](https://github.com/Maxterino/AutoSmokeAPI).
- **Anti-cheat list** - by [AreWeAntiCheatYet](https://github.com/AreWeAntiCheatYet/AreWeAntiCheatYet), MIT licensed.

AutoSmokeAPI itself is released into the public domain under the [Unlicense](LICENSE).
