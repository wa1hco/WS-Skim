# WS Skim tester notes

Thank you for testing. Read this once before your first run. (These notes
used to be the MAP144 alpha notes; the old install and B210 kit steps are
now in [dev/b210-windows-kit.md](dev/b210-windows-kit.md).)

## What WS Skim is
A wideband skimmer for the weak-signal modes. It listens to a whole slice of
a band at once (96 kHz on the Flex and RSPduo, a 12 kHz slice per KiwiSDR
channel) and decodes FT8, FT4, MSK144, Q65, JT65 and JT4, sends the spots to
WS Hub, GridTracker, PSKReporter and DX clusters, and lists every station in
a "needed station" roster. The full list is in [FEATURES.md](FEATURES.md).

For MSK144 the priorities are, in order: (1) meteor-scatter pings, (2) weak
fading signals, and not strong locals, which belong to FT8, SSB and CW. A
missed weak ping is a bug worth reporting. A missed strong local that is
re-decoded is usually not, because WS Skim limits how many decodes it starts
per channel to save CPU.

## Install and update
Follow the [README](../README.md): download the installer for your system from
the Latest release, run it, start WS Skim from the desktop icon. It offers
updates itself (the Updates section on the main window). No administrator rights are needed.
Install WSJT-X as well, because WS Skim uses its `jt9` decoder.

The test releases are listed in the [CHANGELOG](../CHANGELOG.md). Linux is the
best-tested path; Windows works but has had less soak testing. The USRP B210
on Windows needs the separate kit in
[dev/b210-windows-kit.md](dev/b210-windows-kit.md).

## What to report
In order of usefulness:
1. **Missed MSK144 pings.** A station WSJT-X decoded from the same audio that
   WS Skim did not. Give the time (UTC), the callsign and, if you have it,
   WSJT-X's SNR and DT. Save the MSK144 Fast Graph capture (click the MSK144 Fast Graph; the
   status bar says "Capture saved"), or note the marker's time.
2. **False decodes.** Anything in the Roster or Band Activity that looks like
   garbage. FT8 and FT4 false decodes are filtered and counted in the status
   window (the Filtered row); the dropped ones are kept in `rejected.jsonl`.
3. **Window problems.** Anything stalled, blank, mislabeled or drawn oddly.
   A screenshot (File → Screenshots) helps.
4. **Crashes.** Attach the newest log.

## Where things are
- **Logs:** Linux `~/.local/state/ws-skim/logs`, Windows `%LOCALAPPDATA%\WS-Skim\logs`.
  Attach the newest one.
- **Settings:** Linux `~/.config/ws-skim`, Windows `%APPDATA%\WS-Skim`.
- **Recordings:** Linux `~/WS-Skim/recordings` (File → Captures → Browse
  Captures Folder opens the captures folder there); Windows, the `MSK144`
  folder next to the program. `detections/decodes.jsonl` is the decode log and
  `detections/launches.jsonl` has one line per detection, decoded or not.
- A one-minute `[msk144]` line in the log counts detections, jt9 launches,
  decodes and dropped audio while MSK144 runs alongside FT8/FT4.

## Comparing against WSJT-X
`tools/dev/compare_msk144_vs_wsjtx.py` (a developer tool, see
[dev/linux.md](dev/linux.md)) lines up WS Skim's decodes with WSJT-X's
`ALL.TXT` for the same period. Attaching `decodes.jsonl`, the matching log and
the WSJT-X `ALL.TXT` for that window is enough to reproduce most "WSJT-X heard
it, WS Skim did not" reports. The words used for detection performance
(what dB and SNR mean here) are in [msk144_detection_baseline.md](msk144_detection_baseline.md), which is still an outline,
and the test protocol is in [msk144_detection_test_protocol.md](msk144_detection_test_protocol.md).
