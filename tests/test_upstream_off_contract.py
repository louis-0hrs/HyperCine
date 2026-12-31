#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Issue #253: HYPERCINE_BUILD_UPSTREAM=OFF must configure, not fail at link time.

The guard added in #253 is only worth anything if the two directions are both
real, so this contract configures the project twice in throwaway directories and
compares them:

  * BUILD_UPSTREAM=OFF -- configure succeeds, no generated build rule mentions
    the frozen CFHDCodecStatic archive, the omission is reported at configure
    time, and the SDK-free targets are still registered.
  * BUILD_UPSTREAM=ON (default) -- the same targets ARE registered again, so a
    guard that quietly disabled everything would be caught here.
  * CUDA=ON with BUILD_UPSTREAM=OFF -- configuration fails before CUDA setup,
    rather than reaching unresolved frozen-SDK symbols at link time.

Configure-only, no GPU and no private corpus. Each child configure is a fresh
build directory outside the parent build tree.
"""
import os
import json
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

# Every target that was linked against the frozen archive without a guard.
# The first three are registered as CTest cases; benchmark_codec is a plain
# tool target, so its presence is checked in the generated build rules.
SDK_BACKED_TESTS = (
    'test_codec_roundtrip',
    'test_yuy2_stability',
    'test_avi_sample',
)
SDK_BACKED_TOOL = 'benchmark_codec'
SDK_BACKED_TARGETS = SDK_BACKED_TESTS + (SDK_BACKED_TOOL,)

# Registered by the SDK-free paths and therefore expected in every configure.
SDK_FREE_TESTS = (
    'test_reference_oracle',
    'test_transform_wavelet',
    'test_reference_release_inventory',
)

# Targets that reference the archive anywhere in a generated build tree.
ARCHIVE_RE = re.compile(r'CFHDCodecStatic')

# A generated build file is searched only within a diagnostic extent. The bound
# applies to the bytes actually read, never to a size observed before the read.
ARCHIVE_READ_LIMIT = 4 * 1024 * 1024
ARCHIVE_READ_CHUNK = 64 * 1024


def _generator_args():
    if shutil.which('ninja'):
        return ['-G', 'Ninja']
    return []


def _configure(build_dir, **defines):
    query = Path(build_dir) / '.cmake/api/v1/query/codemodel-v2'
    query.parent.mkdir(parents=True, exist_ok=True)
    query.touch()
    args = ['cmake', '-S', str(ROOT), '-B', str(build_dir)]
    args += _generator_args()
    args += ['-DCMAKE_BUILD_TYPE=Release']
    for key, value in defines.items():
        args.append('-D{}={}'.format(key, value))
    env = dict(os.environ)
    # Keep the child configure independent of the parent's cache variables.
    for name in list(env):
        if name.startswith('HYPERCINE_'):
            del env[name]
    # CMake diagnostics use UTF-8; a Windows ANSI code page can reject them
    # in the subprocess reader before the actual configure result is checked.
    completed = subprocess.run(args, capture_output=True, text=True,
                               encoding='utf-8', errors='replace', env=env)
    log = completed.stdout + completed.stderr
    return completed.returncode, log


def _codemodel(build_dir):
    reply = Path(build_dir) / '.cmake/api/v1/reply'
    models = list(reply.glob('codemodel-v2-*.json'))
    if len(models) != 1:
        raise AssertionError('expected one fresh CMake codemodel reply')
    model = json.loads(models[0].read_text())
    return reply, model['configurations']


def _tool_is_built(build_dir, name):
    """Inspect exact executable targets for VS, Ninja and Make alike."""
    reply, configs = _codemodel(build_dir)
    for config in configs:
        for target in config.get('targets', []):
            if target['name'] == name:
                details = json.loads((reply / target['jsonFile']).read_text())
                if details['name'] == name and details['type'] == 'EXECUTABLE':
                    return True
    return False


def _registered_tests(build_dir):
    completed = subprocess.run(
        ['ctest', '--test-dir', str(build_dir), '-N'],
        capture_output=True, text=True, encoding='utf-8', errors='replace')
    if completed.returncode != 0:
        raise AssertionError(
            'ctest -N failed in {}:\n{}{}'.format(
                build_dir, completed.stdout, completed.stderr))
    listed = completed.stdout + completed.stderr
    return {name for name in SDK_BACKED_TARGETS + SDK_FREE_TESTS + ('wavelet_sdk_off',)
            if re.search(r'\b{}\b'.format(re.escape(name)), listed)}


def _read_extent(stream, maximum):
    """Read at most `maximum` bytes, accumulating legitimate short reads.

    A size observed before the read is not a read bound: a generated file can
    grow or be replaced after that check. Every read therefore carries the
    remaining budget, and the one read after the extent is only a probe whose
    result is never returned. The admitted extent comes from the configured
    limit, not from a caller's arbitrary request.
    """
    if type(maximum) is not int or not 0 < maximum <= ARCHIVE_READ_LIMIT:
        raise ValueError('invalid build-file read extent')
    chunks = []
    remaining = maximum
    while remaining:
        block = stream.read(min(ARCHIVE_READ_CHUNK, remaining))
        if not block:
            break
        chunks.append(block)
        remaining -= len(block)
    if not remaining and stream.read(1):
        raise ValueError('generated build file exceeds the search extent')
    return b''.join(chunks)


def _searchable_text(path):
    """Read one generated build file through one descriptor within its extent.

    The directory walk cannot pin what the path still refers to, so the
    regular-file check belongs to the descriptor that is read. It has to run
    before the descriptor is wrapped: POSIX opens a directory successfully and
    only fdopen refuses it, so a check placed after the wrap would turn a
    directory into an exception instead of a skip. A file beyond the
    diagnostic extent is out of scope for this scan: its prefix is not
    interpreted as if it were the whole file. A path that cannot be opened is
    skipped, as before.
    """
    flags = os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)
    try:
        descriptor = os.open(str(path), flags)
    except OSError:
        return None
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        return None
    with os.fdopen(descriptor, 'rb', buffering=0) as stream:
        try:
            return _read_extent(stream, ARCHIVE_READ_LIMIT).decode('utf-8', 'ignore')
        except ValueError:
            return None


def _archive_references(build_dir):
    hits = []
    for path in sorted(Path(build_dir).rglob('*')):
        if path.name in ('CMakeCache.txt', 'ConfigureLog.txt'):
            continue
        text = _searchable_text(path)
        if text is None:
            continue
        for line in text.splitlines():
            if ARCHIVE_RE.search(line):
                # CMake keeps the target name in the project's own metadata;
                # only actual link rules matter here.
                if 'lCFHDCodecStatic' in line or 'CFHDCodecStatic.lib' in line:
                    hits.append('{}: {}'.format(path.relative_to(build_dir),
                                                line.strip()[:160]))
    return hits


class GeneratedTargetTests(unittest.TestCase):
    def test_exact_executable_required(self):
        with tempfile.TemporaryDirectory() as temporary:
            reply = Path(temporary) / '.cmake/api/v1/reply'
            reply.mkdir(parents=True)
            target = dict(name=SDK_BACKED_TOOL, jsonFile='target.json')
            (reply / 'codemodel-v2-test.json').write_text(json.dumps(
                dict(configurations=[dict(targets=[target])])))
            for name, kind, expected in [(SDK_BACKED_TOOL, 'EXECUTABLE', True),
                                         (SDK_BACKED_TOOL, 'STATIC_LIBRARY', False),
                                         (SDK_BACKED_TOOL + '_other', 'EXECUTABLE', False)]:
                (reply / 'target.json').write_text(json.dumps(dict(name=name, type=kind)))
                self.assertEqual(_tool_is_built(temporary, SDK_BACKED_TOOL), expected)

    def test_absent_and_malformed_model_are_fatal(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(AssertionError):
                _tool_is_built(temporary, SDK_BACKED_TOOL)
            reply = Path(temporary) / '.cmake/api/v1/reply'
            reply.mkdir(parents=True)
            (reply / 'codemodel-v2-test.json').write_text('{broken')
            with self.assertRaises(ValueError):
                _tool_is_built(temporary, SDK_BACKED_TOOL)


class UpstreamOffContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='hypercine-253-'))
        cls.off_dir = cls.tmp / 'upstream-off'
        cls.on_dir = cls.tmp / 'upstream-on'
        (cls.off_code, cls.off_log) = _configure(
            cls.off_dir,
            HYPERCINE_BUILD_UPSTREAM='OFF',
            HYPERCINE_BUILD_TESTS='ON',
            HYPERCINE_BUILD_STANDALONE='OFF')
        (cls.on_code, cls.on_log) = _configure(
            cls.on_dir,
            HYPERCINE_BUILD_UPSTREAM='ON',
            HYPERCINE_BUILD_TESTS='ON',
            HYPERCINE_BUILD_STANDALONE='OFF')
        cls.cuda_off_dir = cls.tmp / 'cuda-upstream-off'
        (cls.cuda_off_code, cls.cuda_off_log) = _configure(
            cls.cuda_off_dir,
            HYPERCINE_BUILD_UPSTREAM='OFF',
            HYPERCINE_BUILD_TESTS='ON',
            HYPERCINE_BUILD_STANDALONE='OFF',
            HYPERCINE_ENABLE_CUDA='ON')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_upstream_off_configures(self):
        self.assertEqual(self.off_code, 0,
                         'BUILD_UPSTREAM=OFF must configure:\n' + self.off_log[-4000:])

    def test_upstream_off_emits_no_archive_link_rule(self):
        self.assertEqual(self.off_code, 0, self.off_log[-2000:])
        hits = _archive_references(self.off_dir)
        self.assertEqual(
            hits, [],
            'generated build tree still links the frozen archive without the '
            'SDK built:\n' + '\n'.join(hits))

    def test_wavelet_wrapper_matches_sdk_availability(self):
        # A static archive can hide an unresolved SDK dependency until a
        # consumer calls the wrapper. Check every generated configuration.
        for directory, enabled in ((self.off_dir, False), (self.on_dir, True)):
            reply, configs = _codemodel(directory)
            self.assertTrue(configs)
            self.assertEqual('wavelet_sdk_off' in _registered_tests(directory), not enabled)
            for config in configs:
                targets = [t for t in config['targets'] if t['name'] == 'hypercine_wavelet']
                self.assertEqual(len(targets), 1)
                target = json.loads((reply / targets[0]['jsonFile']).read_text())
                # HEADER_FILE_ONLY entries also appear in the source list.
                sources = [Path(s['path']).as_posix() for s in target['sources']
                           if 'compileGroupIndex' in s]
                self.assertEqual(sources.count('src/cpu/upstream_wrapper.cpp'), int(enabled))
                self.assertEqual(sources.count('src/cpu/upstream_stub.cpp'), int(not enabled))

    def test_upstream_off_reports_the_omission(self):
        self.assertIn('HYPERCINE_BUILD_UPSTREAM=OFF', self.off_log)
        for target in SDK_BACKED_TARGETS:
            self.assertIn(target, self.off_log,
                          'omitted target {} is not named at configure time'.format(target))
        self.assertNotIn('HYPERCINE_BUILD_UPSTREAM=OFF',
                         self.on_log,
                         'default configure must not report an omission')

    def test_upstream_off_keeps_the_sdk_free_subset(self):
        self.assertEqual(self.off_code, 0, self.off_log[-2000:])
        registered = _registered_tests(self.off_dir)
        for name in SDK_FREE_TESTS:
            self.assertIn(name, registered,
                          '{} must stay registered with BUILD_UPSTREAM=OFF'.format(name))
        for name in SDK_BACKED_TESTS:
            self.assertNotIn(name, registered,
                             '{} cannot be registered without the SDK'.format(name))
        self.assertFalse(_tool_is_built(self.off_dir, SDK_BACKED_TOOL),
                         '{} must not have a build rule without the SDK'.format(
                             SDK_BACKED_TOOL))

    def test_upstream_on_negative_control(self):
        """The guard must not be vacuous: SDK ON registers the same targets."""
        self.assertEqual(self.on_code, 0, self.on_log[-4000:])
        registered = _registered_tests(self.on_dir)
        for name in SDK_BACKED_TESTS + SDK_FREE_TESTS:
            self.assertIn(name, registered,
                          '{} disappeared from the default configure'.format(name))
        self.assertTrue(_tool_is_built(self.on_dir, SDK_BACKED_TOOL),
                        '{} lost its build rule in the default configure'.format(
                            SDK_BACKED_TOOL))

    def test_cuda_upstream_off_fails_at_configure(self):
        self.assertNotEqual(
            self.cuda_off_code, 0,
            'CUDA with BUILD_UPSTREAM=OFF must not reach SDK-symbol link errors')
        self.assertIn(
            'CUDA requires HYPERCINE_BUILD_UPSTREAM=ON', self.cuda_off_log)


if __name__ == '__main__':
    unittest.main(verbosity=2)
