# WS Skim architecture (developer notes)

For users, see [FEATURES.md](../FEATURES.md). This page is for people
changing the code. It describes the layout on `main` at v0.1.4-test.51 and
the cleanup in progress on branch `modularize`, tracked in
[plan/modularization-finish.md](../plan/modularization-finish.md).

> **Status of the module map.** Today `ws_skim/` is a flat package of about
> 90 modules. Stage 3 of the modularization plan groups them into
> subpackages. The groups below are the plan's target; the per-module
> tables list every module by its **current** path. When the `modularize`
> branch merges, update the paths here (each file moves whole, so
> `git log --follow` still works).

## The data path

```
receiver (Flex DAX IQ, SDRconnect, KiwiSDR, B210, Airspy, RTL-SDR, SDRangel, WAV)
   |  IQ in blocks, one stream_source description per receiver
   v
process_iq_data  (processing.py)  six stages, in this order
   _stage_source  ->  _blank  ->  _ring  ->  _channelize  ->  _detect  ->  _display
   |                   |          |           |                |           |
   source/time base    noise      history     48 channels     MSK144      waterfalls,
   (timebase.py)       blanker    ring        at 12 kHz       detection   markers
                                  (11 min)    (channelizer)   + TFMF
                                     |
                                     +--> FT8/FT4 and Q65/JT65/JT4: per-period sync search
                                          -> decoder_router -> jt9 (WSJT-X)
   decodes -> reporting.py -> WSJT-X UDP, PSKReporter, roster, Band Map, Band Activity
```

- **Legacy path and block pipeline.** The legacy `process_iq_data` hop loop
  is still the default. It is now a short driver over the six stage
  functions, protected by a bit-for-bit golden test
  (`tests/test_process_iq_parity.py`). The block pipeline
  (`block_pipeline.py`, `blocks/`) does the same work as `Block`s joined by
  bounded `Stream`s; it is **off by default** and waits for the live A/B
  bake-in in [block-ab-bake-in.md](../block-ab-bake-in.md).
  [block-stream-design.md](../block-stream-design.md) is the design.
- **Time.** `timebase.py` is the single owner of sample-to-UTC conversion:
  a sample clock and a wall clock, with gaps filled as blank rows rather
  than compressing time.
- **Rates.** `rates.py` decides the IQ rate per receiver: 48 kHz base, 96 kHz
  for SDRconnect, and for Flex when WS Skim makes its own panadapter. MSK144
  alongside FT8/FT4 cuts its own 48 kHz slice from the 96 kHz stream
  (`msk_subband.py`, `msk_alongside.py`).
- **GPU.** Only the time-frequency matched filter for MSK144 can use
  CuPy/CUDA (`gpu_tfmf/`), with a CPU fallback and a parity test. See
  [PERFORMANCE.md](../PERFORMANCE.md).
- **Engine and window.** `engine.py` is the Qt-free DSP base class;
  `visualizer.py` defines the main window as a subclass of the Engine and
  `QMainWindow`. About 100 free functions in other modules are bound onto
  it. The Engine split plan in [TODO.md](../TODO.md) is the way out of
  that, and it mostly waits for the block pipeline to become the default.

## Target groups (plan stage 3)

| Group | Holds |
| --- | --- |
| top level | app infrastructure (version, paths, settings, env, single instance, updater) and the pipeline core (`engine`, `processing`, `block_pipeline`, `timebase`, `iq_records`) |
| `sources/` | receivers and their lifecycle code (stage 4 moves per-receiver connect/start/stop here from `runtime.py`) |
| `dsp/` | channelizer, noise blankers, detection, spectrogram, history ring |
| `decode/` | MSK144 decoders, FT8/FT4 search and decode, Q65/JT65/JT4 sync and averaging, decoder router |
| `wsjtx/` | WSJT-X UDP, frequency list, WSJT-X for WS Skim, click-to-work links |
| `output/` | reporting, PSKReporter, MAP65 export, audio export, roster server |
| `gui/` | windows (stage 5 splits `source_windows.py` into one module per receiver under `gui/source_windows/`, shared helpers in `common.py`) |

The paths the installers and launchers use (`ws_skim.py`, `router_app.py`,
`ws_skim.buildinfo`, `ws_skim.app_identity`, and `find_jt9` in `install.sh`)
are checked after the move.

## Current modules

### Entry points and app infrastructure

| Module | Role |
| --- | --- |
| `ws_skim.py`, `router_app.py` (repo root) | The two programs: WS Skim and the B210 router |
| `buildinfo`, `app_identity`, `user_paths`, `env`, `single_instance` | Version string, desktop identity, settings/log/recordings locations, `WS_SKIM_` environment switches, one copy per user |
| `update_check`, `update_ui` | Check GitHub for a newer release, download and install; the dialogs |
| `runtime` | Radio client setup, the background thread loop and shutdown |

### Receivers

| Module | Role |
| --- | --- |
| `stream_source`, `rates`, `receiver_context`, `receivers`, `rx2_controls` | Receiver description, sample rates, receiver-first selection, RSPduo second tuner |
| `sdrconnect_source`, `kiwi_source`, `kiwi_slots`, `kiwi_rx`, `usrp_source`, `airspy_source`, `rtlsdr_source`, `sdrangel_source` | One module per receiver family |
| `flexclient/` (repo root), `flex_pan`, `slice_keeper`, `agc_audio` | Flex client, own panadapter placement, home-dial slice keeper, AGC-off servo |
| `blocks/flex_source`, `wav_source`, `synthetic_source` | Block-form sources (Flex, WAV replay, test signal) |

### Signal processing and detection

| Module | Role |
| --- | --- |
| `timebase`, `history_ring`, `iq_records` | Time base, stored wideband IQ, typed stage records |
| `noise_blanker`, `nb_nr0v_wideband` | Blanker backends (Bypass, Linrad, NR0V-Wideband) |
| `channelizer`, `channel_plan`, `spectrogram`, `waterfall` | 48-channel polyphase channelizer, channel grid, shared spectrogram and waterfall kernels |
| `processing`, `detection`, `sq_det`, `gpu_tfmf/` | MSK144 detection pipeline, helpers, sync-quality formula, GPU matched filter |
| `costas_search`, `ft8_engine`, `ft8_decode`, `decode_filter` | FT8/FT4 wideband sync search, per-period run, jt9 decode, false-decode filter |
| `sync_tone`, `average_dispatch`, `average_output`, `average_menu`, `decoder_router` | Q65/JT65/JT4 detectors and averaging hook, Mode menu choices, routing candidates to jt9 |
| `msk144_decode`, `msk144_spd` | Python MSK144 frame decoders |
| `msk_alongside`, `msk_subband`, `fast_graph_marks` | MSK144 alongside FT8/FT4 |
| `modes` | The one mode table (timing, tones, bandwidth, jt9 flags) |
| `jt9_guide` | Plain-language help when jt9 is missing |

### Block pipeline

`block_pipeline`, `blocks/` (`block`, `stream`, `types`, `graph`,
`topology`, and one block per stage: `noise_blanker_block`,
`channelizer_block`, `combiner_block`, `detector_block`,
`tfmf_detector_block`, `decoder_block`, `display_block`, `history_block`,
`reporter_block`, plus `tee` and `jsonl_sink`). Not the default yet.

### WSJT-X links, click to work and reporting

| Module | Role |
| --- | --- |
| `wsjtx_udp`, `wsjtx_freqlist`, `wsjtx_audio_export` | WSJT-X UDP protocol, read-only frequency list, audio bridge to a virtual sound card |
| `operator_link`, `click_to_work`, `rigctl` | Same-band click-to-work to the operator's WSJT-X, glue, Hamlib NET rigctl client |
| `skim_wsjtx`, `skim_link`, `skim_session` | "WSJT-X for WS Skim" (experimental own-slice path) |
| `reporting`, `reporting_window`, `spot_bus`, `map65_export`, `map65_window` | WSJT-X UDP and PSKReporter output, Reporting panel, normalized spot bus, MAP65 export |
| `roster/`, `needed/` | Browser roster (HTTP and server-sent events) and needed-station logic (ADIF, cty, LoTW, zones) |
| `data/` | Bundled `cty.dat`, world map, WSJT-X frequency table |

### Windows and displays

| Module | Role |
| --- | --- |
| `visualizer`, `ui`, `status_panel`, `widgets`, `ws_style`, `plot_style`, `displays` | Main window, layout and sliders, status panel, shared widgets and styling, display update logic |
| `source_windows`, `transceiver_window`, `roster_window`, `reporting_window`, `screenshot_window` | Per-receiver windows (including the IQ / Noise Blanker window), settings and tool windows |
| `band_activity_window`, `band_map_window`, `geo`, `ft8_window` | Band Activity, Band Map, map geometry, Mode menu and FT8 Sync Map |
| `analysis_window`, `analysis_engine`, `capture` | Analysis Window, its offline replay engine, capture files |

### The B210 router

`router/` (`engine`, `gui`, `lo_planner`, `band_plan`, `dial_audio`,
`wideband_iq`) is a separate program that shares the B210 across several
WSJT-X instances. See [router.md](../router.md).

## Where else to look

- [env.md](env.md) for the developer environment switches,
  [linux.md](linux.md), [windows.md](windows.md) and
  [releasing.md](releasing.md) for platform and release work.
- [TODO.md](../TODO.md) for the open work list and the Engine split plan.
- `tests/` for the contracts: `test_process_iq_parity.py` (golden test for
  the six stages), `test_tfmf_gpu_cpu_parity.py`, `test_user_facing_docs.py`.
