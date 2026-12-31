#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.

"""Regression coverage for the Windows SDK-oracle log replay filter."""
import base64
import errno
import hashlib
import importlib.util
import inspect
import json
import os
import subprocess
import struct
import sys
import tempfile
import time
import tracemalloc
import types
from unittest.mock import patch
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location(
    "compare_sdk_oracle", Path(__file__).resolve().parent / "compare_sdk_oracle.py")
compare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compare)

from tools import process_identity
from tools.process_identity import observe_process_exit


class ObservationFilter(unittest.TestCase):
    def test_retired_pass_marker_is_not_required(self):
        self.assertFalse(compare.is_observation_line(
            "SDK decode PASS: all three standalone packets"))

    def test_summary_line_is_recorded(self):
        self.assertTrue(compare.is_observation_line(
            "standalone_sdk_decode_3_packets quality_measured=1 "
            "quality_meets_threshold=1 distinctOutputsMax=1 "
            "BLOCKED_ORACLE_NOT_QUALIFIED exit=77"))

    def test_per_pattern_lines_are_recorded(self):
        self.assertTrue(compare.is_observation_line(
            "flat distinctYU64=1 distinctBGRA=1"))
        self.assertTrue(compare.is_observation_line(
            "invalid zero header PrepareToDecode status=1"))

    def test_strict_failure_lines_are_recorded(self):
        self.assertTrue(compare.is_observation_line(
            "gradient STRICT_FAILURE Cannot open fixture"))
        self.assertTrue(compare.is_observation_line(
            "Oracle harness error: boom"))

    def test_unrelated_lines_are_ignored(self):
        self.assertFalse(compare.is_observation_line("100% tests passed"))


class OracleFailClosed(unittest.TestCase):
    def test_full_bounded_inventory(self):
        lines = []
        for name in sorted(compare.ORACLE_NAMES):
            raw = b'cfhd' if name == 'control.cfhd' else bytes(65536)
            lines.extend(['ORACLE_DATA_BEGIN %s %d' % (name, len(raw)),
                          'ORACLE_DATA ' + base64.b64encode(raw).decode('ascii'),
                          'ORACLE_DATA_END ' + name])
        data = compare.extract_log(lines)
        self.assertEqual(set(data), compare.ORACLE_NAMES)

    def test_external_decoded_control_read_is_bounded_and_exact(self):
        # The child decoder can produce an oversized file even if ffprobe
        # previously reported 128x128. The reader must never use read_bytes().
        self.assertIn('read_bounded_decoded(decoded)', inspect.getsource(compare.main))

        class GuardedOutput:
            def __init__(self, length):
                self.length = length
                self.requested = []

            def open(self, mode):
                if mode != 'rb':
                    raise AssertionError('expected binary read')
                return self

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size=-1):
                self.requested.append(size)
                if size != 65537:
                    raise AssertionError('unbounded FFmpeg output read')
                return bytes(min(size, self.length))

        for size in (0, 65535, 65536, 65537, 65538):
            with self.subTest(size=size):
                output = GuardedOutput(size)
                if size == 65536:
                    self.assertEqual(len(compare.read_bounded_decoded(output)), 65536)
                else:
                    with self.assertRaisesRegex(ValueError, 'invalid decoded control size'):
                        compare.read_bounded_decoded(output)
                self.assertEqual(output.requested, [65537])

    def test_unsafe_filename_and_incomplete_log_are_rejected(self):
        for name in ('../escape', '/tmp/escape', 'foreign.sdk-p10'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                compare.extract_log(['ORACLE_DATA_BEGIN %s 4' % name])
        with self.assertRaises(ValueError):
            compare.extract_log(['ORACLE_DATA_BEGIN control.cfhd 4',
                                 'ORACLE_DATA ZGF0YQ==', 'ORACLE_DATA_END control.cfhd'])

    def test_duplicate_and_oversize_refusals(self):
        with self.assertRaises(ValueError):
            compare.extract_log(['ORACLE_DATA_BEGIN control.cfhd 16777217'])
        with self.assertRaises(ValueError):
            compare.extract_log(['ORACLE_DATA_END control.cfhd'])

    def test_invalid_p10_identical_pixels_are_not_perfect_metrics(self):
        bad = struct.pack('<32768H', *([1024] * 32768))
        with self.assertRaises(ValueError):
            compare.p10_metrics(bad, bad)

    def test_main_never_writes_untrusted_log_name(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log = root / 'oracle.log'
            log.write_text('ORACLE_DATA_BEGIN ../escape 4\n', encoding='utf-8')
            output = root / 'output'
            argv = ['compare_sdk_oracle.py', '--log', str(log), '--run-url',
                    'https://example.invalid/run', '--ffmpeg', 'unused',
                    '--ffprobe', 'unused', '--output', str(output)]
            with patch.object(sys, 'argv', argv), self.assertRaises(ValueError):
                compare.main()
            self.assertFalse((root / 'escape').exists())
            self.assertFalse(any(output.iterdir()))


    def test_all_output_destinations_checked_before_extraction(self):
        # A valid oracle inventory must not clobber an unrelated earlier comparison.
        lines = []
        for name in sorted(compare.ORACLE_NAMES):
            raw = b'cfhd' if name == 'control.cfhd' else bytes(65536)
            lines.extend(['ORACLE_DATA_BEGIN %s %d' % (name, len(raw)),
                          'ORACLE_DATA ' + base64.b64encode(raw).decode('ascii'),
                          'ORACLE_DATA_END ' + name])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log = root / 'oracle.log'
            log.write_text(chr(10).join(lines) + chr(10), encoding='utf-8')
            output = root / 'output'
            output.mkdir()
            sentinel = output / 'comparison.json'
            sentinel.write_bytes(b'prior-independent-evidence')
            argv = ['compare_sdk_oracle.py', '--log', str(log), '--run-url',
                    'https://example.invalid/run', '--ffmpeg', 'must-not-run',
                    '--ffprobe', 'must-not-run', '--output', str(output)]
            with patch.object(sys, 'argv', argv), self.assertRaises(ValueError):
                compare.main()
            self.assertEqual(sentinel.read_bytes(), b'prior-independent-evidence')
            self.assertEqual(sorted(p.name for p in output.iterdir()), ['comparison.json'])

    def test_exclusive_evidence_write_does_not_clobber(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            occupied = root / 'comparison.json'
            occupied.write_bytes(b'previous-evidence')
            with self.assertRaises(FileExistsError):
                compare.write_exclusive(occupied, b'corrupt')
            self.assertEqual(occupied.read_bytes(), b'previous-evidence')
            outside = root / 'outside'
            outside.write_bytes(b'protected')
            alias = root / 'alias'
            try:
                alias.symlink_to(outside)
            except (OSError, NotImplementedError):
                return  # Windows without symlink privilege still exercises O_EXCL above.
            with self.assertRaises(OSError):
                compare.write_exclusive(alias, b'corrupt')
            self.assertEqual(outside.read_bytes(), b'protected')


    def test_windows_fixtures_cannot_be_mutated_by_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixtures = root / 'retained-sdk-input'
            fixtures.mkdir()
            for output in (fixtures, fixtures / 'accidental-report'):
                argv = ['compare_sdk_oracle.py', '--windows-fixtures', str(fixtures),
                        '--ffmpeg', 'must-not-run', '--ffprobe', 'must-not-run',
                        '--output', str(output)]
                with self.subTest(output=output), patch.object(sys, 'argv', argv):
                    with self.assertRaises(ValueError):
                        compare.main()
                self.assertFalse((fixtures / 'accidental-report').exists())


    def test_extreme_decimal_length_is_rejected_before_conversion(self):
        # Length bound is checked before int(), also on Python 3.9 without its
        # newer built-in maximum-digit conversion limit.
        with self.assertRaisesRegex(ValueError, 'invalid oracle length'):
            compare.extract_log(['ORACLE_DATA_BEGIN control.cfhd ' + '9' * 10000])

    def test_retained_fixture_manifest_rejects_bad_entries_before_binary_read(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixtures = root / 'retained'
            fixtures.mkdir()
            output = root / 'output'
            for label, first_name, bad_value in (
                ('unhashable', 'control.cfhd', []),
                ('oversized_packet', 'control.cfhd', 16 * 1024 * 1024 + 1),
                ('invalid_pixel_storage', 'flat.sdk-p10', 64),
            ):
                names = [first_name] + sorted(compare.ORACLE_NAMES - {first_name})
                records = [{'file': name, 'bytes': 65536, 'sha256': '0' * 64}
                           for name in names]
                records[0]['file' if label == 'unhashable' else 'bytes'] = bad_value
                manifest = {'files': records, 'run_url': 'https://example.invalid/run',
                            'log_sha256': '0' * 64}
                (fixtures / 'manifest.json').write_text(json.dumps(manifest))
                argv = ['compare_sdk_oracle.py', '--windows-fixtures', str(fixtures),
                        '--ffmpeg', 'must-not-run', '--ffprobe', 'must-not-run',
                        '--output', str(output)]
                with self.subTest(label=label), patch.object(sys, 'argv', argv), \
                     patch.object(Path, 'read_bytes', side_effect=AssertionError('unbounded read')):
                    with self.assertRaisesRegex(ValueError, 'invalid or duplicate fixture name'
                                               if label == 'unhashable' else
                                               'invalid fixture byte count'):
                        compare.main()
                self.assertFalse(any(output.iterdir()))

    def test_oversized_oracle_log_refuses_before_payload_read(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log = root / 'huge.log'
            with log.open('wb') as target:
                target.truncate(64 * 1024 * 1024 + 1)
            output = root / 'output'
            argv = ['compare_sdk_oracle.py', '--log', str(log), '--run-url',
                    'https://example.invalid/run', '--ffmpeg', 'must-not-run',
                    '--ffprobe', 'must-not-run', '--output', str(output)]
            with patch.object(sys, 'argv', argv), \
                 patch.object(Path, 'read_bytes', side_effect=AssertionError('unbounded read')):
                with self.assertRaisesRegex(ValueError, 'oracle log exceeds size limit'):
                    compare.main()
            self.assertFalse(any(output.iterdir()))


    def test_retained_fixture_reads_are_io_bounded(self):
        # stat() alone cannot protect a read if a producer grows its file.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixtures = root / 'retained'
            fixtures.mkdir()
            name = 'flat.sdk-p10'
            first_file = fixtures / name
            first_file.write_bytes(bytes(65536))
            manifest_path = fixtures / 'manifest.json'
            manifest_path.write_text(json.dumps({
                'files': [{'file': item, 'bytes': 65536, 'sha256': '0' * 64}
                          for item in [name] + sorted(compare.ORACLE_NAMES - {name})],
                'run_url': 'https://github.com/louis-0hrs/HyperCine/actions/runs/1',
                'log_sha256': '0' * 64,
            }))
            real_open = Path.open
            seen = {}

            class BoundedReader:
                def __init__(self, stream, subject):
                    self.stream, self.subject = stream, subject

                def __enter__(self):
                    self.stream.__enter__()
                    return self

                def __exit__(self, *exc):
                    return self.stream.__exit__(*exc)

                def read(self, size=-1):
                    seen[self.subject.name] = size
                    # An unbounded read() would violate this contract.
                    expected = 64 * 1024 + 1 if self.subject == manifest_path else 65536 + 1
                    if size != expected:
                        raise AssertionError('oracle input read is not bounded')
                    return self.stream.read(size)

            def intercept_open(subject, *args, **kwargs):
                stream = real_open(subject, *args, **kwargs)
                # Replay resolves the retained root before reading packets.
                # Windows temporary roots may have alternate physical spellings.
                # Match the actual resolved fixture, not the original path text.
                if (args and args[0] == 'rb' and
                        subject.resolve() in (manifest_path.resolve(), first_file.resolve())):
                    return BoundedReader(stream, subject)
                return stream

            argv = ['compare_sdk_oracle.py', '--windows-fixtures', str(fixtures),
                    '--ffmpeg', 'unused', '--ffprobe', 'unused',
                    '--output', str(root / 'output')]
            with patch.object(sys, 'argv', argv), \
                 patch.object(Path, 'open', autospec=True, side_effect=intercept_open):
                with self.assertRaisesRegex(ValueError, 'fixture length or digest mismatch'):
                    compare.main()
            self.assertEqual(seen, {'manifest.json': 64 * 1024 + 1,
                                    name: 65536 + 1})

    def test_log_digest_binds_exact_parsed_bytes_even_if_file_changes(self):
        # A producer can rewrite the log immediately after the bounded read.
        original = b'status=1\nORACLE_DATA_BEGIN control.cfhd 4\n'
        changed = b'status=0\nORACLE_DATA_BEGIN control.cfhd 5\n'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'sdk-oracle.log'
            path.write_bytes(original)
            real_open = Path.open
            sizes = []

            class MutatingReader:
                def __init__(self, stream):
                    self.stream = stream

                def __enter__(self):
                    self.stream.__enter__()
                    return self

                def __exit__(self, *exc):
                    # Close before rewriting: Windows may deny an in-place
                    # overwrite while the input handle remains open.
                    result = self.stream.__exit__(*exc)
                    path.write_bytes(changed)
                    return result

                def read(self, size=-1):
                    sizes.append(size)
                    return self.stream.read(size)

            def intercept_open(subject, *args, **kwargs):
                stream = real_open(subject, *args, **kwargs)
                if subject == path and args and args[0] == 'rb':
                    return MutatingReader(stream)
                return stream

            with patch.object(Path, 'open', autospec=True, side_effect=intercept_open), \
                 patch.object(Path, 'read_bytes',
                              side_effect=AssertionError('unbounded log read')):
                digest, lines = compare.read_bounded_log(path)
            self.assertEqual(sizes, [64 * 1024 * 1024 + 1])
            self.assertEqual(digest, hashlib.sha256(original).hexdigest())
            self.assertEqual(lines, original.decode('utf-8').splitlines())
            self.assertEqual(path.read_bytes(), changed)


class OraclePublicationPrivacy(unittest.TestCase):
    def test_public_run_url_requires_canonical_credential_free_github_link(self):
        good = 'https://github.com/louis-0hrs/HyperCine/actions/runs/38627689864'
        self.assertEqual(compare.validated_run_url(good), good)
        for bad in (None, 100, '', '/private/host/path',
                    'https://user:token@github.com/louis-0hrs/HyperCine/actions/runs/1',
                    good + '?access_token=dummy',
                    good + '#PRIVATE_DO_NOT_PUBLISH',
                    'https://internal.example/actions/runs/123',
                    'https://github.com/louis-0hrs/HyperCine/actions/runs/not-a-number'):
            with self.subTest(bad=type(bad).__name__), self.assertRaisesRegex(
                    ValueError, 'invalid public oracle run URL'):
                compare.validated_run_url(bad)

    def test_ffmpeg_version_receipt_never_copies_vendor_banner_or_paths(self):
        for line, expected in (
            ('ffmpeg version n8.0 Copyright /private/SDK_PATH PRIVATE_TOKEN',
             'ffmpeg version n8.0'),
            ('ffmpeg version 7.0.2-essentials_build built with INTERNAL_PATH',
             'ffmpeg version 7.0.2-essentials_build'),
            ('ffmpeg version N-118228-g1234abcd local:/sensitive',
             'ffmpeg version N-118228-g1234abcd'),
            ('ffmpeg version 7.1.5-0+deb13u1 Copyright /private/VENDOR_PATH',
             'ffmpeg version 7.1.5-0+deb13u1'),
        ):
            with self.subTest(line=line.split()[2]):
                self.assertEqual(compare.validated_ffmpeg_version(line), expected)
        for invalid in ('ffmpeg version PRIVATE_CREDENTIAL',
                        'ffmpeg version 8.0/PRIVATE_PATH',
                        'ffmpeg version 7.1.5-0+deb13u1/PRIVATE_PATH',
                        'external-version', ''):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                compare.validated_ffmpeg_version(invalid)

    def test_unrecognized_cli_arguments_are_not_echoed(self):
        cmd = [sys.executable, '-B', str(Path(compare.__file__)),
               '--log', 'unused', '--run-url',
               'https://github.com/louis-0hrs/HyperCine/actions/runs/1',
               '--ffmpeg', 'unused', '--ffprobe', 'unused',
               '--output', 'unused',
               '--unrecognized', 'PRIVATE_CREDENTIAL_DO_NOT_PUBLISH']
        proc = subprocess.run(cmd, capture_output=True, text=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(proc.stderr.strip(),
                         'FAIL: SDK oracle replay rejected or unavailable')
        self.assertNotIn('PRIVATE_CREDENTIAL_DO_NOT_PUBLISH',
                         proc.stdout + proc.stderr)
        self.assertNotIn('Traceback', proc.stderr)

    def test_observation_receipt_never_echoes_raw_log_content(self):
        line = ('2026-11-11T12:00Z status=1 '
                '/private/PRIVATE_SOURCE_PATH ACCESS_KEY_DO_NOT_PUBLISH')
        receipt = compare.observation_receipt(line)
        self.assertEqual(set(receipt), {'marker', 'line_sha256'})
        self.assertEqual(receipt['marker'], 'status=')
        self.assertEqual(receipt['line_sha256'],
                         hashlib.sha256(line.encode('utf-8')).hexdigest())
        self.assertNotIn('PRIVATE_SOURCE_PATH', json.dumps(receipt))
        self.assertNotIn('ACCESS_KEY_DO_NOT_PUBLISH', json.dumps(receipt))

    def test_cli_error_does_not_publish_private_path_or_traceback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log = root / 'PRIVATE_SDK_LOG_DO_NOT_PUBLISH.txt'
            log.write_text('Oracle harness error: /private/HOST_SECRET_PATH\n',
                           encoding='utf-8')
            cmd = [sys.executable, '-B', str(Path(compare.__file__)),
                   '--log', str(log), '--run-url', 'https://example.invalid/run',
                   '--ffmpeg', 'not-executed', '--ffprobe', 'not-executed',
                   '--output', str(root / 'output')]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(proc.stderr.strip(),
                             'FAIL: SDK oracle replay rejected or unavailable')
            self.assertNotIn('Traceback', proc.stderr)
            self.assertNotIn('PRIVATE_SDK_LOG_DO_NOT_PUBLISH',
                             proc.stdout + proc.stderr)
            self.assertNotIn('HOST_SECRET_PATH', proc.stdout + proc.stderr)

    def test_excessive_observations_fail_before_receipts_written(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log = root / 'oracle.log'
            log.write_text('status=1\n' * 4097, encoding='utf-8')
            output = root / 'output'
            argv = ['compare_sdk_oracle.py', '--log', str(log),
                    '--run-url', 'https://example.invalid/run',
                    '--ffmpeg', 'not-executed', '--ffprobe', 'not-executed',
                    '--output', str(output)]
            with patch.object(sys, 'argv', argv), self.assertRaisesRegex(
                    ValueError, 'too many oracle observations'):
                compare.main()
            self.assertEqual(list(output.iterdir()), [])



class LinuxProcfs:
    """Controlled procfs, clock and sleep for the real observer's Linux arm.

    ``observe_process_exit`` selects its arm from ``sys.platform`` and reads
    process records and the boot token through the module's ``Path``. Patching
    those names with this object drives the real observer from a scripted
    table: a record is a string, an exception to raise, or a callable of the
    current clock returning either.
    """

    BOOT_ID = '/proc/sys/kernel/random/boot_id'
    BOOT = 'abcd1234'
    BOOT_TEXT = 'abcd1234-0000-4000-8000-000000000000\n'

    def __init__(self, now):
        self.now = now
        self.records = {self.BOOT_ID: self.BOOT_TEXT}
        self.reads = []
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds

    def record(self, path, value):
        self.records[path] = value

    def read(self, path):
        self.reads.append((self.now, path))
        value = self.records.get(path, FileNotFoundError(path))
        if callable(value):
            value = value(self)
        if isinstance(value, BaseException):
            raise value
        return value

    def __enter__(self):
        procfs = self

        class FakePath:
            def __init__(self, value):
                self.value = value

            def __truediv__(self, part):
                return FakePath(self.value.rstrip('/') + '/' + str(part))

            def is_dir(self):
                return self.value == '/proc/self'

            def read_text(self, encoding=None, errors=None):
                return procfs.read(self.value)

        self._patch = patch.multiple(
            process_identity, Path=FakePath,
            sys=types.SimpleNamespace(platform='linux'), time=self)
        self._patch.__enter__()
        return self

    def __exit__(self, *exc):
        return self._patch.__exit__(*exc)

    @staticmethod
    def stat(pid, state, ticks=54321):
        """A complete /proc/<pid>/stat record naming one instance."""
        fields = [state] + ['0'] * 18 + [str(ticks)] + ['0'] * 3
        return '%d (oracle-child.py) %s\n' % (pid, ' '.join(fields))


class SharedOracleSupervisor(unittest.TestCase):
    """#379 clean forward-port: real synthetic children, no second process manager."""

    def child(self, root, code, name='synthetic-oracle.py'):
        path = Path(root) / name
        path.write_text(code, encoding='utf-8')
        return [sys.executable, '-I', '-B', str(path)]

    def test_adapter_uses_approved_supervisor_and_bounded_discard(self):
        with patch.object(compare.compat_process, 'run_bounded', return_value=b'') as shared:
            self.assertEqual(compare.run_bounded(['synthetic'], 30, None), b'')
            shared.assert_called_once_with(
                ['synthetic'], timeout=30, stdout_limit=65536, discard_stdout=True)
        with patch.object(compare.compat_process, 'run_bounded', return_value=b'x') as shared:
            self.assertEqual(compare.run_bounded(['synthetic'], 60, 128), b'x')
            shared.assert_called_once_with(
                ['synthetic'], timeout=60, stdout_limit=128, discard_stdout=False)

    def test_invalid_limits_rejected_without_launch(self):
        with patch.object(compare.compat_process, 'run_bounded') as shared:
            for timeout, limit in ((0, 1), (121, 1), (float('nan'), 1),
                                   (True, 1), ('20', 1), (30, 0), (30, -1),
                                   (30, 65537), (30, 1.0), (30, True)):
                with self.subTest(timeout=timeout, limit=limit), self.assertRaisesRegex(
                        ValueError, 'invalid external tool budget'):
                    compare.run_bounded(['synthetic'], timeout, limit)
            shared.assert_not_called()

    def test_tool_error_or_containment_uncertainty_cannot_become_success(self):
        for error, expected in (
                (compare.compat_process.ToolFailure('private/argument'),
                 'external tool rejected'),
                (compare.compat_process.ToolFailure('private/argument', cleanup_failed=True),
                 'external tool cleanup or containment unconfirmed'),
                (compare.compat_process.ToolFailure('private/argument', containment_unconfirmed=True),
                 'external tool cleanup or containment unconfirmed')):
            with self.subTest(expected=expected), patch.object(
                    compare.compat_process, 'run_bounded', side_effect=error):
                with self.assertRaisesRegex(ValueError, expected) as caught:
                    compare.run_bounded(['private/argument'], 30, 128)
                self.assertNotIn('private/argument', str(caught.exception))

    def test_real_stdout_capture_exact_limit_and_overflow(self):
        with tempfile.TemporaryDirectory() as directory:
            exact = self.child(directory, 'import sys\nsys.stdout.buffer.write(b"A"*4096)\n')
            self.assertEqual(compare.run_bounded(exact, 20, 4096), b'A' * 4096)
            over = self.child(directory, 'import sys\nsys.stdout.buffer.write(b"A"*4097)\n',
                              'overflow.py')
            with self.assertRaisesRegex(ValueError, 'external tool rejected'):
                compare.run_bounded(over, 20, 4096)

    def test_real_stdout_discard_drains_large_output_without_capture(self):
        with tempfile.TemporaryDirectory() as directory:
            talker = self.child(directory,
                                'import sys\nsys.stdout.buffer.write(b"x"*(4*1024*1024))\n')
            self.assertEqual(compare.run_bounded(talker, 25, None), b'')

    def test_large_stdout_discard_keeps_retained_memory_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            talker = self.child(directory,
                                'import sys\nsys.stdout.buffer.write(b"x"*(8*1024*1024))\n')
            tracemalloc.start()
            try:
                result = compare.run_bounded(talker, 25, None)
                retained_bytes, peak_bytes = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
            self.assertEqual(result, b'')
            # 8 MiB of child output must not stay in this process: a capturing
            # path would retain the full payload well above this bound.
            self.assertLess(peak_bytes, 1024 * 1024)
            self.assertLess(retained_bytes, 1024 * 1024)

    def test_real_nonzero_and_missing_child_fail_without_path(self):
        with tempfile.TemporaryDirectory() as directory:
            failing = self.child(directory,
                'import sys\nprint("PRIVATE_TOKEN /private/thing")\nsys.exit(7)\n')
            for argv in (failing, [str(Path(directory)/'MISSING_PRIVATE_TOKEN')]):
                with self.subTest(argv=argv[0]), self.assertRaises(ValueError) as caught:
                    compare.run_bounded(argv, 20, 4096)
                self.assertNotIn('PRIVATE_TOKEN', str(caught.exception))
                self.assertNotIn(directory, str(caught.exception))

    def test_real_timeout_is_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            hanging = self.child(directory, 'import time\ntime.sleep(20)\n')
            with self.assertRaisesRegex(ValueError, 'external tool rejected'):
                compare.run_bounded(hanging, 1.0, 1024)

    @staticmethod
    def heartbeat(path):
        """Count beats from file size; the live counter is never opened."""
        try:
            return path.stat().st_size
        except FileNotFoundError:
            return 0

    def wait_for_file(self, path, timeout=10.0):
        """Bounded wait for a fixture-owned marker; no process is probed."""
        deadline = time.monotonic() + timeout
        while not path.is_file() and time.monotonic() < deadline:
            time.sleep(0.01)
        return path.is_file()

    CONTAINMENT_GRACE = 2.0

    @staticmethod
    def report_instance(identity):
        """Child-side source publishing its own PID and process-instance token.

        The child reads the observer's own ``instance_token`` definition by
        path, so both sides agree on the token format without loading the
        test module in the isolated child.
        """
        return (
            'import importlib.util, os\n'
            + 'spec = importlib.util.spec_from_file_location('
            + "'_process_identity', "
            + repr(str(Path(process_identity.__file__).resolve())) + ')\n'
            + 'module = importlib.util.module_from_spec(spec)\n'
            + 'spec.loader.exec_module(module)\n'
            + 'token = module.instance_token(os.getpid())\n'
            + 'identity = Path(' + repr(str(identity)) + ')\n'
            + 'pending = Path(str(identity) + ".tmp")\n'
            + 'pending.write_text(str(os.getpid()) + "\\n" + token + "\\n",'
            + ' encoding="utf-8")\n'
            + 'os.replace(pending, identity)\n'
        )

    def reported_identity(self, path):
        """Read the descendant's own PID and process-instance token."""
        self.assertTrue(self.wait_for_file(path),
                        'grandchild never reported its process instance')
        lines = Path(path).read_text(encoding='utf-8').splitlines()
        self.assertEqual(len(lines), 2, 'grandchild identity report is incomplete')
        self.assertTrue(lines[0].isdigit() and int(lines[0]) > 0,
                        'grandchild identity report names no PID')
        self.assertTrue(lines[1] and not any(ch.isspace() for ch in lines[1]),
                        'grandchild identity report names no instance token')
        return int(lines[0]), lines[1]

    def instance_exited_within(self, identity, refused_at, *,
                               grace=None, now=time.monotonic,
                               observe=observe_process_exit):
        """Whether the reported descendant instance exited inside the grace.

        The deadline is anchored at the refusal and never moved by a later
        sample or by a quiet heartbeat counter. The observer reads the process
        instance itself (PID plus its self-reported identity token), so a
        recycled PID names the started child's exit while a still-running
        instance is never read as gone. A window already expired when the
        observation starts is not an exit, and an observation that completes
        only after the original cutoff is checked against that cutoff once
        more: a late verdict is not proof of an exit inside the grace.
        """
        if grace is None:
            grace = self.CONTAINMENT_GRACE
        cutoff = refused_at + grace
        remaining = cutoff - now()
        if remaining <= 0:
            return False
        if not observe(identity[0], remaining, identity=identity[1]):
            return False
        return now() <= cutoff

    def assert_contained(self, identity, refused_at, **options):
        """The containment decision the positive observation arm uses."""
        if not self.instance_exited_within(identity, refused_at, **options):
            self.fail('grandchild survived')

    def descendant_pipe_case(self, root, delay=0.0, stop_grace=0.0):
        """An ended parent whose grandchild inherits its captured stdout pipe.

        The readiness marker proves the grandchild started and held the pipe
        before the parent printed valid-prefix JSON. The child reports its own
        PID and process-instance token before that marker, so fixture cleanup
        can await an owned exit instead of reading a quiet heartbeat while the
        child has not started beating. The child also polls the stop file
        during its initial delay and writes an explicit completion
        acknowledgement in its finally block.
        """
        ready = Path(root) / 'descendant-started'
        beats = Path(root) / 'descendant-heartbeat'
        stop = Path(root) / 'descendant-stop'
        escaped = Path(root) / 'descendant-escaped'
        done = Path(root) / 'descendant-done'
        identity = Path(root) / 'descendant-identity'
        descendant = self.child(root,
            'from pathlib import Path\nimport time\n'
            + self.report_instance(identity)
            + 'beats = Path(' + repr(str(beats)) + ')\n'
            + 'stop = Path(' + repr(str(stop)) + ')\n'
            + 'escaped = Path(' + repr(str(escaped)) + ')\n'
            + 'done = Path(' + repr(str(done)) + ')\n'
            + 'handle = None\n'
            + 'try:\n'
            + '    beats.write_bytes(b".")\n'
            + '    Path(' + repr(str(ready)) + ').write_text("started")\n'
            + '    wake = time.monotonic() + ' + repr(delay) + '\n'
            + '    while time.monotonic() < wake and not stop.exists():\n'
            + '        time.sleep(0.01)\n'
            + '    if not stop.exists():\n'
            + '        escaped.write_text("escaped")\n'
            + '        handle = open(beats, "ab", buffering=0)\n'
            + '        deadline = time.monotonic() + 20\n'
            + '        while time.monotonic() < deadline and not stop.exists():\n'
            + '            handle.write(b".")\n'
            + '            time.sleep(0.05)\n'
            + '    if stop.exists():\n'
            + '        time.sleep(' + repr(stop_grace) + ')\n'
            + 'finally:\n'
            + '    if handle is not None:\n'
            + '        handle.close()\n'
            + '    done.write_text("exited")\n',
            'descendant.py')
        parent = self.child(root,
            'import subprocess,sys,time,pathlib\n'
            + 'subprocess.Popen(' + repr(descendant)
            + ',stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n'
            + 'while not pathlib.Path(' + repr(str(ready))
            + ').is_file(): time.sleep(0.01)\n'
            + 'print(\'{"streams":[{"codec_name":"cfhd"}]}\',flush=True)\n',
            'parent.py')
        return parent, ready, beats, stop, escaped, done, identity

    def stop_descendant(self, stop, done):
        """Stop a deliberately surviving grandchild and await its exit ack.

        The heartbeat only shows whether a beating writer kept advancing. A
        child still inside its pre-heartbeat delay never advances it, and a
        quiet interval cannot distinguish a stopped child from one that never
        started beating. Fixture cleanup publishes STOP and waits for the
        child's own completion acknowledgement, written in its finally block,
        before the temporary directory may be removed.
        """
        stop.write_text('stop', encoding='utf-8')
        if not self.wait_for_file(done):
            self.fail('surviving grandchild never acknowledged stop')

    def cleanup_descendant_case(self, process, stop, done):
        """Stop the owned grandchild before killing and waiting for the parent.

        Waiting for the spawned parent first can time out on an early failure
        before `ready` exists and skip the child's exit acknowledgement. The
        nested finally still kills and waits for the parent if the stop
        acknowledgement fails.
        """
        try:
            self.stop_descendant(stop, done)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=10)

    def legacy_stop_descendant(self, stop, beats):
        """The reviewed-head helper, kept only as the causal control.

        It publishes STOP and returns after one 300 ms interval in which the
        heartbeat did not advance, so it also returns while a child is still
        inside its initial delay and has not started beating yet.
        """
        stop.write_text('stop', encoding='utf-8')
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            before = self.heartbeat(beats)
            time.sleep(0.3)
            if self.heartbeat(beats) == before:
                return
        self.fail('surviving grandchild did not stop')

    def test_ended_parent_with_descendant_pipe_never_yields_partial_json(self):
        """Native runners must reject a valid JSON prefix with missing pipe EOF."""
        with tempfile.TemporaryDirectory() as directory:
            parent, ready, beats, _, _, done, identity = self.descendant_pipe_case(directory)
            with self.assertRaisesRegex(ValueError, 'external tool rejected'):
                compare.run_bounded(parent, 1.0, 65536)
            refused_at = time.monotonic()
            self.assertTrue(ready.is_file(), 'grandchild never entered the held-pipe case')
            self.assertGreaterEqual(self.heartbeat(beats), 1,
                                    'grandchild heartbeat never started')
            self.assert_contained(self.reported_identity(identity), refused_at)
            self.assertFalse(done.is_file(),
                             'terminated grandchild acknowledged a graceful stop')

    def test_containment_decision_is_anchored_at_refusal(self):
        """The positive arm's decision, modelled with a deterministic clock.

        A last beat that lands after refusal and an instance that exits
        inside the grace pass. A live survivor and a survivor that exits only
        after the grace both fail, although the removed settled sampling
        accepted the latter by moving its baseline to 3.3 s. An observation
        started after the deadline is never read as an exit.
        """
        refused_at = 100.0
        identity = (4242, 'linux:boot:7')
        cases = (
            ('late final beat exits inside grace', 0.0, 0.6, True, [2.0]),
            ('live survivor', 0.0, None, False, [2.0]),
            ('survivor exits after grace', 0.0, 3.0, False, [2.0]),
            ('late-started observation keeps refusal anchor', 1.0, 2.5,
             False, [1.0]),
            ('observation starts after deadline', 2.0, 0.1, False, []),
        )
        for name, started_after, exits_after, contained, windows in cases:
            with self.subTest(name):
                seen = []
                def observe(pid, seconds, identity=None):
                    seen.append((pid, seconds, identity))
                    return (exits_after is not None
                            and exits_after <= started_after + seconds)
                def now():
                    return refused_at + started_after
                if contained:
                    self.assert_contained(identity, refused_at, now=now, observe=observe)
                else:
                    with self.assertRaisesRegex(AssertionError, 'grandchild survived'):
                        self.assert_contained(identity, refused_at, now=now, observe=observe)
                self.assertEqual(seen, [(identity[0], seconds, identity[1])
                                        for seconds in windows])

    def test_observation_completing_after_the_cutoff_is_not_contained(self):
        """A verdict that arrives after the cutoff is checked against it again.

        The observation starts inside the grace, but an exit reported only
        after ``refused_at + grace`` is not an exit within it. The witness
        rejects the late verdict even when the observer reports an exit, and
        accepts a completion exactly at the cutoff.
        """
        refused_at = 100.0
        identity = (4242, 'linux:boot:7')
        for completes_at, contained in ((102.0, True), (102.001, False)):
            with self.subTest(completes_at=completes_at):
                clock = [refused_at + 0.011]

                def observe(pid, seconds, identity=None):
                    clock[0] = completes_at
                    return True

                if contained:
                    self.assert_contained(identity, refused_at,
                                          now=lambda: clock[0], observe=observe)
                else:
                    with self.assertRaisesRegex(AssertionError, 'grandchild survived'):
                        self.assert_contained(identity, refused_at,
                                              now=lambda: clock[0], observe=observe)

    def test_fixture_cleanup_awaits_exit_ack_during_initial_delay(self):
        """STOP published before the heartbeat starts must not outlive cleanup.

        The reviewed helper returned after one quiet 300 ms heartbeat
        interval. A child still inside its initial delay has not started
        beating, so that helper returned while the child was alive and the
        temporary directory could be removed under it. The child now polls
        STOP during the delay and acknowledges its exit in its finally block;
        corrected cleanup waits for that acknowledgement.
        """
        with tempfile.TemporaryDirectory() as directory:
            parent, ready, beats, stop, escaped, done, _ = self.descendant_pipe_case(
                directory, delay=10.0, stop_grace=3.0)
            process = subprocess.Popen(parent, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL)
            try:
                self.assertTrue(self.wait_for_file(ready), 'child never started')
                self.assertEqual(self.heartbeat(beats), 1,
                                 'heartbeat advanced before the initial delay ended')
                started = time.monotonic()
                self.legacy_stop_descendant(stop, beats)
                self.assertLess(time.monotonic() - started, 1.0)
                # The old helper returned while the child was still alive: it
                # had not acknowledged its exit and never wrote its escape.
                self.assertFalse(done.is_file(),
                                 'legacy helper waited for the child to exit')
                self.assertFalse(escaped.is_file(), 'child escaped instead of stopping')
                corrected = time.monotonic()
                self.stop_descendant(stop, done)
                self.assertGreaterEqual(time.monotonic() - corrected, 1.0,
                                        'corrected cleanup did not await the child exit')
                self.assertTrue(done.is_file(), 'cleanup returned without an acknowledgement')
                self.assertFalse(escaped.is_file(), 'child escaped instead of stopping')
            finally:
                try:
                    self.stop_descendant(stop, done)
                finally:
                    if process.poll() is None:
                        process.kill()
                    process.wait(timeout=10)

    def test_unscheduled_grandchild_is_still_witnessed_after_cleanup(self):
        """Absence of one delayed marker is not evidence that a child died.

        Descendant containment is omitted in a disposable copy of the actual
        runner, exactly as in the merged positive control, so the grandchild
        survives. This child is not scheduled inside the refusal-anchored
        grace, so the legacy one-shot marker is absent for it as well and
        that shape reports PASS. The positive arm's decision, observing the
        same process-instance witness, must reject the survivor while it is
        still alive past the grace.
        """
        source = Path(compare.compat_process.__file__).read_text(encoding='utf-8')
        old, new = (('limits.Basic.Flags = 0x2000', 'limits.Basic.Flags = 0')
                    if os.name == 'nt' else
                    ('os.killpg(anchor.pid, signal.SIGKILL)',
                     'os.kill(anchor.pid, signal.SIGKILL)'))
        self.assertEqual(source.count(old), 1, 'cleanup mutation target changed')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'compat_process_omission.py'
            path.write_text(source.replace(old, new), encoding='utf-8')
            spec = importlib.util.spec_from_file_location('compat_process_omission', path)
            mutant = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mutant)
            parent, ready, beats, stop, escaped, done, identity = self.descendant_pipe_case(
                directory, delay=4.0)
            try:
                with self.assertRaisesRegex(ValueError, 'tool timeout'):
                    mutant.run_bounded(parent, 1.0, 65536)
                refused_at = time.monotonic()
                self.assertTrue(ready.is_file(), 'grandchild never entered the held-pipe case')
                # The survivor is still inside its delay, so the legacy shape
                # would pass it; the anchored witness must reject it.
                with self.assertRaisesRegex(AssertionError, 'grandchild survived'):
                    self.assert_contained(self.reported_identity(identity), refused_at)
                self.assertFalse(escaped.exists(),
                                 'the legacy shape would pass this survivor')
                deadline = time.monotonic() + 10
                while self.heartbeat(beats) < 2 and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertGreaterEqual(self.heartbeat(beats), 2,
                                        'delayed survivor writer never became active')
                self.assertTrue(escaped.is_file(), 'survivor writer never escaped')
            finally:
                self.stop_descendant(stop, done)

    def test_one_heartbeat_in_flight_is_not_a_survivor(self):
        """A last beat published after refusal is not a live grandchild.

        The writer reports its own instance, publishes one beat and then
        waits on an explicit release marker. The release is created only
        after the refusal anchor is recorded, so the final beat and the
        process exit are synchronized inside the refusal-anchored grace;
        no sampling interval and no sleep decide the outcome.
        """
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            beats = root / 'descendant-heartbeat'
            ready = root / 'descendant-started'
            release = root / 'descendant-release'
            identity = root / 'descendant-identity'
            writer = self.child(root,
                'from pathlib import Path\nimport time\n'
                + self.report_instance(identity)
                + 'beats = Path(' + repr(str(beats)) + ')\n'
                + 'ready = Path(' + repr(str(ready)) + ')\n'
                + 'release = Path(' + repr(str(release)) + ')\n'
                + 'beats.write_bytes(b".")\n'
                + 'ready.write_text("started")\n'
                + 'while not release.exists():\n'
                + '    time.sleep(0.01)\n'
                + 'with open(beats, "ab", buffering=0) as handle:\n'
                + '    handle.write(b".")\n',
                'in-flight.py')
            process = subprocess.Popen(writer, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL)
            try:
                self.assertTrue(self.wait_for_file(ready), 'in-flight writer never started')
                before = self.heartbeat(beats)
                refused_at = time.monotonic()
                release.write_text('release', encoding='utf-8')
                self.assert_contained(self.reported_identity(identity), refused_at)
                self.assertEqual(self.heartbeat(beats), before + 1,
                                 'the final beat did not land inside the grace')
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=10)

    def test_survivor_exiting_after_grace_is_rejected_with_cleanup(self):
        """A survivor that exits on its own after the grace is still RED.

        The writer reports its own instance and exits only when released.
        It stays alive across the whole refusal-anchored grace, so the
        decision fails at the anchored deadline. The release is written
        afterwards, so the child exits naturally rather than being killed,
        and cleanup sits in finally so a failing assertion cannot leak it.
        """
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ready = root / 'descendant-started'
            release = root / 'descendant-release'
            done = root / 'descendant-done'
            identity = root / 'descendant-identity'
            writer = self.child(root,
                'from pathlib import Path\nimport time\n'
                + self.report_instance(identity)
                + 'ready = Path(' + repr(str(ready)) + ')\n'
                + 'release = Path(' + repr(str(release)) + ')\n'
                + 'done = Path(' + repr(str(done)) + ')\n'
                + 'ready.write_text("started")\n'
                + 'while not release.exists():\n'
                + '    time.sleep(0.01)\n'
                + 'done.write_text("exited")\n',
                'late-survivor.py')
            process = subprocess.Popen(writer, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL)
            try:
                self.assertTrue(self.wait_for_file(ready), 'late survivor never started')
                refused_at = time.monotonic()
                with self.assertRaisesRegex(AssertionError, 'grandchild survived'):
                    self.assert_contained(self.reported_identity(identity), refused_at)
                self.assertIsNone(process.poll(), 'survivor exited before the grace ended')
                release.write_text('release', encoding='utf-8')
                self.assertTrue(self.wait_for_file(done), 'released survivor never exited')
            finally:
                release.write_text('release', encoding='utf-8')
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=10)

    def test_real_observer_requires_a_timely_unambiguous_exit(self):
        """The real procfs observer proves an exit only when it is certain.

        The witness decision and the real ``observe_process_exit`` run
        against a controlled procfs and clock. A missing entry, a valid
        instance replacement and a zombie state are exits observed by the
        original cutoff. Access denial, a malformed or short record, an
        unavailable boot token or invalid start ticks stay unresolved and
        never become proof; an exit first seen after the cutoff - an
        observation started inside the grace but completed late - is not an
        exit within it. A zombie or dead record is accepted only when it is
        complete, names the expected identifier and carries valid start
        ticks; a malformed state, missing PID/command delimiters or a
        non-numeric field before the start time stay unresolved.
        """
        pid = 4242
        identity = (pid, 'linux:%s:%s' % (LinuxProcfs.BOOT, 54321))
        refused_at = 1000.0
        stat = '/proc/%d/stat' % pid
        live = LinuxProcfs.stat(pid, 'S', 54321)
        zombie = LinuxProcfs.stat(pid, 'Z', 54321)
        zombie_replacement = LinuxProcfs.stat(pid, 'Z', 99999)
        replacement = LinuxProcfs.stat(pid, 'S', 99999)
        short = '4242 (oracle-child.py) S 1 2 3 4\n'
        malformed = '4242 (oracle-child.py S 1 2 3 4\n'
        invalid_ticks = '4242 (oracle-child.py) ' + ' '.join(
            ['S'] + ['0'] * 18 + ['noticks'] + ['0'] * 3) + '\n'
        truncated_zombie = '4242 (oracle-child.py) Z\n'
        truncated_dead = '4242 (oracle-child.py) X\n'
        malformed_prefix = 'garbage) ' + ' '.join(
            ['Z'] + ['0'] * 18 + ['54321'] + ['0'] * 3) + '\n'
        other_pid_zombie = LinuxProcfs.stat(9999, 'Z', 54321)
        invalid_zombie_ticks = '4242 (oracle-child.py) ' + ' '.join(
            ['Z'] + ['0'] * 18 + ['noticks'] + ['0'] * 3) + '\n'
        unknown_state = LinuxProcfs.stat(pid, '?', 99999)
        missing_delimiter = zombie.replace('4242 (', '4242(', 1)
        non_numeric_field = '4242 (oracle-child.py) ' + ' '.join(
            ['Z', 'garbage'] + ['0'] * 17 + ['54321'] + ['0'] * 3) + '\n'
        valid_comm = '4242 (oracle child (copy).py) ' + ' '.join(
            ['Z'] + ['0'] * 18 + ['54321'] + ['0'] * 3) + '\n'
        valid_signed = '4242 (oracle-child.py) ' + ' '.join(
            ['Z', '0', '0', '0', '0', '-1', '0', '0', '0', '0', '0',
             '0', '0', '-2', '-3', '-4', '-5', '1', '0', '54321']) + '\n'
        denials = [1]

        def denied_then_zombie(procfs):
            if denials[0]:
                denials[0] -= 1
                return PermissionError(errno.EACCES, 'synthetic access denial')
            return zombie

        def run(name, stat_record, contained, *,
                boot=LinuxProcfs.BOOT_TEXT):
            with self.subTest(name):
                procfs = LinuxProcfs(refused_at + 0.011)
                procfs.record(LinuxProcfs.BOOT_ID, boot)
                procfs.record(stat, stat_record)
                with procfs:
                    if contained:
                        self.assert_contained(identity, refused_at,
                                              now=procfs.monotonic)
                    else:
                        with self.assertRaisesRegex(
                                AssertionError, 'grandchild survived'):
                            self.assert_contained(identity, refused_at,
                                                  now=procfs.monotonic)

        run('missing entry inside the grace', FileNotFoundError(stat), True)
        run('valid instance replacement', replacement, True)
        run('valid zombie replacement', zombie_replacement, True)
        run('zombie state', zombie, True)
        run('access denied then zombie', denied_then_zombie, True)
        run('live survivor', live, False)
        run('exit first seen after the cutoff',
            lambda procfs: (live if procfs.now < refused_at + 2.0
                            else FileNotFoundError(stat)), False)
        run('access denied throughout',
            PermissionError(errno.EACCES, 'synthetic access denial'), False)
        run('malformed record', malformed, False)
        run('short record', short, False)
        run('truncated zombie record', truncated_zombie, False)
        run('truncated dead record', truncated_dead, False)
        run('malformed zombie prefix', malformed_prefix, False)
        run('zombie for another identifier', other_pid_zombie, False)
        run('zombie with invalid start ticks', invalid_zombie_ticks, False)
        run('unknown state with changed ticks', unknown_state, False)
        run('missing PID/command delimiter', missing_delimiter, False)
        run('non-numeric field before start ticks', non_numeric_field, False)
        run('valid command with spaces and parentheses', valid_comm, True)
        run('valid signed fields through start ticks', valid_signed, True)
        run('unavailable boot token', live, False,
            boot=OSError(errno.EIO, 'boot identity unreadable'))
        run('invalid start ticks', invalid_ticks, False)

        # The observer itself, not only the witness around it, rejects a
        # proof that completes after the window it was given and keeps an
        # unreadable record unresolved until the window ends.
        for name, stat_record, window, expected in (
                ('late completion', lambda procfs: (
                    live if procfs.now < refused_at + 2.0
                    else FileNotFoundError(stat)), 1.989, False),
                ('access denied', PermissionError(errno.EACCES, 'denied'),
                 0.1, False),
                ('missing entry', FileNotFoundError(stat), 0.1, True)):
            with self.subTest(observer=name):
                procfs = LinuxProcfs(refused_at + 0.011)
                procfs.record(stat, stat_record)
                with procfs:
                    self.assertEqual(
                        observe_process_exit(pid, window, identity=identity[1]),
                        expected)

        # The inference bug itself: a truncated, malformed-prefix or
        # foreign-identifier zombie/dead record used to satisfy the Z/X arm
        # before structure and identity were checked. The exact observer
        # call with the expected PID and a two-second window must accept a
        # complete zombie or zombie replacement and leave every incomplete
        # or foreign record unresolved until the window ends.
        for name, stat_record, expected in (
                ('complete zombie', zombie, True),
                ('zombie replacement', zombie_replacement, True),
                ('truncated zombie', truncated_zombie, False),
                ('truncated dead', truncated_dead, False),
                ('malformed zombie prefix', malformed_prefix, False),
                ('zombie for another identifier', other_pid_zombie, False),
                ('zombie with invalid start ticks', invalid_zombie_ticks, False),
                ('unknown state with changed ticks', unknown_state, False),
                ('missing PID/command delimiter', missing_delimiter, False),
                ('non-numeric field before start ticks', non_numeric_field, False),
                ('valid command with spaces and parentheses', valid_comm, True),
                ('valid signed fields through start ticks', valid_signed, True)):
            with self.subTest(observer=name):
                procfs = LinuxProcfs(refused_at)
                procfs.record(stat, stat_record)
                with procfs:
                    self.assertEqual(
                        observe_process_exit(pid, 2, identity=identity[1]),
                        expected, name)

    def test_cleanup_before_ready_stops_owned_grandchild(self):
        """Early-failure cleanup stops the child before killing the parent.

        The Windows-only reader test can fail before its readiness marker
        exists, with the spawned parent still waiting for it. Waiting for the
        parent first would time out and skip the child's exit acknowledgement;
        cleanup stops the owned child first and then kills and waits for the
        parent.
        """
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stop = root / 'descendant-stop'
            done = root / 'descendant-done'
            child = self.child(root,
                'from pathlib import Path\nimport time\n'
                + 'stop = Path(' + repr(str(stop)) + ')\n'
                + 'done = Path(' + repr(str(done)) + ')\n'
                + 'deadline = time.monotonic() + 20\n'
                + 'while time.monotonic() < deadline and not stop.exists():\n'
                + '    time.sleep(0.01)\n'
                + 'done.write_text("exited")\n',
                'waiting-descendant.py')
            parent = self.child(root,
                'import subprocess,sys,time,pathlib\n'
                + 'subprocess.Popen(' + repr(child)
                + ',stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n'
                + 'while not pathlib.Path(' + repr(str(root / 'never-ready'))
                + ').is_file(): time.sleep(0.01)\n',
                'waiting-parent.py')
            process = subprocess.Popen(parent, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL)
            try:
                self.assertIsNone(process.poll(), 'parent exited before cleanup')
                self.cleanup_descendant_case(process, stop, done)
                self.assertTrue(done.is_file(), 'child was not acknowledged')
                self.assertIsNotNone(process.poll(), 'spawned parent survived cleanup')
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=10)

    @unittest.skipUnless(os.name == 'nt', 'delete sharing is a Windows file semantic')
    def test_heartbeat_witness_tolerates_a_reader_holding_the_file(self):
        """A reader holding the counter open must not stall the witness.

        The arm's reads and the grandchild's beats share this counter. A
        replace-based counter fails with WinError 5 while any reader holds
        the file open, which stops the witness; the append-based counter
        keeps advancing under the same reader.
        """
        with tempfile.TemporaryDirectory() as directory:
            parent, ready, beats, stop, _, done, _ = self.descendant_pipe_case(directory)
            process = subprocess.Popen(parent, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL)
            try:
                self.assertTrue(self.wait_for_file(ready), 'witness never started')
                started = self.heartbeat(beats)
                with open(beats, 'rb'):
                    time.sleep(1.0)
                self.assertGreaterEqual(self.heartbeat(beats) - started, 5,
                                        'heartbeat stalled while a reader held the file')
            finally:
                self.cleanup_descendant_case(process, stop, done)

    def test_stdout_and_ffprobe_parsers_reject_malformed_data(self):
        self.assertEqual(compare.bounded_stdout_text(b'ffmpeg version 7.1\n'),
                         'ffmpeg version 7.1\n')
        self.assertEqual(compare.parse_probe_stream(
            b'{"streams":[{"codec_name":"cfhd"}]}')['codec_name'], 'cfhd')
        for payload in (b'', b'not json', b'{}', b'{"streams":[]}',
                        b'{"streams":[null]}', b'\xff'):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                compare.parse_probe_stream(payload)

    def test_oracle_source_does_not_fork_a_second_process_manager(self):
        source = inspect.getsource(compare)
        self.assertIn('from tools import compat_process', source)
        self.assertNotIn('subprocess.Popen(', source)
        self.assertNotIn('taskkill', source)
        self.assertNotIn('os.killpg(', source)

if __name__ == '__main__':
    unittest.main()
