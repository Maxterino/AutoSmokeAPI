# Changelog

## 1.2.0

### New
- **Warning for online games.** Before patching, AutoSmokeAPI checks for anti-cheat and online features and lets you skip those games, cancel, or continue at your own risk.
- **Hook file choice.** Hook mode can use `version.dll`, `winhttp.dll` or `winmm.dll`, automatically or by choice ([#1](https://github.com/Maxterino/AutoSmokeAPI/issues/1)).
- **Update notice.** AutoSmokeAPI checks for a new version of itself at every start.
- **⋯ button per game** to see what was detected and pick the right `.exe`.
- Drop a whole game folder onto the window to add it.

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

## 1.1.0

- Hook mode, dark mode, click-to-select, faster scanner

## 1.0.0

- First release
