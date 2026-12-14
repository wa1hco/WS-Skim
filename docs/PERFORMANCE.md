# WS Skim performance features

Numbers below come from the code, tests, commits or other docs in this
repository and name their source. Anything not recorded there is marked
**unmeasured**.

## GPU acceleration
- **What runs on it:** only the time-frequency matched-filter (TFMF) surface and its peak picking, which feed **View → MSK144 Sync Detection** and **View → MSK144 Sync Candidate Map**. Detection and decoding do not need the GPU.
- **Backend:** CuPy with NVIDIA's CUDA libraries (runtime compiler, cuFFT). The installer puts them in WS Skim's own Python environment (about 400 MB), so no CUDA toolkit has to be installed on the computer. The card needs a recent NVIDIA driver; RTX 50 cards need driver 570 or newer (CUDA 12.8 support).
- **Detection and fallback:** at start-up WS Skim probes the GPU; if CuPy is missing or the GPU or driver is unusable, it logs the reason and uses the CPU (NumPy/SciPy) path. Nothing for you to set.
- **Memory:** the GPU memory pool is capped at the smaller of half the card's memory and 4 GiB.
- **Installing:** the Linux and Windows installers add CuPy and the CUDA libraries by themselves when they find an NVIDIA card with its driver, try the GPU and say whether it will be used. They do this on every install and update, so updating keeps the GPU working. Computers without an NVIDIA card skip it and use the CPU.
- **Parity tests:** an automated test compares the GPU and CPU results (2 Hz, 5 ms, 0.5 dB tolerances). It is skipped on machines without a GPU.
- **Recorded figures** (code comments and a commit message, not re-measured here): the surface takes about 10 ms on a GPU against 4–7 s on the CPU.
- **Not done:** keeping IQ resident on the GPU across blocks, and using the GPU to drive decodes.

## CPU
- **numba kernels:** the channelizer and the MSK144 sync correlator are compiled once and cached. For MSK144 alongside FT8/FT4 they are warmed before the first live block (about 1.5 s per the code comment).
- **Batching:** the MSK144 slice feeds its engine 4800 samples (0.1 s) at a time, about ten channelizer calls a second. The test.50 release notes say this cut the detector's CPU to about a third; no measurement is kept in the repository.
- **Queues:** the MSK144 alongside queue holds 20 s of IQ, so a start-up or band-change stall no longer drops audio.
- **Threads:** jt9 runs as separate programs, up to 4 at once, with a lower depth when more than 8 FT8/FT4 sections are busy; each RSPduo tuner and the MSK144 slices run on their own thread.
- **Second MSK144 slice:** on 6 m, MSK144 alongside FT8/FT4 uses two 48 kHz slices (50.260 and 50.290) so the whole segment up to 50.307 MHz is searched. That is a second slice filter, channelizer and detector, on the same MSK144 thread, so the MSK144 part of the work is roughly double; it has not been measured.
- **Block pipeline:** a newer MSK144 pipeline is built from blocks joined by bounded queues. It is off by default behind a Diagnostics switch; its recorded CPU was 0.86 of the old decoder's in one test.
- **Section filtering:** on 40 recorded 40 m periods, jt9 sections per period fell from 11.7 to 4.9 and decodes rose from 1982 to 2129 (test.11 notes).

## Only when needed
- MSK144 Sync Detection and MSK144 Sync Candidate Map compute only while one of those windows is visible. Before this, about 85% of CPU in a profile was spent there (commit db5131c).
- Band Activity costs nothing while hidden or with Waterfall unticked.
- The MSK144 channelizer does not run when MSK144 is off.
- The Q65/JT65/JT4 history (11 minutes of IQ) exists only while one is ticked: 127 MB at 48 kHz, 253 MB at 96 kHz.

## Measured costs from the plan docs (8-core test machine)
From `docs/plan/ws-skim-two-tuner.md`: SDRconnect 2 MS/s reduced to 48 kHz uses 13–14% of one core per tuner; an FT8 receiver without jt9 uses 0.32 core-seconds per audio-second; an MSK144 receiver about 1.1. jt9 cost was not measured.
