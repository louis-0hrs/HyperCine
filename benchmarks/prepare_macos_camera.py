# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Build the single #45 benchmark input offline. No general EXR support."""
import hashlib
import math
import os
from pathlib import Path
import stat
import struct
import sys
import tempfile

# Original plates from Tears of Steel, Blender Foundation / Blender Institute,
# 2012, CC BY. See docs/validation/METAL_CAMERA_20261230.md for attribution,
# technical-use conditions, source links, crop and test playback rate.
SOURCES = (
    "c862bf6c10f38b4bb3a21025bd0819a957a8cff852d6731ae69d0f0689ee7da6",
    "c21ca502a9f267e061763390b3d9af92360de0a9f5ac5e4a4f1551551dc5b3cc",
    "11116858a987f2a77f302be1878e7326c2a715b68dde4d6144284cfc2bc03cb4",
    "f1d087ee8c983c5b2f0c6c161d4f3f4fe420a1451c9d5abea4a5e51de05acf8c",
    "6250aaec7ded62593f0abb53bbc3401a392eb3afedf98d35dceebc4c13816d63",
    "e6072f7cf8e252a12755e757f2bc58f4a77e0590976b8e4b3bb1df114360a5a8",
    "dc86a3723e1ae05935943f16c2aa266f13b826254ff9546522c15796e54cd97f",
    "164c74145630d86374b100cc19c9b0fdbd4052507d9651623d19e230c9bdc08b",
    "f8fd74dd455d6132e048520cfa59cb483045a27e1514c7f4c957a47e00e70156",
    "19c25bfe4a65c3e96c4f6e06b0ba5eab9e3fa74ede85ef98ea74cac1806aefe3",
    "804f1ba4a40d0e4fc371ad1a344fa8948934058815545606efa95e3de374e6bc",
    "8dcc6e176af54ff2645b059935006da38028e7c7fea775ca81ffc37b4ed47a5a",
    "28975f94bc9d919e21270adf2352db6d5492053a774f9893bebcd60a9f52f6a7",
    "d7ca1e0e1c3713948694e4f9c286ee386cffd04fda6cc253c301067749e653dc",
    "ba3de2ad2bf912d206eb987c5bac23a7dc996c07fe087df71031f677f05c46fa",
    "d1c4778ce9c3fd1d705ba953f18553bfcb07c509ccd28fb2beadc60a9a409e3d",
    "cf6308104cbfe80038cb1e69c78c96d127e2682ae2c82d76b6a5513053bf1f07",
    "5a061743a95b85e4e58d6a058ef5b6502b2dc6f6da82d4abfeaa51c5d93dd362",
    "58fd5f9dfcd75d6474ae174342621d5bd377a86bdafbde57465fd338afb2a850",
    "e88637ad95a5ed027c0d6581494568c84a26369a7e2731ab429b5d281f1e29fb",
    "ec2ed4476e92a71d4456bf2a148f25d92bdd9b7398ef316a5075843df8f30060",
    "3522910c9589b004f80debb1c049a0ee08348ab3d38a321c809ae6a35a0b2aa7",
    "44f43bb2d8eb47107943b0a28eec8568be99c363df6f67a5970df99dc588214f",
    "28954c9c3549b74722d2ff5e8948f0779c3656b5f3f214965ddccdbb2f21ad0d",
    "2e7467c53ed68ccbb9e8b07c7fe9839971bcd6c1985e532ca9e9d59ea1c7a457",
    "36d8757ea3f866e0c75abd362badfc73e9fc59e7321d66ef81ea49c4d13cd974",
    "a6cbb037fcb2f2e17594727a825f9033fabd8a73f3ca7e706b1e248f1f726c30",
    "20e365962c865cdafb1d0abc5e5f1656a8dba0597bfed006e57f5482c3a3b9da",
    "22c9d3ac7a70e0f3c6914f77cce8f4555db0ffc72b73f417492bb0aef647de24",
    "90d8159a504100460ff764ad2a42dbfbbe99433519d1d9c225c3a80022c0916f",
    "dffb55f27ac508f0d0157a98bf8458c4116417287100c523241c1c9f244dd636",
    "8fab2947c8344f96017b4ce278c3641279b725f0680014bacefad1b4f86f20eb",
)
CLIP = "a26c9627c86f048d1c64d5b3e7572a9be9280f27568e218887a30590b57d4931"
FRAME_BYTES = 3840 * 2160 * 4
SOURCE_BYTES = 53119147


def transfer(word):
    value, = struct.unpack("<e", struct.pack("<H", word))
    if not math.isfinite(value):
        return None
    x = max(0.0, min(1.0, value))
    y = 4.5 * x if x < 0.018 else 1.099 * x ** 0.45 - 0.099
    return int(255 * y + 0.5)


TABLE = tuple(map(transfer, range(65536)))


def row_bgra(row):
    # The pinned scanlines hold 4096 B, G, R half samples per channel.
    result = bytearray(b"\0\0\0\xff" * 3840)
    for channel in range(3):
        start = 8192 * channel + 2 * 128
        try:
            result[channel::4] = bytes(map(TABLE.__getitem__, row[start:start + 7680].cast("H")))
        except TypeError as error:
            raise ValueError("nonfinite channel") from error
    return result


def read_picture(path, digest):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size != SOURCE_BYTES:
            raise ValueError("source size")
        with os.fdopen(fd, "rb", closefd=False) as src:
            data = src.read(SOURCE_BYTES + 1)
    finally:
        os.close(fd)
    if len(data) != SOURCE_BYTES or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("source digest")
    # Only the 32 byte-pinned, uncompressed files reach this point.
    # Header 427 bytes, 2160 offsets, then one chunk per scanline.
    picture = bytearray()
    view = memoryview(data)
    for y in reversed(range(2160)):
        pos, = struct.unpack_from("<Q", data, 427 + 8 * y)
        if pos != 17707 + y * 24584 or struct.unpack_from("<ii", data, pos) != (y, 24576):
            raise ValueError("scanline")
        picture.extend(row_bgra(view[pos + 8:pos + 24584]))
    if len(picture) != FRAME_BYTES:
        raise ValueError("picture size")
    return picture


def prepare(folder, destination):
    if sys.byteorder != "little":
        raise ValueError("little-endian host required")
    if os.path.lexists(destination):
        raise FileExistsError("output exists")
    # Publish with a no-replace link only after the complete file validates.
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        pending = Path(tmp) / "clip.bgra"
        sha = hashlib.sha256()
        with pending.open("xb") as target:
            for index, digest in enumerate(SOURCES, 640):
                frame = read_picture(folder / f"02_3a_{index:05}.exr", digest)
                sha.update(frame)
                if target.write(frame) != FRAME_BYTES:
                    raise OSError("short write")
        if pending.stat().st_size != 32 * FRAME_BYTES or sha.hexdigest() != CLIP:
            raise ValueError("clip digest")
        os.link(pending, destination)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("Usage: prepare_macos_camera.py EXR_DIRECTORY NEW_CLIP.bgra")
    try:
        prepare(Path(sys.argv[1]), Path(sys.argv[2]))
    except (OSError, ValueError):
        sys.exit("Camera input preparation failed")
    print("PASS 32 frames", CLIP)
