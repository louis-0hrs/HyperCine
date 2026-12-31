# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Optional #381 replay. See docs/validation/METAL_RETAINED_INPUT_381.md."""
from array import array
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT / 'tests')]
from compat_process import run_bounded
from validate_filmscan3_geometry import open_regular, read_extent
from validate_standalone import avi

FIXTURES = ROOT / 'tests/fixtures/macos-filmscan3'
PICTURE_BYTES = 1920 * 1080 * 4
TRANSFER = '2343a5efae40590de81cc87b275fce382cc59565f3ae4689f21cc83f48218205'
# Independent reconstruction hashes in Eighth, Quarter, Half, Full order.
# Source comparisons use (different samples, largest error, squared error sum)
# in public plane order. Each source digest covers bottom-up BGRA8.
CASES = (
    dict(frame=0, name='flat.cfhd', length=185648,
         packet='d75e6af7980558e42a520e8ce3bd3513626a854c3210da1c8b78240f4d75d6df',
         source='760ea8d69feb7f0d9bc12a2ebcc0d4ed037deea9c85391e289021b4ce4bd74b9',
         p10='41c87838f4ab6b932a8a25d626a24fc86bd37f24c21731880c538228f6d399f6',
         levels=('bc73405c762759d15610deb73e43abd94103a6577b90767a19ec1eea9cebc794',
                 'f035bb41ddcb3d6cf3da52d283374ba61e037ec2040d70af2ab4475aceb01eaa',
                 '83e954aa96f508162a3abd9e31a9d6544aa3e6af045c8afe9539d4c072f6dd00',
                 '64a6fa851411690a2f2b53e9afc50f5b1c086a3a4da5f6f6ed5a35b3abd28339'),
         native=((20390, 8, 70021), (6751, 5, 14891), (7092, 5, 17478)),
         capture='ab5fd41c064b943e53877d0ba6106614e1983d9c0d2701e255a632564b95f774',
         external=((22412, 9, 80286), (8001, 6, 19341), (7913, 6, 21752)),
         between=((13228, 3, 13977), (5531, 3, 5902), (5201, 2, 5552))),
    dict(frame=3, name='gradient.cfhd', length=315720,
         packet='5e8ea4785c00dd6406e85be7ddee426dd093e1007aca7effa9e1aff4f95aa1ca',
         source='b1a98238671a4911a493c980a7f42edd65ba2c1326e6afa64e6839759071ee57',
         p10='d7ffaa4bc3309a5649c4ccf4cefdc961ba38b8a5e647d961aa9017da3ba18e06',
         levels=('7f18f503fc04b18678e47675142dc0b560c7f96d7c315aedd7acdd3052b277cc',
                 '9c3ccfd52a76d7f654443ea3c9c3599635b384cb388931de6ed7475e9c602294',
                 'bd1193a097f2b885d8d4c1ffc6b6d20bbd8cbd36ff719acc22f79638fe484e7d',
                 '8981c9aee7ab6340265364add6a2936e7a614ba7941e79fb5e56a9abfcf33558'),
         native=((857602, 6, 893004), (456497, 5, 572103), (411997, 4, 445330)),
         capture='254424357dd387cfdb7a1c33d8648e4215b753e897c7e9a7e104922d6de1bb51',
         external=((981265, 7, 1201347), (598095, 5, 971242), (493441, 4, 561419)),
         between=((561644, 2, 614483), (630060, 2, 656127), (307885, 2, 308227))),
)


def require(ok):
    if not ok:
        raise ValueError('invalid evidence')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verify(data, expected):
    require(digest(data) == expected)
    return data


def packets():
    # This JSON is Git text. The packets and private transfer index are byte-pinned.
    raw = read_extent(FIXTURES / 'manifest.json', 4096, 'manifest')
    text = raw.replace(b'\r\n', b'\n')
    require(raw == text or raw == text.replace(b'\n', b'\r\n'))
    manifest = json.loads(verify(text, 'b0e4d8dfd83f2fc15414a5e58dd89b2c0e093a3ee44788ac289fb11b4d6701b7'))
    result = []
    for case, row in zip(CASES, manifest['samples']):
        require((row['file'], row['frame_index'], row['byte_length'], row['input_sha256'], row['sha256']) ==
                (case['name'], case['frame'], case['length'], case['source'], case['packet']))
        data = read_extent(FIXTURES / case['name'], case['length'], 'packet')
        result.append(verify(data, case['packet']))
    require(len(result) == len(CASES))
    return result


def retained():
    configured = os.environ['HYPERCINE_QUALITY_ORACLE_ROOT']
    require(configured)
    root = Path(configured).resolve(strict=True)
    data = verify(read_extent(root / 'TRANSFER_SHA256.tsv', 272142, 'transfer'), TRANSFER)
    rows = [line.split('\t') for line in data.decode('ascii').splitlines()]
    result = []
    for case in CASES:
        frame = 'frame_%04d' % case['frame']
        name, = [name for name, length, pin in rows
                 if name.startswith('filmscan3/1080p-16f/frames/') and name.endswith('/' + frame + '/input.bgra')
                 and pin == case['source'] and length == str(PICTURE_BYTES)]
        path = root / PurePosixPath(name)
        require(path.resolve(strict=True) == path and root in path.parents)
        result.append(verify(read_extent(path, PICTURE_BYTES, 'BGRA'), case['source']))
    return result


def components(data):
    require(sys.byteorder == 'little' and len(data) % 2 == 0)
    return memoryview(data).cast('H')


def convert(bgra, width, height):
    """Integer CG709, bottom-up BGRA8 to tight top-down p10, one chroma pair per even x."""
    require(sys.byteorder == 'little' and width % 2 == 0 and len(bgra) == width * height * 4)
    words = array('H')
    for plane, weights in enumerate(((507, 5029, 1499), (3596, -2768, -827), (-327, -3268, 3596))):
        b, g, r = [[k * v // 512 for v in range(256)] for k in weights]
        bias = 2048 if plane else 256
        for y in reversed(range(height)):
            for pos in range(y * width * 4, (y + 1) * width * 4, 8 if plane else 4):
                words.append((bias + b[bgra[pos]] + g[bgra[pos + 1]] + r[bgra[pos + 2]]) // 4)
    return words.tobytes()


def metrics(source, output, pixels):
    require(len(source) == len(output) == pixels * 4 and pixels > 0 and pixels % 2 == 0)
    a, b = components(source), components(output)
    result = []
    start = 0
    for count in (pixels, pixels // 2, pixels // 2):
        changed = maximum = squared = 0
        stop = start + count
        for x, y in zip(a[start:stop], b[start:stop]):
            require(x < 1024 and y < 1024)
            if x != y:
                changed += 1
                delta = abs(x - y)
                maximum = max(maximum, delta)
                squared += delta * delta
        result.append((changed, maximum, squared))
        start = stop
    return tuple(result)


def unpack(raw):
    sizes = [PICTURE_BYTES >> shift for shift in (6, 4, 2, 0)]
    total = sum(sizes) * len(CASES)
    require(len(raw) == 2 * total and raw[:total] == raw[total:])
    full = []
    pos = 0
    for case in CASES:
        for index, n in enumerate(sizes):
            image = verify(raw[pos:pos + n], case['levels'][index])
            pos += n
        full.append(image)
    return full


def executable(name, pin):
    path = Path(name).resolve(strict=True)
    with open_regular(path, 'executable') as (stream, size):
        require(0 < size <= 256 * 1024 * 1024)
        sha = hashlib.sha256()
        remaining = size
        while remaining:
            block = stream.read(min(remaining, 1 << 20))
            require(block)
            sha.update(block)
            remaining -= len(block)
        require(not stream.read(1) and sha.hexdigest() == pin)
    return path


def native(root, inputs, program, pin):
    probe = executable(program, pin)
    staged = root / 'packets.bin'
    staged.write_bytes(b''.join(inputs))
    limit = 2 * len(CASES) * sum(PICTURE_BYTES >> shift for shift in (6, 4, 2, 0))
    result = None
    for _ in range(2):
        require(read_extent(staged, sum(map(len, inputs)), 'packets') == b''.join(inputs))
        raw = run_bounded([probe, staged], timeout=45, stdout_limit=limit, reject_any_stderr=True)
        full = unpack(raw)
        require(result is None or result == full)
        result = full
        require(executable(program, pin) == probe)
    return result


def interop(root, packet, case, program, pin):
    # Replay a named historical capture. No pixel conversion or rate conversion.
    ffmpeg = executable(program, pin)
    path = root / 'picture.avi'
    container = avi(packet, 1920, 1080)
    path.write_bytes(container)
    for workers in ('1', '4'):
        command = [ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-threads:v', workers,
                   '-c:v', 'cfhd', '-i', path, '-map', '0:v:0', '-fps_mode', 'passthrough',
                   '-pix_fmt', '+yuv422p10le', '-threads:v', '1', '-c:v', 'rawvideo', '-f', 'rawvideo', 'pipe:1']
        data = run_bounded(command, timeout=30, stdout_limit=PICTURE_BYTES, reject_any_stderr=True)
        verify(data, case['capture'])
        require(read_extent(path, len(container), 'AVI') == container and executable(program, pin) == ffmpeg)
    return data


def main(args):
    try:
        require((len(args) == 3 and args[0] in ('--native', '--retained')) or
                (len(args) == 5 and args[0] == '--interop'))
        require(sys.byteorder == 'little')
        inputs = packets()
        sources = retained() if args[0] != '--native' else None
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            decoded = native(root, inputs, *args[1:3])
            if sources is not None:
                for i, case in enumerate(CASES):
                    source = verify(convert(sources[i], 1920, 1080), case['p10'])
                    scores = metrics(source, decoded[i], 1920 * 1080)
                    require(scores == case['native'])
                    for (_, _, sse), n in zip(scores, (2073600, 1036800, 1036800)):
                        require(sse**2 * 10**7 < (1023**2 * n)**2)  # PSNR > 35 dB
                    if args[0] == '--interop':
                        out = interop(root, inputs[i], case, *args[3:])
                        require(metrics(source, out, 1920 * 1080) == case['external'])
                        require(metrics(decoded[i], out, 1920 * 1080) == case['between'])
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, IndexError):
        print('Metal picture check failed.')
        return 1
    print('CpuHost verified two FilmScan 3 packets at all four resolutions in two processes.')
    if sources is not None:
        print('Verified two retained BGRA inputs, converted p10 hashes and native component errors.')
    if args[0] == '--interop':
        print('Reproduced both FFmpeg captures and measured differences from source and CpuHost.')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
