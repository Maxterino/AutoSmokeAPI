import os
from pathlib import Path

import pytest

import pe
from conftest import X64, X86, make_pe

REPO = Path(__file__).resolve().parent.parent
SYSTEM_VERSION_DLL = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "version.dll"


def write(tmp_path, data, name="a.dll"):
    p = tmp_path / name
    p.write_bytes(data)
    return p


@pytest.mark.parametrize("arch", [X86, X64])
def test_detects_architecture(tmp_path, arch):
    assert pe.detect_pe_arch(write(tmp_path, make_pe(arch))) == arch


@pytest.mark.parametrize("data", [b"", b"MZ", b"MZ" + b"\0" * 10, b"MZ" + b"\xff" * 100, make_pe()[:0x86]])
def test_damaged_file_falls_back_to_filename(tmp_path, data):
    p = write(tmp_path, data, "steam_api64.dll")
    assert pe.detect_pe_arch(p) in (pe.ARCH_64, pe.ARCH_UNKNOWN)
    assert pe.pe_imports(p) == set()
    assert pe.is_smokeapi_dll(p) is False
    assert pe.is_valve_signed(p) is False


@pytest.mark.parametrize("arch", [X86, X64])
def test_reads_normal_and_delay_imports(tmp_path, arch):
    p = write(tmp_path, make_pe(arch, imports=["KERNEL32.dll", "VERSION.dll"], delay_imports=["WINMM.dll"]))
    assert pe.pe_imports(p) == {"kernel32.dll", "version.dll", "winmm.dll"}


def test_missing_file_is_nothing(tmp_path):
    p = tmp_path / "nope.dll"
    assert pe.pe_imports(p) == set()
    assert pe.version_strings(p) == {}
    assert pe.is_smokeapi_dll(p) is False
    assert pe.is_valve_signed(p) is False


@pytest.mark.parametrize("name,arch", [("smoke_api32.dll", X86), ("smoke_api64.dll", X64)])
def test_recognises_bundled_smokeapi(name, arch):
    p = REPO / "SmokeAPI" / name
    assert pe.version_strings(p)["ProductName"] == "SmokeAPI"
    assert pe.is_smokeapi_dll(p)
    assert pe.detect_pe_arch(p) == arch
    assert pe.is_valve_signed(p) is False
    assert pe.file_version(p).count(".") == 3


def test_recognises_smokeapi_without_version_info(tmp_path):
    assert pe.is_smokeapi_dll(write(tmp_path, make_pe(tag=b"..SmokeAPI..")))
    assert not pe.is_smokeapi_dll(write(tmp_path, make_pe(tag=b"something else"), "b.dll"))


def test_windows_dll_is_neither_smokeapi_nor_valve():
    assert pe.version_strings(SYSTEM_VERSION_DLL)["CompanyName"] == "Microsoft Corporation"
    assert not pe.is_smokeapi_dll(SYSTEM_VERSION_DLL)
    assert not pe.is_valve_signed(SYSTEM_VERSION_DLL)
