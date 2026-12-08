# Finishing the modularization

Status: **stages 1–7 done on branch `modularize`, not yet merged** (asked by Jeff on 7 Dec 2026:
"finish modularization and cleanup the source").
Baseline: `main` at 8502aa6 (v0.1.4-test.51).

The rule for every stage: refactor and cleanup only. Nothing a user can see
changes, each stage is its own commit, and each commit keeps the full
test suite and `ruff` green. The only tests allowed to fail are the ones
already failing on `main`:

- Fail only on the build box: `test_msk144_block_pipeline_replay.py::TestLegacyVsBlockReplay::test_positive_half_channel`
  and `test_msk144_block_pipeline_stage3.py::TestSensitivitySmokeGate::test_block_matches_legacy_at_moderate_snr`.
- Flaky (pass on a rerun): `test_parity_on_strong_multi_ping_sim` and
  `test_msk144_block_pipeline_e2e.py::TestBlockPipelineEndToEnd::test_synthetic_msk144_decodes_through_pipeline`
  (seen failing once on unchanged code, 7 Dec 2026).

## Where things stood (survey, 7 Dec 2026)

- **Block pipeline.** It is still **off by default**. The legacy
  `process_iq_data` still runs, but it is now a short driver over six
  stage functions (`_stage_source`, `_blank`, `_ring`, `_channelize`,
  `_detect`, `_display`) that a bit-for-bit golden test protects
  (`tests/test_process_iq_parity.py`). Turning the blocks on for good,
  and deleting the legacy hop loop, still needs Jeff's live A/B
  bake-in (`docs/block-ab-bake-in.md`). No bake-in has been run yet, so
  the legacy path stays.
- **Engine split plan** (`docs/TODO.md`, "Engine split plan"). Step 1
  is done only for `BlockPipeline` and `TimeBase`. The rest of steps 1
  to 4 are not started: stage state is still on Engine, the GUI
  subclasses Engine, and about 100 free functions are bound onto it.
  Most of that waits for the default flip, because the stages move into
  blocks then.
- **Flat package.** `ws_skim/` held about 90 modules side by side:
  sources, DSP, decoders, WSJT-X links, outputs and GUI windows. That is
  the main reason the code was hard to find your way around.
- **Biggest files.** `source_windows.py` (2830 lines), `processing.py`
  (2425), `runtime.py` (2387), `analysis_window.py` (2071), `ui.py`
  (1655), `band_activity_window.py` (1633), `sdrangel_source.py`
  (1412), `ft8_window.py` (1223), `sdrconnect_source.py` (1170),
  `msk144_detection.py` (1020).
- **Dead code.** About 40 functions and methods that nothing calls,
  including tests and tools (from vulture, each one checked by hand).
- **Top level.** `fortran_bp_test/` (Fortran test harnesses) shipped in
  releases. `tools/dev/msk144_gap2_diagnose.py` looked for it under `tools/dev/`
  and could not find it.

## Stages

1. **Top-level tidy.** Move `fortran_bp_test/` to
   `tools/dev/fortran_bp_test/`, where the one tool that uses it looks
   for it. Releases already leave out the developer-only parts of
   `tools/dev`.
2. **Dead code.** Delete functions and methods that are provably unused:
   nothing in the program, tests, tools or scripts calls them, and they
   are not Qt or HTTP override hooks.
3. **Package layout.** Group the flat modules into subpackages by
   responsibility: `sources/`, `dsp/`, `decode/`, `wsjtx/`, `output/` and
   `gui/`. Each file moves whole, so git still tracks its history, and
   every import is rewritten to the new path. The app infrastructure
   (version, paths, settings, env, single instance, updater) and the
   pipeline core (`engine`, `processing`, `block_pipeline`, `timebase`,
   `iq_records`) stay at the top. The paths the installers and
   launchers use (`ws_skim.py`, `router_app.py`, `ws_skim.buildinfo`,
   `ws_skim.app_identity`, and `find_jt9` in `install.sh`) are checked
   after the move.
4. **Split `runtime.py`.** The receiver lifecycle code (connect, start
   and stop for each receiver) moves into one module per receiver under
   `sources/`. `runtime.py` keeps the radio thread loop and shutdown.
5. **Split `source_windows.py`.** The window for each receiver moves into
   its own module under `gui/source_windows/`, with the shared helpers
   in `common.py`.
6. **Docs.** Add the module map below and update the Engine split status
   in `docs/TODO.md`. Move `docs/make_slides.py` and `docs/sync_pptx.py`
   to `tools/dev/`.
7. **Split the big GUI files**, one commit each:
   - `analysis_window.py` (2071 lines) and `analysis_engine.py` become the
     `gui/analysis/` package: the window, its layout, drawing and decoding
     mixins, widget-free computation, plot helpers and the replay engine.
   - `ui.py` (1658 lines) is split by responsibility: menu bar
     (`menus.py`), band toolbar (`toolbar.py`), band tables (`bands.py`),
     panel window base (`panel_window.py`), slider handlers
     (`level_controls.py`), receiver and band selection
     (`source_select.py`) and capture handling (`captures.py`). `ui.py`
     keeps `setup_ui` and About.
   - `band_activity_window.py` (1626 lines) keeps the window, its panes,
     tick and redraw; its building blocks move to the `gui/band_activity/`
     package (settings, waterfall, mode legends, detections, markers, time
     axis, Kiwi drag-to-tune).

All seven stages are done, one commit each (stage 7: one per file). `ws_skim/sources/control/`
holds the per-receiver lifecycle split out of `runtime.py`, and
`ws_skim/gui/source_windows/` holds the per-receiver windows.

## Left for later (needs Jeff's live bake-in first)

- Turn the block pipeline on by default, then delete the legacy hop loop
  and finally `process_iq_data`. Phase 5 items #13, #14 and the public
  half of #16 go with it.
- Engine split steps 1 to 4 for the stage state. Moving each stage's
  state into its block only pays off once the blocks own the work.
- GUI by composition (`WSSkimVisualizer` holding an Engine instead of
  being one). This comes after the display stage owns its state.

## Module map

Final layout on branch `modularize` (line counts as of the GUI splits).
Entry points: `ws_skim.py` (the app), `router_app.py` (the B210 router),
`scripts/install.sh` / `scripts/windows/install.ps1` (use
`ws_skim.decode.msk144_detection.find_jt9` and `ws_skim.buildinfo`).
Other top-level packages: `flexclient/` (FlexRadio TCP / VITA-49 client),
`tools/dev/` (developer tools, including `fortran_bp_test/`, `make_slides.py`
and `sync_pptx.py`), `scripts/` (install and run), `packaging/` (installers).

### `ws_skim/` — App infrastructure and the pipeline core

| Module | Lines | Responsibility |
| --- | ---: | --- |
| `__init__.py` | 76 | ws_skim — MSK144 meteor scatter decoder application package. |
| `app_identity.py` | 124 | Desktop, dock, and taskbar identity for WS Skim windows. |
| `block_pipeline.py` | 238 | ``BlockPipeline`` — the block-primary runtime as its own component. |
| `buildinfo.py` | 75 | Human version plus git hash, e.g. ``0.1.4 (51b9fd9)``. |
| `engine.py` | 942 | DSP engine — no Qt imports.  Base class for WSSkimVisualizer(Engine, QMainWindow). |
| `env.py` | 81 | Environment variables with the ``WS_SKIM_`` prefix. |
| `iq_records.py` | 82 | Typed records passed between the ``process_iq_data`` stream stages. |
| `processing.py` | 2425 | FFT and channelised MSK144 detection pipeline for incoming IQ sample data. |
| `runtime.py` | 872 | Radio client setup, background thread runtime loop, and shutdown handling. |
| `single_instance.py` | 281 | One running WS Skim per user, with a request to raise the open window. |
| `timebase.py` | 150 | Dual-clock time base — the single owner of sample↔UTC time handling. |
| `update_check.py` | 338 | Check GitHub for a newer WS Skim release, download it, and install it. |
| `user_paths.py` | 488 | Settings, log and recordings locations outside the program folder. |

### `ws_skim/sources/` — Receivers (drivers and selection)

| Module | Lines | Responsibility |
| --- | ---: | --- |
| `__init__.py` | 18 | Receivers: one driver per radio or SDR, plus receiver selection, rates and IQ captures. |
| `agc_audio.py` | 138 | Listen to WS Skim's slice audio (the same audio WSJT-X gets) to set the receive level. |
| `airspy_source.py` | 320 | AirspyHFSource: ctypes wrapper for Airspy HF+ IQ streaming via libairspyhf. |
| `capture.py` | 324 | Capture I/O — save and load 15-second IQ captures with JSON metadata. |
| `flex_pan.py` | 140 | Where WS Skim's own Flex panadapter goes, and what rate it runs at. |
| `kiwi_rx.py` | 333 | Decoders for every enabled KiwiSDR slot, not just the first. |
| `kiwi_slots.py` | 882 | Plan for KiwiSDR receive slots: enable, band and mode, frequency. |
| `kiwi_source.py` | 559 | KiwiSDRSource: one control-mode IQ channel from a KiwiSDR. |
| `rates.py` | 65 | IQ sample rate per receiver. |
| `receiver_context.py` | 215 | Receiver-first selection: coverage labels, band filtering and each receiver's remembered band. |
| `receivers.py` | 294 | Receiver 2: the RSPduo's second tuner as a second decoder in one WS Skim. |
| `rtlsdr_source.py` | 305 | NesdrSmartSource: ctypes wrapper for RTL-SDR (NooElec NESDR Smart) IQ streaming. |
| `sdrangel_source.py` | 1342 | SDRAngelSource: IQ stream receiver for SDRangel via UDP Sink channel plugin. |
| `sdrconnect_source.py` | 1166 | SDRconnectSource: SDRplay radios (RSPduo, RSP1B, ...) through SDRconnect. |
| `slice_keeper.py` | 174 | Keep WS Skim's own Flex slice on the home dial while WSJT-X for WS Skim runs. |
| `stream_source.py` | 274 | A radio-agnostic description of the wideband stream that feeds WS Skim. |
| `usrp_source.py` | 743 | USRPSource: UHD Python wrapper for USRP B210 IQ streaming. |

### `ws_skim/sources/control/` — Receiver lifecycle: connect / start / stop per receiver

| Module | Lines | Responsibility |
| --- | ---: | --- |
| `__init__.py` | 15 | Per-receiver lifecycle: connect, start and stop for each receiver WS Skim supports. |
| `airspy.py` | 68 | Airspy HF+ receiver: connect, start and stop. |
| `common.py` | 174 | Receiver lifecycle helpers shared by every receiver: dual-pol switching, Fast Graph pane sizing and the WSJT-X audio export tap. |
| `flex.py` | 132 | FlexRadio DAXIQ receiver: connect, start, stop, restart and the owned-pan reconciler. |
| `kiwi.py` | 294 | KiwiSDR receiver: the slot plan, connect, start, stop, AGC and slot reconciling. |
| `rtlsdr.py` | 69 | RTL-SDR receiver: connect, start and stop. |
| `sdrangel.py` | 210 | SDRangel receiver: connect, start, stop and the SSB demod service. |
| `sdrconnect.py` | 161 | SDRplay through SDRconnect: settings, auto-start, connect, start, stop, and the sample-rate and receiver-2 reconcilers. |
| `usrp.py` | 103 | USRP B210 receiver: connect, start and stop. |
| `wav.py` | 516 | WAV file source: load and resample IQ WAVs, replay them step by step, and the legacy-vs-WSJT-X comparison run. |

### `ws_skim/dsp/` — Signal-processing kernels

| Module | Lines | Responsibility |
| --- | ---: | --- |
| `__init__.py` | 18 | Signal processing kernels: channelizer, noise blankers, detectors, spectrograms and IQ history. |
| `channel_plan.py` | 147 | IF channel grid: indices, coarse mix frequencies, and usable rows. |
| `channelizer.py` | 491 | Polyphase channelizer: splits 48 kHz IQ into 48 channels at 12 kHz complex rate. |
| `costas_search.py` | 580 | Wideband FT8 / FT4 Costas sync search (plan step 5.1). |
| `history_ring.py` | 481 | Stored wideband IQ for the short average, and 12 kHz audio cut from it. |
| `msk_subband.py` | 113 | MSK144's own 48 kHz slice cut out of a 96 kHz IQ stream. |
| `nb_nr0v_wideband.py` | 407 | NR0V wideband noise blanker — Stage 2 backend. |
| `noise_blanker.py` | 410 | Noise-blanker backends — selectable impulse-blanking strategies. |
| `spectrogram.py` | 191 | Shared multi-resolution power spectrogram (plan step 5). |
| `msk144_sq_det.py` | 528 | WSJT-X sq_det formula for MSK144, ported from msk144spd.f90 lines 23-138. |
| `sync_tone.py` | 396 | Single-period sync detectors for Q65, JT65 and JT4 (plan steps 6 and 8). |
| `waterfall.py` | 82 | Shared waterfall (spectrogram) kernel — one implementation for both paths. |

### `ws_skim/decode/` — Modes and decoders

| Module | Lines | Responsibility |
| --- | ---: | --- |
| `__init__.py` | 18 | Mode table and decoders: MSK144, FT8/FT4 and the Q65/JT65/JT4 averaging path, all via jt9. |
| `average_dispatch.py` | 288 | Per-period hook: detect Q65 / JT65 / JT4 and send them to the decoder router. |
| `average_output.py` | 132 | Q65 / JT65 / JT4 decodes from the averaging hook into the normal output paths. |
| `decode_filter.py` | 469 | FT8 / FT4 false-decode filter: drop decodes that cannot be real. |
| `decoder_router.py` | 387 | Send detector candidates to jt9, with a short average for the misses. |
| `msk144_detection.py` | 919 | MSK144 detection helpers: pair scanning, SNR estimate, ring readout, decode. |
| `ft8_decode.py` | 264 | FT8 / FT4 decode: one jt9 run per Costas-search section. |
| `ft8_engine.py` | 786 | FT8 / FT4 mode: run the Costas sync search on each finished UTC period. |
| `modes.py` | 153 | The one mode table: timing, tones, bandwidth and jt9 flags per mode. |
| `msk144_decode.py` | 628 | msk144_decode.py — Pure-Python MSK144 frame decoder. |
| `msk144_spd.py` | 884 | Python port of WSJT-X msk144spd / msk144sync coherent frame-averaging decoder. |
| `msk_alongside.py` | 619 | MSK144 alongside FT8/FT4 on one 96 kHz receiver (Mode menu). |

### `ws_skim/blocks/` — Block / Stream pipeline (block-primary path, off by default)

| Module | Lines | Responsibility |
| --- | ---: | --- |
| `__init__.py` | 104 | Block / Stream / Record scaffolding for the Phase 3 pipeline refactor. |
| `block.py` | 251 | Block base class — see ``docs/block-stream-design.md`` §4 / §7. |
| `channelizer_block.py` | 280 | ChannelizerBlock — Block-form polyphase channelizer. |
| `combiner_block.py` | 252 | CombinerBlock — dual-polarization merge at ChannelStream granularity. |
| `decoder_block.py` | 736 | DecoderBlock — Phase 4 #11. |
| `msk144_detector_block.py` | 967 | MSK144DetectorBlock — Block-form sync correlator + squared-FFT detector + cluster gate. |
| `display_block.py` | 715 | DisplayBlock — channel-metric heatmap + detection-marker state. |
| `flex_source.py` | 178 | FlexSource — Block-form ingress for FlexRadio DAX-IQ. |
| `graph.py` | 219 | Runtime — graph wiring and lifecycle. |
| `history_block.py` | 66 | HistoryBlock — feeds a :class:`~ws_skim.dsp.history_ring.HistoryRing` from an IQ stream. |
| `jsonl_sink.py` | 145 | JsonlSink — records an event stream to a JSONL file. |
| `noise_blanker_block.py` | 203 | NoiseBlankerBlock — Block-form wideband noise blanker. |
| `reporter_block.py` | 305 | ReporterBlock — Phase 4 #12. |
| `source.py` | 287 | Source — abstract base for radio / file / synthetic IQ ingress. |
| `stream.py` | 329 | Stream — bounded queue between blocks. |
| `synthetic_source.py` | 125 | SyntheticSource — deterministic IQ generator for tests and diagnostics. |
| `tee.py` | 159 | TeeBlock — fan-out a single sample/event stream to N consumers. |
| `msk144_tfmf_detector_block.py` | 142 | TFMF detector block (TODO R4, first slice). |
| `topology.py` | 181 | Graph builder with a ``(mode, gpu)`` topology switch — docs/TODO.md R4.2. |
| `types.py` | 169 | Block / Stream payload types — Records and Events. |
| `wav_source.py` | 149 | WavSource — replay IQ WAV files through the Block / Stream pipeline. |

### `ws_skim/msk144_tfmf/` — GPU / CPU time-frequency matched filter library

| Module | Lines | Responsibility |
| --- | ---: | --- |
| `__init__.py` | 3 | GPU/CPU time-frequency matched-filter detector used by the MSK144 path. |
| `sync_template.py` | 225 | MSK144 sync template generator, parameterised by sample rate. |
| `tfmf.py` | 607 | GPU Time-Frequency Matched Filter (TFMF) for MSK144. |

### `ws_skim/wsjtx/` — WSJT-X integration

| Module | Lines | Responsibility |
| --- | ---: | --- |
| `__init__.py` | 18 | WSJT-X integration: UDP protocol, WSJT-X for WS Skim, click-to-work, rigctl and audio export. |
| `click_to_work.py` | 695 | Glue between the roster, the transceiver and the operator's WSJT-X. |
| `operator_link.py` | 369 | UDP link to the operator's existing WSJT-X for same-band click-to-work. |
| `rigctl.py` | 272 | Hamlib NET rigctl client for frequency and operating mode only. |
| `skim_link.py` | 417 | Click-to-work: WS Skim talks to "WSJT-X for WS Skim" over WSJT-X UDP. |
| `skim_session.py` | 210 | WSJT-X for WS Skim as a helper that lives for the WS Skim session. |
| `skim_wsjtx.py` | 518 | "WSJT-X for WS Skim": a separate WSJT-X that works stations on WS Skim's slice. |
| `wsjtx_audio_export.py` | 442 | MAP144 -> WSJT-X audio bridge: live baseband → virtual soundcard. |
| `wsjtx_freqlist.py` | 251 | Read WSJT-X's frequency list (Settings > Frequencies) from its .ini, read-only. |
| `wsjtx_udp.py` | 755 | WSJT-X UDP Network Message protocol — builders, identity, and a parser. |

### `ws_skim/output/` — Where decodes go

| Module | Lines | Responsibility |
| --- | ---: | --- |
| `__init__.py` | 18 | Where decodes go: WSJT-X UDP / PSKReporter reporting, the spot bus, MAP65 export, geography. |
| `geo.py` | 309 | Pure geographic helpers for the Band Map panel. |
| `map65_export.py` | 350 | MAP65 timf2 I/Q export — tee a 96 kHz dual-pol stream from the B210 to MAP65. |
| `reporting.py` | 859 | Reporting — WSJT-X UDP export and PSKReporter upload for decoded spots. |
| `spot_bus.py` | 314 | Normalized spot bus for the Band Map. |

### `ws_skim/gui/` — Qt windows and panels

| Module | Lines | Responsibility |
| --- | ---: | --- |
| `__init__.py` | 18 | Qt windows and panels: the main window, its displays, and every View/Diagnostics window. |
| `average_menu.py` | 216 | The Mode menu's averaging modes: names, saved choice and submodes. |
| `band_activity_window.py` | 696 | Band Activity window (View → Band Activity): the whole band, every mode. |
| `band_map_window.py` | 540 | Band Map panel — live great-circle activity map (v1: PSKReporter layer). |
| `bands.py` | 181 | Band tables per mode and the main window's band selector list. |
| `captures.py` | 238 | Captures and decode history: save a capture from the Fast Graph, open it in the Analysis Window, browse captures, and refill the decode panel at start-up. |
| `displays.py` | 816 | Display update/render logic for spectrogram, noise-floor, and energy overlays. |
| `fast_graph_marks.py` | 209 | MSK144 detections on the Fast Graph while MSK144 runs alongside FT8/FT4. |
| `ft8_window.py` | 1224 | Mode menu (MSK144, or FT8 and/or FT4) and the FT8 Sync Map (Diagnostics) window. |
| `jt9_guide.py` | 41 | Plain-language guidance when the jt9 decoder from WSJT-X is missing. |
| `level_controls.py` | 154 | Slider handlers: display levels, detection levels, noise blanker factor and backend, time-domain scale and span. |
| `map65_window.py` | 202 | MAP65 Export panel — set the destination IP/port and frequency plan for the 96 kHz dual-pol timf2 I/Q stream tee'd from the B210 to MAP65. |
| `menus.py` | 204 | Main window menu bar: File (receivers, captures), View, Mode, Diagnostics and Help. |
| `panel_window.py` | 69 | Free-floating panel window that remembers its geometry and keeps its View menu action in step. |
| `plot_style.py` | 112 | Shared pyqtgraph axis typography for WS Skim plots. |
| `reporting_window.py` | 265 | Reporting panel window — My Station settings, WSJT-X UDP and PSKReporter controls. |
| `roster_window.py` | 254 | View → Roster: Hub-style browser roster (needed badges, filters, Ctrl+/-). |
| `rx2_controls.py` | 119 | Toolbar controls for receiver 2 (RSPduo tuner 2), WSJT-X style. |
| `screenshot_window.py` | 240 | Screenshot capture window — save any combination of MAP144 windows to PNG. |
| `source_select.py` | 228 | Receiver and band selection from the File menu and the band pulldown: switch receiver, retune, apply a band. |
| `status_panel.py` | 634 | Main window: program status only, in the style of the WS Hub launcher. |
| `toolbar.py` | 52 | Main window band selector toolbar. |
| `transceiver_window.py` | 192 | View → Transceiver and WSJT-X: click-to-work settings for the existing radio. |
| `ui.py` | 719 | Main window layout (``setup_ui``) and Help → About for the radio IQ visualizer. |
| `update_ui.py` | 231 | Update dialogs: a check shortly after startup and Help → Check for Updates. |
| `visualizer.py` | 108 | WSSkimVisualizer — main window for the map144 MSK144 meteor scatter decoder. |
| `widgets.py` | 36 | Shared custom PyQtGraph/Qt widgets. |
| `ws_style.py` | 146 | Shared look for WS-series windows. |

### `ws_skim/gui/analysis/` — Analysis Window (offline IQ capture viewer)

| Module | Lines | Responsibility |
| --- | ---: | --- |
| `__init__.py` | 19 | Analysis Window: offline IQ capture viewer (window, layout, rendering, decoding, replay engine). |
| `compute.py` | 131 | Computation behind the Analysis Window that needs no widgets: finding a capture's launch record, its period offset, and the audio spectrogram. |
| `decoding.py` | 255 | Analysis Window decoding: the replay decode queue, manual decodes on click, and candidate coherence. |
| `layout.py` | 762 | Analysis Window layout: builds every widget, and saves and restores the window's settings. |
| `plotting.py` | 39 | Plot helpers for the Analysis Window: plot widgets and the heatmap colour map. |
| `render.py` | 654 | Analysis Window drawing: the spectrogram, heatmaps, epoch row, TFMF dots, audio spectrogram and info bars. |
| `replay.py` | 568 | Offline IQ replay engine for the Analysis Window. |
| `window.py` | 351 | Analysis Window — offline IQ capture viewer. |

### `ws_skim/gui/band_activity/` — Band Activity window building blocks

| Module | Lines | Responsibility |
| --- | ---: | --- |
| `__init__.py` | 4 | Band Activity window building blocks: settings, waterfall, detections, mode legends, markers, time axis and Kiwi drag-to-tune.  The window itself is ``ws_skim.gui.band_activity_window``. |
| `axis.py` | 62 | Band Activity time axis with quarter-minute ticks. |
| `detections.py` | 263 | Band Activity detections: decode and IQ-record conversion and the time-windowed store. |
| `kiwi_drag.py` | 83 | Band Activity: drag a Kiwi pane to retune the KiwiSDR. |
| `markers.py` | 120 | Band Activity detection markers and sub-band shading. |
| `modes.py` | 128 | Band Activity mode tables, colours and legends. |
| `settings.py` | 128 | Band Activity window settings: keys, limits and saved-value helpers. |
| `waterfall.py` | 362 | Band Activity waterfall: spectrum history buffer, resampling and the image item. |

### `ws_skim/gui/source_windows/` — Receiver windows (View menu)

| Module | Lines | Responsibility |
| --- | ---: | --- |
| `__init__.py` | 164 | Per-source radio interface windows and IQ/Noise Blanker window. |
| `airspy.py` | 58 | Airspy HF+ window. |
| `common.py` | 158 | Shared pieces of the receiver windows: label and form helpers, stream rows, and the signal / noise / peak level readouts. |
| `flex.py` | 542 | FlexRadio window, including the WSJT-X for WS Skim set-up button and status. |
| `iq_nb.py` | 558 | View → IQ / Noise Blanker window: blanker controls, blanking bar and IQ levels. |
| `kiwi.py` | 399 | KiwiSDR window: the slot table (enable, preset, frequency), AGC and retune. |
| `rtlsdr.py` | 60 | RTL-SDR window. |
| `sdrangel.py` | 538 | SDRangel window: executable, layout, UDP sink and SSB service set-up. |
| `sdrconnect.py` | 227 | SDRplay / SDRconnect window: tuner and mode choice, apply, status bar. |
| `usrp.py` | 328 | USRP B210 window: gain and antenna per channel, stream status. |

### `ws_skim/needed/` — "Needed" logic: LoTW, ADIF logs, DXCC / zones / places

| Module | Lines | Responsibility |
| --- | ---: | --- |
| `__init__.py` | 16 | Needed-station logic for the WS Skim roster (adapted from WS Hub). |
| `adif.py` | 250 | Length-aware ADIF reader. WS Skim only reads logs; it never writes one. |
| `bands.py` | 51 | Amateur band labels from frequency. Slim copy of the WS Hub table (no IF mapping). |
| `callsign.py` | 157 | Callsign shape shared by the country file and the builtin prefix list. |
| `checklist.py` | 813 | Just-operating checklist: why a heard station is needed or not. |
| `cty.py` | 594 | Read-only ``cty.dat`` (AD1C country file) for continent and zones. |
| `filter.py` | 79 | Operate roster show-menu: which heard stations stay on the page. |
| `logs.py` | 176 | Discover and poll the ADIF log used for worked-before. |
| `lotw.py` | 385 | LoTW confirmations GridTracker already downloaded. |
| `message.py` | 128 | Best-effort (is_cq, dx_call, to_call, grid, message_tail) from a decode. |
| `paths.py` | 70 | Standard directories used to find WSJT-X logs and cty.dat. |
| `places.py` | 146 | US states, DC, and Canadian provinces — postal abbreviations only. |
| `zones.py` | 156 | CQ and ITU zone from a Maidenhead grid. Stdlib only. |

### `ws_skim/roster/` — Browser roster (Hub style)

| Module | Lines | Responsibility |
| --- | ---: | --- |
| `__init__.py` | 27 | Browser roster: session, local HTTP + SSE server, and window opener. |
| `browser.py` | 132 | Open the roster in a dedicated browser app window (Hub-style). |
| `model.py` | 446 | In-memory decode list and one-row-per-station roster (Hub-style). |
| `server.py` | 324 | Local stdlib HTTP + SSE server for the roster page. |

### `ws_skim/router/` — B210 multi-mode audio / IQ router (router_app.py)

| Module | Lines | Responsibility |
| --- | ---: | --- |
| `__init__.py` | 30 | B210 multi-mode audio / IQ router core. |
| `band_plan.py` | 129 | WSJT-X dial-frequency table for the B210 audio/IQ router. |
| `dial_audio.py` | 147 | Per-dial NCO + decimate bank → WsjtxAudioExporter sinks. |
| `engine.py` | 435 | Router engine: plan LO, open B210, blank, run dial-audio + wideband banks. |
| `gui.py` | 607 | PyQt5 GUI for the B210 multi-mode audio / IQ router. |
| `lo_planner.py` | 156 | Choose B210 pan_center + hardware sample rate to cover selected dials. |
| `wideband_iq.py` | 82 | Optional MAP65 / QMAP TIMF2 destinations for the router. |

