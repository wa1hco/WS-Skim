# Developer environment variables

These names are for development, tests, and checkout installs. They
must not appear in user-facing text (README, installer screens, in-app
help).

Every name below is read as `WS_SKIM_<NAME>` first, then `MAP144_<NAME>`.
When both are set, `WS_SKIM_` wins. An explicitly empty `WS_SKIM_` value
counts as set.

The `MAP144_*` fallback is deprecated. It will be removed in the first
release after **2027-03-01**, or in **v0.2.0**, whichever comes first.
Using an old name logs a one-time warning (in the app, through
`ws_skim.env.getenv`; in `scripts/install.sh`, on stderr).

Python call sites should use `ws_skim.env.getenv("NAME")` rather than
reading `os.environ` directly, so the prefix order and the deprecation
warning stay in one place.

## Inventory

| Suffix (use as `WS_SKIM_<suffix>`) | Where read | Purpose |
|------------------------------------|------------|---------|
| `PYTHON` | `scripts/install.sh` | Python interpreter used to create the checkout venv |
| `GPU` | `scripts/install.sh` | `1` forces GPU extras, `0` skips them |
| `JT9` | `ws_skim/decode/msk144_detection.py` | Full path to `jt9` if it is not found automatically |
| `OUTPUT_DIR` | `ws_skim/decode/msk144_detection.py` | Override the output / captures directory (tests use this) |
| `ADIF_GLOBS` | `ws_skim/gui/band_map_window.py` | Local ADIF file globs for call-to-grid lookup |
| `BASEMAP` | `ws_skim/gui/band_map_window.py` | Optional override path to a coastline / state-border GeoJSON basemap (default: the bundled Natural Earth file) |
| `WSJTX_AUDIO` | `ws_skim/sources/control/common.py` | Set to `0` to disable the WSJT-X audio export |
| `WSJTX_DEVICE` | `ws_skim/wsjtx/wsjtx_audio_export.py` | PortAudio output device name (substring OK); comma-list for multiple ports |
| `WSJTX_DEVICE_RF0` / `WSJTX_DEVICE_RF1` | `ws_skim/wsjtx/wsjtx_audio_export.py` | Per-port override of `WSJTX_DEVICE` |
| `WSJTX_SINK` | `ws_skim/wsjtx/wsjtx_audio_export.py` | PipeWire / Pulse sink name (default `map144_out`) |
| `WSJTX_TARGET_RMS` | `ws_skim/wsjtx/wsjtx_audio_export.py` | Target int16 RMS for the audio export (default `26`) |
| `BLOCKS_TOPOLOGY` | `ws_skim/block_pipeline.py` | Set to `gpu` to ask for the GPU matched-filter shadow graph when a GPU is present (default: CPU graph) |
| `USE_BLOCKS` | `ws_skim/engine.py` | Set to `1` to run the opt-in block pipeline as the primary path |
| `SHADOW_SQDET` | `ws_skim/processing.py`, `ws_skim/blocks/msk144_detector_block.py` | Set to `0` to disable the shadow sq_det comparison log |
| `TFMF_COHERENCE` | `ws_skim/processing.py` | Set to `0` to skip the TFMF coherence path |
| `TEST_CLOCK_DRIFT_PPM` | `ws_skim/blocks/source.py` | Inject clock drift in tests (parts per million) |
| `WSJTX_ALL` | `tools/dev/compare_msk144_vs_wsjtx.py` | Pin the path to WSJT-X `ALL.TXT` for decoder comparison |

That is 19 names: the 17 rows above, with `WSJTX_DEVICE_RF0` and
`WSJTX_DEVICE_RF1` counted separately.

## Debug logging

There is no GUI control for log level. From a checkout, pass
`--log-level DEBUG` when starting WS Skim (see [linux.md](linux.md) and
[windows.md](windows.md)). Log files also live in the user log
directory (outside the program folder). Debug is cheap to leave in
hot paths: `log.debug("...", arg, exc_info=True)` formats the message
only when debug is on.
