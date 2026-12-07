#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Assert that the OpenCL frontend is genuinely SDK-free.

Three independent facts are checked against the built tree:

1. the parity binary has no link-time dependency on an OpenCL library
   (DT_NEEDED / ldd), so the build host does not need the OpenCL SDK and the
   binary runs on a host without any ICD;
2. no translation unit or public header includes an OpenCL SDK header;
3. the implementation resolves the ICD loader at runtime, so the absence of a
   device is reported instead of failing at load time.

The test is deliberately narrow: it does not claim that a device exists, only
that the build artefact does not depend on the SDK.
"""
import argparse
import re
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


def dynamic_entries(binary):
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
    entries = dynamic_entries(binary)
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
        try:
            text = path.read_text(errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("#include") and re.search(r"[<\"](CL|OpenCL)/", stripped):
                offenders.append(f"{path.relative_to(source_root)}: {stripped}")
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
            return
    fail("no platform ICD loader name is declared")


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