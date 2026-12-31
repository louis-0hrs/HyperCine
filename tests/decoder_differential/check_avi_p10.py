# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.

"""Prepare the fixed P7.A packet set or check a saved Full p10 observation."""

import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
import compat_process  # noqa: E402
import reference_sample  # noqa: E402

AVI = "18baa60e401a9ebddddb5691d1c23c48ab1e26bc6f6cbc1aaa5b00869a2ccb44"
INDEX = "9779aad17186a11ed3a9c54b275687453367c38a36c28f3389be27dc32e5f902"
INVERSE = "c3dd90d6790f9c7a5e9d3bb6867ab201cfa8ec5a17c80a92f39ef6574bceb80c"
RECORDS = "11245fdcefad5b28ecb548a7e33701348dfe910250c038290a58592cee3da1de"
ACTIVE = "cb5f9387c161b042a430c0c14c05b60d63889366da54777579a14e3742590f7b"
FRAME_LIST = "04ca94759696141a07b6639e755a9dbced8a7677bb54a87e476eee87df910571"
SUMMARY = b"active=99532800 nonzero=3523451\n"


class Mismatch(ValueError):
    """Report only fixed test labels."""


def require(ok, label):
    if not ok:
        raise Mismatch(label)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path, limit):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= limit, "file size or type")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(0 < len(data) <= limit, "read length")
    return data


def blob(name):
    # Both original artifacts use LF in Git, including on CRLF checkouts.
    return subprocess.run(["git", "--no-optional-locks", "cat-file", "blob", "HEAD:" + name],
                          cwd=ROOT, capture_output=True, check=True, timeout=15).stdout


def inverse():
    source = blob("tests/test_cpu_host_encoder_packets.cpp")
    start = source.index(b"std::unordered_map<uint32_t, int> Symbols()")
    block = source[start:source.index(b"struct Counts", start)]
    require(sha(block) == INVERSE, "test inverse")
    return block


def packets(avi, index):
    require(sha(avi) == AVI and sha(index) == INDEX, "AVI or index")
    meta = json.loads(index)
    require(meta["fixture_sha256"] == AVI and len(meta["packets"]) == 24, "index binding")
    # Only this pinned movi layout with adjacent 00dc chunks, no general demux.
    pos = 4108
    for row in meta["packets"]:
        tag, size = struct.unpack_from("<4sI", avi, pos)
        pos += 8
        packet = avi[pos:pos + size]
        require(tag == b"00dc" and str(size) == row["size"] and 36 <= size <= 703168 and
                len(packet) == size and "SHA256:" + sha(packet) == row["data_hash"] and
                packet[32:36] == b"\0\x47\0\x78", "indexed packet")
        yield packet
        pos += size + (size & 1)
    require(avi[pos:pos + 4] == b"idx1", "index offset")


def describe(packet):
    bands = reference_sample.parse_sample(packet)["bands"]
    require(len(bands) == 30, "band count")
    result = bytearray(struct.pack("<I", len(packet)) + packet)
    for i, band in enumerate(bands):
        c, s = divmod(i, 10)
        divisor = (8, 8, 8, 8, 4, 4, 4, 2, 2, 2)[s]
        w, h = (960 if c else 1920) // divisor, 1080 // divisor
        require((band["channel"], band["subband"], band["width"], band["height"]) == (c, s, w, h),
                "band geometry")
        fields = list(struct.iter_unpack(">hH", packet[band["frame_start"]:band["chunk_offset"]]))
        if s == 0:
            q = 1
            require(fields == [(4, 0x1a4a), (25, 0), (26, 3), (27, w), (28, h), (31, 0),
                               (29, 0), (32, 0), (30, 0), (33, 0), (34, 1), (35, 16)], "lowpass")
        else:
            q, scale = dict(fields)[53], dict(fields)[54]
            require(0 < q <= 160 and 0 < scale <= 32 and
                    fields == [(4, 0x0e0e), (48, 1 + (s - 1) % 3), (72, 1), (49, w),
                               (50, h), (51, s), (52, 3), (53, q), (54, scale)], "detail")
        result.extend(struct.pack("<6I", s, w, h, q, band["offset"], len(band["payload"])))
    return result


def bundle():
    avi = read(ROOT / "upstream/Example/videos/CFHDsample422.AVI", 6869096)
    index = blob("docs/validation/macos-decode-p7/public-sdk-fixture.json")
    inputs = {f"in_{i:04d}.cfhd": p for i, p in enumerate(packets(avi, index))}
    records = b"".join(describe(p) for p in inputs.values())
    require(sha(records) == RECORDS, "descriptor binding")
    return {**inputs, "inputs.txt": ("\n".join(inputs) + "\n").encode("ascii"),
            "records.bin": records, "avi_p10_inverse.inc": inverse()}


def prepare(destination):
    directory = destination.resolve()
    require(directory != ROOT and ROOT not in directory.parents, "use a new private directory")
    items = bundle()
    directory.mkdir()
    for name, data in items.items():
        with (directory / name).open("xb") as stream:
            stream.write(data)
        require(read(directory / name, len(data)) == data, "readback")
    print("Prepared 24 packets and 720 bands. No picture comparison yet.")


def pictures(directory):
    require(not directory.is_symlink() and directory.is_dir(), "picture directory")
    names = [f"frame_{i:04d}.p10" for i in range(24)]
    require(sorted(p.name for p in directory.iterdir()) == names, "picture inventory")
    active = hashlib.sha256()
    ordered = hashlib.sha256()
    for name in names:
        frame = read(directory / name, 8294400)
        require(len(frame) == 8294400, "Full p10 frame length")
        active.update(frame)
        ordered.update(hashlib.sha256(frame).digest())
    return active.hexdigest(), ordered.hexdigest()


def check(directory, probe, pin, saved):
    require(not probe.is_symlink(), "probe type")
    exe = probe.resolve(strict=True)

    def verify_inputs():
        require(sha(read(exe, 16 << 20)) == pin, "arithmetic executable")
        for name, data in bundle().items():
            require(read(directory / name, len(data)) == data, "prepared input")

    verify_inputs()
    identity = pictures(saved)
    result = compat_process.run_bounded(
        [str(exe), str(directory / "records.bin"), str(saved)], timeout=90,
        stdout_limit=128, reject_any_stderr=True)
    require(result == SUMMARY, "arithmetic summary")
    verify_inputs()
    require(identity == (ACTIVE, FRAME_LIST) == pictures(saved), "picture binding")
    print("PASS 24 saved Full p10 pictures, 72 planes, 99532800 active values.")
    print("Ordered frame digest SHA-256", FRAME_LIST)
    print("Check capture provenance separately. No CpuHost admission implied.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("prepare").add_argument("directory", type=Path)
    verify = actions.add_parser("check", allow_abbrev=False)
    verify.add_argument("directory", type=Path)
    verify.add_argument("--probe", type=Path, required=True)
    verify.add_argument("--sha256", required=True)
    verify.add_argument("--pictures", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.directory)
    else:
        check(args.directory, args.probe, args.sha256, args.pictures)


if __name__ == "__main__":
    try:
        main()
    except Mismatch as exc:
        sys.exit(f"AVI p10 mismatch in {exc}")
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, struct.error,
            subprocess.SubprocessError) as exc:
        sys.exit("AVI p10 comparison failed: " + type(exc).__name__)
