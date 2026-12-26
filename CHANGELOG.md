# Changelog

## 1.2.0

Merry Christmas! 🎄

This is the biggest AutoSmokeAPI update so far. Patching and reverting are much safer for your game files, you get a warning before patching online games, and large game lists are faster and easier to search. From now on, AutoSmokeAPI can also update itself with one click.

Coming from 1.1.0? Download this version by hand one last time. Games you already patched keep working and can still be reverted.

### New
- **Warning for online games.** Before patching, AutoSmokeAPI checks for anti-cheat and online features and lets you skip those games, cancel, or continue at your own risk.
- **Hook file choice.** Hook mode can use `version.dll`, `winhttp.dll` or `winmm.dll`, automatically or by choice ([#1](https://github.com/Maxterino/AutoSmokeAPI/issues/1)).
- **One-click updates.** AutoSmokeAPI checks for a new version of itself at every start. The yellow button installs it and restarts the app.
- **Search, filter and sort** the game list. Patch, Revert and the list buttons only affect the games that are shown.
- **One card per game.** A game with several steam_api files is one card, which you can open to pick single files.
- **Verifiable downloads.** Releases are built by GitHub from the public source code, with a SHA-256 checksum and a virus scan.
- **Gear button per game** to see what was detected and pick the right `.exe`.
- Drop a whole game folder onto the window to add it.
- Rest the mouse on a path to see all of it.

### Changed
- Long lists scroll smoothly, and the app starts faster.
- Nothing is ticked at startup, so Patch never targets everything by accident.
- "Method" is now called "Mode". Its explanation, and that of the config option, open from an "i" icon.

### Fixed: your game files
- Hook mode no longer overwrites or deletes a game's own `version.dll`.
- Hook mode installs the right 32-bit or 64-bit DLL for games that ship both.
- The right `.exe` is found for Unreal Engine games and for games with extra tools.
- Games updated by Steam after patching are no longer shown as patched, and their new DLL is kept.
- Files of other unlockers and mods are left alone.
- Hook patches can be reverted after removing a game from the list and adding it again.
- Switching methods never removes a working patch if the new one fails.
- Edited `SmokeAPI.config.json` files are kept. Newly added ones have logging off.

### Fixed: the app
- A failed SmokeAPI update can't leave broken files behind, and downloads are verified.
- A damaged game list no longer stops the app from starting.
- Closing the window during a patch finishes the current game first.
- Buttons that would interfere are disabled while the app is working.
- The window fits on screens with display scaling, and all text is readable in dark mode.
- Cancelling a scan keeps what was found.
- More games get their image, and failed image downloads are tried again.
- Clicking an open dropdown menu closes it.
- The game settings and online warning windows show the AutoSmokeAPI logo.

## 1.1.0

- Hook mode, dark mode, click-to-select, faster scanner

## 1.0.0

- First release
