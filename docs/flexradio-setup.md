# FlexRadio setup

WS Skim receives IQ from a FlexRadio 6000/8000-series radio over DAX IQ.

## Before you start

1. Power on the radio and make sure it is on the same network as the
   computer running WS Skim.
2. In SmartSDR, set the panadapter center and bandwidth you want.
   SmartSDR owns pan tuning; WS Skim follows it.
3. Choose the FlexRadio source in WS Skim's **File** menu. WS Skim
   tries to assign DAX IQ channel 1 to the panadapter itself. If SmartSDR
   is controlling that panadapter and the assignment is refused, enable
   it by hand: right-click slice A and enable DAX IQ channel 1.

## Work a station from the roster (same band, the normal way)

Click a roster station that is on the band your radio is on. WS Skim
retunes your radio through the hamlib server your WSJT-X already uses, puts
the station's call in that WSJT-X's DX Call, and, when that WSJT-X decodes
the station's CQ, starts the call the way a double-click in WSJT-X would.
This works with any radio WSJT-X controls through hamlib, Flex or not, and
does not need WS Skim's own panadapter.

Settings are in **View → Transceiver and WSJT-X**: the hamlib host and port
(this computer and 4532 by default), which WSJT-X to use, the radio mode for
digital contacts (DATA-USB or PKTUSB by default, or USB, or leave it
unchanged), how many minutes without transmitting before the radio is put
back (5 by default), and a **Return the radio now** button.

- If the radio is in SSB or CW, WS Skim first switches it to the digital
  mode, then sets the frequency. A radio already in a data mode is left alone.
- When the contact is logged, you cancel, or the time runs out, the earlier
  mode, filter and frequency are put back, but only if the radio is still
  where WS Skim left it, and never while it is transmitting.
- A click is refused while Enable Tx is on, while the radio is transmitting,
  when WSJT-X has not been heard, or for a station on another band. The
  reason stays on the roster's status line and is written to the log.
- To start a contact, turn Enable Tx off, then click. WS Skim never
  turns Enable Tx on, never keys the radio and never sets transmit on a slice.

## WS Skim's own panadapter (experimental; FT8, FT4 and MSK144 at 96 kHz)

This is in the **Experimental** group of **View → Flex Radio** and is off by
default. Normal click-to-work (above) does not need it. You need it for
decoding the whole 96 kHz span, for decoding MSK144 beside FT8/FT4, and for the
separate WSJT-X below. Tick **WS Skim makes its own panadapter**. WS Skim
then:

- opens a panadapter of its own on the radio. It shows in SmartSDR and on
  the front panel, with a slice that WS Skim mutes and parks at the pan
  centre. Leave that pan and slice alone; WS Skim removes both when it
  stops (or the next time it starts, if it was closed by a crash or power
  cut);
- keeps that pan on the band picked in WS Skim's Band pulldown, with the
  FT8 and FT4 frequencies inside it (40 m: FT8 7.074 and FT4 7.0475) and
  the pan centre between them. If you drag the pan somewhere else, WS Skim
  moves it back within a few seconds;
- uses a free DAX IQ channel (2, 3 or 4) for it and receives 96 kHz,
  or 48 kHz when only MSK144 is ticked in the Mode menu. With FT8 or FT4
  and MSK144 ticked (all three are ticked by default) the pan stays at 96 kHz and
  MSK144 gets its own 48 kHz slices; on 6 m the pan centre moves to about
  50.281 MHz so that MSK144 50.260, FT8 50.313 and FT4 50.318 all fit. On
  6 m there are two MSK144 slices, on 50.260 and on 50.290, so MSK144 is
  searched from 50.239 to 50.307 MHz, just below the FT8 dial; one slice
  alone only reaches 50.278 MHz.

Your own panadapters, slices, DAX channels and transmit settings are not
changed. Your other programs on DAX IQ channel 1 keep running.

Band memory: when a new panadapter opens, the radio can move a DAX IQ
channel onto it from one of your panadapters (seen with channel 1). WS
Skim never changes your panadapters, so it does not put the channel back
itself; it takes its own free channel, and View → Flex Radio tells you
which panadapter lost which channel. If you use that channel, set it
again in SmartSDR (WS Skim in follow mode sets it by itself).

Note: if WS Skim's slice is the only slice on the radio, SmartSDR makes it
the transmit slice. WS Skim never transmits, but open a slice of your own
before you transmit.

With the box unticked WS Skim follows your SmartSDR panadapter as before,
at 48 kHz. Changing the box reconnects to the radio.

Note: the radio's front panel (SmartSDR-M) shows at most two
panadapters. With WS Skim's pan open, a third pan opened from a program
is closed by the front panel right away, so keep to one pan of your own.

## Work a station on WS Skim's own slice (WSJT-X for WS Skim, experimental)

WS Skim can hand a station you see in its roster to a WSJT-X of its own,
"WSJT-X for WS Skim", which works it on WS Skim's slice while you carry
on with SSB, CW or your usual WSJT-X on your own slice. Linux only for
now. It needs:

- **WS Skim makes its own panadapter** ticked (above);
- the nCAT and nDAX helpers running for WS Skim's slice letter (usually
  B), the same way you run them for your own slices.

WS Skim's slice letter: the radio gives a new slice the first free letter.
With your slice A open, WS Skim's slice is B. If no slice is open (for
example right after the radio restarts), WS Skim's slice is A. WS Skim
points WSJT-X for WS Skim at whichever slice it got, so you don't need to
press Set up WSJT-X again. Keep the helpers running for both A and B so
either case works. If the helpers for WS Skim's slice are not running, or
WSJT-X for WS Skim is still open on the old slice, the line in View →
Flex Radio says what to start or close.

Then:

1. In **View → Flex Radio**, press **Set up WSJT-X**. WS Skim finds the
   helpers for its slice, copies your Flex WSJT-X settings (call, grid,
   colours, log) into a separate copy, and points that copy at WS Skim's
   slice, its DAX audio and the same network group as your other WSJT-X.
   It also adds a **WSJT-X for WS Skim** launcher to your menu and
   desktop. Your own WSJT-X settings are not changed. Close WSJT-X for
   WS Skim before pressing the button again; WS Skim won't change its
   settings while it runs.
2. WS Skim starts **WSJT-X for WS Skim** by itself once its own
   panadapter is on the radio, with Enable Tx off, and leaves it running
   for the whole session. Make its window small or minimise it: WSJT-X
   remembers its own window size and place. (Untick **Start WSJT-X for
   WS Skim with WS Skim** in View → Flex Radio if you would rather start
   it yourself from its launcher.)
3. In the roster, click a station (FT8 or FT4). WSJT-X for WS Skim
   comes back up on the screen, WS Skim tunes its slice to that station's
   frequency and, when WSJT-X for WS Skim decodes the station (usually
   the next period), tells it to call, just as if you had double-clicked
   the station in WSJT-X. WSJT-X for WS Skim then runs the contact and
   logs it.

When WS Skim stops, or you untick **WS Skim makes its own panadapter**,
WS Skim closes WSJT-X for WS Skim (it saves its settings as usual). Your
other WSJT-X copies are never started or closed by WS Skim. If you close
WSJT-X for WS Skim yourself (or it stops), WS Skim does not start it
again straight away; it starts it the next time you click a
station, and the roster says so.

Bringing the window back: Set up WSJT-X turns on WSJT-X's own settings
"Accepted UDP request restores window" and "brings window to front", so
WSJT-X shows itself when WS Skim asks it to work a station. On an X11
desktop WS Skim also raises it with wmctrl or xdotool if one of them is
installed (Ubuntu package "wmctrl"). On a Wayland desktop (Ubuntu's
default) programs are not allowed to raise other programs' windows, so
WSJT-X may only flash in the dock; the roster reminds you to click it
there.

The line under the button (and above the roster) shows what WSJT-X for
WS Skim is doing.

Transmitting: the radio has one transmitter and one transmit slice.
When WSJT-X for WS Skim transmits, the transmit slice moves to WS Skim's
slice. As soon as that transmission ends, WS Skim gives transmit back to
the slice that had it before (normally your slice A), so your microphone,
key and your own WSJT-X work as usual between WS Skim's periods. That is
the only time WS Skim moves transmit, and WS Skim itself never keys the
radio. If the slice that had transmit is gone by then, or WS Skim's slice
was the only slice, transmit stays on WS Skim's slice and the roster shows
a warning: click TX on your own slice before you talk or send CW.

Do not key your own radio while WSJT-X for WS Skim is sending: it does
not stop by itself. Untick Enable Tx (or press Halt Tx) in WSJT-X for WS
Skim first.

Change bands with WS Skim's Band pulldown, not in WSJT-X for WS Skim:
WS Skim keeps its pan, and the slice with it, on the band it is
decoding.

## Receive level: AGC off, set for WSJT-X

When WS Skim makes its slice, and on every band change, it turns that
slice's AGC off and adjusts the slice's level (the AGC-T slider) so the audio
WSJT-X gets reads about 20 dB on WSJT-X's input meter during the quiet moments
between FT8 periods (within 3 dB). Without this, a high AGC threshold lets
the radio's AGC keep working on a busy band, and WSJT-X read every station
about 7 to 9 dB weaker than WS Skim did.

- It starts from the level the slice already has, assumes about 1 dB per level
  point, and moves at most 10 points at a time.
- It then checks the busy part of the period: if strong signals come within
  about 3 dB of clipping, it lowers the level a little. Both readings are
  written to the log.
- It takes about a minute. The WSJT-X line in the Flex window says "Setting
  the receive level for WSJT-X…" meanwhile, then shows the result.
- If it cannot measure (no audio, or a transmission fell in the measurement,
  which it repeats), it keeps the level the slice already had, or the level
  that worked last time on this band.
- If the slice gives no audio at all (right after the radio restarts, its
  DAX audio can take a minute or more to start), the Flex window says so and
  WS Skim keeps listening with a short check now and then, never while you
  transmit. As soon as audio arrives it sets the level again by itself.
- The level that worked is remembered for each band and each radio, by the
  radio's serial number, so it is still found when the radio comes back on
  a different network address.
- Only WS Skim's own slice is changed, never yours.

## When the radio restarts

You do not need to restart WS Skim or WSJT-X for WS Skim after the radio
crashes, is switched off and on, or comes back on a new network address.

- WS Skim keeps trying to reconnect, both when the radio closes its
  connection and when WS Skim's own panadapter disappears while the radio
  stays connected (for example if the front panel restarts during a
  transmission). The log says why each try failed (no radio yet, no
  SmartSDR or front-panel client yet, no panadapters yet), and when it is
  connected again.
- If the radio already has its maximum panadapters open after a restart
  (for example two panadapters on an M-model) and closes WS Skim's new
  panadapter right away, the Flex window tells you to close the extra
  panadapter on the radio so WS Skim can open its own.
- It waits for SmartSDR or the radio's front panel to be back before it
  makes its panadapter, so its slice belongs to the same station as your
  slices and the radio's CAT and DAX audio helpers can find it.
- The receive level is set again once the slice's audio is back (see
  above).
- WS Skim checks the CAT port WSJT-X for WS Skim uses (for example
  localhost:4533). When that port answers again after the radio or its CAT
  helper restarted, WS Skim closes WSJT-X for WS Skim and starts it again,
  so it connects to the working CAT. It waits while WSJT-X for WS Skim is
  transmitting or Enable Tx is on. Your other WSJT-X windows and your own
  slice are never touched.
- If WSJT-X for WS Skim does not close, the Flex window says so; close it
  yourself and it starts again when you click a station.

## Home dial: the Pref line of WSJT-X's frequency list

WS Skim's slice, and WSJT-X for WS Skim with it, sit on one dial frequency
for the mode being decoded. That frequency is the line of that exact mode
that has **Pref** ticked in WSJT-X for WS Skim's own list (its Settings →
Frequencies tab). If two lines are ticked, the one nearest the dial you used
last wins. If none is ticked, WS Skim uses the dial you used last, or the
standard one (7.074 MHz on 40 m, 14.074 on 20 m, 50.313 on 6 m). Lines
whose mode is "ALL" never count. WS Skim only reads the list, never changes
it, and reads it again when it starts and when it changes.

If WSJT-X for WS Skim moves its dial more than about 500 Hz from the home
dial in FT8 or FT4 (for example because it applies its own list when it
starts), WS Skim tunes its slice back, once more 1.5 seconds after WSJT-X
starts. It leaves things alone while a click-to-work hold is in force, while
Enable Tx is on, while WSJT-X is transmitting, and in any mode other than FT8
or FT4 (MSK144, JT65 and the rest stay where you put them). It never tunes
more than once a second, and after three tries in a row that do not bring
WSJT-X back it stops and writes a warning to the log. To move the dial for
good, use click-to-work or change the Pref line.

**Keeping the frequency list sane (in WSJT-X for WS Skim, Settings →
Frequencies):**

- Tick **Pref** on one line per band per mode. If two lines for the same mode
  on the same band are ticked, WSJT-X takes whichever is first in its table.
- Check lines whose mode is **ALL** that have Pref ticked: WSJT-X treats a
  ticked ALL line as preferred for every mode on that band that has no line of
  its own ticked, so it can pull the dial away, for example to 50.320 for
  MSK144 or to 7.052 for any mode.
- Such lines usually come from a frequency table made by WSJT-X Improved: its
  FT2 lines, with Pref ticked for FT2, load into official WSJT-X (which has no
  FT2 mode) as ticked ALL lines. If you have used a table from Improved, save
  a copy of yours (right-click the table, Save as…), then use **Reset** to
  restore WSJT-X's own list, and tick Pref on the lines you want, for example
  MSK144 50.260 and 144.150 for Region 2. Do the same in each other WSJT-X
  configuration you have copied the table into.
- Region 2 (the Americas) is the usual choice for North America. Lines for
  other regions are not shown once your region is set.

## How it connects

- **Discovery:** finds the radio with a UDP broadcast.
- **Control:** TCP connection to the radio on port 4992.
- **Data:** IQ arrives over UDP on a local port chosen at startup.

## If no data appears

1. Check that DAX IQ channel 1 is enabled on slice A in SmartSDR.
2. Check that the radio and the computer are on the same network.
3. Check that a firewall is not blocking incoming UDP to the local
   listen port.

When the radio accepts the client bind but rejects a control command,
it usually means the radio's ownership or policy rules do not allow
that operation in the current firmware or context.

Technical background on the Flex API is in FlexRadio's
[SmartSDR API wiki](https://github.com/flexradio/smartsdr-api-docs/wiki).
