# WS Skim on Linux — developer notes

These notes are for running WS Skim from a git checkout. Most users
should follow the install steps in the top-level [README](../../README.md)
instead. This page covers command-line options and environment
variables that are deliberately left out of the user-facing docs.

Linux is the primary development and station platform (tested on
**Ubuntu 22.04 / 24.04**).

## Requirements

- Python **3.10–3.12** (the range in pyproject.toml `requires-python`;
  `scripts/install.sh` reads it and prefers 3.12).  If the computer
  only has a newer Python, the installer stops and says how to get 3.12.
- [WSJT-X](https://wsjt.sourceforge.io/) (provides `jt9` / `msk144sim`)
- Git
- Optional: `python3-uhd` (apt) for USRP/B210. `scripts/install.sh`
  creates the venv with `--system-site-packages` so UHD is visible.
- Optional NVIDIA GPU: CuPy extras via `./scripts/install.sh --gpu`, or
  auto-detected.

## Install from a checkout

```bash
git clone https://github.com/wa1hco/WS-Skim.git ~/ws-skim
cd ~/ws-skim
./scripts/install.sh
```

The screenshots named by `docs/briefing.md`, `tools/dev/make_slides.py` and a
few analysis tools stay in `docs/figures/`. Older corpus galleries and
unused screenshots are not tracked, so a new clone or an update of an
existing one will not have them in your folder (they remain in git
history). The list and a command to restore them are in
`docs/figures/UNTRACKED.txt`.

What `scripts/install.sh` does (re-runnable, so it is also the update
step):

- Creates or reuses `.venv` (with system site-packages for UHD)
- `pip install -r requirements.txt`
- Installs GPU extras (`requirements-gpu.txt`: CuPy plus NVIDIA's CUDA
  libraries as pip packages) when an NVIDIA driver is detected
  (`nvidia-smi` or `/proc/driver/nvidia`), then runs
  `ws_skim.cuda_preload.gpu_self_test()` and reports the result.
  `--gpu` or `WS_SKIM_GPU=1` forces it and `WS_SKIM_GPU=0` skips it
  (CI uses that). `ws_skim/cuda_preload.py` points CuPy at those packages
  before every `import cupy`.
- Verifies `jt9` discovery (warning only if missing)

Override the Python interpreter:
`WS_SKIM_PYTHON=/path/to/python3 ./scripts/install.sh`

To add the WS Skim menu entry and desktop icon for a checkout, run
`./scripts/install-desktop.sh` (`--remove` to take them away).

## Update

```bash
git pull
./scripts/install.sh
```

## Run

```bash
./scripts/run.sh
```

or directly:

```bash
.venv/bin/python ws_skim.py --bind-client-id <uuid> --log-level DEBUG
```

| Option | Default | Description |
|--------|---------|-------------|
| `--bind-client-id UUID` | — | FlexRadio `client bind` when required |
| `--bind-client UUID` | — | Deprecated alias |
| `--log-level LEVEL` | INFO | `DEBUG` … `CRITICAL` |

Sample rate and source type are chosen in the app (**File** menu),
not on the command line. The first launch may take ~10 s while numba
JIT-compiles hot paths.

## Environment variables

See [env.md](env.md) for the full list, the `MAP144_*` fallback, and
the drop date for the old names.

| Variable | Used by | Purpose |
|----------|---------|---------|
| `WS_SKIM_PYTHON` | `install.sh` | Python interpreter to build the venv from |
| `WS_SKIM_GPU` | `install.sh` | `1` forces GPU extras, `0` skips them |
| `WS_SKIM_JT9` | app | Full path to `jt9` if it is not found automatically |

The older `MAP144_` spelling of each variable still works until the
first release after 2027-03-01, or v0.2.0, whichever comes first; when
both are set, `WS_SKIM_` wins.

## Debug logging

There is no GUI control for log level. Start WS Skim with
`--log-level DEBUG` (see the Run section above). The same flag writes
a more detailed log file in the user log directory. Swallowed errors
in sources, reporters, and the UI are recorded at debug (warning when
a source, reporter, or decode is at risk).

## Test signals

```bash
.venv/bin/python tools/dev/generate_msk144.py --count 10
.venv/bin/python tools/dev/generate_msk144.py --count 10 --callsigns
```

Output goes under `MSK144/simulations/` in a checkout (or, once the
app has been started, `~/WS-Skim/recordings/simulations`). Load it with
**File → WAV File**.

## jt9 not found

Install WSJT-X so `jt9` is on `PATH` (often `/usr/bin/jt9` or
`~/.local/bin/jt9`), or set `WS_SKIM_JT9=/full/path/to/jt9`.

## USRP / B210

Install the distro UHD bindings, for example on Debian/Ubuntu:

```bash
sudo apt install python3-uhd
./scripts/install.sh   # the venv must see system site-packages
```

See also [windows.md](windows.md) and [../router.md](../router.md).

## Shared look with WS Hub

The main status window follows the WS Hub launcher (colours, type and
sizes live in ``ws_skim/gui/ws_style.py``). The roster page keeps a copy of
Hub's console stylesheet in ``ws_skim/roster/static/wims.css``. To check
those against a Hub checkout, or to refresh the stylesheet copy (the
Skim-only appendix is kept):

```bash
.venv/bin/python tools/dev/sync_ws_style.py --hub /path/to/WS-Hub
.venv/bin/python tools/dev/sync_ws_style.py --hub /path/to/WS-Hub --write
```

A neighbour of this tree named ``WS-Hub``, ``ws-hub-ro`` or ``wims`` is
used if ``--hub`` is omitted.
