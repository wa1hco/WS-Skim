# Finishing the modularization

Status: **in progress on branch `modularize`** (asked by Jeff on 7 Dec 2026:
"finish modularization and cleanup the source").
Baseline: `main` at 8502aa6 (v0.1.4-test.51).

The rule for every stage: refactor and cleanup only. Nothing a user can see
changes, each stage is its own commit, and each commit keeps the full
test suite and `ruff` green. The only tests allowed to fail are the three
already failing on `main`: the two msk144 replay tests that fail only on
the build box, and the flaky `test_parity_on_strong_multi_ping_sim`.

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
  `detection.py` (1020).
- **Dead code.** About 40 functions and methods that nothing calls,
  including tests and tools (from vulture, each one checked by hand).
- **Top level.** `fortran_bp_test/` (Fortran test harnesses) shipped in
  releases. `tools/dev/gap2_diagnose.py` looked for it under `tools/dev/`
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
   in `docs/TODO.md`.

## Left for later (needs Jeff's live bake-in first)

- Turn the block pipeline on by default, then delete the legacy hop loop
  and finally `process_iq_data`. Phase 5 items #13, #14 and the public
  half of #16 go with it.
- Engine split steps 1 to 4 for the stage state. Moving each stage's
  state into its block only pays off once the blocks own the work.
- GUI by composition (`WSSkimVisualizer` holding an Engine instead of
  being one). This comes after the display stage owns its state.
