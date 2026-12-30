# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""P7.A observation only. A matching refusal is never a decoded picture."""
from pathlib import Path
import struct
import sys
import tempfile

import baseline

sys.path.insert(0, str(baseline.ROOT / "tools"))
import compat_process  # noqa: E402

INDEX = "9779aad17186a11ed3a9c54b275687453367c38a36c28f3389be27dc32e5f902"
CONTROL = "2d9d57e3bd9334eca6e9a2e26b27df8a05555ee910bc673cdf0bd44a2671e411"
PIXELS = "816499be6629179393e20af57e066a295c909a03d3dcc9326ab9568dfce48d75"
OBSERVATION = (b"AVI parsed=24 pictures=0 failed=96\n"
               b"Control tag_refusals=1 recoveries=97 exact_values=3178496\n")


def require(ok):
    if not ok:
        raise ValueError("fixture or observation changed")


def pinned(path, limit, digest):
    require(path.is_file() and not path.is_symlink())
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(len(data) <= limit and baseline.sha(data) == digest)
    return data


def packets(avi, index):
    # This one pinned AVI has 24 adjacent 00dc chunks, then idx1. No general
    # container or codec parsing. Check the original ffprobe packet identities.
    require(avi[4104:4108] == b"movi" and len(index) == 24)
    pos = 4108
    for row in index:
        name, size = struct.unpack_from("<4sI", avi, pos)
        require(name == b"00dc" and str(size) == row["size"] and 0 < size <= 703168)
        pos += 8
        data = avi[pos:pos + size]
        require(len(data) == size and "SHA256:" + baseline.sha(data) == row["data_hash"])
        yield data
        pos += size + (size & 1)
    require(avi[pos:pos + 4] == b"idx1")


def prepare():
    root = baseline.ROOT
    report = pinned(root / "docs/validation/macos-decode-p7/public-sdk-fixture.json", 32768, INDEX)
    ref = baseline.load_object(report.decode("utf-8"))
    avi = pinned(root / baseline.FIXTURE, 6869096, ref["fixture_sha256"])
    windows = root / "tests/fixtures/windows-oracle"
    control = pinned(windows / "control.cfhd", 9184, CONTROL)
    pixels = pinned(windows / "control.sdk-p10", 65536, PIXELS)
    return control + pixels + b"".join(struct.pack("<I", len(p)) + p for p in packets(avi, ref["packets"]))


def verify(exe, expected):
    def identity():
        pinned(exe, 16 * 1024 * 1024, expected)

    identity()
    data = prepare()
    for _ in range(2):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "packets.bin"
            path.write_bytes(data)
            result = compat_process.run_bounded([str(exe), str(path)], timeout=30, stdout_limit=256,
                                                reject_any_stderr=True)
            require(result == OBSERVATION)
            identity()


def main():
    try:
        require(len(sys.argv) == 4 and sys.argv[1] == "--verify-refusal")
        exe = Path(sys.argv[2])
        require(not exe.is_symlink())
        verify(exe.resolve(strict=True), sys.argv[3])
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, struct.error):
        raise SystemExit("P7.A observation unavailable or changed.") from None
    print("Verified the refusal in two processes. Native AVI pictures remain BLOCKED (0/24 per resolution).")


if __name__ == "__main__":
    main()
