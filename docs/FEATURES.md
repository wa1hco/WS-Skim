# WS Skim features

WS Skim is a wideband weak-signal skimmer: it listens to a whole slice of a
band at once, decodes the modes in it, lists the stations, and reports the
spots. This page lists everything it does, grouped by what you want to do.
Each feature says where to find it as a menu or window path. The page about
speed, including the GPU, is [PERFORMANCE.md](PERFORMANCE.md).

**Status marks.**
**stable** — in use since the v0.1.x alpha releases and not reworked since.
**test** — added in the 0.1.4 test releases; works, still being polished.
**experimental** — off by default or marked experimental in the program.
A feature with no mark is part of the 0.1.4 test series and in regular use.
Nothing outside the alpha releases is marked stable, because there has been
no full release since them.

## Contents

1. [Get on the air](#1-get-on-the-air)
2. [Decode FT8 and FT4 across the band](#2-decode-ft8-and-ft4-across-the-band)
3. [See what's happening on the band](#3-see-whats-happening-on-the-band)
4. [Find the stations I want](#4-find-the-stations-i-want)
5. [Work a station](#5-work-a-station)
6. [Chase meteor scatter](#6-chase-meteor-scatter)
7. [Work weak-signal and EME modes](#7-work-weak-signal-and-eme-modes)
8. [Share what I hear](#8-share-what-i-hear)
9. [Review and dig deeper](#9-review-and-dig-deeper)
10. [Keep it running well](#10-keep-it-running-well)

---

## 1. Get on the air

### 1.1 Install and start

- **Windows installer** (`WS-Skim-Setup.exe`) and **Linux installer**
  (`ws-skim-linux-install.sh`): a desktop and menu icon, no administrator
  rights. Python 3.10, 3.11 or 3.12 (the Windows installer offers to fetch
  3.12). Linux (Ubuntu 22.04 and 24.04) is the best tested; Windows is less
  soak-tested; there is no macOS installer.
- Starting a second copy raises the open window instead of opening another.
- **Help → About** shows the version and build.
- Settings, logs and recordings live outside the program folder, so an
  update keeps them.
- When `jt9` from WSJT-X is missing, a radio is unreachable, or a receiver
  cannot cover the band, WS Skim says so in plain language and what to do
  next.
- After you are running, [updates](#101-updates-and-platforms) arrive from
  inside the program.

### 1.2 Pick a receiver and connect

Receivers are in the **File** menu; each radio's settings and connection
status are in the matching **View** window (Flex Radio, USRP B210, Airspy
HF+, RTL-SDR, SDRangel, SDRplay (SDRconnect), KiwiSDR). One receiver at a
time.

- **Receiver first, then band.** Each name in the list shows what it covers
  for the current mode (for example "Flex Radio (HF, 6 m)"). Picking one
  fills the **Band** pulldown (Bands & Modes on the main window) with only the bands it
  can reach and returns to the band you last used with it, remembered per
  mode. If a mode change leaves the receiver without your band, WS Skim
  moves to one it can reach and says so in the status line.
- **FlexRadio (DAX IQ)** — found on the network; 6000 and 8000 series
  (tested on a FLEX-8600). Linux and Windows. The usual way is to follow
  the panadapter you already have open; the steps are in
  [flexradio-setup.md](flexradio-setup.md). For WS Skim's own panadapter
  and its own WSJT-X, see [1.4](#14-flexradio-follow-your-pan-or-let-ws-skim-make-its-own).
- **SDRplay RSPduo and others (through SDRconnect)** — Source → SDRplay
  (SDRconnect). WS Skim starts SDRconnect if it is not running (in the
  background, with its window, or never; your choice) and reconnects if it
  restarts. See [sdrplay-setup.md](sdrplay-setup.md).
  - Single or dual tuner, tuner and LNA state, antenna port.
  - **Two bands at once** — tick **Tuner 2** in the toolbar next to Band
    (Tuner 1) to decode a second band with the same modes. Each tuner has
    its own Band Activity pane, status row and WSJT-X ids. **test**
  - **WS Skim tunes the radio to the band** (on by default) and keeps each
    tuner's centre and its DC spur outside the decoded band.
- **KiwiSDR** — Source → KiwiSDR or View → KiwiSDR; host kiwisdr.local, port
  8073 by default. Up to 8 receive slots, about 12 kHz each, tunable
  0–30 MHz. **test**
  - One row per slot: enable box, band and mode picker (fills a standard
    FT8 or FT4 dial), editable frequency. All slots start off so opening
    the window takes no channel.
  - Every enabled slot is decoded at the same time and gets its own Band
    Activity pane; channels used by other listeners are shown, and a full
    Kiwi says so.
  - Fixed 50 dB manual gain unless you tick AGC; optional user and
    time-limit passwords (never written to the log).
  - Drag a waterfall sideways to retune its slot.
- **USRP B210** (mainly Linux): dual-polarisation reception, gain and
  antenna settings in its window. **stable**
- **Airspy HF+**, **NESDR Smart (RTL-SDR)** (Linux only) and **SDRangel**
  (UDP sink): listed in the Source picker; less tested. **stable**
- **WAV File** — replay a saved capture through the live decoders; see
  [Review and dig deeper](#9-review-and-dig-deeper). Those decodes are
  never reported to PSKReporter or the DX cluster.

### 1.3 Choose what to decode

The **Mode** menu is where you choose what is decoded. FT8, FT4 and
MSK144 are ticked by default, so all three are decoded together without
any setting. Untick a mode to leave it out; the choice is remembered. At
least one of them always stays on.

- **FT8** and **FT4** — separate check marks; both can be on at once. This
  is the usual way to skim a band; the details are in
  [section 2](#2-decode-ft8-and-ft4-across-the-band).
- **MSK144** — meteor scatter on 6 m, 2 m and 1.25 m. With FT8 or FT4
  ticked, MSK144 is decoded beside them when the receiver is 96 kHz wide.
  Untick FT8 and FT4 to decode MSK144 on its own, which also works on a
  48 kHz receiver. On other bands MSK144 is greyed out, with a tip saying
  why, and your choice is kept for when you return. See
  [Chase meteor scatter](#6-chase-meteor-scatter). **stable** / **test**
- After updating from an earlier version, FT8, FT4 and MSK144 all start
  ticked once, whatever the old Mode menu had saved.
- **Q65-15, Q65-30, Q65-60, JT65, JT4** — separate check marks, off by
  default, for weak-signal and EME. A submenu per family picks the letter
  (Q65 A–E, JT65 A–C, JT4 A–G). Until you pick, the letter follows the
  band; after you pick it is kept on every band. See
  [section 7](#7-work-weak-signal-and-eme-modes). **test**

The **Band** pulldown lists the WSJT-X FT8/FT4 dials from 160 m to 70 cm
that the receiver can reach.

### 1.4 FlexRadio: follow your pan, or let WS Skim make its own

- **Follow mode (the usual way)** — WS Skim follows your SmartSDR
  panadapter at 48 kHz on DAX IQ channel 1 and asks the radio to assign
  that channel if needed. Setup is in [flexradio-setup.md](flexradio-setup.md).
- **WS Skim's own panadapter** (**experimental**, off by default) —
  View → Flex Radio, tick "WS Skim makes its own panadapter". WS Skim
  opens a panadapter and a muted slice of its own at 96 kHz, on a free
  DAX IQ channel (2, 3 or 4), on the band you picked, with the FT8/FT4
  frequencies inside it. If the pan is dragged away, it is steered back.
  It is removed when WS Skim stops, or on the next start after a crash.
  This (or an SDRplay radio) is what
  [decoding MSK144 beside FT8/FT4](#6-chase-meteor-scatter) needs on Flex.
- **WSJT-X for WS Skim** — a separate WSJT-X that works stations on
  WS Skim's slice. In View → Flex Radio, **Set up WSJT-X** builds its
  settings and a desktop launcher; **Start WSJT-X for WS Skim with WS Skim**
  starts and stops it with WS Skim (Enable Tx off). Linux. Your own
  WSJT-X copies are never changed. How a click uses this path is in
  [Work a station](#52-on-ws-skims-own-flex-slice).
- **AGC-off receive-level servo** — AGC off on WS Skim's slice, with the
  level set so WSJT-X's meter reads about 20 dB on the noise; repeated
  when you change band.
- **Your other slices stay as they are** — only WS Skim's own pan, slice
  and stream are ever changed.

---

## 2. Decode FT8 and FT4 across the band

Once FT8 and/or FT4 are ticked, WS Skim searches the receiver's whole
span every period, not just the dial frequency.

- **Both modes at once** — each has its own period clock (15 s and 7.5 s),
  its own decoding and its own WSJT-X ids.
- **The dial is always decoded.** The stretch of about 2.8 kHz that starts
  at the band's dial frequency is decoded every period. Elsewhere, a
  stretch is opened for a strong sync or recent activity, and every few
  minutes the whole band is searched again.
- **Period timing follows the radio's clock**, not the computer's. The
  clock keeps running while your radio transmits, and the period you
  transmitted in is skipped.
- **False-decode filter** — drops a priori guesses, impossible callsigns
  (using a bundled country file, so it works offline), grids far from the
  sender's country, and duplicates. The count is in the status window
  (hover for the breakdown); rejected decodes are kept in a log.
- **Diagnostics → FT8 Sync Map** shows the search: sync score by frequency
  and DT, the numbered decoder sections and the candidates. The **Show**
  box picks FT8 or FT4. See also
  [See what's happening](#34-detector-windows).

---

## 3. See what's happening on the band

### 3.1 Band Activity (View → Band Activity)

The operating view for every mode. It opens on start.

- A waterfall of the receiver's whole span, frequency across the top and
  time scrolling down, with every decode marked at its frequency and
  period. Check boxes: **Waterfall** and **Detections** (remembered).
- Marker colours by mode (FT8, FT4, MSK144, Q65, JT65, JT4); the key and
  the shaded sub-bands show only the modes ticked in the Mode menu. Hover
  a marker for call, grid, SNR, mode, UTC time and frequency.
- **History** (1–30 minutes) and **Noise** slider (how dark band noise is
  drawn).
- One pane per band: stacked for RSPduo tuners and for each KiwiSDR slot,
  each with its band and status line under it.
- Costs nothing while the window is hidden or Waterfall is off.

### 3.2 MSK144 Fast Graph (View → MSK144 Fast Graph)

The live spectrogram for meteor scatter: the current and previous 15 s,
with the detector's markers on it. Marker shapes and clicking a ping are
in [Chase meteor scatter](#62-detections-and-pings).

- When MSK144 runs beside FT8/FT4 it shows the whole 96 kHz receiver
  and the MSK144 markers at their RF frequency, with dashed edges around the
  range MSK144 is searched over and one legend per pane. **test**
- **Click the graph** (not a marker) to save the last 15 s as a capture.

### 3.3 Band Map (View → Band Map)

A live great-circle map of PSKReporter spots and WS Skim's own decodes,
with country outlines (a bundled public-domain outline; GridTracker's map
is used when present). Check boxes: Auto-frame, Highlight simultaneous,
My decodes, In range.

### 3.4 Detector windows

- **View → MSK144 Tone Detection SNR**, **MSK144 Sync Detection**,
  **MSK144 Sync Candidate Map** — the MSK144 detector views; they follow MSK144 beside FT8/FT4 as
  well. See [Chase meteor scatter](#62-detections-and-pings). **test**
- **Diagnostics → FT8 Sync Map** — the FT8/FT4 search view described in
  [section 2](#2-decode-ft8-and-ft4-across-the-band).

**View → Zoom In / Zoom Out / Reset Zoom** (Ctrl +, Ctrl −, Ctrl 0) resize
the main window and wrap long lines.

---

## 4. Find the stations I want

**View → Roster** is a browser window (a Chrome or Edge app window, or
your browser if those are not available): one row per station, sortable,
with a column chooser and Ctrl +/− zoom. It reconnects by itself after a
restart and never opens a second window.

- **Show** — All, Needed, Needed and CQ, Needed and CQ or 73; a max-age
  limit; band and mode check boxes (including MSK144 when it runs
  alongside).
- **Needed badges** say why a station is flagged: grid, state, DXCC,
  zones, continent, call, unconfirmed, and "us" when they call you.
  Upper case means never worked, lower case means worked but unconfirmed
  (so colour is not needed). Hover a badge for the sentence.
- **Columns** — the column chooser can also show **Audio**, the station's
  audio frequency in Hz above the dial (WSJT-X's DF), as a plain number
  you can sort on.
- **Worked-before** comes from WSJT-X's log, found automatically
  (including separate WSJT-X instance folders) or one you choose with
  "Choose log…". LoTW confirmations come from GridTracker's file when
  present. WS Skim only reads logs; it never writes them.

Click a row to try to work that station; see
[Work a station](#5-work-a-station).

---

## 5. Work a station

### 5.1 Same band, the normal way

Click a station on your radio's band in the Roster. This works with
any radio your own WSJT-X already controls.

- WS Skim retunes the radio through the hamlib server that WSJT-X already
  uses, switches SSB/CW to your digital mode if needed, puts the call in
  WSJT-X's DX Call (and DX Grid when WS Skim knows the station's grid, from
  the roster, an earlier decode or your log), and selects the station as
  soon as that WSJT-X decodes it. For a CQ, QRZ or 73 WSJT-X then turns on
  Enable Tx itself if its own setting says so; a station that only answers
  other callers is selected too, but Enable Tx is left to you.
- Afterwards (the contact is logged, you cancel, or there is no transmit
  for a set time) the radio's earlier mode, filter and frequency come
  back. **View → Transceiver and WSJT-X** holds the settings, including
  **Return the radio now**.
- **Safety** — refused while Enable Tx is on, while transmitting, when
  WSJT-X has not been heard, or for another band; the reason stays on the
  roster and in the log. WS Skim never enables Tx or keys the radio.

### 5.2 On WS Skim's own Flex slice

This path is **experimental** and needs
[WS Skim's own panadapter and WSJT-X for WS Skim](#14-flexradio-follow-your-pan-or-let-ws-skim-make-its-own).

- Click a roster station: WS Skim tunes its slice, fills DX Call,
  and selects the station when that WSJT-X decodes it (a CQ is called as
  above; a station that only answers others is selected and Enable Tx is
  left to you). After each transmission,
  transmit goes back to your slice. WS Skim never keys the radio.
- **Pref home dial and slice keeper** — the slice sits on the Pref line
  (FT8/FT4 only) of WSJT-X for WS Skim's frequency list, and is put back
  if WSJT-X moves it. Use one starred line per band per mode. Old WSJT-X
  Improved FT2 lines can load as starred ALL lines in official WSJT-X;
  if the list looks wrong, reset it. The steps are in
  [flexradio-setup.md](flexradio-setup.md).

---

## 6. Chase meteor scatter

### 6.1 MSK144, on its own or beside FT8/FT4

- **MSK144** — real-time detection and decoding of meteor pings across
  about ±22 kHz of the calling frequency, on 6 m, 2 m and 1.25 m.
  WS Skim's own decoder runs first; WSJT-X's decoder is the fallback.
  **stable**
- **MSK144 beside FT8/FT4** (on by default, since MSK144 is ticked) — with
  FT8 or FT4 on and a 96 kHz receiver (Flex with its own panadapter, or SDRplay), MSK144 is
  decoded beside them from its own 48 kHz slice of the same stream. On 6 m
  the receiver centre moves to about 50.281 MHz so MSK144, FT8 50.313 and
  FT4 50.318 all fit; 2 m also fits. If the
  receiver is 48 kHz or the band has no MSK144, FT8/FT4 carry on alone and
  the status line says why. On a 48 kHz receiver, untick FT8 and FT4 to
  decode MSK144 on its own. Untick MSK144 to leave meteor scatter out.
  **test**
- **Where MSK144 is searched beside FT8/FT4** — on 6 m, from 50.239 to
  50.307 MHz, just below the FT8 dial, using two 48 kHz slices on 50.260
  and 50.290. The status line shows the range ("searching 50.239 to
  50.307 MHz"), and the Fast Graph's dashed edges mark it. On 2 m one slice
  covers the MSK144 segment. **test**
- **Dual-polarisation combining** on dual-channel receivers (B210) picks
  the best antenna combination before decoding, as MAP65 does. **stable**

### 6.2 Detections and pings

- **View → MSK144 Fast Graph** shows the pings as they arrive. Markers use shape,
  not colour: translucent disc = decoded, open ring = no decode, open
  square = jt9 still running. When MSK144 runs alongside, the markers sit
  at RF frequency on the 96 kHz graph; see
  [MSK144 Fast Graph](#32-msk144-fast-graph-view--msk144-fast-graph). **test**
- **Click a marker** to open it in the MSK144 Analysis Window (a decoded ping
  opens its saved recording; any other detection opens the 15 s around
  it). **test**
- **View → MSK144 Tone Detection SNR**, **MSK144 Sync Detection** and
  **MSK144 Sync Candidate Map** are the detector's own views; they follow
  MSK144 alongside as well. Each has detection-threshold and colour-scale sliders. The sync
  surface is calculated only while one of those windows is open. **test**
- A **one-minute summary** in the log counts detections, decoder launches,
  decodes and dropped audio.

---

## 7. Work weak-signal and EME modes

Tick **Q65-15**, **Q65-30**, **Q65-60**, **JT65** or **JT4** in the Mode
menu (off by default). Each finds signals across the band, not just at
one frequency, and can average a short run of periods. **test**

- Submodes are in a submenu per family; the letter is shown in the entry
  name (for example Q65-60C). See
  [Choose what to decode](#13-choose-what-to-decode).
- Averaged Q65 decodes carry the q-flag WSJT-X shows.
- Each message is reported once. The status window shows last-period
  decodes over detections (for example "Q65-60A 1/4").
- About 11 minutes of radio data is kept only while one of these is
  ticked (a few hundred megabytes); clearing them frees it.

Decodes appear in Band Activity, the Roster and the reporting links like
any other mode.

---

## 8. Share what I hear

Reporting settings are in **View → Reporting**.

### 8.1 WSJT-X UDP, PSKReporter and the DX cluster

- **WSJT-X UDP** — one emulated WSJT-X instance per receiver, band, mode
  and dial, named by its kHz in the band (for example
  `SKIM-FLEX-40m-FT8-74`, `SKIM-RSP2-30m-FT8-136`), each with Heartbeat,
  Status and Decode. The audio offset is the signal minus the dial, so
  WS Hub can add them to get RF. The default destination is the WS Hub
  multicast group 224.0.0.73 port 2237; host and port can be changed.
  An instance appears with its first decode and closes after 8 idle
  periods; Close is sent on exit. For WS Hub, GridTracker, N1MM Logger+,
  JTAlert and others.
- **PSKReporter** upload, batched every 5 minutes.
- **DX cluster** telnet spots (host and port).
- **My Station** callsign and grid, and a status box with packets sent,
  spots queued and uploaded, and the last error.
- Both receivers of an RSPduo and all Kiwi slots feed the same links.
- Replayed WAV files are never sent to PSKReporter or the DX cluster
  (see [Review](#9-review-and-dig-deeper)).

### 8.2 Audio and IQ for other programs

- **WSJT-X audio bridge** — 12 kHz audio from the B210 into WSJT-X
  (Linux PipeWire/Pulse; Windows and macOS through a virtual cable). The
  status row is "Audio to WSJT-X".
- **MAP65 Export** (View → MAP65 Export) — 96 kHz dual-polarisation I/Q
  (Linrad timf2 format) to MAP65 or QMAP, with a frequency plan. **stable**
- **B210 audio/IQ router** — a separate window that picks WSJT-X dial
  frequencies for a band and streams each to a virtual audio port, with
  optional MAP65/QMAP IQ. See [router.md](router.md) and
  [router-windows.md](router-windows.md).
- WS Skim **reads**, and never writes, WSJT-X's frequency list, WSJT-X
  ADIF logs, and GridTracker's LoTW file and map.

### 8.3 Do I need WS Hub?

- **One operator, one radio** — WS Skim alone is enough: it decodes the
  whole band, shows the stations you need, and tunes that radio when you
  click one.
- **Add WS Hub** when you want one station-wide view of more than one
  radio or band, of WS Skim together with your own WSJT-X copies, of
  several operators or seats, or of a remote WS Skim. The WSJT-X UDP
  destination is already the address WS Hub listens on; tick **Enable**
  in **View → Reporting** if that feed is off. See
  [Do I need WS Hub?](../README.md#do-i-need-ws-hub).

---

## 9. Review and dig deeper

### 9.1 Captures and recordings

- **File → Captures → Open Capture…, Browse Captures Folder** — 15-second
  IQ captures with their metadata. **stable**
- **Decode recordings** — a short WAV around each MSK144 decode, kept
  with a launch log of every detection, decoded or not.
- **Save FT8 period IQ (last 10 min)** (Diagnostics) — keeps each FT8/FT4
  period for offline work.
- **File → Screenshots** — saves chosen windows as PNG.
- Recordings stay outside the program folder, so updating keeps them.

### 9.2 MSK144 Analysis Window and replay

- **View → MSK144 Analysis Window…** — opens a capture or a decode
  recording: spectrogram, per-channel heatmap, noise-blanker re-run,
  decoder settings you can change, and **Re-run**, **Clear Circles**,
  **Report All Decodes**. Several can be open at once. **stable**
- **Click a marker on the MSK144 Fast Graph** to open that ping here (see
  [Detections and pings](#62-detections-and-pings)).
- **Source → WAV File** replays any capture through the live decoders.
  Those decodes are not reported outward.

---

## 10. Keep it running well

### 10.1 Updates and platforms

- A check runs shortly after start; an amber **update** mark and banner
  appear when a newer release is waiting. The **Updates** section on the
  main window lists recent releases (available, this copy, older; hover a
  row for its notes). **Check now** only looks. **Install this update**
  installs the selected newer release and **Go back** an older one; either
  downloads the installer, checks it against
  the release's checksum file, restarts WS Skim and keeps your settings.
  A copy installed from a test release is offered tests and full releases;
  a Linux-only release is offered to Linux copies only.
- **GPU extras** are added by the Linux and Windows installers when an
  NVIDIA card with its driver is found, and kept on every update (see
  [PERFORMANCE.md](PERFORMANCE.md)). Without an NVIDIA card WS Skim uses
  the CPU.

### 10.2 Receive quality, speed and the GPU

- **View → Noise Blanker** — for impulse noise that is wiping signals.
  Backends: **Bypass**, **Linrad** and **NR0V-Wideband** (needs a native
  library; falls back to Linrad where it is missing, for example on
  Windows), with K sliders for the H and V channels. The choice is saved
  per mode; FT8/FT4 default to Bypass.
- Period boundaries stay on the radio's clock even when processing falls
  behind. Missing samples show as gaps in time, not as the waterfall
  being squeezed.
- Heavy views (the MSK144 sync surface, Band Activity's waterfall) are
  computed only while you are looking at them, so leaving them closed
  keeps the machine cooler.
- Speed, the GPU matched filter, queues and recorded CPU figures are in
  [PERFORMANCE.md](PERFORMANCE.md).

### 10.3 Status, diagnostics and logs

- The **main window** matches the WS Hub launcher's modular light-grey
  look: header with version, live UTC and amber **update** mark, a
  plain-English status banner, and five labelled sections (**Receiver** with
  Source picker and **Configure…**, **Bands & Modes** with Band picker and
  FT8 / FT4 / MSK144 checkboxes synced with the **Mode** menu, **Decoding**,
  **Spots and reporting** with bidirectional WSJT-X UDP, and **Updates**
  with version list, **Check now**, **Install this update** and **Go back**).
  Every banner and row pairs plain words with colour so colour is never the
  only cue; hover any section, control or row for details.
- **Diagnostics menu** — raw power display, state snapshot, FT8 Sync Map,
  save FT8 period IQ, **Test the new MSK144 decoder pipeline** (off at
  every start) and **Compare decoder pipelines on recordings…**
  ([block-ab-bake-in.md](block-ab-bake-in.md)).
- **Logs** — one per run in the user log folder; a `[msk144]` line every
  minute; Flex, slice-keeper and click-to-work steps are logged.
