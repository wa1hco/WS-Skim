# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
"""Make CuPy find the NVIDIA CUDA libraries that the installer put in WS Skim's
own Python environment.

The installer adds NVIDIA's CUDA runtime-compiler (NVRTC), cuFFT, CUDA runtime
and nvJitLink as ordinary Python packages (``nvidia-*-cu12``; see
``requirements-gpu.txt``) next to CuPy, so no CUDA toolkit has to be installed
on the computer.  CuPy 13 does not look inside those packages by itself, so
without this module it logs "failed to load libnvrtc.so.12" and the GPU path
falls back to the CPU.

Call :func:``preload_cuda_libraries`` before every ``import cupy``.

* Linux: the libraries are loaded now, in dependency order, so the system
  loader already has them when CuPy asks for them by name.  These copies win
  over a CUDA toolkit installed on the computer, because a toolkit older than
  12.8 cannot compile for RTX 50 cards.
* Windows: the packages' ``bin`` folders are added to the DLL search path.
* Anything else, or no such packages in the environment: nothing happens, and
  a CUDA toolkit installed on the computer is used as before.

It never raises.  If anything goes wrong the GPU is simply not found and WS
Skim uses the CPU, exactly as on a computer without an NVIDIA card.
"""

from __future__ import annotations

import ctypes
import glob
import logging
import os
import re
import sys
import threading

logger = logging.getLogger(__name__)

# (package folder under nvidia/, file-name pattern), in dependency order:
# cuFFT needs nvJitLink; NVRTC and the runtime stand alone.  Only the plain
# versioned library is loaded (not libcufftw, nor NVRTC's builtins, which
# NVRTC finds next to itself).
_LINUX_LIBS = (
    ("nvjitlink", re.compile(r"^libnvJitLink\.so\.\d+$")),
    ("cuda_runtime", re.compile(r"^libcudart\.so\.\d+$")),
    ("cuda_nvrtc", re.compile(r"^libnvrtc\.so\.\d+$")),
    ("cufft", re.compile(r"^libcufft\.so\.\d+$")),
)

_lock = threading.Lock()
_done = False
_loaded: list[str] = []
_dll_dirs: list[object] = []      # keep the Windows search-path handles alive


def nvidia_package_dirs(search_path: list[str] | None = None) -> list[str]:
    """The ``nvidia`` folders (pip's ``nvidia-*-cu12`` packages) on the path."""
    found: list[str] = []
    for entry in (sys.path if search_path is None else search_path):
        if not entry:
            continue
        cand = os.path.join(entry, "nvidia")
        if os.path.isdir(cand) and cand not in found:
            found.append(cand)
    return found


def _load_linux(nvidia_dirs: list[str], loader=None) -> list[str]:
    loader = loader or (lambda p: ctypes.CDLL(p, mode=ctypes.RTLD_GLOBAL))
    loaded: list[str] = []
    for sub, pattern in _LINUX_LIBS:
        for base in nvidia_dirs:
            libdir = os.path.join(base, sub, "lib")
            if not os.path.isdir(libdir):
                continue
            names = sorted(n for n in os.listdir(libdir) if pattern.match(n))
            if not names:
                continue
            path = os.path.join(libdir, names[-1])      # highest version
            try:
                loader(path)
                loaded.append(path)
            except OSError as exc:
                logger.debug("[cuda] could not load %s: %s", path, exc)
            break            # first environment folder that has it wins
    return loaded


def _load_windows(nvidia_dirs: list[str], add_dll_directory=None) -> list[str]:
    add_dll_directory = add_dll_directory or getattr(os, "add_dll_directory", None)
    added: list[str] = []
    for base in nvidia_dirs:
        for bindir in sorted(glob.glob(os.path.join(base, "*", "bin"))):
            if not os.path.isdir(bindir):
                continue
            try:
                if add_dll_directory is not None:
                    _dll_dirs.append(add_dll_directory(bindir))
                # LoadLibrary by plain name also searches PATH.
                parts = os.environ.get("PATH", "").split(os.pathsep)
                if bindir not in parts:
                    os.environ["PATH"] = bindir + os.pathsep + os.environ.get("PATH", "")
                added.append(bindir)
            except OSError as exc:
                logger.debug("[cuda] could not add %s: %s", bindir, exc)
    return added


def preload_cuda_libraries() -> list[str]:
    """Make the environment's NVIDIA CUDA libraries visible to CuPy.

    Safe to call any number of times, from any thread; the work is done once.
    Returns the libraries loaded (Linux) or folders added (Windows); empty when
    there was nothing to do.
    """
    global _done
    with _lock:
        if _done:
            return list(_loaded)
        _done = True
        try:
            dirs = nvidia_package_dirs()
            if not dirs:
                return []
            if sys.platform.startswith("linux"):
                _loaded.extend(_load_linux(dirs))
            elif sys.platform.startswith("win"):
                _loaded.extend(_load_windows(dirs))
            if _loaded:
                logger.info("[cuda] using the CUDA libraries in the WS Skim "
                            "environment (%d found)", len(_loaded))
        except Exception as exc:        # never let GPU setup stop the program
            logger.debug("[cuda] preload skipped: %s", exc)
        return list(_loaded)


def gpu_self_test() -> tuple[bool, str]:
    """Try the GPU for real: compile a small kernel and run an FFT.

    Returns ``(True, card name)`` or ``(False, plain-language reason)``.  Used
    by the installer to tell the operator whether the GPU will be used.
    """
    preload_cuda_libraries()
    try:
        import cupy as cp                       # type: ignore[import-not-found]
    except Exception as exc:
        return False, "CuPy could not be loaded (%s)" % _short(exc)
    try:
        if cp.cuda.runtime.getDeviceCount() < 1:
            return False, "no NVIDIA graphics card was found"
        props = cp.cuda.runtime.getDeviceProperties(0)
        name = props["name"]
        name = name.decode() if isinstance(name, (bytes, bytearray)) else str(name)
        kernel = cp.ElementwiseKernel("float32 x", "float32 y", "y = x * 2", "ws_skim_probe")
        doubled = kernel(cp.arange(8, dtype=cp.float32)).get()
        spectrum = cp.fft.fft(cp.arange(8, dtype=cp.complex64)).get()
        if float(doubled.sum()) != 56.0 or abs(complex(spectrum[0]) - 28) > 1e-3:
            return False, "the GPU gave wrong answers in a test"
        return True, name
    except Exception as exc:
        text = _short(exc)
        low = text.lower()
        if "driver" in low or "insufficient" in low:
            text += (" - the NVIDIA driver is too old; RTX 50 cards need "
                     "driver 570 or newer")
        return False, text


def _short(exc: BaseException) -> str:
    first = str(exc).strip().splitlines()[0][:160] if str(exc).strip() else ""
    return ("%s: %s" % (type(exc).__name__, first)).rstrip(": ")
