"""The CUDA libraries the installer puts in WS Skim's environment must be found by
CuPy without any setting by the operator, and must never get in the way of a
computer that has no GPU.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from ws_skim import cuda_preload

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _fresh_state(monkeypatch):
    monkeypatch.setattr(cuda_preload, "_done", False)
    monkeypatch.setattr(cuda_preload, "_loaded", [])
    monkeypatch.setattr(cuda_preload, "_dll_dirs", [])


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


def _linux_tree(site: Path) -> Path:
    nv = site / "nvidia"
    for rel in (
        "cufft/lib/libcufft.so.11", "cufft/lib/libcufftw.so.11",
        "cuda_nvrtc/lib/libnvrtc.so.12", "cuda_nvrtc/lib/libnvrtc.alt.so.12",
        "cuda_nvrtc/lib/libnvrtc-builtins.so.12.9",
        "cuda_runtime/lib/libcudart.so.12",
        "nvjitlink/lib/libnvJitLink.so.12",
    ):
        _touch(nv / rel)
    return nv


# -- nothing there: a no-op -------------------------------------------------


def test_no_nvidia_packages_is_a_no_op(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "path", [str(tmp_path)])
    monkeypatch.setattr(sys, "platform", "linux")

    def never(_path):
        raise AssertionError("must not load anything")

    assert cuda_preload.nvidia_package_dirs() == []
    assert cuda_preload._load_linux([], loader=never) == []
    assert cuda_preload.preload_cuda_libraries() == []


def test_empty_nvidia_folder_loads_nothing(tmp_path):
    (tmp_path / "nvidia").mkdir()
    seen = []
    assert cuda_preload._load_linux([str(tmp_path / "nvidia")], loader=seen.append) == []
    assert seen == []


# -- Linux: order and selection -----------------------------------------------


def test_linux_loads_in_dependency_order_and_only_the_plain_libraries(tmp_path):
    nv = _linux_tree(tmp_path)
    seen: list[str] = []
    loaded = cuda_preload._load_linux([str(nv)], loader=seen.append)
    names = [os.path.basename(p) for p in seen]
    assert names == ["libnvJitLink.so.12", "libcudart.so.12", "libnvrtc.so.12", "libcufft.so.11"]
    assert loaded == seen
    # not the builtins, the .alt copy, or the FFTW-compatible library
    assert not any("builtins" in n or ".alt." in n or "cufftw" in n for n in names)


def test_linux_takes_the_highest_version_and_the_first_environment_folder(tmp_path):
    first = tmp_path / "a" / "nvidia"
    second = tmp_path / "b" / "nvidia"
    _touch(first / "cufft/lib/libcufft.so.10")
    _touch(first / "cufft/lib/libcufft.so.11")
    _touch(second / "cufft/lib/libcufft.so.12")
    seen: list[str] = []
    cuda_preload._load_linux([str(first), str(second)], loader=seen.append)
    assert [Path(p).relative_to(tmp_path).as_posix() for p in seen] == ["a/nvidia/cufft/lib/libcufft.so.11"]


def test_linux_a_library_that_will_not_load_is_skipped_not_fatal(tmp_path):
    nv = _linux_tree(tmp_path)
    seen: list[str] = []

    def picky(path):
        if "nvrtc" in path:
            raise OSError("cannot open shared object file")
        seen.append(os.path.basename(path))

    loaded = cuda_preload._load_linux([str(nv)], loader=picky)
    assert seen == ["libnvJitLink.so.12", "libcudart.so.12", "libcufft.so.11"]
    assert len(loaded) == 3


def test_preload_on_linux_uses_the_path_and_runs_once(tmp_path, monkeypatch):
    nv = _linux_tree(tmp_path)
    monkeypatch.setattr(sys, "path", [str(tmp_path)])
    monkeypatch.setattr(sys, "platform", "linux")
    calls: list[str] = []
    monkeypatch.setattr(cuda_preload.ctypes, "CDLL", lambda p, mode=0: calls.append(p))
    first = cuda_preload.preload_cuda_libraries()
    second = cuda_preload.preload_cuda_libraries()
    assert [os.path.basename(p) for p in first] == [
        "libnvJitLink.so.12", "libcudart.so.12", "libnvrtc.so.12", "libcufft.so.11"]
    assert second == first
    assert len(calls) == 4                      # the second call did no work
    assert all(p.startswith(str(nv)) for p in calls)


# -- Windows: DLL folders --------------------------------------------------------


def _windows_tree(site: Path) -> Path:
    nv = site / "nvidia"
    for rel in ("cuda_nvrtc/bin/nvrtc64_120_0.dll", "cufft/bin/cufft64_11.dll",
                "cuda_runtime/bin/cudart64_12.dll", "cuda_runtime/include/cuda.h"):
        _touch(nv / rel)
    return nv


def test_windows_adds_every_bin_folder(tmp_path, monkeypatch):
    nv = _windows_tree(tmp_path)
    monkeypatch.setenv("PATH", "existing-dir")
    added: list[str] = []
    result = cuda_preload._load_windows([str(nv)], add_dll_directory=lambda d: added.append(d) or d)
    expected = sorted(str(nv / sub / "bin") for sub in ("cuda_nvrtc", "cufft", "cuda_runtime"))
    assert added == expected
    assert result == expected
    path = os.environ["PATH"].split(os.pathsep)
    assert set(expected) <= set(path) and path[-1] == "existing-dir"
    assert not any(p.endswith("include") for p in added)


def test_preload_on_windows_uses_the_windows_branch(tmp_path, monkeypatch):
    _windows_tree(tmp_path)
    monkeypatch.setattr(sys, "path", [str(tmp_path)])
    monkeypatch.setattr(sys, "platform", "win32")
    added: list[str] = []
    monkeypatch.setattr(os, "add_dll_directory", lambda d: added.append(d) or d, raising=False)
    monkeypatch.setattr(cuda_preload.ctypes, "CDLL",
                        lambda *a, **k: pytest.fail("Windows must not dlopen"))
    result = cuda_preload.preload_cuda_libraries()
    assert len(result) == 3 and len(added) == 3


def test_windows_add_dll_directory_failure_is_not_fatal(tmp_path, monkeypatch):
    nv = _windows_tree(tmp_path)
    monkeypatch.setenv("PATH", "")

    def boom(_d):
        raise OSError("nope")

    assert cuda_preload._load_windows([str(nv)], add_dll_directory=boom) == []


# -- never crashes ------------------------------------------------------------


def test_other_platforms_do_nothing(tmp_path, monkeypatch):
    _linux_tree(tmp_path)
    monkeypatch.setattr(sys, "path", [str(tmp_path)])
    monkeypatch.setattr(sys, "platform", "darwin")
    assert cuda_preload.preload_cuda_libraries() == []


def test_preload_never_raises(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(cuda_preload, "nvidia_package_dirs", boom)
    assert cuda_preload.preload_cuda_libraries() == []


# -- the installer's GPU test -----------------------------------------------------


def test_gpu_self_test_says_so_when_cupy_is_missing(monkeypatch):
    monkeypatch.setitem(sys.modules, "cupy", None)           # import raises ImportError
    ok, why = cuda_preload.gpu_self_test()
    assert ok is False and "CuPy could not be loaded" in why


def _fake_cupy(device_count=1, kernel_error=None):
    class _Arr:
        def __init__(self, a):
            self._a = a

        def get(self):
            return self._a

    def kernel(*_a):
        if kernel_error:
            raise kernel_error
        return lambda x: _Arr(x._a * 2)

    runtime = SimpleNamespace(getDeviceCount=lambda: device_count,
                              getDeviceProperties=lambda i: {"name": b"Fake RTX"})
    fft = SimpleNamespace(fft=lambda x: _Arr(np.fft.fft(x._a)))
    return SimpleNamespace(
        cuda=SimpleNamespace(runtime=runtime), ElementwiseKernel=kernel, fft=fft,
        arange=lambda n, dtype=None: _Arr(np.arange(n, dtype=dtype)),
        float32=np.float32, complex64=np.complex64)


def test_gpu_self_test_passes_with_a_working_gpu(monkeypatch):
    monkeypatch.setitem(sys.modules, "cupy", _fake_cupy())
    assert cuda_preload.gpu_self_test() == (True, "Fake RTX")


def test_gpu_self_test_reports_no_card_and_old_driver(monkeypatch):
    monkeypatch.setitem(sys.modules, "cupy", _fake_cupy(device_count=0))
    ok, why = cuda_preload.gpu_self_test()
    assert not ok and "no NVIDIA graphics card" in why
    err = RuntimeError("CUDARuntimeError: cudaErrorInsufficientDriver: driver version is insufficient")
    monkeypatch.setitem(sys.modules, "cupy", _fake_cupy(kernel_error=err))
    ok, why = cuda_preload.gpu_self_test()
    assert not ok and "driver 570 or newer" in why


# -- wiring ----------------------------------------------------------------------


def test_every_cupy_import_in_the_program_preloads_first():
    offenders = []
    for path in (ROOT / "ws_skim").rglob("*.py"):
        if path.name == "cuda_preload.py":
            continue
        text = path.read_text(encoding="utf-8")
        m = re.search(r"^\s*import cupy\b", text, re.M)
        if not m:
            continue
        before = text[: m.start()]
        if "preload_cuda_libraries" not in before or not re.search(r"_preload_cuda\(\)", before):
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []


def test_gpu_requirements_bring_the_cuda_libraries_and_keep_numpy_one():
    lines = [ln.strip() for ln in (ROOT / "requirements-gpu.txt").read_text().splitlines()
             if ln.strip() and not ln.lstrip().startswith("#")]
    by_name = {re.split(r"[<>=!]", ln, maxsplit=1)[0]: ln for ln in lines}
    assert set(by_name) == {"cupy-cuda12x", "nvidia-cuda-nvrtc-cu12", "nvidia-cuda-runtime-cu12",
                            "nvidia-cufft-cu12", "nvidia-nvjitlink-cu12"}
    assert "<14" in by_name["cupy-cuda12x"]                  # CuPy 14 needs numpy 2
    for name in ("nvidia-cuda-nvrtc-cu12", "nvidia-cuda-runtime-cu12"):
        assert ">=12.8" in by_name[name] and "<13" in by_name[name]    # RTX 50 needs 12.8+


def test_installers_set_up_the_gpu_without_asking():
    sh = (ROOT / "scripts" / "install.sh").read_text(encoding="utf-8")
    ps = (ROOT / "scripts" / "windows" / "install.ps1").read_text(encoding="utf-8")
    for text in (sh, ps):
        assert "requirements-gpu.txt" in text
        assert "gpu_self_test" in text
        assert "read -p" not in text and "Read-Host 'Install" not in text
    assert "has_nvidia_driver" in sh and "nvcuda.dll" in ps


@pytest.mark.skipif(sys.platform == "win32" or shutil.which("bash") is None, reason="bash only")
def test_install_sh_detects_an_nvidia_driver_from_nvidia_smi(tmp_path):
    text = (ROOT / "scripts" / "install.sh").read_text(encoding="utf-8")
    func = text[text.index("has_nvidia_driver() {"): text.index("has_nvidia_card() {")]
    fake = tmp_path / "nvidia-smi"
    fake.write_text("#!/bin/sh\necho 'GPU 0: Fake RTX 5060 Ti (UUID: GPU-1234)'\n")
    fake.chmod(0o755)
    env = dict(os.environ, PATH=str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))

    def run() -> int:
        script = "set -eo pipefail\n" + func + "\nhas_nvidia_driver"
        return subprocess.run(["bash", "-c", script], env=env, capture_output=True).returncode

    assert run() == 0
    fake.write_text("#!/bin/sh\nexit 9\n")           # driver not loaded: nvidia-smi fails
    if not Path("/proc/driver/nvidia/version").exists():
        assert run() != 0
