# WS Skim features

WS Skim is a wideband weak-signal skimmer: it listens to a whole slice of a
band at once, decodes the modes in it, lists the stations, and reports the
spots. This page lists everything it does, grouped by area. Each feature says
where to find it as a menu or window path. The page about speed, including the
GPU, is [PERFORMANCE.md](PERFORMANCE.md).

**Status marks.**
**stable** — in use since the v0.1.x alpha releases and not reworked since.
**test** — added in the 0.1.4 test releases; works, still being polished.
**experimental** — off by default or marked experimental in the program.
A feature with no mark is part of the 0.1.4 test series and in regular use.
Nothing outside the alpha releases is marked stable, because there has been
no full release since them.

## Contents

1. [Receivers](#1-receivers)
2. [Modes and decoding](#2-modes-and-decoding)
3. [Signal processing](#3-signal-processing)
4. [Displays](#4-displays)
5. [Roster and operating](#5-roster-and-operating)
6. [Reporting and WSJT-X integration](#6-reporting-and-wsjt-x-integration)
7. [Flex integration](#7-flex-integration)
8. [Recordings and analysis](#8-recordings-and-analysis)
9. [Install, update and platforms](#9-install-update-and-platforms)
10. [Performance](#10-performance)
11. [Diagnostics and tools](#11-diagnostics-and-tools)

---

## 1. Receivers

### 1.1 Choosing a receiver
- **Receiver list** — File menu: Flex Radio, USRP B210, Airspy HF+, NESDR Smart (RTL-SDR), SDRangel, SDRplay (SDRconnect), KiwiSDR, WAV File. One at a time.
- **Receiver first, then band** — each name in the list shows what it covers for the current mode (for example "Flex Radio (HF, 6 m)"). Picking one fills the **Band** pulldown (main window toolbar) with only the bands it can reach and returns to the band you last used with it, remembered per mode. If a mode change leaves the receiver without your band, WS Skim moves to one it can reach and says so in the status line.
- **Per-source windows** — View menu: Flex Radio, USRP B210, Airspy HF+, RTL-SDR, SDRangel, SDRplay (SDRconnect), KiwiSDR. Each holds that radio's settings and its connection status.
- **Sample rate** — 48 kHz everywhere, 96 kHz when FT8/FT4 run on a receiver that can (Flex with its own panadapter, SDRplay); MSK144 on its own runs at 48 kHz.

### 1.2 FlexRadio (DAX IQ)
- Radio found by network discovery; IQ over DAX; 6000 and 8000 series (tested on a FLEX-8600). Linux and Windows. See [flexradio-setup.md](flexradio-setup.md).
- **WS Skim's own panadapter** (**experimental**, off by default) — View → Flex Radio, tick "WS Skim makes its own panadapter". See section 7.

### 1.3 SDRplay RSPduo and others (through SDRconnect)
- File → SDRplay (SDRconnect), settings in View → SDRplay (SDRconnect). WS Skim starts SDRconnect if it is not running (background, with its window, or never; your choice) and reconnects if it restarts. See [sdrplay-setup.md](sdrplay-setup.md).
- **RSPduo single or dual tuner**, tuner and LNA state, antenna port.
- **Two bands at once** — tick **Tuner 2** in the toolbar next to Band (Tuner 1) to decode a second band with the same modes. Each tuner has its own Band Activity pane, status row and WSJT-X ids. **test**
- **WS Skim tunes the radio to the band** (on by default) and keeps each tuner's centre and its DC spur outside the decoded band.
- 96 kHz per tuner for FT8/FT4.

### 1.4 KiwiSDR (**test**)
- File → KiwiSDR or View → KiwiSDR; host kiwisdr.local, port 8073 by default. Up to 8 receive slots, about 12 kHz each, tunable 0–30 MHz.
- One row per slot: enable box, band and mode picker (fills a standard FT8 or FT4 dial), editable frequency. All slots start off so opening the window takes no channel.
- Every enabled slot is decoded at the same time and gets its own Band Activity pane; channels used by other listeners are shown, and a full Kiwi says so.
- Fixed 50 dB manual gain unless you tick AGC; optional user and time-limit passwords (never written to the log).
- Drag a waterfall sideways to retune its slot.

### 1.5 USRP B210, Airspy HF+, RTL-SDR, SDRangel, WAV
- **USRP B210** (UHD; mainly Linux): dual-polarisation reception with H/V combining, B210 gain and antenna settings in its window. **stable**
- **Airspy HF+**, **NESDR Smart (RTL-SDR)** (Linux only), **SDRangel** (UDP sink): less tested. **stable**
- **WAV File** — replay saved IQ (stereo float32, left = I, right = Q); replayed decodes are never reported to PSKReporter or the DX cluster.
- **B210 audio/IQ router** — separate program, see section 11.

---

## 2. Modes and decoding

### 2.1 The Mode menu
- **MSK144** — meteor scatter; offered on 6 m, 2 m and 1.25 m only (greyed out elsewhere, with a tip saying why). **stable**
- **FT8** and **FT4** — separate check marks; both can be on at once, each with its own period clock (15 s and 7.5 s), its own decoding and its own WSJT-X ids.
- **MSK144 alongside FT8/FT4** (on by default) — with FT8 or FT4 on and a 96 kHz receiver, MSK144 gets its own 48 kHz slice of the stream around its calling frequency and is decoded beside them. On 6 m the receiver centre moves to about 50.281 MHz so MSK144 50.260, FT8 50.313 and FT4 50.318 all fit; 2 m also fits. If the receiver is 48 kHz or the band has no MSK144, FT8/FT4 carry on alone and the status line says why. **test**
- **Q65-15, Q65-30, Q65-60, JT65, JT4** — separate check marks, off by default. Each finds signals across the band, not just at one frequency, and can average a short run of periods. **test**
- **Submodes** — a submenu per family: Q65 A–E, JT65 A–C, JT4 A–G. One letter per family, shown in the entry name (for example Q65-60C). Until you pick, the letter follows the band; after you pick it is kept on every band.
- The choice is remembered, and the noise blanker choice is saved separately for each mode.

### 2.2 MSK144
- Real-time detection and decoding of meteor pings across about ±22 kHz of the calling frequency, on a 48-channel polyphase channelizer with paired-tone detection, a coincidence gate and a per-channel sync correlator; decoded by WS Skim's own decoder and by WSJT-X's `jt9` as the fallback. **stable**
- **Dual-polarisation combining** on dual-channel receivers (B210) — picks the best antenna combination before decoding, as MAP65 does. **stable**
- **Detection markers** with outcomes: decoded, no decode, jt9 still running (see 4.2).
- **One-minute summary** in the log: detections, jt9 launches, decodes, dropped audio.

### 2.3 FT8 and FT4
- **Wideband sync search** — a Costas search on every finished period finds candidates across the whole band, then `jt9` decodes each section (about 2.8 kHz). The section starting at the band's dial frequency is always decoded; elsewhere sections open only for strong sync or recent activity, and every few minutes the whole band is searched again.
- **Period timing** follows the radio's clock, not the CPU; the clock keeps running while your radio transmits, and the period you transmitted in is skipped.
- **False-decode filter** — drops a priori guesses, impossible callsigns (using a bundled country file, so it works offline), grids far from the sender's country and duplicates. Counted in the status window (hover for the breakdown) and kept in a rejected log.
- **Band pulldown** lists the WSJT-X FT8/FT4 dials from 160 m to 70 cm that the receiver can reach.

### 2.4 Q65, JT65 and JT4 (**test**)
- Single-period sync detector, then `jt9` with averaging over a short run of periods; averaged Q65 decodes carry the q-flag WSJT-X shows.
- Keeps about 11 minutes of radio data only while one of these is ticked (127 MB at 48 kHz, 253 MB at 96 kHz); clearing them frees it.
- Each message is reported once. The status window shows last-period decodes over detections (for example "Q65-60A 1/4").

---

## 3. Signal processing

- **Noise blanker** — View → Noise Blanker. Backend choices: **Bypass**, **Linrad** and **NR0V-Wideband** (needs a native library; falls back to Linrad where it is missing, for example on Windows), with K sliders for the H and V channels. The choice is saved per mode, and FT8/FT4 default to Bypass.
- **Detection threshold and colour-scale** sliders in the detector windows.
- **Time base** — one owner for sample-to-UTC time with a per-period re-pairing, so period boundaries stay right when processing falls behind.
- **Two-clock safety** — dropped or missed packets are filled with gaps, not by squeezing time.

---

## 4. Displays

### 4.1 Main window
- **Status only**, in the same light-grey look as the WS Hub launcher. One row each: Receiver, Band / modes, Centre frequency, IQ data, Tuner 2, Audio to WSJT-X (B210), Decodes (per minute per mode), Q65/JT65/JT4, Filtered, WSJT-X UDP, PSKReporter, DX cluster, MSK144 channels, Last error, UTC.
- Every row has a word and a dot (working, check, not working, off), so colour is never the only cue; hover for details.
- **View → Zoom In / Zoom Out / Reset Zoom** (Ctrl +, Ctrl −, Ctrl 0); the window resizes and long lines wrap.
- Starting a second copy raises the open window instead.

### 4.2 Fast Graph (View → Fast Graph)
- MSK144 spectrogram of the current and previous 15 s, with the detector's markers.
- Alongside FT8/FT4 it shows the whole 96 kHz receiver and the MSK144 detector's markers at their RF frequency, with dashed edges for the slice the detector listens to and one legend per pane. **test**
- **Markers by shape**, not colour: translucent disc = decoded, open ring = no decode, open square = jt9 running.
- **Click a marker** to open it in the Analysis Window (a decoded ping opens its saved recording; any other detection opens the 15 s around it). **test**
- **Click the graph** to save the last 15 s as a capture.

### 4.3 Band Activity (View → Band Activity)
- Waterfall of the receiver's whole span, frequency across the top and time scrolling down, with every decode marked at its frequency and period. Check boxes: **Waterfall** and **Detections** (remembered).
- Marker colours by mode (FT8, FT4, MSK144, Q65, JT65, JT4); the key and the shaded sub-bands show only the modes ticked in the Mode menu. Hover a marker for call, grid, SNR, mode, UTC time and frequency.
- **History** (1–30 minutes) and **Noise** slider (how dark band noise is drawn).
- One pane per band: stacked for RSPduo tuners and for each KiwiSDR slot, each with its band and status line under it.
- Costs nothing while hidden or with Waterfall off.

### 4.4 Detector windows
- **Tone Detection SNR**, **Sync Detection**, **Sync Candidate Map** — the MSK144 detector views; they now also follow MSK144 alongside FT8/FT4. Sync surface is calculated only while one of them is open. **test**
- **Diagnostics → FT8 Sync Map** — sync score by frequency and DT, the numbered jt9 sections and candidates; **Show** box picks FT8 or FT4.

### 4.5 Band Map (View → Band Map)
- Live great-circle map of PSKReporter spots and WS Skim's own decodes, with country outlines (a bundled public-domain outline; GridTracker's map is used when present). Check boxes: Auto-frame, Highlight simultaneous, My decodes, In range.

---

## 5. Roster and operating

### 5.1 The Roster (View → Roster)
- A browser window (Chrome or Edge app window, else your browser), one row per station, sortable, column chooser, Ctrl +/− zoom. Reconnects by itself after a restart; never opens a second window.
- **Show**: All, Needed, Needed and CQ, Needed and CQ or 73; max age; band and mode check boxes (including MSK144 when it runs alongside).
- **Needed badges** say why: grid, state, DXCC, zones, continent, call, unconfirmed, and "us" when they call you. Upper case = never worked, lower case = worked but unconfirmed (so colour is not needed); hover for the sentence.
- **Worked-before** comes from WSJT-X's log found automatically (including separate WSJT-X instance folders) or one you choose with "Choose log…"; LoTW confirmations come from GridTracker's file when present. WS Skim only reads logs.

### 5.2 Click to work
- **Same band, any radio WSJT-X controls** — double-click a station on your radio's band. WS Skim retunes the radio through the hamlib server your WSJT-X already uses, switches SSB/CW to your digital mode if needed, puts the call in WSJT-X's DX Call, and calls once that WSJT-X decodes its CQ. Afterwards (contact logged, cancelled, or no transmit for a set time) the radio's earlier mode, filter and frequency come back. Settings in **View → Transceiver and WSJT-X**, including **Return the radio now**.
- **Safety** — refused while Enable Tx is on, while transmitting, when WSJT-X has not been heard, or for another band; the reason stays on the roster and in the log. WS Skim never enables Tx or keys the radio.
- **On WS Skim's own slice** (Flex, **experimental**) — see 7.2.

---

## 6. Reporting and WSJT-X integration

### 6.1 WSJT-X UDP (View → Reporting)
- One emulated WSJT-X instance per receiver, band, mode and dial, named by its kHz in the band (for example `SKIM-FLEX-40m-FT8-74`, `SKIM-RSP2-30m-FT8-136`), each with Heartbeat, Status and Decode; the audio offset is the signal minus the dial so WS Hub can add them to get RF. Default destination is the WS Hub multicast group 224.0.0.73 port 2237; host and port can be changed.
- An instance appears with its first decode and closes after 8 idle periods; Close is sent on exit.
- For WS Hub, GridTracker, N1MM Logger+, JTAlert and others.

### 6.2 PSKReporter and DX cluster (View → Reporting)
- **PSKReporter** upload (IPFIX UDP), batched every 5 minutes.
- **DX cluster** telnet spots (host and port).
- **My Station** callsign and grid; a status box with packets sent, spots queued and uploaded, last error.
- Both receivers of an RSPduo and all Kiwi slots feed the same links.

### 6.3 Audio and IQ for other programs
- **WSJT-X audio bridge** — 12 kHz audio streams from the B210 for WSJT-X (Linux PipeWire/Pulse, Windows and macOS through a virtual cable). Status row "Audio to WSJT-X".
- **MAP65 Export** (View → MAP65 Export) — 96 kHz dual-polarisation I/Q (Linrad timf2 format) to MAP65 or QMAP, with a frequency plan. **stable**

### 6.4 Station files WS Skim reads
- WSJT-X's frequency list (read-only), WSJT-X ADIF logs, GridTracker's LoTW file and map. WS Skim never writes to any of them.

---

## 7. Flex integration

### 7.1 Follow mode (normal)
- WS Skim follows your SmartSDR panadapter at 48 kHz on DAX IQ channel 1 and asks the radio to assign it if needed.

### 7.2 WS Skim's own panadapter (**experimental**)
- View → Flex Radio → "WS Skim makes its own panadapter" (off by default). A panadapter and muted slice of its own at 96 kHz, on a free DAX IQ channel (2, 3 or 4), kept on the band picked in WS Skim with the FT8/FT4 frequencies inside it; dragged away, it is steered back. Removed when WS Skim stops, or the next start after a crash.
- **MSK144 alongside** needs this (or an SDRplay radio).
- **WSJT-X for WS Skim** — a separate WSJT-X on WS Skim's slice. View → Flex Radio → **Set up WSJT-X** builds its settings and a desktop launcher; **Start WSJT-X for WS Skim with WS Skim** starts and stops it with WS Skim (Enable Tx off). Linux. Your own WSJT-X copies are never changed.
- **Double-click a roster station** — tunes WS Skim's slice, fills DX Call, and calls when that WSJT-X decodes the CQ. After each transmission transmit goes back to your slice. WS Skim never keys the radio.
- **Pref home dial and slice keeper** — the slice sits on the Pref line (FT8/FT4 only) of WSJT-X for WS Skim's frequency list, and is put back if WSJT-X moves it. Details and the frequency-list advice are in [flexradio-setup.md](flexradio-setup.md).
- **AGC-off receive-level servo** — AGC off on WS Skim's slice, level set so WSJT-X's meter reads about 20 dB on the noise; repeated on band change.
- **Receive-level keeps your slices safe** — only WS Skim's own pan, slice and stream are ever changed.

---

## 8. Recordings and analysis

### 8.1 Captures and recordings
- **File → Captures → Open Capture…, Browse Captures Folder** — 15-second IQ captures with their metadata. **stable**
- **Decode recordings** — a short WAV around each MSK144 decode, kept with a launch log of every detection, decoded or not.
- **Save FT8 period IQ (last 10 min)** (Diagnostics) — keeps each FT8/FT4 period for offline work.
- **File → Screenshots** — saves chosen windows as PNG.
- Recordings, settings and logs are outside the program folder, so updating keeps them.

### 8.2 Analysis Window (View → Open Analysis Window…)
- Opens a capture or a decode recording: spectrogram, per-channel heatmap, noise-blanker re-run, jt9 settings you can change and **Re-run**, **Clear Circles**, **Report All Decodes**. Several can be open at once. **stable**

### 8.3 Replay
- File → WAV File replays any capture through the live decoders.

---

## 9. Install, update and platforms

- **Windows installer** (`WS-Skim-Setup.exe`) and **Linux installer** (`ws-skim-linux-install.sh`): desktop and menu icon, no administrator rights; Python 3.10–3.12 (the Windows installer offers to fetch 3.12).
- **Updater** — a check shortly after start and **Help → Check for Updates**; Update Now downloads the installer, checks it against the release's checksum file, restarts WS Skim and keeps your settings. A copy installed from a test release is offered tests and full releases; a Linux-only release is offered to Linux copies only.
- **One copy per user.**
- **Help → About** shows the version and build.
- **GPU extras** are added on Linux when an NVIDIA GPU is found (see [PERFORMANCE.md](PERFORMANCE.md)).
- **Platforms** — Linux (Ubuntu 22.04 and 24.04) best tested; Windows less soak-tested; no macOS installer.
- **Plain-language help** when `jt9` is missing, a radio is unreachable, or a receiver cannot cover the band.

---

## 10. Performance

See [PERFORMANCE.md](PERFORMANCE.md): GPU matched filter, numba kernels, batching, queues, threads, on-demand computation and recorded CPU figures.

---

## 11. Diagnostics and tools

- **Diagnostics menu** — raw power display, state snapshot, FT8 Sync Map, save FT8 period IQ, **Test the new MSK144 decoder pipeline** (off at every start) and **Compare decoder pipelines on recordings…** ([block-ab-bake-in.md](block-ab-bake-in.md)).
- **B210 audio/IQ router** — a separate window that picks WSJT-X dial frequencies for a band and streams each to a virtual audio port, with optional MAP65/QMAP IQ ([router.md](router.md), [router-windows.md](router-windows.md)).
- **Developer tools** under `tools/dev/` — decoder comparison against WSJT-X, test-signal generators, SNR and detection measurements ([dev/linux.md](dev/linux.md)).
- **Logs** — one per run in the user log folder; a `[msk144]` line every minute; Flex, slice-keeper and click-to-work steps are logged.
