#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Independent FFmpeg geometry, frame count and p10 quality gate for P4."""
import argparse
import array
import contextlib
import sys
import hashlib
import json
import math
import operator
import os
from pathlib import Path
import platform
import stat
import struct
import subprocess
import tempfile
from reference_sample import parse_sample
from validate_standalone import chunk


def avi(packets, width=3840, height=2160):
    count = len(packets)
    size = max(map(len, packets))
    avih = struct.pack('<14I', 40000, 0, 0, 0, count, 0, 1, size, width, height, 0, 0, 0, 0)
    strh = struct.pack('<4s4sIHH8I4h', b'vids', b'CFHD', 0, 0, 0, 0, 1, 25, 0, count,
                       size, 0xffffffff, 0, 0, 0, width, height)
    strf = struct.pack('<IiiHH4sIiiII', 40, width, height, 1, 24, b'CFHD', size, 0, 0, 0, 0)
    hdrl = chunk(b'LIST', b'hdrl' + chunk(b'avih', avih) +
                 chunk(b'LIST', b'strl' + chunk(b'strh', strh) + chunk(b'strf', strf)))
    return chunk(b'RIFF', b'AVI ' + hdrl + chunk(b'LIST', b'movi' + b''.join(chunk(b'00dc', p) for p in packets)))


# One 4K frame is 3840*2160*4 = 33 177 600 B in p10 and in BGRA. A decoded
# frame, a reference frame and an input frame are each exactly that, so the
# budget is the extent the gate already requires, not a looser guess. A CFHD
# sample is one encoded packet, which is smaller; the metadata row is small JSON.
FRAME_4K_BYTES = 3840 * 2160 * 4
MAX_DECODED_BYTES = FRAME_4K_BYTES
MAX_INPUT_BYTES = FRAME_4K_BYTES
MAX_SAMPLE_BYTES = 32 * 1024 * 1024
MAX_METADATA_BYTES = 1024 * 1024
READ_CHUNK = 64 * 1024


@contextlib.contextmanager
def open_regular(path, what):
    """Yield (stream, size) for one regular file, resolved exactly once.

    The extent is the one the opened descriptor reports, so a path replaced or
    grown after an earlier observation cannot change the bytes that are read.
    O_NONBLOCK keeps a FIFO in place of an input from blocking the open; the
    descriptor is then rejected instead. O_NOFOLLOW is absent on Windows, where
    the regular-descriptor check is the remaining guard.
    """
    flags = (os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) |
             getattr(os, 'O_NONBLOCK', 0))
    try:
        descriptor = os.open(path, flags)
    except OSError:
        raise ValueError('missing or unsafe ' + what) from None
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError('non-regular ' + what)
        # fdopen() would raise IsADirectoryError on Linux for a directory, but
        # that is an OSError from the wrap, not the refusal this gate names.
        with os.fdopen(descriptor, 'rb', closefd=False) as stream:
            yield stream, info.st_size
    finally:
        os.close(descriptor)


def read_admitted(stream, size, maximum, what):
    """Read exactly the admitted extent, never more, and refuse a short read."""
    if size > maximum:
        raise ValueError('oversized ' + what)
    data = bytearray()
    remaining = size
    while remaining:
        block = stream.read(min(remaining, READ_CHUNK))
        if not block:
            raise ValueError('truncated ' + what)
        data += block
        remaining -= len(block)
    if stream.read(1):
        raise ValueError(what + ' grew beyond its admitted extent')
    return bytes(data)


def read_extent(path, maximum, what):
    """Return the bytes of one regular file within an explicit byte budget."""
    with open_regular(path, what) as (stream, size):
        return read_admitted(stream, size, maximum, what)


def sha(path, what='hash input', maximum=MAX_DECODED_BYTES):
    return hashlib.sha256(read_extent(path, maximum, what)).hexdigest()


def verify_sequence_stream(stream, size, expected_hashes, frame_bytes):
    """Compare decoded frames in order from one already admitted descriptor."""
    hashes = []
    extent = len(expected_hashes) * frame_bytes
    if size > extent:
        raise ValueError('trailing decoded sequence data')
    if size < extent:
        raise ValueError('truncated sequence frame ' + str(size // frame_bytes))
    for index, expected in enumerate(expected_hashes):
        value = hashlib.sha256()
        remaining = frame_bytes
        while remaining:
            block = stream.read(min(remaining, 1024 * 1024))
            if not block:
                raise ValueError('truncated sequence frame ' + str(index))
            value.update(block)
            remaining -= len(block)
        actual = value.hexdigest()
        if actual != expected:
            raise ValueError('sequence frame ' + str(index) + ' differs from independent decode')
        hashes.append(actual)
    if stream.read(1):
        raise ValueError('trailing decoded sequence data')
    return hashes


def verify_sequence(path, expected_hashes, frame_bytes):
    """Compare decoded frames in order, resolving the path exactly once."""
    with open_regular(path, 'decoded sequence') as (stream, size):
        return verify_sequence_stream(stream, size, expected_hashes, frame_bytes)


def probe(executable, path, frames):
    info = json.loads(subprocess.check_output([executable, '-v', 'error', '-count_frames',
        '-show_entries', 'stream=width,height,pix_fmt,nb_read_frames', '-of', 'json', str(path)]))
    streams = info['streams']
    if len(streams) != 1 or streams[0] != dict(width=3840, height=2160, pix_fmt='yuv422p10le', nb_read_frames=str(frames)):
        raise ValueError('wrong native CFHD format/geometry/framecount: ' + str(info))
    return streams[0]


def decoded_psnr(actual_bytes, reference_bytes):
    if not actual_bytes or len(actual_bytes) % 2 or len(reference_bytes) % 2:
        raise ValueError('empty or odd p10 storage')
    # In little-endian p10 storage the high byte is at most 3. Check both
    # inputs before allocating the native-endian arrays.
    if (len(actual_bytes) != len(reference_bytes)
            or max(actual_bytes[1::2]) > 3 or max(reference_bytes[1::2]) > 3):
        raise ValueError('invalid decoded p10 values/length')
    actual = array.array('H', actual_bytes)
    expected = array.array('H', reference_bytes)
    if sys.byteorder != 'little':
        actual.byteswap();expected.byteswap()
    square = sum(delta * delta for delta in map(operator.sub, actual, expected))
    psnr = 10*math.log10(1023.0**2*len(actual)/square) if square else math.inf
    if psnr <= 35:
        raise ValueError('4K p10 PSNR <=35 dB: ' + str(psnr))
    return psnr


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--encoder', required=True)
    parser.add_argument('--ffmpeg', required=True)
    parser.add_argument('--ffprobe', required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    report = dict(status='PASS', geometry=[3840, 2160], source_sdk='REFERENCE_BLOCKED',
                  eight_k='PENDING_8K', system=platform.platform(), seed='0x1337BEEF', frames=[])
    report['ffmpeg_version'] = subprocess.check_output([args.ffmpeg, '-version'], text=True).splitlines()[0]
    with tempfile.TemporaryDirectory(prefix='fs3-geometry-') as temporary:
        work = Path(temporary)
        subprocess.run([args.encoder, '--export', str(work)], check=True)
        try:
            import resource
            rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
            report['encoder_peak_rss_bytes'] = rss if platform.system() == 'Darwin' else rss*1024
            report['peak_rss_method'] = 'maximum child RSS after exporter and ffmpeg -version; exporter dominates'
        except ImportError:
            report['encoder_peak_rss_bytes'] = None
            report['peak_rss_method'] = 'unavailable on this host; use native allocator/process telemetry'
        sequence = []
        for index in range(19):
            stem = work / str(index)
            raw = read_extent(stem.with_suffix('.cfhd'), MAX_SAMPLE_BYTES, 'sample')
            parsed = parse_sample(raw)
            row = json.loads(read_extent(stem.with_suffix('.json'), MAX_METADATA_BYTES,
                                         'metadata row').decode('utf-8'))
            row.update(artifact_index=index, pattern=('Flat', 'GradientChecker', 'Noise')[index] if index < 3 else ('Noise', 'HorizontalGradient', 'Checkerboard')[(index-3) % 3],
                       input_sha256=sha(stem.with_suffix('.bgra'), 'input frame', MAX_INPUT_BYTES),
                       sample_sha256=hashlib.sha256(raw).hexdigest(), sample_bytes=len(raw),
                       payload_sha256=[hashlib.sha256(b['payload']).hexdigest() for b in parsed['bands']],
                       framed_sha256=[hashlib.sha256(b['framed']).hexdigest() for b in parsed['bands']])
            if len(row['quant']) != 36 or len(row['scale']) != 36 or len(row['coefficient_fnv64']) != 30:
                raise ValueError('missing coefficient/table evidence')
            ufrm = raw.index(b'UFRM')
            if raw[ufrm+4:ufrm+8] != b'\x04\x00\x00L' or struct.unpack_from('<I', raw, ufrm+8)[0] != row['frame_index']:
                raise ValueError('UFRM metadata/frame state mismatch')
            container = stem.with_suffix('.avi');container.write_bytes(avi([raw]))
            row['probe'] = probe(args.ffprobe, container, 1)
            decoded = stem.with_suffix('.decoded.yuv')
            subprocess.run([args.ffmpeg, '-v', 'error', '-xerror', '-y', '-i', str(container),
                '-frames:v', '1', '-pix_fmt', 'yuv422p10le', '-f', 'rawvideo', str(decoded)], check=True)
            decoded_bytes = read_extent(decoded, MAX_DECODED_BYTES, 'decoded frame')
            if len(decoded_bytes) != 3840*2160*4:
                raise ValueError('decoded p10 extent')
            reference = read_extent(stem.with_suffix('.reference.yuv'), MAX_DECODED_BYTES,
                                    'reference frame')
            psnr = decoded_psnr(decoded_bytes, reference)
            row['psnr_db'] = psnr if math.isfinite(psnr) else None
            row['lossless'] = math.isinf(psnr)
            # Hash the bytes that were just compared, not a second open of the
            # same path: the PSNR input and this digest must be the same bytes.
            row['decoded_sha256'] = hashlib.sha256(decoded_bytes).hexdigest()
            if index >= 3:
                sequence.append(raw)
            report['frames'].append(row)
        multi = work/'sequence.avi';multi.write_bytes(avi(sequence))
        report['sequence_probe'] = probe(args.ffprobe, multi, 16)
        sequence_yuv = work/'sequence.yuv'
        subprocess.run([args.ffmpeg, '-v', 'error', '-xerror', '-y', '-i', str(multi), '-pix_fmt', 'yuv422p10le', '-f', 'rawvideo', str(sequence_yuv)], check=True)
        frame_hashes = [row['decoded_sha256'] for row in report['frames'][3:]]
        with open_regular(sequence_yuv, 'decoded sequence') as (stream, sequence_size):
            if sequence_size != 16*3840*2160*4:
                raise ValueError('sequence decoded p10 extent/frame count')
            report['sequence_decoded_sha256'] = verify_sequence_stream(
                stream, sequence_size, frame_hashes, 3840*2160*4)
        report['sequence_pixel_identity'] = 'PASS'
        if len({r['sample_sha256'] for r in report['frames'][3:]}) != 16:
            raise ValueError('sequence packets do not change')
    (args.output_dir/'geometry.json').write_text(json.dumps(report, indent=2) + '\n')
    print('PASS: 19 independent 4K FFmpeg p10 decodes, 16-frame sequence pixel identity, PSNR >35 dB')


if __name__ == '__main__':
    main()
