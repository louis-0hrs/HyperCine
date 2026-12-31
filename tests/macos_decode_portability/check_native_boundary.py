# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""P7.A observation of public AVI admission; pictures are compared by digest."""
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
OBSERVATION = (b"AVI parsed=24 pictures=96 failed=0 digests=8\n"
               b"Control tag_refusals=1 recoveries=1 exact_values=32768\n")

# One line per field combination, in probe order. Each line covers the
# strict parser and all four public resolutions. The signed advisory form
# and the positive input format at or above the upstream threshold 100 are
# admitted; the positive form below the threshold stays a refusal control.
_EXTRAS = (("none", 9184), ("-80/0", 9188), ("-80/0,-80/0", 9192),
           ("-93/0", 9188), ("-93/1", 9188), ("-92/1", 9188), ("-92/2", 9188),
           ("-92/1,-93/0", 9192), ("-92/2,-93/0", 9192), ("-92/2,-93/1", 9192))
_READY = ("Ready",) * 10
_REFUSED = ("InvalidSample",) * 10
FIELDS = "".join(
    f"{fmt} {extra} {size} {statuses[i]}\n"
    for fmt, statuses in (("-71/12", _READY), ("-71/120", _READY),
                          ("71/12", _REFUSED), ("71/120", _READY))
    for i, (extra, size) in enumerate(_EXTRAS)
).encode("ascii") + (b"requests=160 accepted=120 invalid=40 unsupported=0 "
                     b"recoveries=40 exact_values=1310720\n")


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


def control_input():
    windows = baseline.ROOT / "tests/fixtures/windows-oracle"
    control = pinned(windows / "control.cfhd", 9184, CONTROL)
    return control + pinned(windows / "control.sdk-p10", 65536, PIXELS)


def prepare():
    root = baseline.ROOT
    report = pinned(root / "docs/validation/macos-decode-p7/public-sdk-fixture.json", 32768, INDEX)
    ref = baseline.load_object(report.decode("utf-8"))
    avi = pinned(root / baseline.FIXTURE, 6869096, ref["fixture_sha256"])
    return control_input() + b"".join(struct.pack("<I", len(p)) + p for p in packets(avi, ref["packets"]))


def verify(exe, expected, *, fields=False):
    def identity():
        pinned(exe, 16 * 1024 * 1024, expected)

    identity()
    data = control_input() if fields else prepare()
    digest = baseline.sha(data)
    command = [str(exe), "--control-fields"] if fields else [str(exe)]
    observation = FIELDS if fields else OBSERVATION
    for _ in range(2):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "packets.bin"
            path.write_bytes(data)
            pinned(path, len(data), digest)
            result = compat_process.run_bounded(command + [str(path)], timeout=30 if fields else 60,
                                                stdout_limit=len(FIELDS) if fields else 256,
                                                reject_any_stderr=True)
            require(result == observation)
            pinned(path, len(data), digest)
            identity()


def main():
    try:
        require(len(sys.argv) == 4 and sys.argv[1] in ("--verify-admission", "--verify-fields"))
        exe = Path(sys.argv[2])
        require(not exe.is_symlink())
        fields = sys.argv[1] == "--verify-fields"
        verify(exe.resolve(strict=True), sys.argv[3], fields=fields)
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, struct.error):
        raise SystemExit("P7.A observation unavailable or changed.") from None
    if fields:
        sys.stdout.buffer.write(FIELDS)
    else:
        print("Verified admission in two processes. 96 native AVI pictures matched the published digests.")


if __name__ == "__main__":
    main()
