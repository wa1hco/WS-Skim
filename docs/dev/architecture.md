# WS Skim architecture (developer notes)

For users, see [FEATURES.md](../FEATURES.md). This page is for people
changing the code. It describes the package layout on branch `modularize`,
where stages 1–7 of [plan/modularization-finish.md](../plan/modularization-finish.md)
are done. That plan has the full module map with line counts; this page is
the shorter guide to where things live and how the data moves.

## The data path

```
receiver (Flex DAX IQ, SDRconnect, KiwiSDR, B210, Airspy, RTL-SDR, SDRangel, WAV)
   |  IQ in blocks, one stream_source description per receiver
   |  connect / start / stop: sources/control/<receiver>.py
   v
radio thread loop  (runtime.py)  ->  process_iq_data  (processing.py)
                                      six stages, in this order
   _stage_source  ->  _blank  ->  _ring  ->  _channelize  ->  _detect  ->  _display
   |                   |          |           |                |           |
   source/time base    noise      history     48 channels     MSK144      waterfalls,
   (timebase.py)       blanker    ring        at 12 kHz       detection   markers
                                  (11 min)    (dsp/channelizer) + TFMF    (gui/displays)
                                     |
                                     +--> FT8/FT4 and Q65/JT65/JT4: per-period sync search
                                          -> decode/decoder_router -> jt9 (WSJT-X)
   decodes -> output/reporting.py -> WSJT-X UDP, PSKReporter, roster, Band Map, Band Activity
```

- **Legacy path and block pipeline.** The legacy `process_iq_data` hop loop
  is still the default. It is a short driver over the six stage functions,
  protected by a bit-for-bit golden test (`tests/test_process_iq_parity.py`).
  The block pipeline (`block_pipeline.py`, `blocks/`) does the same work as
  `Block`s joined by bounded `Stream`s; it is **off by default** and waits
  for the live A/B bake-in in [block-ab-bake-in.md](../block-ab-bake-in.md).
  [block-stream-design.md](../block-stream-design.md) is the design.
- **Time.** `timebase.py` is the single owner of sample-to-UTC conversion:
  a sample clock and a wall clock, with gaps filled as blank rows rather
  than compressing time.
- **Rates.** `sources/rates.py` decides the IQ rate per receiver: 48 kHz
  base, 96 kHz for SDRconnect, and for Flex when WS Skim makes its own
  panadapter. MSK144 alongside FT8/FT4 cuts its own 48 kHz slices from the
  96 kHz stream (`dsp/msk_subband.py`, `decode/msk_alongside.py`): on 6 m
  two, centred on 50.260 and 50.290, each with its own bare MSK144 engine
  and a `launch_channel_window` on the engine that limits where it launches,
  so the two search adjacent dial ranges (50.239-50.272 and 50.273-50.307)
  without overlap. 2 m has one slice.
- **GPU.** Only the time-frequency matched filter for MSK144 can use
  CuPy/CUDA (`msk144_tfmf/`), with a CPU fallback and a parity test. See
  [PERFORMANCE.md](../PERFORMANCE.md).
- **Engine and window.** `engine.py` is the Qt-free DSP base class.
  `gui/visualizer.py` defines the main window as a subclass of the Engine
  and `QMainWindow`. About 100 free functions in other modules are bound
  onto it. The Engine split plan in [TODO.md](../TODO.md) is the way out of
  that, and it mostly waits for the block pipeline to become the default.

## Package layout

`ws_skim/` is grouped by responsibility. App infrastructure and the
pipeline core stay at the top. The six groups from the plan are
`sources/`, `dsp/`, `decode/`, `wsjtx/`, `output/` and `gui/`. Packages that
were already separate stayed where they were: `blocks/`, `msk144_tfmf/`,
`roster/`, `needed/` and `router/`.

The installers and launchers still use `ws_skim.py`, `router_app.py`,
`ws_skim.buildinfo`, `ws_skim.app_identity`, and `find_jt9` in
`ws_skim.decode.msk144_detection` (called from `scripts/install.sh`).

Whole files moved, so `git log --follow` still tracks them. A few large
files were also split by responsibility; those splits are listed under
the package they landed in.

### Top level — app infrastructure and the pipeline core

| Module | Role |
| --- | --- |
| `ws_skim.py`, `router_app.py` (repo root) | The two programs: WS Skim and the B210 router |
| `app_identity`, `buildinfo`, `user_paths`, `env`, `single_instance` | Desktop identity, version string, settings/log/recordings locations, `WS_SKIM_` environment switches, one copy per user |
| `update_check` | Check GitHub for a newer release, download it and install it |
| `engine`, `processing`, `block_pipeline`, `timebase`, `iq_records` | DSP engine (no Qt), the six-stage `process_iq_data` driver, the block-pipeline component, the dual-clock time base, typed records between stages |
| `runtime` | Radio client setup, the radio thread loop (`run_radio_source`), the tuned-frequency readout and shutdown. Per-receiver connect/start/stop moved to `sources/control/` |

### `sources/` — receivers

| Module | Role |
| --- | --- |
| `stream_source`, `rates`, `receiver_context`, `receivers` | Receiver description, sample rates, receiver-first selection, RSPduo second tuner |
| `sdrconnect_source`, `kiwi_source`, `kiwi_slots`, `kiwi_rx`, `usrp_source`, `airspy_source`, `rtlsdr_source`, `sdrangel_source` | One driver per receiver family |
| `flex_pan`, `slice_keeper`, `agc_audio`, `capture` | Own panadapter placement, home-dial slice keeper, AGC-off servo, 15-second IQ captures |
| `flexclient/` (repo root) | FlexRadio TCP / VITA-49 client |

`sources/control/` holds the receiver lifecycle split out of `runtime.py`.
One module per receiver (`flex`, `usrp`, `airspy`, `rtlsdr`, `sdrangel`,
`sdrconnect`, `kiwi`), shared helpers in `common.py` (dual-pol switching,
Fast Graph pane sizing, the WSJT-X audio export tap), and `wav.py` for
loading and replaying IQ WAVs. These are still free functions that take the
main window as `self`, not source objects.

### `dsp/` — signal-processing kernels

| Module | Role |
| --- | --- |
| `channelizer`, `channel_plan` | 48-channel polyphase channelizer and the IF channel grid |
| `noise_blanker`, `nb_nr0v_wideband` | Blanker backends (Bypass, Linrad, NR0V-Wideband) |
| `spectrogram`, `waterfall` | Shared spectrogram and waterfall kernels |
| `msk144_sq_det`, `sync_tone`, `costas_search` | MSK144 sync-quality formula, Q65/JT65/JT4 sync detectors, wideband FT8/FT4 Costas search |
| `history_ring`, `msk_subband` | Stored wideband IQ for the short average, MSK144's 48 kHz slice of a 96 kHz stream |

### `decode/` — modes and decoders

| Module | Role |
| --- | --- |
| `modes` | The one mode table (timing, tones, bandwidth, jt9 flags) |
| `msk144_detection`, `msk144_decode`, `msk144_spd` | MSK144 detection helpers and the Python MSK144 frame decoders |
| `ft8_engine`, `ft8_decode`, `decode_filter` | FT8/FT4 per-period run, jt9 decode per section, false-decode filter |
| `average_dispatch`, `average_output`, `decoder_router` | Q65/JT65/JT4 averaging hook, its output, routing candidates to jt9 |
| `msk_alongside` | MSK144 alongside FT8/FT4 on one 96 kHz receiver; the slice layout and per-slice engines |

### `wsjtx/` — WSJT-X integration

| Module | Role |
| --- | --- |
| `wsjtx_udp`, `wsjtx_freqlist`, `wsjtx_audio_export` | WSJT-X UDP protocol, read-only frequency list, audio bridge to a virtual sound card |
| `operator_link`, `click_to_work`, `rigctl` | Same-band click-to-work to the operator's WSJT-X, the glue, the Hamlib NET rigctl client |
| `skim_wsjtx`, `skim_link`, `skim_session` | "WSJT-X for WS Skim" (experimental own-slice path) |

### `output/` — where decodes go

| Module | Role |
| --- | --- |
| `reporting`, `spot_bus`, `map65_export`, `geo` | WSJT-X UDP and PSKReporter output, the normalized spot bus, MAP65 export, map geometry |

### `gui/` — Qt windows and panels

| Module | Role |
| --- | --- |
| `visualizer` | Main window: `WSSkimVisualizer(Engine, QMainWindow)` |
| `ui` | Main window layout (`setup_ui`) and Help → About. Split out of it: `menus` (menu bar), `toolbar` (band toolbar), `bands` (band tables and the band selector list), `panel_window` (free-floating panel base), `level_controls` (slider handlers), `source_select` (receiver and band selection), `captures` (captures and decode history) |
| `status_panel`, `displays`, `widgets`, `ws_style`, `plot_style` | Status-only main window, display update logic, shared widgets and styling |
| `ft8_window`, `average_menu` | The Mode menu and the FT8 Sync Map; averaging-mode names and submodes |
| `band_activity_window` | Band Activity window (panes, tick and redraw). Its building blocks are the `band_activity/` package: `settings`, `waterfall`, `modes`, `detections`, `markers`, `axis`, `kiwi_drag` |
| `band_map_window`, `roster_window`, `reporting_window`, `transceiver_window`, `map65_window`, `screenshot_window` | The other View windows |
| `fast_graph_marks`, `rx2_controls`, `update_ui`, `jt9_guide` | MSK144 markers on the Fast Graph, receiver-2 toolbar controls, update dialogs, plain-language help when jt9 is missing |

`gui/source_windows/` is the receiver-windows package split out of the old
`source_windows.py`: one module per receiver window (`flex`, `usrp`,
`airspy`, `rtlsdr`, `sdrconnect`, `sdrangel`, `kiwi`), the IQ / Noise
Blanker window in `iq_nb.py`, shared helpers in `common.py`, and the
per-tick dispatcher in the package `__init__.py`.

`gui/analysis/` is the Analysis Window, split from `analysis_window.py`
and `analysis_engine.py`: `window`, `layout`, `render`, `decoding`,
`plotting`, `compute`, and `replay` (the offline replay engine).

### Other packages

| Package | Role |
| --- | --- |
| `blocks/` | Block / Stream pipeline, off by default: `block`, `stream`, `types`, `graph`, `topology`, and one block per stage (`noise_blanker_block`, `channelizer_block`, `combiner_block`, `msk144_detector_block`, `msk144_tfmf_detector_block`, `decoder_block`, `display_block`, `history_block`, `reporter_block`), plus `tee`, `jsonl_sink`, and the block sources `flex_source`, `wav_source`, `synthetic_source` |
| `msk144_tfmf/` | GPU/CPU time-frequency matched filter (`tfmf`, `sync_template`) |
| `roster/` | Browser roster: session, local HTTP and server-sent events, window opener |
| `needed/` | Needed-station logic for the roster (ADIF, cty, LoTW, zones), adapted from WS Hub |
| `router/` | The separate B210 audio/IQ router (`engine`, `gui`, `lo_planner`, `band_plan`, `dial_audio`, `wideband_iq`). See [router.md](../router.md) |
| `data/` | Bundled `cty.dat`, world map, WSJT-X frequency table |

Developer tools, including the WSJT-X-derived Fortran test harnesses
(`fortran_bp_test/`), `make_slides.py` and `sync_pptx.py`, live under
`tools/dev/`.

## Left for later

These wait for Jeff's live A/B bake-in, as recorded in the plan:

- Turn the block pipeline on by default, then delete the legacy hop loop
  and finally `process_iq_data`.
- Engine split steps 1 to 4 for the stage state.
- GUI by composition (`WSSkimVisualizer` holding an Engine instead of
  being one).

## Where else to look

- [plan/modularization-finish.md](../plan/modularization-finish.md) for the
  stage list and the module map with line counts.
- [env.md](env.md) for the developer environment switches,
  [linux.md](linux.md), [windows.md](windows.md) and
  [releasing.md](releasing.md) for platform and release work.
- [TODO.md](../TODO.md) for the open work list and the Engine split plan.
- `tests/` for the contracts: `test_process_iq_parity.py` (golden test for
  the six stages), `test_msk144_tfmf_gpu_cpu_parity.py`, `test_user_facing_docs.py`.
