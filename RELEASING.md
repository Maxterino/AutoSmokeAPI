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

## 3. Test the build

The window tests only run on your own PC, so run all tests there first: `python -m pytest -n 4`.

```bash
git push -u origin release/1.3.0
```

GitHub now makes a trial build, without publishing anything:

1. Open <https://github.com/Maxterino/AutoSmokeAPI/actions> and click the newest **Release** run. It takes a few minutes.
2. When it is green, download **release** under **Artifacts**. The zip for users is inside it.
3. Unzip that one, start the app, and patch and revert a game.

Fix problems on the release branch and push again. To build on your own PC instead, run `build.bat`. It deletes `build\` and `dist\` first, including a game list saved by an app you ran from `dist\`.

## 4. Finish the release

```bash
git switch main
git merge --no-ff release/1.3.0
git tag -a v1.3.0 -m "AutoSmokeAPI v1.3.0"
git switch develop
git merge --no-ff release/1.3.0
git push origin main develop v1.3.0
git branch -d release/1.3.0
git push origin --delete release/1.3.0
```

Pushing the tag starts the real build. It ends with a **draft** release that only you can see, with the zip, the changelog, the SHA-256 and the VirusTotal link filled in. The tag has to match `version.py`, or the build stops.

## 5. Scan it with VirusTotal

The link in the draft only works after you upload the zip once. No account is needed.

1. Open <https://github.com/Maxterino/AutoSmokeAPI/releases>, open the **Draft** and download its zip. Use this one, not the trial build: every build has its own SHA-256.
2. Go to <https://www.virustotal.com>, click **Choose file**, pick the zip and confirm the upload. Uploaded files are public, which is fine for a release.
3. Wait until the scan is done, usually a few minutes.
4. Click the **VirusTotal report** link in the draft. It should open the same report. If it says the file isn't found, you uploaded another zip.

A few warnings are normal for an unsigned Python program that replaces DLLs. Look at who warns:

- **Only a few, with names like `Generic`, `ML`, `AI` or `Heuristic`:** most likely false alarms.
- **Many scanners, or several big ones (Microsoft, Kaspersky, Bitdefender, ESET):** don't publish yet. Compare with the report of the previous release and find out what changed.
- **Microsoft warns and you are sure it is wrong:** report it at <https://www.microsoft.com/en-us/wdsi/filesubmission> as a software developer. Defender is what most users have.

## 6. Publish

Open the draft on GitHub, click the pencil, check the text, keep **Set as the latest release** checked and click **Publish release**.

The app compares the tag with its own version to show **Update available!**. Pre-releases are not offered to users.

## Tips

- Windows SmartScreen warns because the `.exe` isn't code-signed. Users click **More info → Run anyway**. Only a paid certificate removes the warning.
- If a release zip is broken, release a new version, such as `1.3.1`. Replacing the file breaks its SHA-256, virus scan and signed record.
- Don't delete old releases. GitHub always shows the newest as "latest".
