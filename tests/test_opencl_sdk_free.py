#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Assert that the OpenCL stage frontend is genuinely SDK-free (#421).

Three independent facts are checked against the built tree:

1. the stage parity binary has no link-time dependency on an OpenCL library
   (PE import table on Windows, dynamic section on ELF/Mach-O), so the build
   host does not need the OpenCL SDK and the binary starts on a host without
   any ICD;
2. no translation unit or header in the source tree includes an OpenCL SDK
   header;
3. the implementation resolves the ICD loader at runtime (LoadLibraryA or
   dlopen), so the absence of a device is reported instead of failing at load
   time.

The test is deliberately narrow: it does not claim that a device exists, only
that the build artefact does not depend on the SDK.
"""
import argparse
import re
import struct
import subprocess
import sys
from pathlib import Path

FAILURES = []


def fail(message):
    FAILURES.append(message)
    print(f"FAIL {message}")


def run(command):
    try:
        return subprocess.run(command, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return None


def _rva_to_offset(rva, sections):
    for virtual, raw_pointer, raw_size, virtual_size in sections:
        if virtual <= rva < virtual + max(raw_size, virtual_size):
            return raw_pointer + (rva - virtual)
    return None


def _c_string(data, offset):
    if offset is None or offset < 0 or offset >= len(data):
        return None
    end = data.find(b"\0", offset)
    if end < 0:
        return None
    return data[offset:end].decode("ascii", errors="replace")


def pe_imports(binary):
    """Return the imported DLL names from a PE32/PE32+ import directory."""
    data = Path(binary).read_bytes()
    if len(data) < 0x40 or data[:2] != b"MZ":
        return None
    pe_offset = struct.unpack_from("<I", data, 0x3C)[0]
    if pe_offset + 24 > len(data) or data[pe_offset:pe_offset + 4] != b"PE\0\0":
        return None
    coff = pe_offset + 4
    number_of_sections = struct.unpack_from("<H", data, coff + 2)[0]
    size_of_optional = struct.unpack_from("<H", data, coff + 16)[0]
    optional = coff + 20
    magic = struct.unpack_from("<H", data, optional)[0]
    if magic == 0x10B:  # PE32
        directories = optional + 96
    elif magic == 0x20B:  # PE32+
        directories = optional + 112
    else:
        return None
    import_rva, import_size = struct.unpack_from("<II", data, directories + 8)
    if not import_rva or not import_size:
        return []
    section_table = optional + size_of_optional
    sections = []
    for index in range(number_of_sections):
        entry = section_table + index * 40
        virtual_size, virtual_address, raw_size, raw_pointer = struct.unpack_from("<IIII", data, entry + 8)
        sections.append((virtual_address, raw_pointer, raw_size, virtual_size))
    offset = _rva_to_offset(import_rva, sections)
    if offset is None:
        return None
    names = []
    while offset + 20 <= len(data):
        original_first_thunk, timestamp, forwarder, name_rva, first_thunk = \
            struct.unpack_from("<IIIII", data, offset)
        if not (original_first_thunk or timestamp or forwarder or name_rva or first_thunk):
            break
        name = _c_string(data, _rva_to_offset(name_rva, sections))
        if name is not None:
            names.append(name)
        offset += 20
    return names


def tool_dynamic_entries(binary):
    """Return the dynamic section text of an ELF/Mach-O binary, or None."""
    for tool, args in (
        ("readelf", ["-d", str(binary)]),
        ("objdump", ["-p", str(binary)]),
        ("otool", ["-L", str(binary)]),
    ):
        result = run([tool] + args)
        if result is not None and result.returncode == 0:
            return result.stdout
    return None


def check_no_link_dependency(binary):
    binary = Path(binary)
    magic = binary.read_bytes()[:4]
    if magic[:2] == b"MZ":
        imports = pe_imports(binary)
        if imports is None:
            fail(f"could not parse the PE import table of {binary}")
            return
        offenders = [name for name in imports
                     if re.search(r"opencl", name, re.IGNORECASE)]
        if offenders:
            for name in offenders:
                fail(f"link-time OpenCL dependency in {binary.name}: {name}")
        else:
            print(f"PASS no link-time OpenCL dependency in {binary.name} "
                  f"({len(imports)} imported DLLs)")
        return
    entries = tool_dynamic_entries(binary)
    if entries is None:
        fail(f"no ELF/Mach-O inspection tool available for {binary}")
        return
    offenders = [
        line.strip()
        for line in entries.splitlines()
        if re.search(r"(libOpenCL|OpenCL\.dll|OpenCL\.framework)", line, re.IGNORECASE)
    ]
    if offenders:
        for line in offenders:
            fail(f"link-time OpenCL dependency in {binary}: {line}")
    else:
        print(f"PASS no link-time OpenCL dependency in {binary.name}")

    ldd = run(["ldd", str(binary)])
    if ldd is not None and ldd.returncode == 0:
        hits = [line for line in ldd.stdout.splitlines()
                if re.search(r"opencl", line, re.IGNORECASE)]
        if hits:
            for line in hits:
                fail(f"ldd reports an OpenCL library: {line}")
        else:
            print("PASS ldd reports no OpenCL library")


def check_no_sdk_headers(source_root):
    offenders = []
    for path in sorted(source_root.rglob("*")):
        if not path.is_file() or path.suffix not in {".h", ".hpp", ".c", ".cc", ".cpp", ".mm"}:
            continue
        relative = path.relative_to(source_root)
        if any(part == ".git" or part.startswith("build") for part in relative.parts):
            continue
        try:
            text = path.read_text(errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("#include") and re.search(r"[<\"](CL|OpenCL)/", stripped):
                offenders.append(f"{relative.as_posix()}: {stripped}")
    if offenders:
        for line in offenders:
            fail(f"OpenCL SDK header included: {line}")
    else:
        print("PASS no OpenCL SDK header is included anywhere in the tree")


def check_runtime_loader(source_root):
    implementation = source_root / "src" / "opencl" / "opencl_frontend.cpp"
    text = implementation.read_text(errors="replace")
    if "dlopen" not in text and "LoadLibraryA" not in text:
        fail("src/opencl/opencl_frontend.cpp does not resolve the ICD loader at runtime")
    else:
        print("PASS ICD loader is resolved at runtime (dlopen/LoadLibrary)")
    for name in ("libOpenCL.so.1", "libOpenCL.dylib", "OpenCL.dll"):
        if name in text:
            print(f"PASS runtime loader name declared: {name}")
        else:
            fail(f"runtime loader name missing: {name}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--source-root", required=True, type=Path)
    args = parser.parse_args()

    if not args.binary.is_file():
        fail(f"binary does not exist: {args.binary}")
    else:
        check_no_link_dependency(args.binary)
    check_no_sdk_headers(args.source_root)
    check_runtime_loader(args.source_root)

    if FAILURES:
        print(f"RESULT: FAIL ({len(FAILURES)} findings)")
        return 1
    print("RESULT: PASS (SDK-free build contract holds)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
