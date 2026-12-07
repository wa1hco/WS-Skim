# WS Skim features

Where to find each feature is given as a menu or window path. Status:
**stable** (long in use), **test** (shipped in the test releases, still
settling), **experimental** (off by default or limited). Status is marked only
where the release notes or code make it clear. Unmarked items are in regular
use. Performance features are in [PERFORMANCE.md](PERFORMANCE.md).

## 1. Receivers (File menu)
Pick the radio from the **File** menu; the band pulldown then lists only the
bands that receiver reaches and returns to the band you last used with it.
- **Flex Radio** (View → Flex Radio): DAX IQ over the network. Linux and Windows.
  - *WS Skim makes its own panadapter* (experimental, off by default): 96 kHz, its own slice, kept on the band; removed on exit.
  - *Set up WSJT-X* and *Start WSJT-X for WS Skim with WS Skim*: a separate WSJT-X on WS Skim's slice (Linux).
  - Receive level: AGC off and level adjusted until WSJT-X's meter reads about 20 dB on the noise (about a minute, on start-up and band change).
  - Home dial: the slice sits on the Pref line of WSJT-X for WS Skim's frequency list (FT8/FT4 only) and is put back if WSJT-X moves it.
- **SDRplay (SDRconnect)** (View → SDRplay): RSPduo and other SDRplay radios; WS Skim can start SDRconnect. **Tuner 2** in the toolbar decodes a second band. 96 kHz per tuner for FT8/FT4. See [sdrplay-setup.md](sdrplay-setup.md).
- **KiwiSDR** (File or View → KiwiSDR): one row per receive slot (up to 8), every enabled slot decoded at once, fixed manual gain unless AGC is ticked. Test.
- **USRP B210**, **Airspy HF+**, **RTL-SDR (NESDR Smart)**, **SDRangel**: each has its own window under View.
- **WAV File**: replay saved IQ. File → Captures → Open Capture… opens one in the Analysis Window.

## 2. Modes and decoders (Mode menu)
- **MSK144** (6 m, 2 m, 1.25 m only): meteor-scatter detection and decoding.
- **MSK144 alongside FT8/FT4** (on by default; needs a 96 kHz receiver): MSK144's own 48 kHz slice decoded beside FT8/FT4. Test.
- **FT8** and **FT4**: can both be on; each has its own period clock and its own decodes.
- **Q65-15, Q65-30, Q65-60, JT65, JT4**: spotting across the band, with short averaging; a submode submenu for each. Test.
- Decoding uses WSJT-X's `jt9`, which WSJT-X provides.
- **False-decode filter** (FT8/FT4): drops impossible calls, guesses, far grids and duplicates; counted in the status window, kept in a rejected log.
- **Noise Blanker** (View → Noise Blanker): chosen per mode.

## 3. Displays (View menu)
- **Band Activity**: waterfall of the whole span with decode markers by mode; Waterfall and Detections check boxes; History and Noise sliders; one pane per band or tuner.
- **Fast Graph**: MSK144 spectrogram. Alongside FT8/FT4 it shows detection markers, shaped by outcome: filled disc = decoded, open ring = no decode, open square = jt9 running. Click a marker to open it in the Analysis Window. Test.
- **Tone Detection SNR**, **Sync Detection**, **Sync Candidate Map**: MSK144 detector views.
- **Band Map**: live great-circle map of PSKReporter spots.
- **Zoom In / Zoom Out / Reset Zoom**, or Ctrl +, Ctrl −, Ctrl 0.
- **Main window**: program status only, one row per item with a word and a dot (working, check, not working, off) so colour is never the only cue.

## 4. Roster and operating (View → Roster)
- Browser roster: one row per station, sortable, column chooser, filters (All, Needed, Needed and CQ, max age, band, mode).
- "Needed" badges: grid, state, DXCC, zones, continent, call, unconfirmed (upper case = never worked, lower case = unconfirmed). Worked-before comes from WSJT-X's log; LoTW from GridTracker's file when present.
- **Double-click a station** (View → Transceiver and WSJT-X holds the settings):
  - Same-band click-to-work: retunes through the hamlib server your WSJT-X already uses, fills DX Call, and calls once that WSJT-X decodes the CQ; the radio is put back afterwards. Never keys the radio.
  - With WSJT-X for WS Skim (Flex own panadapter): tunes WS Skim's own slice, then hands transmit back to your slice after each transmission.
- Refused while Enable Tx is on or the radio is transmitting; the reason shows on the roster and in the log.

## 5. Reporting and WSJT-X integration (View → Reporting)
- **WSJT-X UDP** (default WS Hub group): one emulated WSJT-X instance per source, band, mode and dial, for WS Hub, GridTracker, N1MM Logger+ and JTAlert.
- **PSKReporter** upload and **DX cluster** spots.
- **MAP65 Export** (View → MAP65 Export): 96 kHz I/Q to MAP65 or QMAP (B210).
- **WSJT-X audio bridge**: 12 kHz audio for WSJT-X (B210).

## 6. Recordings and analysis
- **File → Captures**: Open Capture…, Browse Captures Folder. Click the Fast Graph to save the last 15 s.
- **View → Open Analysis Window…**: spectrogram, per-channel heatmap, noise blanker re-run, jt9 settings.
- **File → Screenshots**.
- **Diagnostics**: raw power, state snapshot, FT8 Sync Map, save FT8 period IQ, new-pipeline test switch and comparison on recordings ([block-ab-bake-in.md](block-ab-bake-in.md)).

## 7. Install, update, platform
- Windows installer and Linux installer with desktop and menu icons; no administrator rights needed.
- **Help → Check for Updates**, and a check shortly after start; checks the download against the release's checksum file.
- One running copy per user: starting it again raises the open window.
- Settings, logs and recordings live outside the program folder (see the README).

## 8. Tools beyond the app
- **B210 audio/IQ router** ([router.md](router.md)).
- Developer and analysis tools in `tools/dev/` ([dev/linux.md](dev/linux.md)).
