# Releasing AutoSmokeAPI

This repo uses [git flow](https://nvie.com/posts/a-successful-git-branching-model/):

| Branch | Holds | Starts from | Merges into |
|---|---|---|---|
| `main` | released versions only, each with a tag | - | - |
| `develop` | finished work for the next release | `main` | - |
| `feature/<name>` | one change | `develop` | `develop` |
| `release/<version>` | final checks and version numbers | `develop` | `main` and `develop` |
| `hotfix/<version>` | urgent fix for a released version | `main` | `main` and `develop` |

Always merge with `--no-ff`, so each feature and release stays visible in the history. The examples below use `1.3.0`; replace it with your version ([semantic versioning](https://semver.org/)).

## 1. Work on a feature

```bash
git switch develop
git switch -c feature/my-change
# commit, then:
git switch develop
git merge --no-ff feature/my-change
git branch -d feature/my-change
```

Run the tests before merging: `pip install -r requirements-dev.txt` once, then `python -m pytest -n 4`.

## 2. Prepare the release

```bash
git switch -c release/1.3.0 develop
```

1. Set the version in `version.py` and `version_info.txt`. A test checks that they match.
2. Add the changes to `CHANGELOG.md`.
3. Refresh the bundled anti-cheat list: `python tools/refresh_anticheat.py`
4. Run the tests and commit: `git commit -am "chore: prepare release 1.3.0"`

## 3. Build and check

`build.bat` deletes `build\` and `dist\` first, including a game list saved by an app you ran from `dist\`.

```powershell
.\build.bat
Compress-Archive -Path dist\AutoSmokeAPI -DestinationPath AutoSmokeAPI-v1.3.0.zip -CompressionLevel Optimal
```

Zip it **before** starting the app from `dist\`, or your own game list ends up in the zip. Then start it once and patch and revert a game. Fix problems on the release branch.

## 4. Finish the release

```bash
git switch main
git merge --no-ff release/1.3.0
git tag -a v1.3.0 -m "AutoSmokeAPI v1.3.0"
git switch develop
git merge --no-ff release/1.3.0
git branch -d release/1.3.0
git push origin main develop v1.3.0
```

## 5. Publish on GitHub

1. Go to <https://github.com/Maxterino/AutoSmokeAPI/releases> and click **Draft a new release**.
2. Choose the tag `v1.3.0` and use `AutoSmokeAPI v1.3.0` as the title.
3. Paste the section from `CHANGELOG.md`.
4. Attach `AutoSmokeAPI-v1.3.0.zip`.
5. Keep **Set as the latest release** checked and publish.

The tag has to look like `v1.3.0`: the app compares it with its own version to show **Update available!**. Pre-releases are not offered to users.

## Tips

- Windows SmartScreen warns because the `.exe` isn't code-signed. Users click **More info → Run anyway**. Only a paid certificate removes the warning.
- If a release zip is broken, replace the file on the GitHub release; the download link stays the same.
- Don't delete old releases. GitHub always shows the newest as "latest".
