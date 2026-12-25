"""Shared helpers: tiny but valid PE files and fake game folders."""
from __future__ import annotations

import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

X86, X64 = "x86", "x64"


def make_pe(arch: str = X64, *, imports=(), delay_imports=(), tag: bytes = b"", size: int = 2048) -> bytes:
    """Build a minimal PE file with one section holding the import tables."""
    is64 = arch == X64
    va, raw = 0x1000, 0x400
    blob = bytearray()
    names: list[tuple[int, bytes]] = []

    def table(dlls, entry_size, name_index):
        start = len(blob)
        for dll in dlls:
            names.append((len(blob) + 4 * name_index, dll.encode() + b"\0"))
            blob.extend(b"\0" * entry_size)
        blob.extend(b"\0" * entry_size)
        return start

    imp = table(imports, 20, 3) if imports else None
    delay = table(delay_imports, 32, 1) if delay_imports else None
    for field_offset, name in names:
        struct.pack_into("<I", blob, field_offset, va + len(blob))
        blob.extend(name)
    blob.extend(tag)
    section_size = max(len(blob), 0x200)

    opt_size = 240 if is64 else 224
    out = bytearray(max(size, raw + section_size))
    out[0:2] = b"MZ"
    struct.pack_into("<I", out, 0x3C, 0x80)
    out[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<HH", out, 0x84, 0x8664 if is64 else 0x14C, 1)
    struct.pack_into("<H", out, 0x80 + 20, opt_size)
    opt = 0x80 + 24
    struct.pack_into("<H", out, opt, 0x20B if is64 else 0x10B)
    dirs = opt + (112 if is64 else 96)
    if imp is not None:
        struct.pack_into("<II", out, dirs + 8 * 1, va + imp, 20 * (len(imports) + 1))
    if delay is not None:
        struct.pack_into("<II", out, dirs + 8 * 13, va + delay, 32 * (len(delay_imports) + 1))
    sec = opt + opt_size
    out[sec:sec + 6] = b".rdata"
    struct.pack_into("<IIII", out, sec + 8, section_size, va, section_size, raw)
    out[raw:raw + len(blob)] = blob
    return bytes(out)


@pytest.fixture
def make_game(tmp_path):
    """make_game({"rel/path": bytes}) -> folder under steamapps/common."""
    def build(files: dict[str, bytes], name: str = "Game") -> Path:
        root = tmp_path / "steamapps" / "common" / name
        root.mkdir(parents=True, exist_ok=True)
        for rel, data in files.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        return root
    return build
