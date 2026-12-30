#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Linux x86_64 diagnostic, not a build/test or runtime dependency.

Record the four trusted GOP1 fixtures at the SDK's entropy/dequant, two LL
and finest vertical strip boundaries. Build observer translation units in a
fresh scratch directory; never edit or compile from an instrumented upstream/.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM_TREE = '837528ef9e9a55c416e9592ecb54e1c8f1ff9cf8'
FIXTURES = ROOT / 'tests/fixtures'
NAMES = ('flat', 'gradient', 'canonical', 'control')
OBSERVE_C = r'''
#include "codec.h"
#include <stdio.h>
#include <stdlib.h>
static void rows(const void *src, int pitch, int channel, int stage, int w, int h, int y)
{
    if (!src || channel < 0 || channel >= 3 || w < 1 || w > 128 ||
        h < 1 || y < 0 || y + h > 128 || pitch < 2 * w) abort();
    char name[32];
    snprintf(name, sizeof name, "ch%d-s%02d-r%03d.bin", channel, stage, y);
    FILE *f = fopen(name, "wbx");
    if (!f) abort();
    for (int i = 0; i < h; ++i)
        if (fwrite((const char *)src + (size_t)i * pitch, 2, w, f) != (size_t)w) abort();
    if (fclose(f)) abort();
}
void ObserveImage(void *img, int channel, int stage, int band, int w, int h)
{
    IMAGE *im = (IMAGE *)img;
    if (!im || band < 0 || band > 3 || stage < 0 || stage > 11) abort();
    rows(im->band[band], im->pitch, channel, stage, w, h, 0);
}
void ObserveStrip(PIXEL **low, const int *low_pitch, PIXEL **high, const int *high_pitch,
                  const int *width, int height, int row)
{
    for (int ch = 0; ch < 3; ++ch) {
        rows(low[ch], low_pitch[ch], ch, 12, width[ch], height, row);
        rows(high[ch], high_pitch[ch], ch, 13, width[ch], height, row);
    }
}
'''
MAIN_CPP = '''
int main(int argc, char** argv) {
    if (argc != 3) return 1;
    Write(argv[2], Planar(Decode(Read(argv[1]), CFHD_PIXEL_FORMAT_YU64, "sdk")));
}
'''


def require(condition, message):
    if not condition:
        raise ValueError(message)


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT)


def source(name):
    path = f'upstream/Codec/{name}.c'
    data = git('show', f'HEAD:{path}').replace(b'\r\n', b'\n')
    require((ROOT / path).read_bytes().replace(b'\r\n', b'\n') == data,
            'frozen source differs from Git')
    return data.decode('latin-1')


def decoder_observer():
    d = source('decoder')
    anchor = '\t// Was the subband successfully decoded?'
    require(d.count(anchor) == 1, 'band observer anchor')
    d = d.replace(anchor, '\tif (result && transform->type == TRANSFORM_TYPE_SPATIAL)\n'
                  '\t\tObserveImage(wavelet, channel, subband, band, width, height);\n' + anchor)
    anchor = 'TransformInverseSpatialQuantLowpass(wavelet, lowpass, scratch, prescale, inverse_prescale);'
    require(d.count(anchor) == 2, 'LL observer anchor')
    d = d.replace(anchor, anchor + '\n\t\t\t\tif (transform_type == TRANSFORM_TYPE_SPATIAL)\n'
                  '\t\t\t\t\tObserveImage(lowpass, channel, 12-index, 0, lowpass_width, lowpass_height);', 1)
    return 'extern void ObserveImage(void *, int, int, int, int, int);\n' + d


def spatial_observer():
    d = source('spatial')
    anchor = '\thorizontal_filter_proc(decoder, thread_index, even_lowpass, lowpass_pitch,'
    require(d.count(anchor) == 3, 'finest vertical strip observer anchors')
    hook = ('\tif (format == DECODED_FORMAT_YU64)\n'
            '\t\tObserveStrip(even_lowpass, lowpass_pitch, even_highpass, highpass_pitch, '
            'channel_width, strip.height, 2 * row);\n')
    include = '#include "spatial.h"'
    require(d.count(include) == 1, 'spatial include anchor')
    declaration = '\nextern void ObserveStrip(PIXEL **, const int *, PIXEL **, const int *, const int *, int, int);'
    return d.replace(anchor, hook + anchor).replace(include, include + declaration)


def compile_c(commands, template, working, name, text):
    row, = [r for r in commands if r['file'] == str(ROOT / f'upstream/Codec/{template}.c')
            and 'upstream/CMakeFiles/CFHDCodecStatic' in r['command']]
    args = shlex.split(row['command'])
    src = working / f'{name}.c'
    obj = working / f'{name}.o'
    src.write_text(text, encoding='latin-1')
    subprocess.run([*args[:args.index('-o')], '-c', src, '-o', obj], cwd=row['directory'], check=True)
    return obj


def fnv(data):
    result = 0xcbf29ce484222325
    for value in data:
        result = ((result ^ value) * 0x100000001b3) & ((1 << 64) - 1)
    return f'{result:016x}'


def run(build, scratch):
    require(git('rev-parse', 'HEAD:upstream').decode().strip() == UPSTREAM_TREE, 'frozen SDK tree mismatch')
    subprocess.run(['git', 'diff', '--quiet', 'HEAD', '--', 'upstream'], cwd=ROOT, check=True)
    library = build / 'upstream/libCFHDCodec.a'
    require(library.is_file(), 'build the upstream CFHDCodecStatic target first')
    commands = json.loads((build / 'compile_commands.json').read_text(encoding='utf-8'))
    objects = [compile_c(commands, template, scratch, name, text) for template, name, text in (
        ('decoder', 'observer_decoder', decoder_observer()), ('spatial', 'observer_spatial', spatial_observer()),
        ('decoder', 'observer_hooks', OBSERVE_C))]
    cpp = scratch / 'capture.cpp'
    # Reuse the pinned Windows oracle's metadata setup and YU64 normalization,
    # not its main(), which writes other captures and encodes a new control.
    helper = (ROOT / 'tests/test_standalone_sdk_oracle.cpp').read_text(encoding='utf-8')
    cpp.write_text(helper[:helper.index('int main(')] + MAIN_CPP, encoding='utf-8')
    command = ['c++', '-std=c++17', '-O3', '-DNDEBUG',
               *[f'-I{ROOT / p}' for p in ('tests', 'include', 'upstream/Common', 'upstream/DecoderSDK', 'upstream/EncoderSDK')], cpp]
    for name, additions in (('pristine', []), ('observer', objects)):
        subprocess.run([*command, *additions, library, '-pthread', '-o', scratch / name], check=True)
    receipts = []
    for name in NAMES:
        packet = FIXTURES / ('windows-oracle' if name == 'control' else 'standalone') / f'{name}.cfhd'
        golden = (FIXTURES / 'windows-oracle' / f'{name}.sdk-p10').read_bytes()
        dest = scratch / name
        dest.mkdir()
        for binary in ('pristine', 'observer'):
            subprocess.run([scratch / binary, packet, f'{binary}.p10'], cwd=dest,
                           check=True, stdout=subprocess.DEVNULL)
            require((dest / f'{binary}.p10').read_bytes() == golden,
                    f'{name}: {binary} Linux SDK output differs from pinned Windows p10')
        pins = []
        for ch in range(3):
            channel = []
            for i, denom in enumerate((8, 8, 8, 8, 4, 4, 4, 2, 2, 2, 4, 2, 2, 2)):
                height = 128 if i >= 12 else 128 // denom
                width = (64 if ch else 128) // denom
                data = b''.join((dest / f'ch{ch}-s{i:02d}-r{row:03d}.bin').read_bytes()
                                for row in (range(0, 128, 2) if i >= 12 else (0,)))
                require(len(data) == width * height * 2, 'stage extent mismatch')
                channel.append(fnv(data))
            pins.append(channel)
        receipts.append({'fixture': name, 'packet_sha256': hashlib.sha256(packet.read_bytes()).hexdigest(),
                         'p10_sha256': hashlib.sha256(golden).hexdigest(), 'stage_fnv1a64': pins})
    return receipts


if __name__ == '__main__':
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('sdk_build', type=Path)
    args.add_argument('--capture-dir', type=Path, help='fresh directory outside checkout (omit to use temporary storage)')
    options = args.parse_args()
    if options.capture_dir:
        dest = options.capture_dir.resolve()
        require(ROOT != dest and ROOT not in dest.parents, 'capture directory must be outside the checkout')
        dest.mkdir()
        print(json.dumps(run(options.sdk_build.resolve(), dest), indent=2))
    else:
        with tempfile.TemporaryDirectory(prefix='hc-cpu-observer-') as name:
            print(json.dumps(run(options.sdk_build.resolve(), Path(name)), indent=2))
