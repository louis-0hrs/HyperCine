#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Compile single-rule mutants of the #17 RGB444 p12 research code.

Each mutant is a single rule change applied to a throwaway copy of
`tests/rgb444_reference/rgb444_p12_reference.cpp` outside the repository,
compiled in a temporary CMake build directory, and required to make the
committed `test_rgb444_p12_reference` fail on the mapped witness message.
No file of the repository is written: the copied sources are checksummed
before and after, and the unmodified copy is the positive control before
and after the mutants. A comment-only no-op edit on a throwaway copy must
survive, so the harness cannot count any non-zero exit as a killed mutant.

The generated report records only mutant names, files, rules, witnesses
and the negative-case names; it pins the SHA-256 of the mutated source and
the frozen sample, never payload bytes or machine paths.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]

REFERENCE_SOURCE = 'tests/rgb444_reference/rgb444_p12_reference.cpp'
SAMPLE_PATH = 'upstream/Example/videos/CFHDsample444.AVI'
SAMPLE_BYTES = 9558660
SAMPLE_SHA = 'ce018f56f9b1aa29d8844722be506315837d948eaa5da3d5c7e4cbd53818c5ea'
REFERENCE_MODEL_REPORT = 'benchmarks/results/issue17_rgb444_p12_reference_model.json'
ENTROPY_MODEL_REPORT = 'benchmarks/results/issue17_rgb444_p12_entropy_model.json'
MUTATION_REPORT = 'benchmarks/results/issue17_rgb444_p12_mutation.json'

NEGATIVE_CASES = (
    'truncated_payload',
    'extra_byte',
    'num_channels_4',
    'precision_10',
    'wrong_subband_count',
    'wrong_band_geometry',
)

COPY_FILES = (
    'src/core/scoped_launch.h',
    'src/core/standalone_codebook.h',
    'src/core/rgb444_quality.cpp',
    'src/core/quality_state.cpp',
    'src/cpu/wavelet_cpu.cpp',
    'src/cpu/wavelet_cpu_bounds.h',
    'src/cpu/standalone_frontend.cpp',
    'src/cpu/rgb444_frontend.cpp',
    'src/cpu/rgb444_transform.cpp',
    'tests/entropy_legacy.h',
    'tests/rgb444_reference/rgb444_p12_reference.h',
    'tests/rgb444_reference/rgb444_p12_reference.cpp',
    'tests/rgb444_reference/rgb444_p12_entropy.h',
    'tests/rgb444_reference/rgb444_p12_entropy.cpp',
    'tests/rgb444_reference/test_rgb444_p12_reference.cpp',
    'tests/rgb444_reference/test_rgb444_p12_entropy.cpp',
    'tests/rgb444_reference/test_rgb444_p12_negative.cpp',
)
COPY_TREES = ('include/hypercine',)

P10_QUALITY_TABLE = '''    QualityStateInput p10_input;
    p10_input.quality = quantized.quality;
    p10_input.coding_width = 1920;
    p10_input.coding_height = 1080;
    p10_input.encoded_precision = 10;
    p10_input.frame_rate_numerator = 30;
    p10_input.frame_rate_denominator = 1;
    p10_input.gop_length = 1;
    p10_input.full_resolution_chroma = false;
    const QualityState p10_state = CalculateQualityState(p10_input);
    ProfileContract contract;
    contract.quality = quantized.quality;
    for (int index = 0; index < kBandsPerFrame; ++index) {
        BandContract& entry = contract.bands[static_cast<std::size_t>(index)];
        const int channel = index / kSubbandsPerChannel;
        const int local = index % kSubbandsPerChannel;
        const int level = BandLevel(local);
        const int orientation = BandOrientation(local);
        entry.quantization = 1;
        entry.scale = 0;
        if (level == 0) continue;
        const int slot = channel * 12 + (level - 1) * 4 + orientation;
        entry.quantization = p10_state.quant[static_cast<std::size_t>(slot)];
        entry.scale = p10_state.scale[static_cast<std::size_t>(slot)];
    }
'''

TRUNCATION_GUARDED_READ = '''        auto* destination = plane.pixels.data() +
            static_cast<std::size_t>(y) * static_cast<std::size_t>(plane.stride);
        for (int x = 0; x < band.width; ++x) {
            const std::size_t at = static_cast<std::size_t>(y) *
                                       static_cast<std::size_t>(band.stride) +
                                   static_cast<std::size_t>(x);
            destination[x] = at < band.coefficients.size()
                ? Dequantize(band.coefficients[at], quantization) : 0;
        }
'''

NOOP_EDIT = (
    '// Stream channel order is G/R/B; source planes are R/G/B.',
    '// Stream channel order is G/R/B; source planes are R/G/B (no-op control).',
)

# name -> (file, rule, test executable, witness substring, edits)
MUTANTS = (
    {
        'name': 'gr_swap',
        'file': REFERENCE_SOURCE,
        'rule': 'stream G/R source order replaced by R/G (kSourceOrder 1,0,2 -> 0,1,2)',
        'test': 'test_rgb444_p12_reference',
        'witness': 'stream channel leaked into another source channel',
        'edits': ((
            'constexpr std::array<int, kChannels> kSourceOrder{{1, 0, 2}};',
            'constexpr std::array<int, kChannels> kSourceOrder{{0, 1, 2}};',
        ),),
    },
    {
        'name': 'level3_prescale_removed',
        'file': REFERENCE_SOURCE,
        'rule': 'level-3 prescale restore skipped (prescale 0 instead of 2)',
        'test': 'test_rgb444_p12_reference',
        'witness': 'reference model report drifted from the committed hash pins',
        'edits': ((
            'quantized.prescale[static_cast<std::size_t>(level - 1)]);',
            '(level == 3 ? 0 : quantized.prescale[static_cast<std::size_t>(level - 1)]));',
        ),),
    },
    {
        'name': 'p10_quality_table_on_p12',
        'file': REFERENCE_SOURCE,
        'rule': 'measured p12 band table replaced by the p10 YUV calculator table (precision 10)',
        'test': 'test_rgb444_p12_reference',
        'witness': 'does not bind to the measured profile table',
        'edits': ((
            '    const ProfileContract contract = MeasuredProfileContract(quantized.quality);\n',
            P10_QUALITY_TABLE,
        ),),
    },
    {
        'name': 'band_geometry_off_by_one',
        'file': REFERENCE_SOURCE,
        'rule': 'expected band width reduced by one pixel',
        'test': 'test_rgb444_p12_reference',
        'witness': 'band geometry mismatch at band 0',
        'edits': ((
            '        const int expected_width = quantized.width / divisor;',
            '        const int expected_width = quantized.width / divisor - 1;',
        ),),
    },
    {
        'name': 'three_channel_check_removed',
        'file': REFERENCE_SOURCE,
        'rule': 'num_channels == 3 check removed from the p12 input contract',
        'test': 'test_rgb444_p12_reference',
        'witness': 'four channels must be rejected',
        'edits': ((
            '    if (quantized.num_channels != kChannels ||\n        quantized.num_levels != kLevels ||',
            '    if (quantized.num_levels != kLevels ||',
        ),),
    },
    {
        'name': 'precision_10_accepted',
        'file': REFERENCE_SOURCE,
        'rule': 'precision 10 accepted alongside p12 on the RGB444 reference path',
        'test': 'test_rgb444_p12_reference',
        'witness': 'p10 precision must be rejected',
        'edits': ((
            '    if (quantized.precision != 12)\n        throw std::invalid_argument("RGB444 reference accepts only p12 precision");',
            '    if (quantized.precision != 12 && quantized.precision != 10)\n        throw std::invalid_argument("RGB444 reference accepts only p12 precision");',
        ),),
    },
    {
        'name': 'truncation_accepted',
        'file': REFERENCE_SOURCE,
        'rule': 'truncated band coefficients accepted and read as zero instead of refused',
        'test': 'test_rgb444_p12_reference',
        'witness': 'truncated band payload must be rejected',
        'edits': ((
            '    if (band.coefficients.size() < required)\n'
            '        throw std::invalid_argument(\n'
            '            "RGB444 p12 reference band coefficients are truncated at band " +\n'
            '            std::to_string(index));\n',
            '    (void)required;  // mutated: truncated coefficients accepted\n',
        ), (
            '        const auto* source = band.coefficients.data() +\n'
            '            static_cast<std::size_t>(y) * static_cast<std::size_t>(band.stride);\n'
            '        auto* destination = plane.pixels.data() +\n'
            '            static_cast<std::size_t>(y) * static_cast<std::size_t>(plane.stride);\n'
            '        for (int x = 0; x < band.width; ++x)\n'
            '            destination[x] = Dequantize(source[x], quantization);\n',
            TRUNCATION_GUARDED_READ,
        )),
    },
    {
        'name': 'clamp_signed_boundary_removed',
        'file': REFERENCE_SOURCE,
        'rule': 'signed int16 saturation in ClampInt16 replaced by a narrowing cast',
        'test': 'test_rgb444_p12_reference',
        'witness': 'reference model report drifted from the committed hash pins',
        'edits': ((
            'std::int16_t ClampInt16(std::int32_t value) {\n'
            '    if (value < std::numeric_limits<std::int16_t>::min())\n'
            '        return std::numeric_limits<std::int16_t>::min();\n'
            '    if (value > std::numeric_limits<std::int16_t>::max())\n'
            '        return std::numeric_limits<std::int16_t>::max();\n'
            '    return static_cast<std::int16_t>(value);\n'
            '}',
            'std::int16_t ClampInt16(std::int32_t value) {\n'
            '    return static_cast<std::int16_t>(value);\n'
            '}',
        ),),
    },
)

CMAKE_LISTS = '''cmake_minimum_required(VERSION 3.25)
project(Rgb444P12Mutants LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
find_package(Threads REQUIRED)
add_library(mutant_rgb444 STATIC
    tests/rgb444_reference/rgb444_p12_reference.cpp
    tests/rgb444_reference/rgb444_p12_entropy.cpp
    src/core/rgb444_quality.cpp
    src/core/quality_state.cpp
    src/cpu/rgb444_transform.cpp
    src/cpu/rgb444_frontend.cpp
    src/cpu/wavelet_cpu.cpp
    src/cpu/standalone_frontend.cpp)
target_include_directories(mutant_rgb444 PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}/include"
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/rgb444_reference")
target_link_libraries(mutant_rgb444 PUBLIC Threads::Threads)
add_executable(test_rgb444_p12_reference tests/rgb444_reference/test_rgb444_p12_reference.cpp)
target_link_libraries(test_rgb444_p12_reference PRIVATE mutant_rgb444)
add_executable(test_rgb444_p12_entropy tests/rgb444_reference/test_rgb444_p12_entropy.cpp)
target_link_libraries(test_rgb444_p12_entropy PRIVATE mutant_rgb444)
add_executable(test_rgb444_p12_negative tests/rgb444_reference/test_rgb444_p12_negative.cpp)
target_link_libraries(test_rgb444_p12_negative PRIVATE mutant_rgb444)
'''

TEST_EXECUTABLES = (
    'test_rgb444_p12_reference',
    'test_rgb444_p12_entropy',
    'test_rgb444_p12_negative',
)


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def text_sha256(path):
    # LF-normalised so a Windows checkout with core.autocrlf=true and a Linux
    # checkout pin the same source digest.
    text = path.read_text(encoding='utf-8').replace('\r\n', '\n')
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def snapshot(root):
    hashes = {}
    for relative in COPY_FILES:
        hashes[relative] = sha256_file(root / relative)
    for tree in COPY_TREES:
        for item in sorted((root / tree).iterdir()):
            if item.is_file():
                relative = item.relative_to(root).as_posix()
                hashes[relative] = sha256_file(item)
    return hashes


def copy_sources(root, work):
    for relative in COPY_FILES:
        target = work / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / relative, target)
    for tree in COPY_TREES:
        for item in sorted((root / tree).iterdir()):
            if item.is_file():
                target = work / tree / item.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(item, target)


def apply_mutation(source, edits):
    changed = source
    for before, after in edits:
        if not before or before == after:
            raise ValueError('mutation edit is empty or unchanged')
        if changed.count(before) != 1:
            raise ValueError('mutation target must identify exactly one source site: '
                             + before.splitlines()[0])
        changed = changed.replace(before, after)
    if changed == source:
        raise ValueError('mutation did not change the source')
    return changed


def normalise(text):
    return text.replace('\r\n', '\n')


class Tool:
    """Run CMake under the MSVC environment on Windows, directly elsewhere."""

    def __init__(self, work):
        self.work = work
        self.wrapper = None
        if os.name == 'nt':
            vcvars = find_vcvars()
            if vcvars is not None:
                self.wrapper = work / 'msvc-env.cmd'
                self.wrapper.write_text(
                    '@echo off\r\n'
                    'call "' + str(vcvars) + '" >nul\r\n'
                    'if errorlevel 1 exit /b 1\r\n'
                    '%*\r\n',
                    encoding='ascii')

    def run(self, command, timeout=600):
        if self.wrapper is not None:
            argv = ['cmd', '/c', str(self.wrapper)] + [str(part) for part in command]
        else:
            argv = [str(part) for part in command]
        result = subprocess.run(argv, cwd=str(self.work), capture_output=True,
                                text=True, errors='replace', timeout=timeout)
        if result.returncode != 0:
            raise RuntimeError('command failed (' + str(result.returncode) + '): '
                               + ' '.join(str(part) for part in command) + '\n'
                               + result.stdout[-3000:] + result.stderr[-3000:])
        return result


def find_vcvars():
    if os.name != 'nt':
        return None
    program_files_x86 = os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')
    candidates = []
    vswhere = Path(program_files_x86) / 'Microsoft Visual Studio' / 'Installer' / 'vswhere.exe'
    if vswhere.is_file():
        try:
            found = subprocess.run(
                [str(vswhere), '-latest', '-products', '*', '-requires',
                 'Microsoft.VisualStudio.Component.VC.Tools.x86.x64',
                 '-property', 'installationPath'],
                capture_output=True, text=True, errors='replace', timeout=60)
            for line in found.stdout.splitlines():
                line = line.strip()
                if line:
                    candidates.append(Path(line) / 'VC' / 'Auxiliary' / 'Build' / 'vcvars64.bat')
        except (OSError, subprocess.SubprocessError):
            pass
    for year in ('2022', '2019'):
        for edition in ('BuildTools', 'Community', 'Professional', 'Enterprise'):
            candidates.append(Path(program_files_x86) / 'Microsoft Visual Studio' / year
                              / edition / 'VC' / 'Auxiliary' / 'Build' / 'vcvars64.bat')
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def executable(work, name):
    build = work / 'build'
    for candidate in (build / (name + '.exe'), build / 'Release' / (name + '.exe'),
                      build / name, build / 'Release' / name):
        if candidate.is_file():
            return candidate
    raise RuntimeError('mutant executable missing after build: ' + name)


def test_command(work, root, name):
    exe = executable(work, name)
    if name == 'test_rgb444_p12_reference':
        return [str(exe), str(root / REFERENCE_MODEL_REPORT)]
    if name == 'test_rgb444_p12_entropy':
        return [str(exe), str(root / SAMPLE_PATH), str(root / ENTROPY_MODEL_REPORT)]
    if name == 'test_rgb444_p12_negative':
        return [str(exe), str(root / SAMPLE_PATH)]
    raise KeyError(name)


def run_test(tool, work, root, name):
    return subprocess.run(test_command(work, root, name), cwd=str(work),
                          capture_output=True, text=True, errors='replace',
                          timeout=300)


def build_all(tool, work):
    tool.run(['cmake', '--build', str(work / 'build'), '--parallel', '4'], timeout=1200)


def require_baseline_green(tool, work, root, label):
    for name in TEST_EXECUTABLES:
        result = run_test(tool, work, root, name)
        if result.returncode != 0:
            raise RuntimeError(label + ' positive control failed (' + name
                               + '): ' + (result.stdout + result.stderr)[-2000:])
    output = run_test(tool, work, root, 'test_rgb444_p12_negative')
    rejected = []
    for line in output.stdout.splitlines():
        if line.startswith('REJECTED '):
            rejected.append(line.split(' ', 1)[1].strip())
    if tuple(rejected) != NEGATIVE_CASES:
        raise RuntimeError(label + ' negative cases differ: ' + repr(rejected))
    if '6/6 rejected' not in output.stdout:
        raise RuntimeError(label + ' negative summary differs: ' + output.stdout[-500:])
    return rejected


def build_report(root, rejected, mutants, noop_survived, source_hash, sample_hash):
    report = {
        'copyright': 'Copyright (c) 2026 HyperCine Contributors.',
        'license': 'MIT OR Apache-2.0',
        'issue': 17,
        'slice': 'S4',
        'status': 'RESEARCH_NEGATIVE_MUTATION_CONTROL_ONLY',
        'scope': ('Negative and single-rule mutation controls for the research-only '
                  'RGB444 p12 reference model (S2) and entropy frontend (S3) on the '
                  'frozen public sample. Mutants are compiled in throwaway copies '
                  'outside the source tree; no production source, packet writer, '
                  'SDK comparison, pixel parity or production result is claimed.'),
        'model': 'rgb444_p12_negative_mutation_v1',
        'sample': {'path': SAMPLE_PATH, 'bytes': SAMPLE_BYTES, 'sha256': sample_hash},
        'mutated_source_sha256': {REFERENCE_SOURCE: source_hash},
        'positive_control': {
            'before_mutants': 'PASS',
            'after_mutants': 'PASS',
            'reference_model_report': REFERENCE_MODEL_REPORT,
            'entropy_model_report': ENTROPY_MODEL_REPORT,
        },
        'negative_case_count': len(NEGATIVE_CASES),
        'negative_cases_rejected': len(rejected),
        'negative_cases': list(rejected),
        'mutant_count': len(mutants),
        'mutants_killed': sum(1 for item in mutants if item['killed']),
        'survivors': sum(1 for item in mutants if not item['killed']),
        'mutants': mutants,
        'no_op_control': {
            'file': REFERENCE_SOURCE,
            'edit': 'comment-only text in the kSourceOrder comment',
            'survived': bool(noop_survived),
        },
    }
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build-dir', type=Path, default=None,
                        help='existing project build directory; the scratch work '
                             'directory is created inside it')
    parser.add_argument('--report', type=Path, default=None,
                        help='committed mutation report to compare against')
    parser.add_argument('--emit-report', nargs='?', const=ROOT / MUTATION_REPORT,
                        default=None, type=Path,
                        help='write the generated report instead of comparing')
    parser.add_argument('--keep-work', action='store_true',
                        help='keep the scratch work directory for inspection')
    args = parser.parse_args(argv)

    root = ROOT
    report_path = args.report if args.report is not None else root / MUTATION_REPORT
    before = snapshot(root)
    sample_hash = sha256_file(root / SAMPLE_PATH)
    if sample_hash != SAMPLE_SHA or (root / SAMPLE_PATH).stat().st_size != SAMPLE_BYTES:
        raise RuntimeError('frozen sample differs from the pin')
    source_hash = text_sha256(root / REFERENCE_SOURCE)

    parent = None
    if args.build_dir is not None:
        parent = args.build_dir.resolve()
        parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='rgb444_p12_mutants_',
                                 dir=str(parent) if parent else None))
    try:
        copy_sources(root, work)
        (work / 'CMakeLists.txt').write_text(CMAKE_LISTS, encoding='utf-8', newline='\n')
        tool = Tool(work)
        configure = ['cmake', '-S', str(work), '-B', str(work / 'build'),
                     '-DCMAKE_BUILD_TYPE=Release']
        if shutil.which('ninja'):
            configure += ['-G', 'Ninja']
        tool.run(configure)
        build_all(tool, work)

        rejected = require_baseline_green(tool, work, root, 'before mutants')

        # No-op control: a comment-only edit must survive, otherwise the
        # harness would count a non-mutated red result as a kill.
        pristine = (root / REFERENCE_SOURCE).read_text(encoding='utf-8')
        mutated_path = work / REFERENCE_SOURCE
        noop = apply_mutation(pristine, (NOOP_EDIT,))
        mutated_path.write_text(noop, encoding='utf-8', newline='\n')
        build_all(tool, work)
        noop_result = run_test(tool, work, root, 'test_rgb444_p12_reference')
        mutated_path.write_text(pristine, encoding='utf-8', newline='\n')
        if noop_result.returncode != 0:
            raise RuntimeError('no-op control was killed; the harness cannot '
                               'distinguish a survivor: '
                               + (noop_result.stdout + noop_result.stderr)[-1000:])
        build_all(tool, work)
        require_baseline_green(tool, work, root, 'after no-op control')
        print('SURVIVED no_op_control (comment-only edit)')

        records = []
        for mutant in MUTANTS:
            original = (root / mutant['file']).read_text(encoding='utf-8')
            mutated = apply_mutation(original, mutant['edits'])
            (work / mutant['file']).write_text(mutated, encoding='utf-8', newline='\n')
            try:
                build_all(tool, work)
                result = run_test(tool, work, root, mutant['test'])
            finally:
                (work / mutant['file']).write_text(original, encoding='utf-8', newline='\n')
            output = result.stdout + result.stderr
            if result.returncode == 0:
                raise RuntimeError('mutant survived: ' + mutant['name'])
            if mutant['witness'] not in output:
                raise RuntimeError('mutant failed without the mapped witness: '
                                   + mutant['name'] + '\n' + output[-1500:])
            records.append({
                'name': mutant['name'],
                'file': mutant['file'],
                'test': mutant['test'],
                'rule': mutant['rule'],
                'killed': True,
                'witness': mutant['witness'],
            })
            print('KILLED ' + mutant['name'] + ' witness="' + mutant['witness'] + '"')

        build_all(tool, work)
        require_baseline_green(tool, work, root, 'after mutants')

        after = snapshot(root)
        if after != before:
            raise RuntimeError('repository source changed during the mutant run')

        report = build_report(root, rejected, records, True, source_hash, sample_hash)
        text = json.dumps(report, indent=2) + '\n'
        if args.emit_report is not None:
            args.emit_report.parent.mkdir(parents=True, exist_ok=True)
            args.emit_report.write_text(text, encoding='utf-8', newline='\n')
            print('rgb444 p12 mutation report: emitted')
        else:
            expected_path = report_path if report_path.is_absolute() else root / report_path
            expected = normalise(expected_path.read_text(encoding='utf-8'))
            if normalise(text) != expected:
                raise RuntimeError('mutation report drifted from the committed pins')
        survivors = len(records) - sum(1 for item in records if item['killed'])
        if survivors:
            raise RuntimeError('surviving mutants: ' + str(survivors))
        print('rgb444 p12 mutation controls: ' + str(len(records)) + '/'
              + str(len(MUTANTS)) + ' killed, ' + str(survivors) + ' survivors; '
              + str(len(rejected)) + '/' + str(len(NEGATIVE_CASES))
              + ' negative cases rejected; no-op control survived')
        return 0
    finally:
        if args.keep_work:
            print('work directory kept: ' + str(work))
        else:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    raise SystemExit(main())
