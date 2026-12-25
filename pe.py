"""Inspect Windows .dll/.exe files: architecture, imports, and who made them.

Everything here is read-only and returns an "I don't know" value instead of
raising when a file is missing or damaged.
"""
from __future__ import annotations

import ctypes
import mmap
import struct
from ctypes import wintypes
from pathlib import Path

ARCH_32 = "x86"
ARCH_64 = "x64"
ARCH_UNKNOWN = "unknown"

_MACHINE_ARCH = {0x014C: ARCH_32, 0x8664: ARCH_64}
_DIR_IMPORT = 1
_DIR_CERTIFICATE = 4
_DIR_DELAY_IMPORT = 13
_MAX_IMPORTED_DLLS = 1000

_PARSE_ERRORS = (OSError, ValueError, IndexError, struct.error)


class _PE:
    """The few PE header fields we need, read from a buffer."""

    def __init__(self, buf):
        self.buf = buf
        if buf[:2] != b"MZ":
            raise ValueError("not an MZ file")
        pe = struct.unpack_from("<I", buf, 0x3C)[0]
        if buf[pe:pe + 4] != b"PE\0\0":
            raise ValueError("not a PE file")
        self.machine, section_count = struct.unpack_from("<HH", buf, pe + 4)
        opt_size = struct.unpack_from("<H", buf, pe + 20)[0]
        opt = pe + 24
        magic = struct.unpack_from("<H", buf, opt)[0]
        self._dirs = opt + (112 if magic == 0x20B else 96)
        self._sections = [
            struct.unpack_from("<IIII", buf, opt + opt_size + 40 * i + 8)
            for i in range(section_count)
        ]

    def directory(self, index: int) -> tuple[int, int]:
        return struct.unpack_from("<II", self.buf, self._dirs + 8 * index)

    def offset(self, rva: int) -> int:
        for virtual_size, va, raw_size, raw in self._sections:
            if va <= rva < va + max(virtual_size, raw_size):
                return raw + rva - va
        raise ValueError("address outside all sections")

    def dll_names(self, index: int, entry_size: int, name_field: int) -> set[str]:
        """Names from an import (20-byte) or delay-import (32-byte) table."""
        rva, _ = self.directory(index)
        names: set[str] = set()
        if not rva:
            return names
        pos = self.offset(rva)
        for _ in range(_MAX_IMPORTED_DLLS):
            name_rva = struct.unpack_from("<I", self.buf, pos + 4 * name_field)[0]
            if not name_rva:
                break
            start = self.offset(name_rva)
            raw = self.buf[start:start + 260].split(b"\0", 1)[0]
            names.add(raw.decode("latin-1").lower())
            pos += entry_size
        return names


def _with_pe(path: Path, read, default):
    # mmap touches only the header pages; game executables can be huge.
    try:
        with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as buf:
            return read(_PE(buf))
    except _PARSE_ERRORS:
        return default


def detect_pe_arch(path: Path) -> str:
    """Return ARCH_32, ARCH_64 or ARCH_UNKNOWN. Falls back to the filename."""
    arch = _with_pe(path, lambda pe: _MACHINE_ARCH.get(pe.machine, ARCH_UNKNOWN), None)
    return _arch_from_name(path) if arch is None else arch


def _arch_from_name(path: Path) -> str:
    return {"steam_api64.dll": ARCH_64, "steam_api.dll": ARCH_32}.get(
        Path(path).name.lower(), ARCH_UNKNOWN
    )


def pe_imports(path: Path) -> set[str]:
    """Lowercase names of all DLLs the file imports, including delay-loaded ones."""
    return _with_pe(
        path,
        lambda pe: pe.dll_names(_DIR_IMPORT, 20, 3) | pe.dll_names(_DIR_DELAY_IMPORT, 32, 1),
        set(),
    )


# ----- Version information --------------------------------------------------

class _FixedFileInfo(ctypes.Structure):
    _fields_ = [(name, wintypes.DWORD) for name in (
        "signature", "struc_version", "file_ms", "file_ls", "product_ms", "product_ls",
        "flags_mask", "flags", "os", "type", "subtype", "date_ms", "date_ls",
    )]


class _VersionInfo:
    def __init__(self, path: Path):
        self._dll = ver = ctypes.WinDLL("version", use_last_error=True)
        ver.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
        ver.GetFileVersionInfoSizeW.restype = wintypes.DWORD
        ver.GetFileVersionInfoW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        ]
        ver.GetFileVersionInfoW.restype = wintypes.BOOL
        ver.VerQueryValueW.argtypes = [
            ctypes.c_void_p, wintypes.LPCWSTR,
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.UINT),
        ]
        ver.VerQueryValueW.restype = wintypes.BOOL

        size = ver.GetFileVersionInfoSizeW(str(path), None)
        if not size:
            raise ValueError("no version information")
        self._buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(str(path), 0, size, self._buf):
            raise ValueError("unreadable version information")

    def query(self, block: str) -> tuple[int, int] | None:
        ptr, length = ctypes.c_void_p(), wintypes.UINT()
        found = self._dll.VerQueryValueW(self._buf, block, ctypes.byref(ptr), ctypes.byref(length))
        return (ptr.value, length.value) if found and ptr.value and length.value else None


def version_strings(path: Path) -> dict[str, str]:
    """ProductName / CompanyName from the version resource, or {} if there is none.

    These are plain text and easy to fake, so never trust them as proof that a
    file is genuine. Use `is_valve_signed` for that.
    """
    try:
        info = _VersionInfo(path)
        translation = info.query("\\VarFileInfo\\Translation")
        if translation is None or translation[1] < 4:
            return {}
        lang, codepage = (wintypes.WORD * 2).from_address(translation[0])
        out: dict[str, str] = {}
        for key in ("ProductName", "CompanyName"):
            hit = info.query(f"\\StringFileInfo\\{lang:04x}{codepage:04x}\\{key}")
            if hit:
                out[key] = ctypes.wstring_at(hit[0], hit[1]).split("\0", 1)[0]
        return out
    except (OSError, ValueError, AttributeError):
        return {}


def file_version(path: Path) -> str | None:
    """The four-part FileVersion, e.g. "4.1.3.0", or None."""
    try:
        hit = _VersionInfo(path).query("\\")
    except (OSError, ValueError, AttributeError):
        return None
    if hit is None or hit[1] < ctypes.sizeof(_FixedFileInfo):
        return None
    info = _FixedFileInfo.from_address(hit[0])
    return ".".join(str(n) for n in (
        info.file_ms >> 16, info.file_ms & 0xFFFF, info.file_ls >> 16, info.file_ls & 0xFFFF,
    ))


# ----- Identity -------------------------------------------------------------

def is_smokeapi_dll(path: Path) -> bool:
    """True if the file is SmokeAPI, whatever it is currently named."""
    product = version_strings(path).get("ProductName")
    if product is not None:
        return product == "SmokeAPI"
    try:
        return b"SmokeAPI" in Path(path).read_bytes()
    except OSError:
        return False


class _GUID(ctypes.Structure):
    _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD), ("d3", wintypes.WORD),
                ("d4", ctypes.c_ubyte * 8)]


class _WinTrustFileInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("path", wintypes.LPCWSTR),
                ("file", wintypes.HANDLE), ("subject", ctypes.c_void_p)]


class _WinTrustData(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("policy_data", ctypes.c_void_p), ("sip_data", ctypes.c_void_p),
        ("ui_choice", wintypes.DWORD), ("revocation", wintypes.DWORD),
        ("union_choice", wintypes.DWORD), ("file", ctypes.POINTER(_WinTrustFileInfo)),
        ("state_action", wintypes.DWORD), ("state_data", wintypes.HANDLE),
        ("url", wintypes.LPWSTR), ("flags", wintypes.DWORD), ("ui_context", wintypes.DWORD),
        ("signature_settings", ctypes.c_void_p),
    ]


_WTD_UI_NONE = 2
_WTD_CHOICE_FILE = 1
# No revocation lookups and no certificate downloads: this must work offline.
_WTD_OFFLINE_FLAGS = 0x10 | 0x1000


def _signature_is_valid(path: Path) -> bool:
    generic_verify_v2 = _GUID(
        0x00AAC56B, 0xCD44, 0x11D0,
        (ctypes.c_ubyte * 8)(0x8C, 0xC2, 0x00, 0xC0, 0x4F, 0xC2, 0x95, 0xEE),
    )
    file_info = _WinTrustFileInfo(ctypes.sizeof(_WinTrustFileInfo), str(path), None, None)
    data = _WinTrustData(
        size=ctypes.sizeof(_WinTrustData), ui_choice=_WTD_UI_NONE,
        union_choice=_WTD_CHOICE_FILE, file=ctypes.pointer(file_info), flags=_WTD_OFFLINE_FLAGS,
    )
    try:
        verify = ctypes.WinDLL("wintrust").WinVerifyTrust
    except (OSError, AttributeError):
        return False
    verify.argtypes = [wintypes.HWND, ctypes.POINTER(_GUID), ctypes.c_void_p]
    verify.restype = wintypes.LONG
    return verify(None, ctypes.byref(generic_verify_v2), ctypes.byref(data)) == 0


def is_valve_signed(path: Path) -> bool:
    """True if Windows accepts the file's signature and Valve is the signer."""
    def names_valve(pe: _PE) -> bool:
        # For this one directory the "address" is a plain file offset.
        offset, size = pe.directory(_DIR_CERTIFICATE)
        return bool(offset) and b"Valve" in pe.buf[offset:offset + size]

    return _with_pe(path, names_valve, False) and _signature_is_valid(path)
