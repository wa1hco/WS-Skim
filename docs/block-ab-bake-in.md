# Testing the new MSK144 decoder pipeline (A/B bake-in)

WS Skim has a new way of finding and decoding MSK144 pings, called the block
pipeline. It is switched off: the current decoder does all the work until
this test shows the new pipeline does at least as well on your station.
After that the new pipeline becomes the default and the old decoder is
retired. Until then nothing changes unless you tick the switch below.

The test has two parts. Part 1 compares both decoders on the same
recordings, so band conditions can't skew the result. Part 2 runs the new
pipeline live for a few sessions to show it behaves in day-to-day use.

## Part 1 — same recordings, both decoders

1. Run WS Skim on 6 m MSK144 the way you normally do, during a session with
   pings (a shower or a good evening of random meteors).
2. Each time the MSK144 Fast Graph shows pings, or noise bursts, click the
   MSK144 Fast Graph waterfall. That saves the last 15 seconds as a capture (the status
   bar says "Capture saved"). Collect at least 20, including some with
   impulse noise and some with weak pings.
3. Open **Diagnostics → Compare decoder pipelines on recordings…** and click
   **Compare on recordings…**.
4. Pick the captures (they are in the folder that **File → Captures →
   Browse Captures Folder** opens) and click Open. Each capture is decoded
   twice, once by each decoder. This takes about half a minute per capture,
   and the live display keeps running meanwhile.
5. A window shows **PASS** or **FAIL**. Click **Show Details** for the
   per-capture list:
   - PASS means the new pipeline decoded every message the current decoder
     decoded, on every capture.
   - "decoded by legacy only" lists messages the new pipeline missed. That
     is a FAIL. Keep those captures, because they are what gets fixed.
   - "decoded by blocks only" lists extra decodes from the new pipeline.
     That's fine.

## Part 2 — live sessions

1. Open **Diagnostics** and tick **Test the new MSK144 decoder pipeline**.
   The new pipeline takes over within a second. The waterfall, heatmaps and
   decode list look the same, and the decodes still go to PSKReporter,
   WSJT-X and the DX cluster.
2. The switch goes back to off every time WS Skim starts, so tick it again
   after each restart for the sessions you want on the new pipeline.
3. Alternate between the two. For example, run one evening with the switch
   ticked and the next one without, or swap every hour during a shower. Aim
   for at least three sessions each way, at similar times of day.
4. During the ticked sessions, check that:
   - decodes show up in the decode list and on PSKReporter as usual,
   - transmitting with WSJT-X and going back to receive works, and decodes
     resume afterwards,
   - changing band, or switching to FT8 and back to MSK144, works,
   - nothing freezes and the status bar shows no errors.
5. When you're done, open **Diagnostics → Compare decoder pipelines on
   recordings…** and click **Summarise live sessions**. It lists, for each
   decoder, the hours it ran, the pings it tried, the decodes it got and its
   decode rate. Compare busy hours with busy hours.

## What happens next

If Part 1 passes and the live decode rates match, the new pipeline becomes
the default in a later release, with the old decoder kept as a fallback for
one release and then removed. If anything fails, keep the captures and the
times it happened. Those are what the fix is tested against.

If the new pipeline ever hits an internal error, it switches itself off and
the current decoder carries on with no gap. If you see that happen, note the
time.
