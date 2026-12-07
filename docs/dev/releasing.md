# Releasing WS Skim

Only a version tag changes what users install. Pushes to branches and
to `main` are backup and tracking; they never touch a release.

## What a tag does

Pushing a tag `v*` runs `.github/workflows/installers.yml`:

1. **Linux:** `packaging/linux/build-installer.sh` builds
   `ws-skim-linux-install.sh`, a single self-extracting installer
   (shell header plus a tar.gz of the tree). The job installs it on a
   clean Ubuntu 24.04 runner with the distro Python, checks the menu
   entry and desktop icon, launches the GUI headless for 30 s, then
   uninstalls.
2. **Windows:** `packaging/windows/build-installer.ps1` builds
   `WS-Skim-Setup.exe` with Inno Setup 6. The job installs it silently
   on a clean Windows runner, checks the desktop and Start-menu
   shortcuts and the Python environment, then uninstalls.
3. **Release:** if the jobs that ran pass, a GitHub release is created
   for the tag with the installers that were built and `SHA256SUMS.txt`
   (which lists only those files). A Linux-only test tag therefore
   publishes `ws-skim-linux-install.sh` and `SHA256SUMS.txt`. Tags with
   a suffix (`v0.1.4-test`, `v0.2.0-rc.1`) are marked **prerelease**. If
   the release already exists (made by hand in the web UI or app), the
   files are attached to it instead.

## Windows is opt-in for test work

Test releases and ordinary CI on `main` skip the Windows test job and
the `WS-Skim-Setup.exe` build, so a typical test tag finishes in about
ten minutes. The Windows jobs are still in the workflows; they just
do not run until you turn them on, or until you push a final `vX.Y.Z`
tag (no suffix), which always includes Windows.

To include Windows:

- Re-run **CI** or **Installers** from the Actions tab with **Also run
  the Windows tests** / **Also build and test the Windows installer**
  checked (`windows: true`).
- Or put `[include-windows]` in the commit message (and in a pull-request
  title, if any) before you push or tag.
- Or put `windows` in the tag name, for example `v0.1.4-test.35-windows`.

The in-app updater offers a Linux-only release to Linux copies, and
ignores it on Windows until a release that includes `WS-Skim-Setup.exe`
is published.

The same build and install tests run on pull requests that touch
`scripts/`, `packaging/` or the other installer inputs listed in the
workflow.

Both installer files have no version in their names, so these links
always point at the newest full (non-pre) release:

- `https://github.com/wa1hco/WS-Skim/releases/latest/download/WS-Skim-Setup.exe`
- `https://github.com/wa1hco/WS-Skim/releases/latest/download/ws-skim-linux-install.sh`

GitHub's "latest" skips prereleases, so these links return 404 until the
first full release exists.

## Version and hash

The version lives in `ws_skim/__init__.py` and `pyproject.toml`
(`tools/dev/check-version.py` keeps them equal). The tag must be
`v<version>` or `v<version>-<suffix>`; `tools/dev/stage_release.py`
refuses anything else. The build writes the short git hash to a `BUILD`
file, so the installed app shows `0.1.4 (51b9fd9)` in its startup log line
and **Help → About**, and the release title carries the same pair.

## Self-update

A tag build also writes `RELEASE` (the tag) into the installer. An
installed copy compares it with the GitHub releases
(`ws_skim/update_check.py`) shortly after startup and offers newer ones:
prereleases only to copies installed from a prerelease. Update Now
downloads the platform installer, verifies it against `SHA256SUMS.txt`,
and hands off to a helper script that waits for WS Skim to exit, runs
the installer silently over the same folder (`/SILENT` on Windows,
`--dest <folder>` on Linux) and starts WS Skim again. A release counts
for a given computer once that platform's installer and `SHA256SUMS.txt`
are attached.

## Cutting a release

1. Bump the version in both files if needed and update `CHANGELOG.md`.
   Merge to `main` with CI green.
2. Tag and push:

   ```bash
   git tag v0.1.4-test
   git push origin v0.1.4-test
   ```

3. Watch the **Installers** workflow. The workflow marks a tag with a suffix as a prerelease; the project's practice is to edit each test release afterwards so it is marked **Latest** (not prerelease).
   Then: When it finishes, the release
   appears on the Releases page.
4. For a test release, install it on a clean machine and check that
   the desktop icon appears. A Linux-only test tag has no Start-menu
   entry to check; turn Windows on (see above) if you need `Setup.exe`.

### From a phone (GitHub app or website)

1. Open **Releases → Draft a new release**.
2. Under **Choose a tag**, type the new tag (for example `v0.1.4-test`)
   and pick **Create new tag on publish**, target `main`.
3. Tick **Set as a pre-release** for a test build, then **Publish**.

Publishing creates the tag and starts the same **Installers** workflow.
When the jobs that ran pass their clean-machine tests, the installers
that were built and `SHA256SUMS.txt` are attached to the release you
made. If the tests fail, the release stays without installers: delete
it and its tag, fix the problem, and publish again. To attach
`WS-Skim-Setup.exe` to a test release, turn Windows on as described
above, then publish again (delete the tag first if the workflow already
ran without Windows).

If a tag build fails, fix the problem, delete the tag
(`git push --delete origin <tag>` and `git tag -d <tag>`) and tag again.

## Building locally

- Linux: `packaging/linux/build-installer.sh` → `dist/ws-skim-linux-install.sh`
- Windows: `powershell -ExecutionPolicy Bypass -File packaging\windows\build-installer.ps1`
  → `dist\WS-Skim-Setup.exe` (needs Inno Setup 6)

Both build from the committed tree (`git archive HEAD`), so commit
first. `docs/`, `tests/` and other developer-only paths are left out
of the installers.

## Where things are installed

| | Linux | Windows |
|---|---|---|
| Program | `~/.local/share/ws-skim` | `%LOCALAPPDATA%\Programs\WS-Skim` |
| Launcher | `~/.local/share/applications/ws-skim.desktop` and `~/Desktop/ws-skim.desktop` | Start menu and desktop `WS Skim` shortcuts |
| Admin rights | not needed | not needed (the optional B210 UHD driver asks) |
| Launch | `scripts/run.sh` | `.venv\Scripts\pythonw.exe ws_skim.py` (no console) |
| Settings | `~/.config/ws-skim` | `%APPDATA%\WS-Skim` |
| Logs | `~/.local/state/ws-skim/logs` | `%LOCALAPPDATA%\WS-Skim\logs` (plus `console.log` for pythonw output) |
| Recordings | `~/WS-Skim/recordings` | `{app}\MSK144` (unchanged; next to the program) |
| Python | distro `python3` (`python3-venv`) | found, or installed per-user by `install.ps1` (winget, else python.org 3.12.10) |
| Update | run a newer installer | run a newer installer |
| Uninstall | `bash ws-skim-linux-install.sh --uninstall` | Windows Settings → Apps |

Updates keep the Python environment (`.venv`), the B210 kit (`env`)
and a leftover `MSK144` folder (older Linux recordings, until the app
moves them). Settings, logs and Linux recordings are outside the
program folder (`ws_skim/user_paths.py`), so neither uninstaller
touches them; the Linux uninstaller also leaves a leftover `MSK144`
folder in the install directory if one is still there. On first start,
older settings (the `RadioIQ` QSettings store and `~/.config/map144`)
and in-tree `MSK144/logs` are copied over once, and on Linux any
recordings still in the program folder are moved to
`~/WS-Skim/recordings`.
