# WS Skim

Wideband weak-signal skimmer for amateur radio. Today it is a working
MSK144 meteor-scatter decoder (formerly map144). It is being extended
with FT8/FT4 decoding and a WSJT-X-style UDP spot feed to WS Hub (formerly
WIMS). It is part of the wa1hco WS series.

## Install

Windows and Linux are supported. There is no macOS installer yet.

Install [WSJT-X](https://wsjt.sourceforge.io/) as well; WS Skim uses its
`jt9` decoder as a fallback. WS Skim needs Python 3.10, 3.11 or 3.12: on
Windows the installer offers to download Python 3.12 for you if it is
missing; on Linux use Python 3.12 from your distribution (3.11 or 3.10
is also fine).

Then download the installer for your system from the
[Latest release](https://github.com/wa1hco/WS-Skim/releases/latest)
on the [Releases](https://github.com/wa1hco/WS-Skim/releases) page:

- **Windows:** download `WS-Skim-Setup.exe` and run it. Windows may warn
  that the publisher is unknown; choose **More info → Run anyway**.
- **Linux:** download `ws-skim-linux-install.sh` and run
  `bash ws-skim-linux-install.sh` in a terminal.

Both add a **WS Skim** icon to the desktop (and the Start menu or
application menu); start the app from there. On Ubuntu, if the desktop
icon shows a gear instead of the WS SKIM icon, right-click it and choose
**Allow Launching**. WS Skim checks GitHub for a newer release shortly
after it starts and shows an amber **update** mark and banner when one is
waiting. The **Updates** section on the main window lists recent releases:
pick one and click **Install this update** (or **Go back** to return to an
older one); WS Skim closes, updates itself and starts again. **Check now**
looks on demand and never installs anything by itself. You can also update by running a newer installer. No
administrator rights are needed.

**GPU (optional).** If your computer has an NVIDIA graphics card, the
installer notices it and sets up GPU acceleration for the MSK144 Sync
Detection display on its own: it adds NVIDIA's CUDA libraries (about 400 MB)
to WS Skim's own Python environment, tests the GPU and tells you whether it
will be used. You do not need to install the CUDA toolkit or answer any
question. The card needs a recent NVIDIA driver; RTX 50 cards need driver 570
or newer. WS Skim works the same without a GPU: decoding never uses it, and
the installer skips this step quietly on computers without an NVIDIA card.
Installing a newer release keeps the GPU set up.

Your settings, logs and recordings are kept in your user profile, not in
the program folder, so updating, reinstalling or removing the program
keeps them. On Linux, settings are in `~/.config/ws-skim`, logs in
`~/.local/state/ws-skim/logs`, and recordings (captures, decode WAVs and
related files) in `~/WS-Skim/recordings`; File → Captures → Browse
Captures Folder opens the captures folder there. On Windows, settings
are in `%APPDATA%\WS-Skim`, logs in `%LOCALAPPDATA%\WS-Skim\logs`, and
recordings stay in the `MSK144` folder next to the program. When
reporting a problem, attach the newest log from the logs folder.

The Releases page lists every published build; use the one marked
Latest.

Linux is the best-tested path (Ubuntu 22.04 / 24.04); Windows works but has had
less soak testing. Radio source and sample rate are chosen in the app
under the **File** menu. Reporting is set up under **View → Reporting**.

## Status

### What works today

- Real-time MSK144 detection and decoding around the calling frequency
  (±20 kHz) on 48 kHz IQ, with a 48-channel polyphase channelizer,
  paired-tone detection, a coincidence gate, an optional noise
  blanker, and a GUI (live spectrogram, detection heatmap). The **Mode**
  menu has separate check marks for FT8, FT4 and MSK144, all on by
  default, so FT8, FT4 and MSK144 (meteor scatter, on 6 m, 2 m and 1.25 m)
  are decoded together whenever the receiver is wide enough. Untick any of
  them to leave it out; with FT8 and FT4 unticked, MSK144 runs on its own,
  which also works on a 48 kHz receiver. Each mode is decoded and sent to
  WS Hub separately.
  The main window uses the same modular light-grey look as the WS Hub
  launcher — header with version, live UTC and an amber **update** mark
  when a newer release is waiting, a plain-English status banner, and five
  labelled sections (**Receiver**, **Bands & Modes**, **Decoding**, **Spots
  and reporting**, and **Updates**). Hover any section, control or row for
  details.
  Ctrl + and Ctrl − zoom the status text (Ctrl 0 resets it); the window
  can be resized, and long lines wrap.
  Every decode is listed in **View → Roster**, newest first; click a column
  title to sort. On the MSK144 Fast Graph, click a detection marker to open
  it in the MSK144 Analysis Window.
  False FT8/FT4 decodes (a priori guesses, impossible callsigns, grids on
  the wrong continent, duplicates) are filtered out before they are shown
  or sent; the status bar counts them and they are kept in
  `rejected.jsonl` in the output folder.
  **View → Band Activity** is the operating view for every mode (it opens
  with FT8/FT4): a waterfall of the radio's whole span, frequency across
  the top and time scrolling down, with each decode marked at its
  frequency and period, coloured by mode (FT8, FT4, MSK144), and each
  mode's WSJT-X sub-band lightly shaded.  Check boxes show the real-signal
  **Waterfall**, the **Detections**, or both; hover over a mark for call,
  grid, SNR, mode, UTC time and frequency.  Filtered decodes are not shown.
  The sync detector's own view, **Diagnostics → FT8 Sync Map** (its
  **Show** box picks FT8 or FT4 when both are on), shows the
  Costas sections, candidate bars and decode labels by DT. A 15-second IQ window is passed to the decoder when a
  channel exceeds the threshold. Saved IQ files can be replayed from
  the **File** menu.
- Reporting of decodes to PSKReporter, GridTracker, N1MM Logger+,
  JTAlert, and DX cluster nodes via the WSJT-X UDP protocol (plus
  PSKReporter IPFIX and DX cluster telnet).
- FlexRadio DAX IQ, USRP B210 and SDRplay (through SDRconnect) radio sources.
- A B210 audio/IQ router (`scripts/run-router.sh` / `scripts/windows/run-router.bat`) that
  feeds selected WSJT-X dials as virtual audio, with optional MAP65 /
  QMAP IQ export. MAP65 I/Q export is also available in the GUI
  (**View → MAP65 Export**); see [CHANGELOG.md](CHANGELOG.md)
  (Unreleased).
- Analysis and comparison tools, including `tools/dev/compare_msk144_vs_wsjtx.py` and
  other scripts under `tools/dev/`.

Published builds are on the
[Releases](https://github.com/wa1hco/WS-Skim/releases) page; the one
marked Latest is the current installer.

### Do I need WS Hub?

If you are one operator on one radio, WS Skim alone is enough. It decodes the whole band, shows the stations you need, and tunes that radio when you click one.

Run WS Hub alongside WS Skim when you want one screen for more than that:

- **More than one radio or band** — for example the Flex on 6 m and the IC-9700 on 2 m, or two WS Skims on different bands. Hub puts all of their decodes in one station-wide roster.
- **WS Skim plus your own WSJT-X copies** — Hub shows both together. The same station can appear twice, once from each; that is expected.
- **More than one operator or seat**, such as in a contest. Hub coordinates who works which station so nobody duplicates a contact. Clicking a station in Hub sends it to a seat, rather than tuning WS Skim's radio.
- **A remote WS Skim** whose decodes reach the station. Hub sees it as another WSJT-X instance.

WS Skim never manages other radios or operators, and WS Hub never decodes audio. Running both just means WS Skim's decodes also appear in Hub. There is no extra address to set: the WSJT-X UDP destination is already the one WS Hub listens on. That feed is off until you tick **Enable** under **View → Reporting**.

### Full feature list

Everything WS Skim does, organised by what you want to do, with the menu or window where
you find each feature, is in [docs/FEATURES.md](docs/FEATURES.md). The
performance features, including GPU acceleration, are in
[docs/PERFORMANCE.md](docs/PERFORMANCE.md).

### In progress and planned

- A bidirectional real-time decode stream over a web protocol (live
  WebSocket and an HTTPS history API). Each WS Skim can publish its
  decodes and subscribe to other skimmers, re-emitting them as local
  WSJT-X UDP so WS Hub sees a remote skimmer as another instance
  ([plan](docs/plan/decode-stream.md))
- Moving the MSK144 decoder to the new block pipeline by default
  ([A/B test](docs/block-ab-bake-in.md))

## Supported hardware

| Source | Interface | Notes |
| ------ | --------- | ----- |
| FlexRadio | DAX IQ via SmartSDR (TCP/UDP) | Linux and Windows. Documented for the 6000 series. |
| USRP B210 (Ettus) | UHD | Primarily Linux. |
| SDRplay (RSPduo and others) | SDRconnect WebSocket server | Linux and Windows. WS Skim starts SDRconnect if needed; see [docs/sdrplay-setup.md](docs/sdrplay-setup.md). |
| KiwiSDR | Network (up to 8 receive slots, about 12 kHz each) | FT8/FT4 on HF; see FEATURES.md. |
| Airspy HF+, RTL-SDR (NESDR Smart), SDRangel | Vendor libraries / UDP | Listed in the Receiver section's Source picker; less tested. |
| IQ WAV file | stereo float32, left=I, right=Q | Linux and Windows, for testing. |

There is no macOS support for the main application.

## Project layout

Install and launch files live under `scripts/` (Linux) and
`scripts/windows/` (Windows): `install.sh` / `install.ps1`,
`run.sh` / `run.bat` (the GUI, `ws_skim.py`), `run-router.sh` /
`run-router.bat` and `router_app.py` (B210 router), and `run-b210.bat`.

- `ws_skim/` — decoder, GUI, reporting, and router library
- `packaging/` — Windows (Inno Setup) and Linux installer builds
- `flexclient/` — FlexRadio client
- `tests/` — automated tests
- `docs/` — design notes, alpha notes, and router guides. Screenshots named by the notes and the slide script stay in `docs/figures/`; older corpus galleries are not tracked (see [docs/figures/UNTRACKED.txt](docs/figures/UNTRACKED.txt)).
- `vendor/` — vendored third-party code (including WDSP)

Developer and analysis scripts live under `tools/dev/`
(`analyze_*.py`, `compare_msk144_vs_wsjtx.py`, `generate_msk144.py`, the
WSJT-X-derived Fortran test harnesses in `fortran_bp_test/`, and
others). B210/UHD install helpers live under `scripts/windows/`.

FlexRadio setup is in [docs/flexradio-setup.md](docs/flexradio-setup.md);
SDRplay setup is in [docs/sdrplay-setup.md](docs/sdrplay-setup.md).
Developer notes for running from a git checkout (command-line options,
environment variables, test signals) are in
[docs/dev/linux.md](docs/dev/linux.md) and
[docs/dev/windows.md](docs/dev/windows.md); building installers and
cutting a release is in [docs/dev/releasing.md](docs/dev/releasing.md). See also
[CHANGELOG.md](CHANGELOG.md) and [docs/ALPHA_NOTES.md](docs/ALPHA_NOTES.md).

## License

WS Skim is released under the GNU General Public License, version 3
or (at your option) any later version (GPL-3.0-or-later). The license
text is [LICENSE](LICENSE). Third-party
copyrights and provenance are in [NOTICE](NOTICE).

Copyright © 2026 Jeff Millar, WA1HCO \<wa1hco@gmail.com\>
