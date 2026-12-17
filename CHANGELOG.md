# Changelog

All notable changes to WS Skim (formerly MAP144) are recorded here.  Format roughly follows
[Keep a Changelog](https://keepachangelog.com/) — newest first, ham-readable.

Versions are bumped at noticeable-to-tester intervals, not per commit.
Each released version has a matching git tag (e.g. ``v0.1.1-alpha``).

The 0.1.4 test releases (``v0.1.4-test.N``) are listed newest first.  Before
this file was split, they were all under "Unreleased"; each entry is now filed
under the first test release whose tag contains the commit that introduced it,
and the date is that tag's commit date.  An entry that was reworded later may sit
one release late.  The GitHub release page for each tag has its own short notes.
Test.50, test.51, test.18 and test.20 were added from their release notes.

## Unreleased

### Changed

- **Main window redesigned to match WS Hub's modular launcher look and
  on-page Updates section.**
  - Header shows **WS Skim**, subtitle, version and live UTC on one line,
    an amber **update** mark when a newer release is waiting, and a
    plain-English status banner (always paired with text, never colour alone).
  - Five light-mode labelled sections with tooltips on every section and
    control: **Receiver** (Source picker moved out of the File menu, plus a
    **Configure…** button), **Bands & Modes** (Band picker and independent
    FT8 / FT4 / MSK144 checkboxes synced bidirectionally with the Mode
    menu), **Decoding**, **Spots and reporting** (showing bidirectional
    WSJT-X UDP and click-to-work listening), and **Updates** (moved out of
    Help: release list with hover notes, **Check now**, **Install this
    update**, and **Go back** to an earlier release).
  - Menu bar order is now **File**, **Mode**, **View**, **Diagnostics**,
    **Help** (Help last).

### Fixed

- **WS Skim now recovers by itself when its Flex panadapter disappears
  while the radio stays connected.**  When the radio's front panel crashed
  or restarted without closing the network connection, WS Skim used to log
  that its panadapter was gone every ten seconds and stop decoding until
  restarted by hand.  Now:
  - Once two health checks in a row confirm WS Skim's panadapter is gone
    from the radio, WS Skim rebuilds its Flex connection automatically,
    waiting for SmartSDR or the radio's front panel and an operator
    panadapter to be back before making its own panadapter again.
  - Repeated panadapter losses back off instead of retrying tightly,
    the saved receive level is restored once audio returns, and WSJT-X for
    WS Skim is restarted automatically once its CAT port answers again.
  - If a Flex reboot leaves WS Skim's previous panadapter and muted slice
    on the radio with its DAX IQ channel cleared, WS Skim cleans up its
    own leftover panadapter before making a fresh one.
  - If the radio already has its maximum panadapters open (for example two
    panadapters on an M-model) and immediately closes the new one, the
    Flex window now explains in plain words to close the extra panadapter
    on the radio instead of showing a raw hex error code.

- **WS Skim and WSJT-X for WS Skim come back by themselves after the Flex
  restarts.**  On Dec 17, 2026 the radio crashed and came back on a new
  network address.  WS Skim reconnected, but WSJT-X for WS Skim stayed stuck
  on a dead CAT connection, its slice's receive level dropped to 10, and
  WS Skim had to be restarted by hand.  Now:
  - The saved receive level for each band, and the record of WS Skim's own
    panadapter, are kept by the radio's serial number instead of its
    address.  Levels saved by earlier versions are carried over, so a saved
    6 m level is still used.
  - WS Skim waits for SmartSDR or the radio's front panel to be back and
    binds to it before it makes its panadapter, so its slice belongs to the
    same station and the CAT and DAX audio helpers can find it.  The log
    names the client it bound to and the client that owns its slice.
  - Every new reason a reconnect fails is written to the log, not only the
    first three tries and every 20th.
  - If WS Skim's slice gives no audio when the receive level is set (the
    DAX audio helper still starting), WS Skim keeps the saved level, checks
    now and then for audio (never while transmitting), and sets the level
    again once audio arrives.
  - When the CAT port WSJT-X for WS Skim uses answers again after the radio
    or its CAT helper restarted, WS Skim closes WSJT-X for WS Skim and
    starts it again.  It checks that the port really answers a frequency
    query, waits while WSJT-X for WS Skim is transmitting or Enable Tx is on,
    and never touches any other WSJT-X.
  - A copy of WSJT-X for WS Skim that exited no longer stays behind as a
    defunct process.

### Changed

- **One click on a roster station now works it, the same as WS Hub.**  Before,
  the Roster needed a double-click, while WS Hub works a station on a single
  click.  A single left click on a station in the Roster now asks WSJT-X to
  work it.  If you double-click out of habit, the second click on the same
  station within about six tenths of a second is ignored, so the station is not asked
  for twice.  The row tooltip now says "Click to work <call>."  Clicking with
  Ctrl, Shift, Alt or the right button still does nothing, and a click is
  still acted on when the table refreshes between the press and the release.
- **FT8, FT4 and MSK144 are decoded together by default, and the Mode menu
  has one check mark for each.**  Before, the Mode menu had a separate
  "MSK144" entry that turned FT8 and FT4 off, and a separate "MSK144
  alongside FT8/FT4" entry, so choosing FT8 while on MSK144 looked as if
  MSK144 had been switched off.  Now the Mode menu lists **FT8**, **FT4**
  and **MSK144**, all ticked when you first start this version.  Ticking or
  unticking one never changes the others, and the last one ticked cannot be
  unticked, so something is always decoded.  With FT8 or FT4 ticked and
  MSK144 ticked, MSK144 is decoded beside them on 6 m and 2 m when the
  receiver is 96 kHz wide.  With FT8 and FT4 both unticked, MSK144 runs on
  its own on its calling frequency, which also works on a 48 kHz receiver.
  On a band without MSK144 the MSK144 check mark is greyed out and your
  choice is kept, so going from 6 m to 20 m and back to 6 m brings MSK144
  back as you left it.  The averaged modes (Q65, JT65, JT4) stay below the
  separator, off until you tick them.  The Roster's mode check boxes still
  only choose what the Roster shows.

## v0.1.4-test.56 — 2026-12-14

### Fixed

- **The installer now sets up the GPU, so a computer with an NVIDIA card gets
  GPU acceleration without installing anything else.**  The GPU path needs
  NVIDIA's runtime compiler and FFT libraries, which the CuPy package does not
  bring; without them WS Skim logged "failed to load libnvrtc" and used the
  CPU.  The Linux and Windows installers now notice an NVIDIA card with its
  driver, add those libraries (about 400 MB) to WS Skim's own Python
  environment, try the GPU, and say whether it will be used.  Nothing is asked.
  No CUDA toolkit has to be installed.  A computer without an NVIDIA card
  skips this and WS Skim runs on the CPU as before.  It runs on every install
  and update, so an update puts the packages back if they are missing.  RTX 50
  cards need NVIDIA driver 570 or newer.  The Windows installer had no GPU step
  before.  This replaces the earlier note that the CUDA toolkit has to be
  installed.

## v0.1.4-test.55 — 2026-12-14

### Fixed

- **WS Skim now reconnects by itself when the Flex drops its connection.**  When
  the radio closed the connection (22:36 one night) WS Skim noticed nothing: it
  only logged that its panadapter was gone, every ten seconds, and decoded
  nothing for 43 minutes.  It now sees the connection close, makes a new
  panadapter, slice and stream as at start-up (the old one is removed only if
  it is verifiably WS Skim's own) and retries after 1, 2, 5, 10 and then every
  30 seconds if the radio is not there.  The Flex window says "Not connected …;
  trying again" meanwhile.  A command that was waiting for the radio's reply
  now fails at once instead of waiting out its 5 seconds.

- **A reconnect or a restart of the Flex source now moves its panadapter
  again.**  After the source had been stopped once, the worker that sets the
  panadapter's centre and rate saw the old stop request and quit at once, so
  the new panadapter stayed where it was made: it never went to 48 kHz when you
  picked Mode, MSK144, and never followed a band change.

- **MSK144 alongside FT8/FT4 no longer stops when you switch from the KiwiSDR
  back to the Flex.**  For a moment after the switch the KiwiSDR's 40 m was
  written over the Flex's 6 m band, so MSK144 alongside saw "not a 6 m or 2 m
  band" and stopped, and its check mark stayed ticked.  A receiver's band is
  now written only while that receiver is the one picked.  The log lines of a
  KiwiSDR slot or an MSK144 slice now name it ("Engine (kiwi slot 3): mode …")
  instead of reading as the radio's own engine changing mode or rate.

- **The Fast Graph shows its detection marks with Mode, MSK144 too.**  The
  marks (filled circle decoded, open circle no decode, square still decoding)
  were drawn only for MSK144 running alongside FT8/FT4.  With MSK144 on its own
  they are drawn as well, in the same places, and a click on one opens it in the
  Analysis Window.

- **Decoding no longer dies after a transmission (Flex, MSK144).**  When
  WSJT-X for WS Skim transmitted, WS Skim rebuilt its channel filters without the
  channel offset it uses everywhere else, so afterwards every channel sat 1.5 kHz
  off.  Detections and jt9 launches carried on, but not one more ping decoded
  until WS Skim was restarted (found in a Geminid night: decodes every few seconds
  up to the transmission, none after).  The channels are now rebuilt on the
  same grid as at start-up.

- **No more deaf start-up while the receive level is measured (Flex).**  At every
  start WS Skim spent up to a minute stepping its slice's level through values
  that were far too loud or quiet for WSJT-X for WS Skim (45, 40, 30 ...), and
  that is when no decodes came out.  The level that measured right last time on
  that band is now remembered (per radio and band) and put on the moment the
  slice exists; the measurement then runs in the background and only moves the
  level if the reading is no longer right.  The first start on a band, with
  nothing remembered, measures as before.

- **A GPU that cannot be used no longer floods the log.**  With the NVIDIA
  driver but not the CUDA toolkit installed (no libnvrtc), the Sync Detection
  display failed about ten times a second.  WS Skim now logs once that the GPU
  cannot be used and carries on with the CPU for the rest of the run; decoding
  was never affected.  The GPU path needs the NVIDIA CUDA toolkit (12.8 or newer
  for RTX 50 cards) on the computer; the note in requirements-gpu.txt that the
  CuPy package brings its own CUDA was wrong.

## v0.1.4-test.54 — 2026-12-08

### Added

- **MSK144 alongside FT8/FT4 on 6 m now searches the whole MSK144 segment,
  50.239 to 50.307 MHz.**  Before, one 48 kHz slice on 50.260 only reached
  50.239 to 50.278 MHz, so the detection squares on the Fast Graph all sat
  in the lower half of the spectrum and pings above about 50.279 MHz were
  never looked for.  On 6 m MSK144 now gets a second 48 kHz slice centred
  30 kHz higher, on 50.290, which carries on from where the first stops and
  ends just below the FT8 dial.  Each dial channel is searched by one slice
  only, so a ping is not decoded twice.  The Fast Graph's dashed edges now
  mark the range actually searched, and the status line says
  "searching 50.239 to 50.307 MHz (2 48 kHz slices)".  2 m keeps one slice,
  because there is no room for a second below its FT4 dial.  The second
  slice adds about as much MSK144 work again for your computer.

- **Audio column in the roster.**  Tick **Audio** in the roster's column list
  to see each station's audio frequency in Hz above the dial, the same number
  as WSJT-X's DF column and the DF that WS Skim reports for the decode.  It
  is off until you tick it, it sorts as a number, and hovering a cell or the
  heading explains it.

### Fixed

- **Double-clicking a DX station that never calls CQ now selects it.**  A DX
  operator working a pile-up (VP2MAA on Dec 8) only answers callers, so WS
  Skim waited 150 s for a CQ that never came and then gave up without
  telling WSJT-X anything: no Tx period, no Tx message, and Enable Tx stayed
  off.  WS Skim now sends WSJT-X the best recent decode from the station
  (a CQ first, then a 73 or RR73, then any other message), so WSJT-X selects
  it and sets the transmit period opposite.  WSJT-X turns Enable Tx on by
  itself only for a CQ, QRZ or 73, so for a station that has not sent one the
  roster says so and leaves Enable Tx to you.
- **A late decode no longer switches a QSO you have started.**  While WS Skim
  waits for a clicked station to be decoded, it now sends nothing if you have
  turned Enable Tx on or WSJT-X is transmitting, and says so.
- **Two decoder-comparison tests failed only on some computers.**  They read
  the legacy decoder's results from a folder the program no longer writes
  to, so they always found nothing, and a test run could add its synthetic
  decodes to your real decode log.  They now use their own folder.
- **DX Grid is filled in more often.**  Clicking a station whose roster row has
  no grid (it never sent one) now uses a grid WS Skim saw in an earlier decode
  of that call, one from WSJT-X's own decodes, or, failing that, the newest
  contact with that call in your log.  If none has it, DX Grid is left for
  you to type; WS Skim never guesses a grid.

### Changed

- **The meteor-scatter windows now say MSK144.**  In the View menu,
  **Fast Graph**, **Tone Detection SNR**, **Sync Detection**, **Sync
  Candidate Map** and **Open Analysis Window…** are now **MSK144 Fast
  Graph**, **MSK144 Tone Detection SNR**, **MSK144 Sync Detection**,
  **MSK144 Sync Candidate Map** and **MSK144 Analysis Window…**, and their
  window titles read "WS Skim — MSK144 …" instead of "MapMSK144 — …".  The
  windows work as before and keep their positions and settings.  The
  diagnostic switch for the detection heatmap is now **Show raw MSK144
  detection power**.

## v0.1.4-test.53 — 2026-12-08

### Fixed

- **Old MSK144 calls no longer reappear in the roster at start-up looking a
  few seconds old.**  At start-up WS Skim reloads the last decodes from its
  decode log for the history, but those restored decodes were also added to
  the roster stamped with the launch time, so the same old calls came back
  after every restart until the receiver restarted (for example on a mode
  change).  Now only live decodes fill the roster.

## v0.1.4-test.52 — 2026-12-07

### Fixed

- **WSJT-X for WS Skim now starts when WS Skim's slice is A.**  After a Flex
  restart with no slices open, WS Skim's own panadapter gets slice A instead
  of the usual B, and WSJT-X for WS Skim never started.  WS Skim now points
  WSJT-X for WS Skim at whatever slice its panadapter got (A on port 4532,
  B on port 4533) and starts it, and moves it back when the letter changes
  again.  If the helpers for that slice are not running, or WSJT-X for WS
  Skim is still open on the old slice, the Flex window says what to do.
- **Clearer transmit note when WS Skim's slice is the only slice.**  It now
  says there is no other slice to give transmit back to, instead of "the
  slice that had it before is gone".

### Changed

- Documentation updates for the reorganised source tree: the README and
  the feature list now have a "Do I need WS Hub?" section on when to run
  WS Hub alongside WS Skim, and FEATURES.md is organised by operator goals.
- The source is reorganised into packages (receivers, signal processing,
  decoders, WSJT-X links, outputs and GUI windows), and large files are
  split into smaller modules.  Nothing an operator sees changes.

## v0.1.4-test.51 — 2026-12-07

### Added

- **Clicking a Fast Graph marker opens the existing Analysis Window.**  A decoded
  ping opens its saved recording, the same one the Roster uses; any other
  detection opens the 15 seconds of MSK144 signal around it.
- **Tone Detection, Sync Detection and the Sync Candidate Map show MSK144 data
  while it runs alongside FT8 and FT4.**
- **The Roster has an MSK144 check box when MSK144 runs alongside.**

### Fixed

- The Fast Graph, Tone Detection and Sync Detection windows stay open in FT8 or
  FT4 with MSK144 alongside.  If they were saved as closed by the earlier bug,
  open the Fast Graph once from the View menu and it remembers from then on.
- The band line shows the band by name ("6 m · FT8 + FT4"), not a dial frequency.
- The Fast Graph legend appears once, on the current pane only.
- Detection markers are thin, light and see-through with no dark outline: a
  translucent disc for a decode, an open ring when jt9 found nothing, an open
  square while jt9 is still running.  Shape, not colour, tells them apart.

## v0.1.4-test.50 — 2026-12-07

### Added

- **The Fast Graph shows MSK144 detections when MSK144 runs alongside FT8/FT4.**
  A disc for a decode, an open ring when jt9 found nothing, an open square while
  jt9 is running; dashed lines mark the edges of the slice the detector listens
  to, with a legend on each pane.
- **A `[msk144]` log line every minute** (detections, jt9 launches, decodes,
  dropped audio); the status bar shows detections per minute.

### Fixed

- Starting the MSK144 detector, or changing band, no longer drops about a second
  of audio: the detector is made ready beforehand and its queue holds 20 seconds
  of IQ.
- The detector uses about a third of the CPU it did, by processing audio in
  larger batches (figure from the release notes; no measurement is kept in the
  repository).
- A display test that sometimes crashed the Python 3.12 CI runner (exit 139) no
  longer opens a window or pumps the event loop.

## v0.1.4-test.49 — 2026-12-07

### Changed

- **The FT8 / FT4 frequency WS Skim's slice sits on now comes from WSJT-X for
  WS Skim's own frequency list: the line marked "Pref".**  In WSJT-X for WS
  Skim, Settings > Frequencies lists every frequency with its mode and a
  "Pref" (preferred) checkbox.  For the mode WS Skim is decoding on the band
  you are on, WS Skim's slice (and so WSJT-X, which follows it) goes to the
  line of that exact mode that has Pref ticked; lines set for "ALL" modes are
  never used.  If two are ticked, the one nearest the dial you used last wins;
  if none is, it uses the dial you used last, or the standard one, as before.
  WS Skim looks at the list when it starts and whenever it changes, and never
  changes it.  (Jeff's list has FT8 7.074 ticked, and a 7.052 "ALL" line
  ticked as well; if you do not want WSJT-X itself to prefer 7.052, untick
  that one.)

- **WS Skim's slice goes back when WSJT-X for WS Skim moves it.**  After a
  restart WSJT-X applied its own list and jumped to 7.052 MHz, dragging the
  slice with it.  Now, when WSJT-X reports a dial more than about 500 Hz from
  where the slice belongs, WS Skim tunes its own slice back (and WSJT-X
  follows), and does it once more 1.5 seconds after WSJT-X starts.  It leaves
  things alone while a click-to-work hold is in force, while Enable Tx is on,
  and while WSJT-X is transmitting; it never tunes more than once a second,
  and after three tries in a row that do not bring WSJT-X back it stops and
  writes a warning to the log.  So a manual change of WSJT-X for WS Skim's
  dial of more than 500 Hz is put back (up to those three tries): use
  click-to-work, or change the Pref line, to move it.

- **The receive-level setting starts from the slice's own level and takes
  smaller steps.**  It now begins at the level the slice already has (not
  always 20), assumes about 1 dB per level point, moves at most 10 points at a
  time and learns the slope from what it reads.  If it cannot measure, it
  keeps the level the slice had instead of forcing 20.  (On 40 m, level 20 read
  1.1 dB and 39 read about 20 dB.)

### Fixed

- **WS Skim no longer pulls WSJT-X for WS Skim off MSK144 (or any mode but
  FT8 and FT4) to put the slice back on the FT8 dial.**  The home dial and
  the re-park follow the mode WSJT-X itself reports: FT8 or FT4 go to that
  mode's Pref frequency; MSK144, JT65 and the rest are left where they are.
  (On Dec 7, 2026, with test.48, switching WSJT-X to MSK144 on 6 m at
  50.320 MHz still showed Skim's FT8 home of 50.313; test.49 would have
  tuned the slice back.)

- **The receive-level setting no longer gives up with "no audio" when the
  radio transmits during a measurement.**  On Dec 7, 2026 the second reading
  was lost, and the level fell back to 20, because the slice's audio is
  digitally silent while the radio transmits and a transmission fell inside
  the 16-second capture.  Silent stretches are now left out of the reading, a
  capture that overlaps a transmission is repeated after it ends, a stalled
  capture is retried, and if the audio is lost after a step the level that the
  last reading pointed to is kept.

## v0.1.4-test.48 — 2026-12-06

### Changed

- **WS Skim now sets up the receive level of its own Flex slice for WSJT-X
  the way FlexRadio users do for FT8: AGC off, and the level adjusted until
  WSJT-X's input meter reads about 20 dB on the noise.**  With a high AGC-T
  the radio's AGC keeps working on a busy band, and WSJT-X for WS Skim read
  every station about 7-9 dB weaker than WS Skim and missed most weak ones.
  When WS Skim makes its slice, and on every band change, it turns the
  slice's AGC off, listens to the slice's audio (the same audio WSJT-X gets)
  and moves the level until the quiet moments between FT8 periods read 20 dB
  on WSJT-X's meter (within 3 dB).  It then checks the busy part: if
  strong signals come within about 3 dB of clipping it lowers the level a
  little.  Both readings are written to the log.  It takes about a minute;
  the WSJT-X line in the Flex window says "Setting the receive level for
  WSJT-X…" meanwhile and then shows the result.  If there is no audio to
  listen to or the level cannot be brought in range, the slice stays AGC off
  at level 20.  Only WS Skim's own slice is changed, never yours.  The log
  now records each slice's AGC, filter, DAX channel and audio level at
  start-up, and every change on WS Skim's slice, and WS Skim's slice before
  and after the receive level is set.

### Fixed

- **WS Skim's slice, and the WSJT-X that follows it, now stay on the FT8
  frequency after a restart or a band or mode change.**  On 40 m with both FT8
  and FT4, WS Skim centres its panadapter between the two (7.0624 MHz) so that
  the centre marker sits off both.  The slice was parked on that centre too,
  so after a restart WSJT-X for WS Skim ended up on 7.062 instead of 7.074
  unless a double-click had moved it.  Now the panadapter stays where it fits
  and the slice sits on the dial of the mode WS Skim is decoding: the one you
  last used for that mode on that band, else the standard one (7.074 on 40 m,
  14.074 on 20 m, 50.313 on 6 m, also with MSK144 alongside).  It goes there at
  start-up, on every band or mode change, and after a double-clicked contact is
  logged (WSJT-X for WS Skim then also goes back to the mode WS Skim is
  decoding if the contact had switched it).  Only WS Skim's own slice is ever
  tuned.  The log shows the panadapter centre, the slice, any double-click hold
  and the dial WSJT-X for WS Skim reports.

## v0.1.4-test.47 — 2026-12-06

### Fixed

- **Double-clicking a roster station now puts its call in WSJT-X's DX Call
  straight away.**  Before, WS Skim only passed the call on after WSJT-X had
  decoded that station itself, so a weak station that WSJT-X did not decode
  left DX Call empty.  Now the double-click fills DX Call (and DX Grid when
  the roster knows the grid), sets the receive offset and the mode, and asks
  WSJT-X to generate its standard messages for that call.  Enable Tx is never
  touched.  The roster says "DX Call set to X; calling it when WSJT-X hears
  its CQ".  When WSJT-X later decodes that station's CQ (or QRZ), WS Skim then
  sends the reply that starts the contact, the same as a double-click in
  WSJT-X.  Other messages from that station (a report, RR73) are no longer
  answered, because WSJT-X ignores a reply to anything but a CQ; WS Skim keeps
  waiting for its CQ instead of giving up.  This works for WSJT-X for WS Skim
  and for your own WSJT-X.  WSJT-X for WS Skim now refuses a double-click
  while its Enable Tx is on or it is transmitting, so a click cannot change the
  call in the middle of a contact.  Every step is written to the log.

- **The roster no longer fails now and then with "dictionary changed size
  during iteration".**  Decodes arriving while the page was reading the
  station table could make a refresh fail; the table is now locked while it
  is changed or read.

## v0.1.4-test.46 — 2026-12-05

### Fixed

- **Roster double-clicks no longer get lost.**  The roster page redrew its
  whole table every second, and a click that was pressed before a redraw
  and released after it was thrown away by the browser, so a double-click
  often did nothing.  Now the page acts on the mouse press itself, remembers
  the station by call and not by table row, and updates rows in place
  instead of rebuilding them.  In a test with real mouse presses, 60 of 60
  double-clicks reached WS Skim (before: about 35 of 60).

- **Every double-click result is now shown and logged.**  Before, some of
  the reasons for refusing a double-click on the Flex own-panadapter path
  (not FT8 or FT4, WSJT-X for WS Skim not set up or not running, wrong slice,
  station outside the panadapter) appeared on the roster but never in the
  log, and an unexpected error showed nothing useful.  Now WS Skim logs each
  double-click when it arrives and once more with what it did or why it
  refused, and an unexpected error is logged in full and tells you in plain
  words that nothing was changed.  The roster's live feed also closes and
  reconnects if it breaks, instead of silently stopping, and says so in the
  log.

## v0.1.4-test.45 — 2026-12-05

### Added

- **MSK144 alongside FT8/FT4 from one 96 kHz receiver (6 m and 2 m).**
  Before, turning MSK144 on turned FT8 and FT4 off and pulled the
  receiver back to 48 kHz.  The new Mode menu entry "MSK144 alongside
  FT8/FT4" (on by default) keeps FT8/FT4 on the whole 96 kHz and gives
  MSK144 its own 48 kHz slice centred on its calling frequency, decoded
  beside them.  MSK144 searches only its own segment, about ±22 kHz.
  The slice is a frequency shift, a 95-tap anti-alias low-pass (flat to
  21.5 kHz, at least 90 dB down from 26.5 kHz) and a decimate by 2, with
  no seams between blocks.  The receiver centre is picked so that MSK144
  and every enabled FT8/FT4 frequency fit.  On 6 m that is about 50.281
  MHz, which holds MSK144 50.260, FT8 50.313 and FT4 50.318.  MSK144
  decodes go to the Roster, Band Activity, WSJT-X and PSKReporter on
  their true frequency, and the status bar adds "MSK144 n/min".  It runs
  on the Flex with "WS Skim makes its own panadapter" ticked (the centre
  follows the rate the radio actually grants) and on SDRplay radios
  through SDRconnect.  On a 48 kHz receiver, or on a band without
  MSK144, FT8/FT4 carry on alone and the status bar says why in words.
  The MSK144 heatmap, sync detection and fast graph windows do not show
  the alongside decoder yet.  On 2 m, FT4 144.170 sits at the top edge
  of the MSK144 slice, so MSK144 may now and then try an FT4 signal (it
  does not decode, so nothing is reported).  MSK144 picked on its own
  still runs at 48 kHz, as before.

## v0.1.4-test.44 — 2026-12-05

### Added

- **Every receiver stays selectable on every band, and each one goes
  back to where you left it.**  Before, the band you were on greyed
  out receivers that could not tune it, so Flex Radio vanished from
  the File menu on 2 m and 1¼ m.  Now the menu never greys a receiver.
  Each name says what it covers in the current Mode, for example
  "Flex Radio (HF, 6 m)", "KiwiSDR (HF)" or "USRP B210 (6 m and up)",
  and the text follows the Mode menu.  Picking a receiver fills the Band
  pulldown with only the bands it can reach and returns to the band you
  last used with it (remembered per receiver and per Mode; a receiver you
  have not used yet stays on your current band if it reaches it, else
  its first band).  The KiwiSDR keeps its channel frequencies as before.
  If a Mode change leaves the receiver without your band (for example
  Flex Radio on 20 m switched to MSK144), WS Skim moves to a band it can
  reach and says so in the status line, in words.

## v0.1.4-test.43 — 2026-12-04

### Fixed

- **The roster's yellow unconfirmed badge now says what is unconfirmed**,
  in lower case: grid, state, dxcc.  A needed (never worked) badge is
  in upper case: GRID, STATE, DXCC.  The two differ without relying on
  colour.  Hover still gives the full sentence.

- **The bottom Band Activity waterfall had no description line under
  it.**  Each pane's band and status line sat at the top of its box,
  so it looked like the caption of the waterfall above, and the last
  waterfall had nothing beneath it.  The line now sits under its own
  waterfall, including the last.

## v0.1.4-test.42 — 2026-12-03

### Added

- **The KiwiSDR window lists each of the Kiwi's channels by number
  (0–7)** and shows when another user holds one.  A channel in use by
  the Kiwi's own web page or another program is shown with its
  frequency and mode (for example channel 0 at 7.074 MHz USB FT8, no
  identity), not as a free 80 m slot.  Only the remaining free
  channels can be turned on.

### Fixed

- **The roster window can stay on "no decodes yet…" even while Skim is
  decoding.**  The page only listened for large live updates over
  EventSource; the connection could show as live while the table never
  filled.  It now also reads the same snapshot over a normal request,
  once a second, so the calls appear.

## v0.1.4-test.41 — 2026-12-03

### Added

- **The KiwiSDR window has an AGC checkbox**, off by default, and a
  fixed manual gain used when AGC is off.  Both are remembered and
  applied to every running slot without reconnecting.

### Fixed

- **KiwiSDR band noise no longer drops when a strong FT8 or FT4
  signal appears.**  Skim had been turning the Kiwi's AGC on, which
  pulled the gain — and the noise floor — down around loud signals.
  Each slot now uses a fixed gain unless you tick AGC.

## v0.1.4-test.40 — 2026-12-03

### Added

- **A Noise slider on the Band Activity window** sets how dark the
  band noise is drawn, from nearly white to a dark blue-grey, and
  applies to every pane.  The setting is remembered.  The default is
  a pale blue-grey, lighter than before.

### Fixed

- **KiwiSDR waterfalls no longer break into horizontal streaks** when
  you resize the window.  Each time row was drawn with nearest-neighbour
  scaling, so it became a thick band as the pane grew and rows were
  skipped as it shrank.  The picture is now averaged when shrinking and
  interpolated when stretching, at every pane size.

## v0.1.4-test.39 — 2026-12-03

### Fixed

- **KiwiSDR panes added after start-up now fill with noise and signals.**
  A pane made for a band you tick later held a waterfall that was never
  switched on, so only the first band ever drew anything.  Every pane is now
  switched on with the Waterfall tick, and the band noise draws as a clear
  mid-tone blue-grey with weak signals darker and strong ones navy.

- **Bands ticked in the KiwiSDR window no longer decode as noise.**  The
  decoder loop and the window could both build the decoder for a band you had
  just ticked; the two shared that band's samples and neither could decode
  (17 m and 10 m showed nothing while 15 m and 12 m worked).  Starting and
  stopping bands now happens one at a time.

## v0.1.4-test.38 — 2026-12-03

### Fixed

- **Every KiwiSDR slot now connects, not just one.**  Slots started
  together were given the same connection number, and the Kiwi quietly
  served only the first; the others sat at "connecting" with no error and no
  signal.  Each slot now has its own number.  A slot the Kiwi still does not
  answer is retried, then reports "Kiwi full (N of M in use)" when the Kiwi's
  own count says it is full, or that the Kiwi did not answer.

- **KiwiSDR waterfalls show the band noise.**  The noise was drawn at the
  white end of the colour scale, so the waterfall looked empty even while
  decoding.  Noise now shows as a pale blue-grey and signals stand out.

- **Waterfall time ticks are every 15 s**, on :00, :15, :30 and :45, so each
  tick is the start of an FT8 period.

- **The KiwiSDR window only lets you turn on as many slots as the Kiwi has
  free.**  It reads the Kiwi's status every few seconds, counts the browser
  tabs and other programs using it, and says how many channels are in use and
  free.  Slots you cannot turn on are greyed with a tooltip that explains why.

- **Dragging a KiwiSDR waterfall in Band Activity retunes its slot,** and the
  centre frequency in the KiwiSDR window follows, and the other way round.
  Each slot always shows the Kiwi's full 12 kHz; the wheel zooms the view only.

- **KiwiSDR slots are centred on the band's FT8 and FT4 sub-bands.**  Where
  both fit in 12 kHz (80, 30, 20, 17 and 12 m) the slot sits between them;
  on 40, 15 and 10 m, where FT4 is too far from FT8, it sits on FT8.  The
  centres are 3.5756, 7.0756, 10.1396, 14.0786, 18.1036, 21.0756, 24.9186 and
  28.0756 MHz.  Plain FT8 dials saved by an earlier version move to these
  once; type any other centre, or pick a plain FT8 or FT4 dial, to keep it.

## v0.1.4-test.37 — 2026-12-03

### Fixed

- **KiwiSDR now tunes to the right frequency.**  WS Skim told the Kiwi
  “7.074” when it wants kilohertz (“7074”), so every slot sat near 7 kHz,
  below the shortwave bands.  The 40 m pane showed only noise, and 30 m and
  20 m showed nothing.  Slots now tune to their real frequency.

- **KiwiSDR decodes no longer show phantom stations 12 kHz away.**  The
  Kiwi's 12 kHz stream is stretched to 48 kHz for the decoder, which left
  copies of every signal 12 kHz either side.  Those copies were decoded as
  stations on the wrong frequency.  They are now filtered out.

## v0.1.4-test.36 — 2026-12-02

### Changed

- **The window title shows the full release.**  An installed copy says
  “WS Skim v0.1.4-test.35” (or whichever release you installed), not
  just “v0.1.4”.  Help → About, the version on the status panel, the
  startup log line, and the update dialogs use the same text.

### Fixed

- **KiwiSDR Band Activity no longer looks over-saturated.**  Each Kiwi
  slot is about 12 kHz wide, but the decoder runs at 48 kHz, so the
  waterfall had empty skirts on either side of the real passband.  The
  colour scale was reading those skirts as the noise floor, which made
  the FT8 area look blown out.  The view now shows only the 12 kHz
  each slot actually receives, the same width the Kiwi's own waterfall
  uses.

## v0.1.4-test.35 — 2026-12-02

### Added

- **One WS Skim at a time.**  If you start WS Skim while a copy is already
  open, the existing window comes to the front and the new copy exits.
  On some desktops the open window may only show as ready, and that is
  left as-is.  If the open copy cannot be reached, a short message says
  so.  Updating still restarts WS Skim after the old copy has closed.
  The router is unchanged.

## v0.1.4-test.34 — 2026-12-02

### Fixed

- **SDRconnect's no-window program stays running after WS Skim starts it.**
  That program waits for a key press (it prints “[Press CTRL+C to exit]”).
  WS Skim was closing its input, so it treated that as the key and quit
  after a second or two, and then was started again.  The input is now
  kept open, including after WS Skim itself exits.  If the no-window
  program still exits within a few seconds, WS Skim opens the normal
  SDRconnect window once and says so, instead of starting it over and
  over.

## v0.1.4-test.33 — 2026-12-01

### Changed

- **SDRconnect auto-start when the RSPduo is selected.**  If SDRconnect
  is not already answering, WS Skim starts it — the headless WebSocket
  program when it is installed, otherwise the normal window.  The
  SDRplay window has a "Start SDRconnect if it isn't running" tick box,
  on by default.  A copy that is already running is used as-is, and
  SDRconnect is never stopped when WS Skim closes or you switch source.
  The status line says "Starting SDRconnect…" or, if the program isn't
  installed, "SDRconnect not found – install it from SDRplay".

## v0.1.4-test.32 — 2026-12-01

### Added

- **KiwiSDR as a receiver.**  File → KiwiSDR (or View → KiwiSDR) talks to
  a KiwiSDR over the network, the same way kiwiclient does, without the
  KiwiSDR web page.  The default host is kiwisdr.local, port 8073.  The
  KiwiSDR window shows one row per receive slot (up to 8, or whatever
  the Kiwi reports).  Each row has an enable box, a band and mode
  picker that fills the standard FT8 or FT4 dial, and an editable
  frequency.  Changes take effect immediately and are saved.  If the
  Kiwi has no free channel, that row says so.  Each slot is about
  12 kHz wide; a stock Kiwi covers 0–30 MHz only.  Click-to-work still
  uses your transceiver through hamlib, not these slots.  Every slot
  you enable is decoded at the same time, and Band Activity shows one
  pane per slot, labelled with its band.  Optional user and time-limit
  passwords are in that window; they are never written to the log.

## v0.1.4-test.31 — 2026-11-30

### Changed

- **Colour legends follow the Mode menu.**  The Band Activity colour
  key and sub-band shading, and the roster mode filters, show only the
  modes currently ticked (FT8, FT4, MSK144, Q65, JT65, JT4).  They
  update as soon as you change the menu.  Markers already drawn for a
  mode you later turn off stay until they age out of the history.

### Fixed

- **Roster click-to-work feedback.**  A refused click (Enable Tx is on,
  the radio is transmitting, WSJT-X has not been heard, or the station
  is on another band) now stays visible on the roster status line, is
  written to the log, and no longer depends on the Transceiver and
  WSJT-X window being open.  A single click says "Double-click to work
  …" instead of doing nothing quietly.

## v0.1.4-test.30 — 2026-11-30

### Added

- **Same-band click-to-work through your existing radio and WSJT-X.**
  Double-click a station in the roster and, when that station is on the
  same band as your radio, WS Skim retunes the radio through the hamlib
  server your WSJT-X already uses, then hands the station to that
  WSJT-X.  Once WSJT-X decodes it, the station is selected so you can
  enable TX.  The click is refused while Enable Tx is on or the radio is
  transmitting, and refused for a station on another band.  Settings
  live in View → Transceiver and WSJT-X (host and port, default
  localhost and 4532; which WSJT-X to use).

- **Radio mode for digital contacts.**  If the radio is in SSB or CW,
  the same click first switches it to the mode you pick in that window
  (PKTUSB / DATA-USB by default, or USB, or leave unchanged).  An
  already-data mode is left alone.  After the contact is logged in
  WSJT-X, or you cancel, or there is no transmit for a chosen number of
  minutes, the earlier mode, filter and frequency are put back — but
  only if the radio is still where WS Skim left it, and never while it
  is transmitting.

- **Wideband stream description.**  Every receiver is treated as a
  stream with a centre, a bandwidth, and whether WS Skim follows the
  radio or sets the frequency itself.  Click-to-work uses that, not a
  Flex panadapter, to decide whether a station is in view.

- **Q65, JT65 and JT4 counts on the status page.**  When one of those modes
  is ticked, a compact Q65 / JT65 / JT4 row shows how many signals were
  found and how many decoded in the last period, for example
  ``Q65-60A 1/4 · JT4F 0/2``.  Hover the row for the running totals since
  you ticked the mode.  The row is hidden when none of those modes are on.

### Changed

- **"WS Skim makes its own panadapter" is now Experimental** in the
  Flex Radio window, and still off by default.  The code that creates a
  pan, sets its centre and sets the DAX IQ rate is unchanged.  Normal
  click-to-work no longer needs it.

## v0.1.4-test.29 — 2026-11-28

### Added

- **JT4 in the Mode menu.**  Mode → JT4 turns on JT4 detection for 60 s
  periods, next to Q65 and JT65, with a JT4 submode menu for A to G.  Pick
  the letter that matches the tone spacing you use; until you pick one, the
  letter follows the band (A below 2 GHz, C from 2 GHz, D from 3 GHz, F from
  5 GHz, which covers 5.7 and 10 GHz, G from 20 GHz), and once you pick one it stays.  WS Skim
  finds JT4 by its sync pattern, which is carried in the low bit of each tone
  number, so it needs its own detector rather than the Q65 and JT65 ones.
  Candidates go to the same averaging decoder, so a signal too weak for one
  period can still decode from several.  Decodes appear in the decode lists,
  Band Activity, the log and the WSJT-X UDP output (mode character ``$``).
  Detection of a JT4A signal is about 50 % at -27 dB and 100 % at -25 dB (SNR
  in 2500 Hz), with under one false candidate per period; a period takes
  about 1.5 s of CPU at 48 kHz.

## v0.1.4-test.28 — 2026-11-28

### Added

- **A test switch for the new MSK144 decoder pipeline.**  Diagnostics →
  "Test the new MSK144 decoder pipeline" lets the new pipeline find and
  decode pings for the session (it resets to off at every start, and the
  current decoder stays the default).  Diagnostics → "Compare decoder
  pipelines on recordings…" decodes your saved captures with both decoders
  and shows PASS or FAIL, or sums up the live sessions run each way.  The
  steps are in docs/block-ab-bake-in.md.

- **Linux recordings live in your home folder.**  Captures, decode
  recordings, analysis files, state snapshots and screenshots are
  saved in ``~/WS-Skim/recordings`` (File → Captures → Browse Captures
  Folder opens the captures folder there).  They are no longer written
  into the program folder, so updating or removing WS Skim leaves them
  alone.  On first start, any older recordings still in the program
  folder are moved to the new place (or copied, if they cannot be
  moved), the status bar says where they are, and a saved simulation
  path that pointed at the old folder is updated.  Windows still
  saves recordings in the ``MSK144`` folder next to the program.

- **The main status window matches the WS Hub launcher look.**  Light
  grey page, the same typeface and a 16 point bold title, with status
  colours taken from the Hub window.  Ctrl + and Ctrl − still zoom the
  text (including the new title size).

- **The main status window zooms and resizes.**  Ctrl + and Ctrl −
  make the status text larger or smaller (Ctrl 0 returns it to the
  usual size).  The same commands are under View → Zoom In, Zoom Out
  and Reset Zoom, and the size is remembered.  The window itself can
  be dragged larger or smaller; long lines wrap, and the page scrolls
  when the window is smaller than the text.

- **WSJT-X for WS Skim starts and stops with WS Skim.**  Once WS
  Skim's own panadapter is up, WS Skim starts WSJT-X for WS Skim (with
  Enable Tx off) and leaves it running; make it small or minimise it.
  Double-click a station in the roster and it comes back up for the
  contact.  It is closed when WS Skim stops or the panadapter box is
  unticked; your other WSJT-X copies are never started or closed.  If
  you close it, it starts again on your next double-click.  Turn this
  off with **Start WSJT-X for WS Skim with WS Skim** in View → Flex
  Radio.

### Changed

- **Developer scripts all live under** ``tools/dev/``.  Analysis and
  measurement scripts that were at the top of ``tools/`` have moved
  there.  The Windows B210 and UHD install helpers now live under
  ``scripts/windows/`` with the other operator install scripts.

- **Research experiments moved out of the top level.**  The remaining
  measurement and trial folders now live under
  ``tools/dev/experiments/`` and are not included in the installers.
  See the short README there.

- **The GPU matched-filter detector is part of the program.**  The
  library used for MSK144 detection now lives in ``ws_skim/gpu_tfmf/``
  instead of ``experiments/``.  Installers no longer ship the
  ``experiments/`` folder.

- **Python 3.12 is the newest WS Skim will use.**  It needs Python 3.10,
  3.11 or 3.12 (`requires-python` in pyproject.toml is the one source
  of truth; the installers read it, and a check keeps CI in sync).
  The Linux installer looks for those in that order (3.12 first) and
  stops if the computer only has a newer one, with a note on installing
  Python 3.12 from the distribution (or uv, or the deadsnakes package
  on Ubuntu).  The Windows installer uses 3.12, 3.11 or 3.10, and still
  offers to install Python 3.12 if none of those is present.  The cap
  is 3.12 because WS Skim must stay on NumPy 1.26.4 (for UHD), which has
  official wheels only through 3.12 — on 3.13 the install has no
  official wheel and a source build is unreliable.  Python 3.14 was
  already refused on Linux: that NumPy silently overwrote audio.
  CI now tests every supported version (3.10, 3.11 and 3.12) and checks
  that 3.13 is refused.

- Errors that were previously swallowed with no log entry are now
  written to the debug log (or as a warning when a source, reporter,
  or decode is at risk).  See docs/dev/linux.md for turning on debug
  logging.

- Ruff now runs as a CI Lint job (unused imports, unused variables,
  and a few related checks) so those issues cannot grow unnoticed. It
  covers the whole program, including the signal-processing and
  decoder-pipeline code.

- **Under the hood: the signal processing is split into stages.**  The
  per-chunk receive processing (blanker, IQ buffer, channels, detection,
  waterfall) is now six separate, separately tested steps instead of one
  2,300-line routine. A test checks that the output is bit-for-bit
  unchanged. This is groundwork for the new decoder pipeline, and you
  shouldn't see any difference.

### Fixed

- **The band map draws country outlines on a fresh install.**  It now
  ships a public-domain world outline (Natural Earth 1:110m countries),
  so you no longer need GridTracker or a local copy of ``shapes.json``.
  If you have GridTracker installed, or drop a copy of ``shapes.json``
  into the data folder, that more detailed (state and province) map is
  still used.

- **New decoder pipeline: three fixes ahead of its live test.**  It no
  longer runs an MSK144 search while WS Skim is in FT8 or FT4 mode, it
  stops cleanly when the sample rate changes (the old one used to keep
  running in the background), and its waterfall now reads the same level
  as the one on screen (it was about 1.8 dB high).  None of this affects
  the current decoder, which is still the default.

### Removed

- **Leftover clutter is no longer in the tree.**  The empty ``decoded.txt``,
  two old class-diagram SVGs at the top of the repo, a generated FFTW
  wisdom file under ``MSK144/``, and the unused LibreOffice workbook
  ``tests/corpus/index.ods`` are gone (the CSV next to it is unchanged).
  The 2.2 MB GridTracker map file ``ws_skim/data/shapes.json`` is also
  no longer tracked — it was already listed as not for redistribution,
  but it was still inside the installers.  If you already have a clone,
  updating will remove that file from your copy.  Country outlines now
  come from a public-domain file shipped with WS Skim (see Fixed).

- **Unused documentation figures are no longer tracked.**  The corpus
  galleries under ``docs/figures/*_corpus/`` and ``*_single/``, and
  unused screenshots that no document or tool names, are out of the
  tree (about 36 MB, 228 files).  The fourteen figures still named by
  ``docs/briefing.md``, the slide script, or the analysis tools stay.
  If you already have a clone, updating will delete the untracked
  images from your folder.  They remain in git history; the list and
  a restore command are in ``docs/figures/UNTRACKED.txt``.

### Deprecated

- The old `MAP144_*` developer environment-variable names still work as
  a fallback, but they will be removed in the first release after
  1 March 2027, or in v0.2.0, whichever comes first.  Use the
  `WS_SKIM_*` names.  See docs/dev/env.md.

## v0.1.4-test.27 — 2026-11-23

### Added

- **Flex: work a station from the roster (WSJT-X for WS Skim).**  A new
  **Set up WSJT-X** button in View → Flex Radio makes a separate WSJT-X,
  "WSJT-X for WS Skim", that runs on WS Skim's own slice (through the
  nCAT and nDAX helpers for that slice), plus a launcher for it.  Your
  other WSJT-X copies are not changed.  With it running, double-click a
  station in the roster: WS Skim tunes its slice to the station and,
  when that WSJT-X decodes it, tells it to call.  After each
  transmission from that WSJT-X, WS Skim gives transmit back to the
  slice that had it before (your slice), and warns if it cannot.  It
  never keys the radio.  Linux for now.  See
  docs/flexradio-setup.md.

## v0.1.4-test.26 — 2026-11-23

### Fixed

- **RR73 was read as a grid.**  A sign-off like "K1ABC W9XYZ RR73"
  made the roster treat RR73 as the station's grid (it has a grid's
  shape) and show the station as a needed grid.  Only a whole word that
  is a grid counts now, and RR73, RRR and 73 never do.

## v0.1.4-test.25 — 2026-11-22

### Added

- **Flex: WS Skim can make its own panadapter.**  Tick **WS Skim makes
  its own panadapter** in View → Flex Radio.  WS Skim opens a pan of its
  own (with a muted slice) on the radio, keeps it on the band from the
  Band pulldown with FT8 and FT4 inside (40 m: 7.074 and 7.0475, centre
  between them), and receives it on a free DAX IQ channel (2–4) at
  96 kHz, 48 kHz while MSK144 is on.  If someone drags that pan away,
  WS Skim moves it back.  It is removed when WS Skim stops, or at the
  next start if WS Skim was closed by a crash.  Your own pans, slices
  and DAX channel 1 are not touched; if the radio's band memory moves a
  DAX IQ channel off one of your pans while WS Skim's pan opens, WS
  Skim leaves your pan alone and tells you.  Unticked (the default), WS Skim
  follows your SmartSDR pan at 48 kHz as before.  See
  docs/flexradio-setup.md.

### Fixed

- **Flex: a bad status line could stop all radio replies.**  An error
  while reading one line from the radio ended WS Skim's reader, after
  which every command timed out.  The reader now skips the line and
  carries on.

## v0.1.4-test.24 — 2026-11-21

### Fixed

- **No second roster window after an upgrade or restart.**  A roster
  window left open reconnects by itself (and reloads to show the new
  version), so WS Skim now waits a few seconds at startup and opens a
  window only if none came back.  Closing the roster window unticks
  View → Roster, so WS Skim no longer reopens a window you closed.

## v0.1.4-test.23 — 2026-11-21

### Added

- **96 kHz per tuner for FT8/FT4.**  With Source → SDRplay (SDRconnect)
  and MSK144 off, each tuner now hands the decoders 96 kHz instead of
  48 kHz (Tuner 1 and Tuner 2 alike).  On 40 m with the band on FT8
  7.074 that also takes in FT4 at 7.0475, which is decoded and sent on
  WSJT-X UDP as `SKIM-RSP1-40m-FT4-48` when FT4 is ticked in the Mode
  menu.  Band Activity shows the wider span.  Turning MSK144 on goes
  back to 48 kHz by itself.  The Flex runs 96 kHz when WS Skim makes
  its own panadapter (above); the B210, Airspy, RTL-SDR, SDRangel and WAV
  sources stay at 48 kHz.  When WS Skim tunes
  the radio it keeps the tuner's centre (and its DC spur) outside the
  96 kHz band; if your SDRconnect has a tuner centred inside it, the
  status line says so.

- **Less CPU for FT8/FT4**: the MSK144 channelizer no longer runs when
  MSK144 is off.  FT8+FT4 at 96 kHz takes about 1.6× the CPU of 48 kHz
  before jt9; jt9's share grows with how busy the wider band is.

## v0.1.4-test.22 — 2026-11-21

### Added

- **RSPduo: two bands at once.**  With Source → SDRplay (SDRconnect), tick
  **Tuner 2** in the toolbar and pick its band: one WS Skim then decodes
  both RSPduo tuners, for example 40 m and 30 m FT8, with the same modes
  (Mode menu) on both.  Tuner 2 has its own pane in View → Band Activity
  (same time axis), its own row on the main window, and shares the Roster,
  PSKReporter and DX cluster.  WSJT-X UDP ids now name the tuner:
  `SKIM-RSP1-40m-FT8-74` and `SKIM-RSP2-30m-FT8-136` (test.21's
  `SKIM-RSP-…` ids change once to `SKIM-RSP1-…`).  An SDRconnect that WS
  Skim started switches the RSPduo to dual-tuner mode by itself; your own
  SDRconnect window is never switched, and the Tuner 2 row says when it is
  in single-tuner mode.  In dual-tuner mode, when WS Skim tunes the
  radio, it keeps each band within ±0.70 MHz of its tuner (the flat part
  of the RSPduo's 1.5 MHz IF filter); further out still decodes, with a
  note that signals are weaker there.  It never changes the sample rate
  in dual-tuner mode.  Each decoder still takes 48 kHz per tuner.

- **Two receivers in one process**: a lock keeps numba's parallel
  channelizer kernels from running on two threads at once (needed where
  numba has no OpenMP/TBB, e.g. some Windows installs), and
  `decodes.jsonl` / `launches.jsonl` writes are serialised; FT8/FT4 lines
  in `decodes.jsonl` carry `"rx": 1` or `2`.

### Fixed

- **The Receiver row said "waiting…" while the radio was streaming**
  unless the old Fast Graph window was open.  It now says "receiving" as
  soon as IQ arrives (the IQ data row has the rate).

- **FT8/FT4 started on the wrong band.**  With FT8 or FT4 saved as the
  mode, WS Skim started with the band pulldown showing your band (e.g. 40 m
  7.074) but decoding and tuning 160 m 1.840 until you picked a band again.
  The start-up step used the MSK144 list's position in the FT8 list.  An
  SDRplay radio was retuned to 1.74 MHz at start; it now stays on your band.

## v0.1.4-test.21 — 2026-11-21

### Added

- **Source → SDRplay (SDRconnect): SDRplay radios such as the RSPduo.**
  WS Skim gets the raw IQ from SDRplay's SDRconnect program over its
  WebSocket server.  If SDRconnect is not running, WS Skim starts it in the
  background (or with its window, or never — your choice), opens the
  radio and starts streaming; an SDRconnect you already run is just
  connected to.  WS Skim tunes the chosen RSPduo tuner (1 or 2) to the
  band you pick when the band is outside what the tuner is receiving, and
  mixes and decimates the 2 MHz (or other) stream to WS Skim's 48 kHz in
  about a tenth of one CPU core.  The new View → SDRplay (SDRconnect)
  window holds the settings (host, port, start mode, RSPduo mode, tuner,
  LNA state, antenna, whether WS Skim tunes) and shows the connection
  state, tuner frequency, rate and data gaps; when SDRconnect cannot be
  reached the status says what to do.  Reconnects by itself if
  SDRconnect restarts.  Setup is in docs/sdrplay-setup.md.

## v0.1.4-test.20 — 2026-11-20

Test.19 had no installers; this release has them and includes everything in it.

### Fixed

- A shutdown hang introduced with the new browser Roster.

## v0.1.4-test.19 — 2026-11-20

### Added

- **View → Roster is a WS Hub-style browser window.**  The Qt decode table
  is replaced by a local web page that opens in a Chrome or Edge app
  window (Firefox or your usual browser if those are not installed), with
  no URL or port to remember.  Ctrl +/- zoom works, the look is light
  mode, and there is one row per station (call plus grid).  Filters match
  WS Hub: Show (All, Needed, Needed and CQ, Needed and CQ or 73), max age,
  band checkboxes, plus FT8 / FT4 / MSK144 mode checkboxes, and a columns
  menu.  Badges explain why a station is needed (grid, state, DXCC, CQ
  zone, ITU zone, continent, call, or unconfirmed) or "us" when they are
  calling you; hover for the reason in words.  On All, stations you do
  not need are dimmed.  Worked-before data comes from a discovered
  WSJT-X ``wsjtx_log.adi`` (including wrig instance folders) or a log you
  choose on the page; LoTW confirmations are read from GridTracker's file
  when it is present.  The default checklist is new DXCC and new DXCC on
  band.  Decode rates on the status page still come from an in-memory
  list.  Click-to-work is not in this step.

## v0.1.4-test.18 — 2026-11-20

### Fixed

- **The Band Activity waterfall keeps its picture** when the window is moved,
  resized, minimised or hidden: rows are recorded whenever Waterfall is ticked,
  and changing History keeps what was already recorded instead of wiping it.

## v0.1.4-test.17 — 2026-11-20

### Added

- **Main window shows program status only; decodes move to View → Roster.**
  The main window is now a status page in the style of WS Hub's: receiver,
  band and modes, centre frequency, IQ data rate (against the rate
  expected), audio to WSJT-X, decodes per minute for each mode, filtered
  count, WSJT-X UDP, PSKReporter, DX cluster, last error, UTC and the
  version.  Each row has a dot (green working, amber check, red not
  working, grey off) and a tooltip.  The decode list that filled the main
  window moved to **View → Roster**.  The Roster opens on the first start
  and remembers whether it is open; the main window keeps its old position
  but starts at the new, smaller size.  The roster itself is now the
  Hub-style browser page described above (filters and badges included).

### Changed

- **MSK144 is offered on 6 m, 2 m and 1.25 m only.**  The Mode menu greys
  out MSK144 (with a tooltip saying why) on other bands, and 70 cm
  (432.360) is gone from the MSK144 band list.  Choosing MSK144 while on
  6 m or 2 m FT8 stays on that band (50.260 / 144.150).  An install saved
  in MSK144 on a band where it is no longer offered starts in FT8 + FT4.
  10 m (28.145) is not offered: it is not in WSJT-X's frequency list.

- **View → Waterfall is gone.**  Band Activity's waterfall replaces it.

## v0.1.4-test.16 — 2026-11-20

### Added

- **Band Activity replaces the FT8 Activity window.**  **View → Band
  Activity** shows the whole band for every mode: a waterfall of the
  radio's full span (frequency across the top, UTC time scrolling down,
  newest at the top) made from the real signal, so activity nothing
  decodes shows too.  Each FT8, FT4 and MSK144 decode is marked at its
  frequency and period in its mode's colour (legend at the top), and each
  mode's WSJT-X sub-band is lightly shaded.  Callsigns are no longer
  printed on the plot; hover over a mark for call, grid, SNR, mode, UTC
  time and frequency.  Two check boxes, **Waterfall** and **Detections**,
  show either layer or both, and are remembered, as is **History** (now in
  minutes; the old period count carries over, as does the window's place
  on screen).  Filtered decodes are never shown.  The waterfall costs no
  CPU while the window is hidden or Waterfall is off.  The FT8/FT4
  **Show** box moved to **Diagnostics → FT8 Sync Map**.

## v0.1.4-test.15 — 2026-11-20

### Added

- **False FT8/FT4 decodes are filtered out.**  jt9 still decodes at Deep
  (depth 3), but each period's decodes are checked before they are shown in
  the Activity window or sent to WS Hub, and the ones that cannot be real
  are dropped:
  - *ap* - a priori decodes that assume a QSO partner (jt9 now runs with no
    MyCall/DxCall, so it no longer forces noise into messages to its
    default K1ABC / W9XYZ; anything naming those calls is dropped too).
    CQ a priori decodes are kept.
  - *call* - a callsign not shaped like one, or a sender whose prefix is not
    allocated (checked against a bundled `cty.dat` country file by AD1C,
    see NOTICE; works offline).
  - *grid* - a grid far from the sender's country (larger allowance for big
    countries; /MM, Antarctica and US calls in KH6/KL7 etc. are handled).
  - *dup* - the same message twice in one period from overlapping jt9
    sections; the best SNR is kept.

  On 1 day of 40 m / 20 m decodes this drops 0.1% (126 of 126,666), all
  junk on inspection.  The status bar shows how many were filtered (hover
  for the breakdown), the log has one `filtered N: ap a, call c, grid g,
  dup d` line per period that had any, and the dropped decodes go to
  `rejected.jsonl` next to `decodes.jsonl` for review.

### Changed

- **`decodes.jsonl` no longer grows without limit.**  At 64 MB it is renamed
  `decodes.jsonl.1` (replacing the older one) and a new file starts;
  `rejected.jsonl` does the same at 4 MB.

## v0.1.4-test.14 — 2026-11-19

### Added

- **FT8 and FT4 at the same time.**  The **Mode** menu now has FT8 and FT4
  as separate check marks, and both can be on; MSK144 is still on its own
  (checking it turns FT8 and FT4 off).  Each mode keeps its own period
  clock (15 s / 7.5 s), its own jt9 run and its own WS Hub regions, so on
  20 m both 14.074 (`SKIM-FLEX-20m-FT8-74`) and 14.080
  (`SKIM-FLEX-20m-FT4-80`) are heard from the one receiver.  FT4 regions
  use the band's FT4 dial; an idle FT4 region closes after 1 minute.  The
  choice is remembered; an install that was on FT8 or FT4 comes up with
  both checked.  The status bar shows decodes per minute for each mode,
  and the Activity window had a **Show** box to pick which mode it (and the
  Sync Map) draws (now in the Sync Map; see Band Activity above).

## v0.1.4-test.13 — 2026-11-19

### Changed

- **FT8/FT4 regions are named by their kHz in the band, and WS Hub only
  hears regions that are decoding.**  Each jt9 region now starts on a whole
  kHz (7059, 7074, …) instead of a floating 7059.8 or 7062.6, so the dial
  WS Hub gets matches what operators announce.  Regions are labelled by
  that kHz within the band, "74" for 7074 kHz (also 14074; "313" for
  50313), in the FT8 Activity view and the Sync Map, instead of 1, 2, 3.
  **WS Hub sees new instance names:** every instance now ends in its kHz,
  the standard dial included, e.g. `SKIM-FLEX-40m-FT8-74` (was
  `SKIM-FLEX-40m-FT8`) and `SKIM-FLEX-40m-FT8-59` (was
  `SKIM-FLEX-40m-FT8-7060`).  WS Skim no longer announces every standard
  dial in the passband: a region shows up in WS Hub with its first decode
  and is closed after 8 periods with nothing decoded (2 minutes of FT8,
  1 minute of FT4, 2 minutes for MSK144), as well as on a band change.

## v0.1.4-test.12 — 2026-11-18

### Fixed

- **FT8 Activity time axis no longer zooms.**  A mouse-wheel zoom over the
  plot used to stretch time too, so the ticks bunched up on the left and the
  newest periods fell off screen.  Time is now locked to the History setting
  with the newest period at the right edge; the wheel and drag zoom
  frequency only.

## v0.1.4-test.11 — 2026-11-18

### Changed

- **FT8 jt9 sections follow where FT8 is actually being decoded.**  On a
  busy band the Costas search also scores RTTY, SSB and other digital
  traffic, which opened 10–14 jt9 sections on 40 m (7056–7099 kHz) and
  forced jt9 down to depth 2.  Candidates more than 500 Hz from any decode
  in the last 8 periods now need a very strong sync to open a section, a
  section holding a single weak candidate away from activity is dropped,
  and every 4 minutes two periods (both even and odd) search the whole
  band so new activity is still found; start-up and band changes search
  everything until two periods have decoded.  On 40 periods of real 40 m
  IQ replayed through jt9: 11.7 → 4.9 sections per period (3.4 between
  full scans), jt9 depth 3 on 33 of 40 periods instead of none, and 2129
  decodes instead of 1982.  The Sync Map status line counts the set-aside
  candidates.  `tools/dev/ft8_section_replay.py` reruns that comparison
  on saved periods.

### Fixed

- **FT8 periods around your own transmissions are timed right again.**
  While a Flex radio transmits, WS Skim throws away its IQ.  The sample
  clock used to stop with it, so after each transmission the IQ was glued
  onto the period before: the period before a transmission was searched
  ~14 s late, and the transmit period was "decoded" from the previous
  period's audio, 1 s early (DT about −1.0 s) — repeat spots of stations
  already reported, with the wrong time.  In FT8/FT4 the clock now keeps
  running over the discarded IQ (and over any IQ that never arrives, by
  arrival time), the period before a transmission is searched on time,
  and a period that is mostly transmit is skipped.

## v0.1.4-test.10 — 2026-11-18

### Changed

- **New FT8/FT4 Activity window; the Sync Map moves to Diagnostics.**
  View → FT8 Activity is now the window that opens in FT8 and FT4.  It is
  a sideways waterfall of who was heard: frequency runs up the side with
  the numbered ~3 kHz jt9 sections shaded in alternate bands, and UTC time
  runs along the bottom, one column per period, scrolling left as each
  period ends.  It shows 8 periods (2 minutes of FT8) by default; set
  *History* in the window to 2–40 periods, and it is remembered.  Each
  decoded station is a short tick in its period at its frequency,
  coloured by SNR (light blue = weak, red = strong, with an SNR colour
  bar).  Callsigns are not printed by default: hover over a tick for the
  call, SNR, DT, frequency and message, or tick *Show calls* to print them
  all.  *Show sync candidates* adds every sync hit as a faint grey mark.
  Your frequency zoom is kept from period to period.  The window is redrawn
  only when a period ends or its decodes arrive, and not at all while it
  is closed.  The FT8 Sync Map is unchanged and is now under
  Diagnostics → FT8 Sync Map, for checking the sync detector.

## v0.1.4-test.9 — 2026-11-17

### Changed

- **The Sync Map vertical axis is now DT, and mid-period noise is no longer marked as a candidate.**
  0 s is on time (the same DT as in the Decodes tab).  A faint line marks
  DT = 0, and a light band shows the preferred window (FT8: −0.5 to +1.0 s;
  FT4: −0.3 to +0.6 s).  Real signals almost all start in that window, so
  a peak outside it is kept only when it is clearly stronger than anything
  on time — a late station with a solid sync still shows up, but the
  scatter of mid-window noise bars is gone.

## v0.1.4-test.8 — 2026-11-17

### Added

- **View → Waterfall**, an optional classic scrolling spectrogram of the
  incoming IQ (newest at the top, frequency in MHz).  Off by default; the
  window's size, position and visibility are remembered.  It is a separate
  window from the Sync Map and works in MSK144, FT8, FT4, and simulation
  (WAV) mode.  It reuses the existing overlap-FFT and does no extra work
  while hidden.

### Changed

- **FT8 Sync Map marks sections, candidates, and decodes more clearly.**
  The ~3 kHz jt9 sections are outlined bands numbered across the top of the
  map.  Each sync candidate is a short horizontal bar as wide as the signal
  (~50 Hz in FT8), coloured by sync strength (white = weak, red = strong,
  with a Sync colour bar).  After decoding, each decoded station gets a
  ``CALL SNR`` label next to its bar; undecoded candidates stay unlabeled.
  Labels are a second, labels-only update and are cleared at the next period.

### Fixed

- **FT8 Sync Map no longer jumps: one map update per period, before decoding, with fixed axes.**
  A later decode for the same period updates only the Decodes table and the
  status line.  The Y axis is the mode's fixed DT window, and a manual zoom
  is kept until the frequency, mode, or extent changes.

- **Graph axis labels and tick numbers are larger** (12 pt labels, 11 pt ticks)
  on the Sync Map and the other WS Skim plots, with more room so the text is
  not clipped.

- **Desktop and taskbar icon.** The running window now uses the WS Skim
  icon in the GNOME dock, Alt-Tab, and the Windows taskbar, instead of a
  generic or Python icon.  Existing Linux installs pick this up after
  re-running Install (so the launcher gets ``StartupWMClass=ws-skim``).

### Docs

- **Bidirectional decode stream plan.**  A design note at
  ``docs/plan/decode-stream.md`` describes a web protocol (live
  WebSocket plus an HTTPS history API) for publishing and subscribing
  to real-time decodes, with timing and a comparison to DX cluster,
  RBN, and PSK Reporter.  The first public relay is a home Proxmox
  LXC published as ``live.wa1hco.net``.  Remote spots reappear to
  WS Hub as local WSJT-X UDP instances.

## v0.1.4-test.7 — 2026-11-15

### WSJT-X UDP / WS Hub

- **Decodes are exported the way a real WSJT-X instance would.**  Each
  (radio, band, mode, dial) gets its own id, for example
  ``SKIM-FLEX-2m-FT8`` or ``SKIM-B210-6m-FT8-50323``, with its own
  Heartbeat and Status.  The Decode mode field is the WSJT-X character
  (``~`` FT8, ``+`` FT4, ``&`` MSK144), and the audio offset is
  ``signal − dial`` so WS Hub can add them to get RF.  Close is sent
  when the program stops.  The default destination is the WS Hub
  multicast group ``224.0.0.73:2237`` (the Host field still accepts
  ``127.0.0.1``).  Instance ids are shown read-only in Reporting.

### FT8 decoding fixes

- **Linux: WS Skim no longer runs on Python 3.14.**  With the numpy version
  WS Skim uses, Python 3.14 silently overwrote audio before jt9 read it, so
  FT8 gave 0-2 decodes where the same radio data decodes ~50 stations.  The
  installer now uses Python 3.10-3.13 (3.12 preferred).  If the computer only
  has 3.14 it sets up a private Python 3.12 for WS Skim (no admin rights, no
  system change) and rebuilds the WS Skim environment on the next update.
  On such computers the USRP B210 needs UHD for that Python.

## v0.1.4-test.6 — 2026-11-12

### FT8 decoding fixes

- **The FT8 sub-band section follows the radio.**  If the band pulldown
  is on another band (e.g. still 6 m MSK144) the always-decoded section
  now uses the standard FT8/FT4 dial inside the tuned band (7.074 on 40 m).

## v0.1.4-test.5 — 2026-11-12

### FT8 decoding fixes

- **Static bursts no longer flood the Sync Map with candidates.**  Each
  time slice of the search spectrogram is now scaled to its own noise
  level, so a burst of static weighs like any other moment.  On synthetic
  data one burst went from ~170 false candidates per period to none, and
  weak signals are found as before (-22 dB), and better during static.

## v0.1.4-test.4 — 2026-11-12

### Added

- **The Band pulldown follows the Mode menu.**  In FT8 or FT4 mode it lists
  the WSJT-X FT8/FT4 dial frequencies from 160 m to 70 cm (only the bands the
  current radio can reach are selectable), and the choice is remembered per
  mode.  The decode list's offset column is measured from that dial.  With
  the Flex the radio's pan still sets the frequency.

### FT8 decoding fixes

- **Period timing follows the radio, not the CPU.**  The FT8/FT4 period
  start was stamped with the time the computer *processed* the samples.
  When processing fell behind the radio (the Flex queue holds up to ~10 s),
  every period was cut late by that backlog and jt9 saw the signals at the
  wrong time.  Flex packets are now stamped when they arrive and the period
  start uses that time.

- **The FT8 sub-band is always decoded.**  Besides the sections chosen from
  the Costas candidates, jt9 now always runs on the section that starts at
  the band's dial frequency (e.g. 7.074 MHz), so a busy sub-band is decoded
  even if stronger candidates elsewhere crowd it out.

- **Diagnostics.**  The log now shows, per period, the processing backlog,
  Flex queue depth, dropped/missed packets, where each jt9 section sits and
  the median DT of the decodes.  Diagnostics → Save FT8 period IQ keeps the
  last 10 minutes of periods in the output folder (`ft8_iq/`) for analysis.

- View → FT8 Sync Map is now the first entry in the View menu.

## v0.1.4-test.3 — 2026-11-12

### Added

- **FT8 / FT4 decoding.**  After each period's Costas search, jt9 decodes
  every ~2.8 kHz section of the band (audio 200-3200 Hz around each).  The
  decodes appear in the main decode list and the FT8 Sync Map's new
  Decodes tab, are written to `decodes.jsonl` (with the mode), and are
  sent to WSJT-X UDP, PSKReporter and the DX cluster with mode FT8/FT4 and
  their own frequency.  jt9 runs at depth 3, or 2 when more than 8 sections
  are busy so the period still finishes in time.

## v0.1.4-test.2 — 2026-11-12

### Added

- **Mode menu: MSK144 / FT8 / FT4.**  The choice is remembered.  In FT8 or
  FT4 mode the MSK144 detectors, sync search and decode do not run, the
  MSK144 panels are hidden, and the noise blanker defaults to Bypass (the
  blanker choice is saved separately for each mode).

- **FT8 Sync Map window** (View → FT8 Sync Map).  At the end of every UTC
  period the Costas sync search runs on the whole IQ band and the window
  shows the sync score by frequency and start time, jt9 sections outlined
  and numbered, each candidate as a bar coloured by sync strength, and a
  candidate table.  After decoding, callsign and SNR labels appear next
  to the bars that decoded.

- **Updates itself.**  About 15 s after it starts, an installed WS Skim asks
  GitHub for a newer release and offers **Update Now / Later / Skip This
  Version**.  Update Now downloads the installer for this OS, checks it
  against the release's `SHA256SUMS.txt`, closes WS Skim, installs over this
  copy and starts it again; settings and logs are kept.  **Help → Check for
  Updates** checks on demand.  A copy installed from a test release is
  offered test releases; one installed from a full release only full
  releases.  Installers now carry a `RELEASE` file naming their tag; copies
  without one (git checkouts, v0.1.4-test.1) never offer updates.

## v0.1.4-test.1 — 2026-11-12

### Added

- **FT8/FT4 wideband Costas search (first slice).**  `map144_app/costas_search.py`
  finds FT8 and FT4 sync across a whole IQ period (or a 12 kHz audio WAV) and
  groups the hits into ~3 kHz sections for jt9.  Synthetic tests and a
  developer scan tool (`tools/dev/costas_scan.py`); not yet used by the live
  decoder.

- **Installers.**  `WS-Skim-Setup.exe` for Windows (per-user, no admin;
  desktop and Start-menu shortcuts; optional B210 UHD driver) and a
  single-file `ws-skim-linux-install.sh` for Linux (application-menu entry
  and desktop icon).  A version tag builds both, installs them on clean
  CI runners and publishes a GitHub release; see `docs/dev/releasing.md`.

- **Version with git hash.**  The startup log line and Help → About show
  e.g. `0.1.4 (51b9fd9)`; installed copies read it from a `BUILD` file.

- **Missing WSJT-X is not fatal.**  If `jt9` is not found at startup, a
  dialog explains how to install WSJT-X and the app keeps running (SPD is
  the primary decoder; jt9 is the fallback).  Before, it exited with a
  terminal-only message, invisible when started from an icon.

- **Settings and logs in the user profile** (from PR #6): `~/.config/ws-skim`
  and `~/.local/state/ws-skim/logs` on Linux, `%APPDATA%\WS-Skim` and
  `%LOCALAPPDATA%\WS-Skim\logs` on Windows.  Old settings and in-tree logs
  are copied over once on first start; nothing is deleted.

- **Windows installer installs Python if missing** (from PR #6): Python 3.12
  for the current user via winget, else the python.org 3.12.10 installer.
  Shortcuts start WS Skim with `pythonw.exe`, without a console window.

- **MAP65 I/Q export (View → "MAP65 Export").**  Tees a 96 kHz Linrad **timf2**
  I/Q stream off the USRP B210 to MAP65 over UDP (default `:50002`), so one
  radio feeds MAP65 (EME) while MSK144 detection keeps running unchanged.

  - **Frequency plan.**  The B210 hardware LO (and its DC artifact) is parked at
    `pan_center` via a new `USRPSource(pan_center_mhz=…)`; the MSK144 path's NCO
    then brings its centre to baseband, so the DC artifact is pushed out of both
    sub-bands.  The export taps the *raw* 192 kHz dual-pol IQ inside
    `_recv_loop` (the only place the full band exists) and does its own
    NCO + ÷2 decimate (192→96 kHz, exact — no rational resampling).  Recommended
    setup: single-pol RF0, B210 DC = MAP65 centre = 144.100 MHz, so MAP65's
    centre DC-blank coincides with the (off-band) artifact and the 144.110–
    144.140 EME activity is clear.

  - **Wire format (Linrad timf2).**  24-byte little-endian header
    (`passband_center`, `time`, `userx_freq`, `ptr`, `block_no`, `userx_no`,
    `passband_direction`) + interleaved int16 samples.  Two hard-won
    requirements: payload **must** be exactly `NET_MULTICAST_PAYLOAD` = 1392
    bytes/packet (else MAP65 mis-aligns its ring buffer → dense spurious lines),
    and `userx_no` = **+channel-count** (sign = int16/float, magnitude = channels;
    `0` → MAP65 shows no signal).  Single-pol = +1, dual H+V = +2.

  - **Safety/UX.**  Output is clamped to ±32766 — saturated full-scale int16
    (±32767) crashes MAP65's `INTEGER*2` `*_sync.f90` ("32767 out of range").
    Window settings (enable / IP / port / MAP65 centre / B210 DC centre / int16
    level) and geometry persist across restart; **Enter** applies in any field;
    export **auto-restores** on restart (re-attaches to the B210 at source
    creation).  QSettings keys: `map65_*`.

  - New modules `map144_app/map65_export.py`, `map144_app/map65_window.py`;
    tests in `tests/test_map65_export.py` (13 tests: timf2 header, ÷2 decimator
    + alias rejection, int16 clamp, NCO tone placement, single/dual interleave,
    fixed-payload guard).

- **Diagnostic tools.**  `tools/wsjtx_inject.py` (send a synthetic WSJT-X UDP
  decode to test the GridTracker→N1MM chain without a meteor ping) and
  `tools/udp_listen.ps1` (UDP arrival probe for the MAP65 export).

### Changed

- Window title, About box and install-script messages say **WS Skim**.

- Engine: block work is not started while background workers are stopping
  (from PR #6).

- `install.sh` checks for Python's `venv` module up front and tells
  Ubuntu/Debian users to install `python3-venv`.

- `USRPSource` gains `pan_center_mhz` (decouples the hardware LO / DC position
  from the MSK144 processing centre) and an optional `map65_exporter` tap; the
  NCO table build is refactored into `_build_nco_table()` so `retune()` keeps
  the LO fixed on `pan_center` in pan mode.

### Fixed

- **Selecting the "NR0V-Wideband" noise blanker crashed the radio loop on
  platforms without the WDSP `libnob` native library (e.g. Windows).**  The
  backend loaded `libnob.so` lazily on the first IQ chunk and raised, taking
  down the source thread (and the choice persisted in `nb_backend`, so it
  re-crashed every restart).  `noise_blanker.make()` now checks
  `Blanker.is_available()` and falls back to Linrad with a warning instead of
  crashing; the loader path is platform-aware (`libnob.dll` / `.dylib` / `.so`)
  so a native build is used where present.  Regression test in
  `tests/test_nb_fallback.py`.  `vendor/wdsp` now cross-builds: `comm.h` has a
  `_WIN32` branch using native Win32 APIs (`nob.c` is upstream Windows code),
  and the Makefile/README cover building `libnob.dll` (MinGW or MSVC) so the
  NR0V backend can be enabled on Windows.

### Project

- **Renamed to WS Skim** (repository `wa1hco/WS-Skim`, formerly `map144`).
  The package is now `ws_skim` and the entry point `ws_skim.py`; log files
  are `ws-skim_*.log`; panel titles say WS Skim.  Environment variables
  are `WS_SKIM_*`, and the old `MAP144_*` names still work.  The WSJT-X
  UDP id, PSKReporter software name, audio sink names and router settings
  keep their `map144` names so station setups keep working.  The Windows
  installer removes the old `map144_app` folder and `map144.py` on update.

- **License.**  Added the GPLv3 `LICENSE` and a `NOTICE` with WSJT-X and
  other third-party provenance; WSJT-X-derived files carry attribution
  headers.  Version set to 0.1.4 in `pyproject.toml` and the app.

- **CI.**  GitHub Actions runs the test suite on Python 3.10 and 3.12 for
  every pull request and push to `main`.

- **Layout.**  Install and launch scripts moved to `scripts/` (Linux) and
  `scripts/windows/` (Windows); developer scripts moved to `tools/dev/`.
  Added the WS Skim icon set.

- **Docs.**  The old platform READMEs became developer notes in
  `docs/dev/`; FlexRadio setup moved to `docs/flexradio-setup.md`.  The
  obsolete `README_GUI.md` (for the removed `flex_gui.py`) was dropped.

## v0.1.3-alpha — 2026-05-19

### Fixed

- **Test pollution into production decode log.**  Two test suites
  (``test_engine_block_primary`` and ``test_parity_on_strong_multi_ping_sim``)
  were writing synthetic-test decodes — including phantom-format LDPC
  garbage from the parity_strong10 fixture and ``CQ K1JT FN20`` entries —
  to the operator's real ``MSK144/detections/decodes.jsonl`` and capture
  WAV directory.  An overnight bake on 2026-05-19 was confused by these
  leftover test entries, masking the real bake's true (near-zero) decode
  count.

  Root cause: ``map144_app/processing.py`` (legacy hop loop) and
  ``map144_app/engine.py`` (block-primary runtime) hardcoded the output
  directory to ``<repo>/MSK144/detections/``.  Any test instantiating the
  Engine or invoking the legacy pipeline wrote there.

  Fix: new ``MAP144_OUTPUT_DIR`` env var override.  Default unchanged —
  if unset, production writes go to ``MSK144/detections/``.  Tests set
  the env var to a TempDir in setUp / restore in tearDown.

### Added

- **``MAP144_OUTPUT_DIR`` env var.**  Operators with non-standard layouts
  (e.g., wanting decodes on a different drive) can now redirect WAV /
  ``decodes.jsonl`` / ``launches.jsonl`` writes by setting this variable
  before launching MAP144.

## v0.1.2-alpha — 2026-05-19

### Fixed

- **DAX-IQ stream silently stolen by other Flex clients.**  When WSJT-X
  or a second MAP144 instance created its own DAX-IQ stream on the same
  Flex radio, this MAP144's filter-watch code rewrote its filter to
  follow the foreign stream — and silently stopped receiving IQ (the
  GUI showed "initializing..." while the Flex stream-flow indicators
  for our client went to zero).  On shutdown the cleanup ``stream
  remove`` then targeted the foreign id and was rejected by the radio,
  leaving our own stream orphaned on the radio.

  Fix: ``flexclient/setup.py`` now remembers the stream-id it created
  (``self._own_stream_id``).  Stream-status broadcasts for a different
  stream-id are checked against our slice-id: same slice = radio-
  initiated reassignment (rare; update filter); different slice = a
  foreign client's stream (do NOT update filter; our state untouched).

  Operationally: MAP144 and WSJT-X (and a second MAP144) can now run
  side by side against the same Flex radio, each on its own slice.

## v0.1.1-alpha — 2026-05-19

### Fixed

- **DF column in decode list always showed 0 Hz.**  The block pipeline
  detector wasn't including the within-channel sub-bin frequency offset
  (``fc_offset``) when reporting ``fc_hz`` to the decoder.  As a side
  effect, decoded WAVs were being pre-mixed to channel-centre exactly,
  forcing jt9 to absorb any real signal offset via its FTOL search at
  the cost of decode probability.  Now matches the legacy detector
  formula — sub-Hz pre-correction via the sync-correlator's fine
  frequency-offset estimate is also wired in.

### Added

- **Version is now displayed**:
  - Main window title bar: ``map144 v0.1.1-alpha — 50.260 MHz``
  - Startup log line in ``MSK144/logs/map144_*.log``
  - Install-script "ready" banner

- **CHANGELOG.md** (this file) — versioned record of tester-visible changes.

## v0.1.0-alpha — 2026-05-18

Initial alpha release.  Distributed to the operator's private VHF group.

### Features

- Real-time MSK144 detect + decode pipeline (legacy DSP path is the default).
- 48-channel polyphase channelizer covering ±20 kHz around the MSK144 calling frequency.
- Two-detector design (squared-FFT tone pair + coherent sync-word correlator).
- Decodes reported to PSKReporter, WSJT-X UDP, GridTracker, DXcluster.
- Dual-polarisation support on dual-channel digital receivers (~3 dB advantage on 50 MHz Faraday-rotated pings).
- ``compare_decoders.py`` side-by-side comparison vs WSJT-X.
- Captures browser with substring filter + scrollable list.
- Cross-platform install scripts (``install.sh`` / ``install.ps1``); cross-platform launchers (``run.sh`` / ``run.bat``).
- Block-pipeline architecture available behind ``MAP144_USE_BLOCKS=1`` (opt-in only; not recommended for general use yet).

### Tested with

FlexRadio 6000 series (DAX-IQ), USRP B210, Airspy HF+, NESDR Smart.
