# Archived experiments

These folders are research and measurement trees that are not part of
the shipped program.  They used to live at the repository root under
`experiments/`.

The MSK144 time-frequency matched-filter library that the application
imports is now in `ws_skim/msk144_tfmf/`.  `msk144_gpu_tfmf/` here keeps only
the measurement, proof and sensitivity scripts, plus `synthetic.py`.

The other trees are left as they were:

- `msk144_detection_compare/` — decoder/detection curve measurements
- `msk144_gpu_wideband_sync/` — wideband GPU sync experiments
- `msk144_greedy_integration/` — greedy coherent-integration trials

To run a script, from the repository root:

    PYTHONPATH=tools/dev .venv/bin/python tools/dev/experiments/msk144_gpu_tfmf/benchmark.py

`from experiments.…` imports work when `tools/dev` is on `PYTHONPATH`.
pytest already adds that path.  None of these tests are in the default
CI suite.
