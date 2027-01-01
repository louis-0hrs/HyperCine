#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Exercise the FilmScan3 report writer with synthetic private CLI paths."""
from contextlib import redirect_stdout
import io
import json
import os
import hashlib
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import validate_filmscan3 as filmscan3
from validation_support import portable_command


SENTINEL = 'SYNTHETIC_PRIVATE_VALUE'
VALIDATOR = Path(filmscan3.__file__).resolve()


class FilmScan3ReportProvenance(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / SENTINEL
        self.root.mkdir()
        self.report = self.root / 'report.json'
        self.output = self.root / 'output'
        self.probe = self.root / 'probe'
        self.encoder = self.root / 'encoder'
        self.encoder.write_bytes(b'synthetic test binary')
        self.probe.write_bytes(b'synthetic probe binary')
        self.arguments = ['--probe', str(self.probe), f'--encoder={self.encoder}',
                          '--report', str(self.report), '--output-dir', str(self.output)]

    def write_report(self, arguments, compiler, provenance=('a' * 40, False)):
        # Only the comparison, git provenance and optional private inventory
        # are replaced. The production entry point parses argv and serializes
        # its report.
        with patch.object(sys, 'argv', [str(self.root / VALIDATOR.name), *arguments]), \
                patch.dict(os.environ, {'HYPERCINE_TEST_COMPILER': compiler}), \
                patch.object(filmscan3, 'source_provenance', return_value=provenance), \
                patch.object(filmscan3.gate, 'inspect_inventory', return_value={'status': 'PASS'}), \
                patch.object(filmscan3, 'compare_run', return_value={'frames': [], 'status': 'PASS'}) as compare, \
                redirect_stdout(io.StringIO()):
            filmscan3.main()
        encoded = self.report.read_text(encoding='utf-8')
        self.assertNotIn(SENTINEL, encoded)
        result = json.loads(encoded)
        self.assertNotIn('command', result)
        return result, compare.call_args.args

    def test_written_report_uses_only_placeholders_and_canonical_geometry(self):
        cpu_encoder = self.root / 'cpu-encoder'
        cpu_encoder.write_bytes(b'synthetic comparison binary')
        corpus = self.root / 'corpus'
        ffmpeg = self.root / 'ffmpeg'
        ffmpeg.write_bytes(b'synthetic decoder binary')
        result, compare_args = self.write_report(
            [*self.arguments, '--cpu-encoder', str(cpu_encoder), f'--corpus-root={corpus}',
             '--ffmpeg', str(ffmpeg), '--geometry=03840x02160', '--sequence', '--inject-metadata'],
            f'AppleClang 21.0.0.21000101 ({self.root / "compiler"})',
        )
        self.assertEqual(result['command_template'], [
            'python3', 'tests/validate_filmscan3.py', '--probe', '${HYPERCINE_PROBE}',
            '--encoder', '${HYPERCINE_ENCODER}', '--report', '${HYPERCINE_REPORT}',
            '--output-dir', '${HYPERCINE_OUTPUT_DIR}', '--cpu-encoder', '${HYPERCINE_CPU_ENCODER}',
            '--corpus-root', '${HYPERCINE_GOLDEN_DIR}', '--ffmpeg', '${HYPERCINE_FFMPEG}',
            '--geometry', '3840x2160', '--sequence', '--inject-metadata',
        ])
        self.assertEqual(result['compiler'], 'AppleClang 21.0.0.21000101')
        self.assertEqual(result['probe_sha256'], hashlib.sha256(self.probe.read_bytes()).hexdigest())
        self.assertEqual(result['ffmpeg_sha256'], hashlib.sha256(ffmpeg.read_bytes()).hexdigest())
        self.assertEqual(result['same_input_cpu_encoder_sha256'], hashlib.sha256(cpu_encoder.read_bytes()).hexdigest())
        self.assertEqual(compare_args[3:], (corpus, self.output.resolve(), ffmpeg, True, cpu_encoder, (3840, 2160)))

    def test_default_geometry_and_unqualified_compiler(self):
        result, compare_args = self.write_report(self.arguments, str(self.root / 'compiler'))
        self.assertNotIn('--geometry', result['command_template'])
        self.assertEqual(result['compiler'], 'NOT_RECORDED')
        self.assertEqual(result['source_commit'], 'a' * 40)
        self.assertIs(result['source_dirty'], False)
        self.assertEqual(result['same_input_cpu_encoder_sha256'], 'NOT_USED')
        self.assertEqual(compare_args[-1], (1920, 1080))

    def test_written_report_records_dirty_source_provenance(self):
        commit = '0123456789abcdef' * 2 + '01234567'
        result, _ = self.write_report(self.arguments, str(self.root / 'compiler'),
                                      provenance=(commit, True))
        self.assertEqual(result['source_commit'], commit)
        self.assertIs(result['source_dirty'], True)

    def test_source_provenance_reads_git_without_publishing_output(self):
        commit = 'b' * 40
        root = str(filmscan3.gate.ROOT)
        status_command = ('status', '--porcelain', '--untracked-files=all')
        outputs = {('rev-parse', '--show-toplevel'): root + '\n',
                   ('rev-parse', 'HEAD'): commit + '\r\n',
                   status_command: ' M ' + SENTINEL + '/file\n'}
        def check_output(command, **kwargs):
            self.assertEqual(command[:3], ['git', '-C', root])
            self.assertTrue(kwargs['text'])
            self.assertEqual(kwargs['encoding'], 'utf-8')
            self.assertEqual(kwargs['errors'], 'replace')
            self.assertEqual(kwargs['timeout'], filmscan3.PROVENANCE_TIMEOUT)
            for name in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_CONFIG_PARAMETERS'):
                self.assertNotIn(name, kwargs['env'])
            return outputs[tuple(command[3:])]
        with patch.dict(os.environ, {'GIT_DIR': SENTINEL, 'GIT_WORK_TREE': SENTINEL,
                                     'GIT_INDEX_FILE': SENTINEL,
                                     'GIT_CONFIG_PARAMETERS': SENTINEL}), \
                patch.object(filmscan3.subprocess, 'check_output', side_effect=check_output):
            self.assertEqual(filmscan3.source_provenance(), (commit, True))
        outputs[status_command] = ''
        with patch.object(filmscan3.subprocess, 'check_output', side_effect=check_output):
            self.assertEqual(filmscan3.source_provenance(), (commit, False))
        outputs[status_command] = ' M ' + SENTINEL + '/file\n'
        with patch.object(filmscan3.subprocess, 'check_output', side_effect=check_output):
            result = filmscan3.source_provenance()
        self.assertEqual(result, (commit, True))
        self.assertNotIn(SENTINEL, json.dumps(result))

    def test_source_provenance_unavailable_git_returns_not_recorded(self):
        for error in (FileNotFoundError(SENTINEL), subprocess.CalledProcessError(128, ['git']),
                      subprocess.TimeoutExpired(['git'], filmscan3.PROVENANCE_TIMEOUT),
                      UnicodeDecodeError('utf-8', b'\xff' + SENTINEL.encode(), 0, 1, SENTINEL)):
            with self.subTest(error=type(error).__name__), \
                    patch.object(filmscan3.subprocess, 'check_output', side_effect=error):
                self.assertEqual(filmscan3.source_provenance(),
                                 ('NOT_RECORDED', 'NOT_RECORDED'))

    def test_source_provenance_rejects_mismatched_toplevel(self):
        root = str(filmscan3.gate.ROOT)
        for top in (SENTINEL, str(filmscan3.gate.ROOT / 'nested'), '', root + '/nested'):
            with self.subTest(top=top):
                calls = []
                def check_output(command, **kwargs):
                    calls.append(tuple(command[3:]))
                    return top + '\n'
                with patch.object(filmscan3.subprocess, 'check_output', side_effect=check_output):
                    self.assertEqual(filmscan3.source_provenance(),
                                     ('NOT_RECORDED', 'NOT_RECORDED'))
                self.assertEqual(calls, [('rev-parse', '--show-toplevel')])

    def test_source_provenance_rejects_unqualified_commit_text(self):
        for output in (SENTINEL, '', 'g' * 40, 'a' * 39, 'a' * 41, 'a' * 40 + ' ' + SENTINEL):
            with self.subTest(output=output):
                def check_output(command, **kwargs):
                    if tuple(command[3:]) == ('rev-parse', '--show-toplevel'):
                        return str(filmscan3.gate.ROOT) + '\n'
                    return output if command[3] == 'rev-parse' else ''
                with patch.object(filmscan3.subprocess, 'check_output', side_effect=check_output):
                    self.assertEqual(filmscan3.source_provenance(),
                                     ('NOT_RECORDED', 'NOT_RECORDED'))

    def test_source_provenance_is_computed_before_comparison_or_report_write(self):
        import inspect
        source = inspect.getsource(filmscan3.main)
        provenance = source.index('source_provenance()')
        self.assertLess(provenance, source.index('compare_run('))
        self.assertLess(provenance, source.index('write_text('))
        self.assertIn("'source_commit': source_commit, 'source_dirty': source_dirty", source)

    def test_invalid_arguments_are_rejected_before_report_or_encode(self):
        for extra, reason in (
            ([f'--{SENTINEL}', str(self.root)], 'invalid FilmScan3 arguments'),
            (['--geometr', '1920x1080'], 'invalid FilmScan3 arguments'),
            ([f'--sequence={SENTINEL}'], 'invalid FilmScan3 arguments'),
            (['--geometry', f'1920x1080{SENTINEL}'], 'expects exactly WIDTHxHEIGHT'),
            (['--geometry=1920x0'], 'width and height must be positive'),
            (['--geometry=99999999999x2160'], 'exceeds the encoder range'),
        ):
            with self.subTest(reason=reason):
                python = [sys.executable, '-B', *(['-O'] if sys.flags.optimize else [])]
                run = subprocess.run([*python, str(VALIDATOR), *self.arguments, *extra],
                                     text=True, capture_output=True, timeout=15)
                self.assertEqual(run.returncode, 2)
                self.assertIn(reason, run.stderr)
                self.assertNotIn(SENTINEL, run.stderr + run.stdout)
                self.assertFalse(self.report.exists())
                self.assertFalse(self.output.exists())

    def test_template_allowlist_rejects_invalid_geometry_and_unknown_option(self):
        self.assertEqual(portable_command(VALIDATOR.name, ['--geometry', '001920x01080'])[-2:],
                         ['--geometry', '1920x1080'])
        for arguments in (['--geometry'], [f'--geometry={SENTINEL}'], ['--unknown', SENTINEL]):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                portable_command(VALIDATOR.name, arguments)

    def test_real_failing_child_and_missing_paths_are_private(self):
        # Redirect the fake encoder invocation to a real Python child. Its marker
        # proves the process started, including on Windows where a shebang script
        # cannot be executed as a native program. The output-path arm redirects
        # too: a regression that reaches the encoder before refusing a
        # non-directory output then leaves the marker visible.
        child = self.root / 'encoder-child.py'
        marker = self.root / 'encoder-child-ran'
        child.write_text('import os, pathlib, sys\n'
                         'pathlib.Path(os.environ["HC_TEST_MARKER"]).write_text("executed")\n'
                         'print("SYNTHETIC_PRIVATE_VALUE", *sys.argv)\n'
                         'print("SYNTHETIC_PRIVATE_VALUE", *sys.argv, file=sys.stderr)\n'
                         'sys.exit(7)\n', encoding='utf-8')
        harness = '''import os, runpy, subprocess, sys
import validate_windows_reference as gate
gate.checked_input = lambda *a, **k: None
original = subprocess.run
def run(command, **kwargs):
    if os.environ['HC_TEST_KIND'] in ('failing-child', 'output-path') and command[0] == os.environ['HC_TEST_TARGET']:
        command = [sys.executable, os.environ['HC_TEST_CHILD'], *command]
    return original(command, **kwargs)
subprocess.run = run
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')
'''
        python = [sys.executable, '-B', *(['-O'] if sys.flags.optimize else [])]
        for kind in ('failing-child', 'missing-child', 'output-path'):
            with self.subTest(kind=kind):
                if kind == 'missing-child':
                    self.encoder.unlink()
                if kind == 'output-path':
                    self.output.write_text('not a directory')
                env = dict(os.environ, HC_TEST_KIND=kind, HC_TEST_TARGET=str(self.encoder),
                           HC_TEST_CHILD=str(child), HC_TEST_MARKER=str(marker))
                run = subprocess.run([*python, '-c', harness, str(VALIDATOR), *self.arguments], env=env,
                                     cwd=str(VALIDATOR.parent), text=True, capture_output=True, timeout=30)
                self.assertEqual(run.returncode, 1)
                self.assertIn('FAIL: FilmScan3 validation failed', run.stderr)
                self.assertNotIn(SENTINEL, run.stderr + run.stdout)
                self.assertNotIn('Traceback', run.stderr + run.stdout)
                self.assertNotIn('PASS', run.stderr + run.stdout)
                self.assertFalse(self.report.exists())
                # Only the failing-child arm may reach the encoder; the
                # missing-path and output-path arms must fail before it runs.
                self.assertEqual(marker.exists(), kind == 'failing-child')
                if marker.exists():
                    self.assertEqual(marker.read_text(encoding='utf-8'), 'executed')
                    marker.unlink()
                if self.output.is_dir():
                    import shutil
                    shutil.rmtree(self.output)

    def run_cmake_child(self, exit_code):
        child = self.root / 'cmake-child.py'
        marker = self.root / 'cmake-child-ran'
        child.write_text('import os, pathlib, sys\n'
                         'pathlib.Path(os.environ["HC_TEST_MARKER"]).write_text("executed")\n'
                         'print("cmake version 3.31.5 SYNTHETIC_PRIVATE_VALUE")\n'
                         'print("SYNTHETIC_PRIVATE_VALUE", file=sys.stderr)\n'
                         'sys.exit(int(os.environ["HC_TEST_EXIT"]))\n', encoding='utf-8')
        harness = '''import os, subprocess, sys
import validate_filmscan3 as v
v.compare_run = lambda *a, **k: {'frames': [], 'status': 'PASS'}
original = subprocess.check_output
def check_output(command, **kwargs):
    if command == ['cmake', '--version']:
        command = [sys.executable, os.environ['HC_TEST_CHILD']]
    return original(command, **kwargs)
subprocess.check_output = check_output
sys.argv = sys.argv[1:]
try:
    v.main()
except subprocess.CalledProcessError:
    sys.exit(1)
'''
        python = [sys.executable, '-B', *(['-O'] if sys.flags.optimize else [])]
        env = dict(os.environ, HC_TEST_CHILD=str(child), HC_TEST_MARKER=str(marker), HC_TEST_EXIT=str(exit_code))
        run = subprocess.run([*python, '-c', harness, str(VALIDATOR), *self.arguments],
                             cwd=str(VALIDATOR.parent), env=env, text=True, capture_output=True, timeout=30)
        self.assertTrue(marker.exists(), 'synthetic CMake child did not execute')
        self.assertEqual(marker.read_text(encoding='utf-8'), 'executed')
        return run

    def test_failing_cmake_does_not_disclose_child_stderr(self):
        run = self.run_cmake_child(7)
        self.assertEqual(run.returncode, 1)
        self.assertNotIn(SENTINEL, run.stderr + run.stdout)
        self.assertNotIn('PASS', run.stderr + run.stdout)
        self.assertFalse(self.report.exists())

    def test_successful_cmake_version_is_allowlisted(self):
        for output, expected in (('cmake version 3.31.5\n', 'cmake version 3.31.5'),
                                 ('cmake version 3.31.6-msvc6\n', 'cmake version 3.31.6-msvc6'),
                                 ('cmake version 3.31.6-msvc\n', 'NOT_RECORDED'),
                                 ('cmake version 3.31.5 SYNTHETIC_PRIVATE_VALUE\n', 'NOT_RECORDED'),
                                 ('', 'NOT_RECORDED')):
            with self.subTest(output=output), patch.object(filmscan3.subprocess, 'check_output', return_value=output):
                self.assertEqual(filmscan3.cmake_version(), expected)

        run = self.run_cmake_child(0)
        self.assertEqual(run.returncode, 0)
        report = self.report.read_text(encoding='utf-8')
        self.assertNotIn(SENTINEL, report + run.stderr + run.stdout)
        self.assertEqual(json.loads(report)['cmake'], 'NOT_RECORDED')


class FilmScan3TraceAndPixelContract(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.row = {'frame_index': 0, 'fs_rate_limiter': 0, 'previous_sample_bytes': 0, 'fs_overbitrate': 0,
                    'sample_bytes': 4, 'quant': [1] * 36, 'scale': [1] * 36,
                    'coefficient_hash': 'full', 'coefficient_fnv64': ['0' * 16] * 30}
        self.frame = dict(self.row, width=2, height=2, input_sha256='0' * 64,
                          sdk_byte_length=4, metadata_mask_ranges=[],
                          bands=[{'sdk_coeff_fnv64': '0' * 16}] * 30)
        self.manifest = {'artifacts': [], 'frames': [self.frame]}

    def run_comparison(self, actual, reference, cpu_row=None):
        output = self.root / 'run'
        def fake_run(arguments):
            if arguments[0] in ('encoder', 'cpu'):
                dest = Path(arguments[-2]); dest.mkdir()
                row = cpu_row if arguments[0] == 'cpu' else self.row
                (dest / 'trace.json').write_text(json.dumps({'profile': 'filmscan3', 'frames': [row]}))
                (dest / 'frame_0000.cfhd').write_bytes(b'test')
                (dest / 'frame_0000.reference.yuv').write_bytes(reference)
            else:
                Path(arguments[-1]).write_bytes(actual)
        with patch.object(filmscan3.gate, 'checked_input'), \
             patch.object(filmscan3, 'run_quiet', side_effect=fake_run), \
             patch.object(filmscan3.sample, 'parse_sample', return_value={}), \
             patch.object(filmscan3.sample, 'normalized_sample', return_value=b'test'), \
             patch.object(filmscan3.sample, 'verify_sample'), \
             patch.object(filmscan3, 'avi', return_value=b'avi'):
            return filmscan3.compare_run('probe', 'encoder', self.manifest, None, output, 'ffmpeg',
                                         cpu_encoder='cpu' if cpu_row is not None else None, geometry=(2, 2))

    def test_compare_run_validates_both_p10_snapshots(self):
        import shutil
        good = struct.pack('<8H', *([1023] * 8))
        almost = struct.pack('<8H', *([1022] * 8))
        invalid = struct.pack('<8H', *([1024] * 8))
        huge = struct.pack('<8H', *([65535] * 8))
        low = bytes(16)
        cases = [(invalid, good, False), (good, invalid, False), (huge, huge, False),
                 (good[:-2], good, False), (good + b'\0\0', good, False),
                 (good, good[:-2], False), (good, good + b'\0\0', False),
                 (good, low, False), (good, good, True), (almost, good, True)]
        for actual, reference, valid in cases:
            with self.subTest(actual_len=len(actual), reference_len=len(reference), valid=valid):
                if valid:
                    result = self.run_comparison(actual, reference)
                    self.assertEqual(result['frames'][0]['decoded_sha256'], hashlib.sha256(actual).hexdigest())
                else:
                    with self.assertRaises(ValueError):
                        self.run_comparison(actual, reference)
                shutil.rmtree(self.root / 'run')

    def test_trace_envelope_and_rows_fail_closed(self):
        expected = [self.frame]
        valid = json.dumps({'profile': 'filmscan3', 'frames': [self.row]})
        filmscan3.validate_trace(filmscan3.load_trace(valid), expected)
        bad_envelopes = ['{"profile":"filmscan3","profile":"filmscan3","frames":[]}',
                         '{"profile":"wrong","frames":[]}',
                         '{"profile":"filmscan3","frames":[],"extra":1}',
                         '{"profile":"filmscan3","frames":[NaN]}',
                         '{"profile":"filmscan3"}']
        for text in bad_envelopes:
            with self.subTest(text=text), self.assertRaises(ValueError):
                filmscan3.load_trace(text)
        import copy
        changes = [('frame_index', False), ('frame_index', 0.0), ('frame_index', 1),
                   ('fs_rate_limiter', 1), ('previous_sample_bytes', 1),
                   ('quant', [True] * 36), ('quant', [2] * 36),
                   ('scale', [1] * 35), ('scale', [2] * 36),
                   ('coefficient_fnv64', ['0' * 16] * 29),
                   ('coefficient_fnv64', ['x' * 16] * 30),
                   ('coefficient_fnv64', ['1' * 16] * 30), ('sample_bytes', 0),
                   ('coefficient_hash', 'diagnostic_off'), ('fs_overbitrate', False), ('fs_overbitrate', 17)]
        for key, value in changes:
            row = copy.deepcopy(self.row); row[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                filmscan3.validate_trace([row], expected)
        for mutation in ('missing', 'extra'):
            row = copy.deepcopy(self.row)
            if mutation == 'missing':
                del row['quant']
            else:
                row['extra'] = 1
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                filmscan3.validate_trace([row], expected)

    def test_comparison_encoder_trace_is_also_validated(self):
        row = dict(self.row, frame_index=False)
        valid = struct.pack('<8H', *([1023] * 8))
        with self.assertRaises(ValueError):
            self.run_comparison(valid, valid, cpu_row=row)

    def test_compare_run_refuses_nonzero_filmscan3_overbitrate(self):
        self.row['fs_overbitrate'] = 17
        valid = struct.pack('<8H', *([1023] * 8))
        with self.assertRaises(ValueError):
            self.run_comparison(valid, valid)

    def test_decoded_snapshot_is_read_once(self):
        raw = struct.pack('<8H', *([1023] * 8))
        original_open = Path.open
        reads = []
        def observed_open(path, *args, **kwargs):
            if path.name == 'frame_0000.yuv' and (args[0] if args else kwargs.get('mode', 'r')) == 'rb':
                reads.append(path)
            return original_open(path, *args, **kwargs)
        with patch.object(Path, 'open', observed_open):
            result = self.run_comparison(raw, raw)
        self.assertEqual(len(reads), 1)
        self.assertEqual(result['frames'][0]['decoded_sha256'], hashlib.sha256(raw).hexdigest())


class FilmScan3RealRepositoryProvenance(unittest.TestCase):
    """Exercise source_provenance against disposable local Git repositories."""

    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.base = Path(temporary.name) / SENTINEL
        cls.repo = cls._init_repository(cls.base / 'checkout', {'tracked.txt': 'tracked\n'})
        cls.decoy = cls._init_repository(cls.base / 'decoy',
                                         {'.gitignore': 'export/\n', 'other.txt': 'other\n'})
        (cls.decoy / 'export').mkdir()
        (cls.decoy / 'export' / 'file.txt').write_text('export\n', encoding='utf-8')
        cls.repo_commit = cls._git(cls.repo, 'rev-parse', 'HEAD').strip()
        cls.decoy_commit = cls._git(cls.decoy, 'rev-parse', 'HEAD').strip()
        cls.linked = cls.base / 'linked'
        cls._git(cls.repo, 'worktree', 'add', '-q', '-b', 'linked-branch', str(cls.linked))
        (cls.linked / 'linked.txt').write_text('linked\n', encoding='utf-8')
        cls._git(cls.linked, 'add', 'linked.txt')
        cls._commit(cls.linked, 'linked commit')
        cls.linked_commit = cls._git(cls.linked, 'rev-parse', 'HEAD').strip()

    @classmethod
    def _run_git(cls, *arguments):
        return subprocess.run(['git', *arguments], check=True, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, errors='replace',
                              env=filmscan3.git_environment(), timeout=30)

    @classmethod
    def _git(cls, path, *arguments):
        return cls._run_git('-C', str(path), *arguments).stdout

    @classmethod
    def _commit(cls, path, message):
        cls._git(path, '-c', 'user.name=Provenance Test',
                 '-c', 'user.email=provenance@example.invalid',
                 '-c', 'commit.gpgsign=false', '-c', 'core.autocrlf=false',
                 'commit', '-q', '-m', message)

    @classmethod
    def _init_repository(cls, path, files):
        path.mkdir(parents=True)
        cls._run_git('init', '-q', '--template=', str(path))
        for name, content in files.items():
            (path / name).write_text(content, encoding='utf-8')
        cls._git(path, 'add', '-A')
        cls._commit(path, 'initial')
        return path

    def provenance(self, root, overrides=None):
        with patch.object(filmscan3.gate, 'ROOT', root):
            if overrides:
                with patch.dict(os.environ, overrides):
                    return filmscan3.source_provenance()
            return filmscan3.source_provenance()

    def test_real_checkout_clean_modified_and_untracked_under_conflicting_config(self):
        tracked = self.repo / 'tracked.txt'
        original = tracked.read_bytes()
        self.assertEqual(self.provenance(self.repo), (self.repo_commit, False))
        try:
            tracked.write_bytes(b'modified\n')
            self.assertEqual(self.provenance(self.repo), (self.repo_commit, True))
        finally:
            tracked.write_bytes(original)
        self.assertEqual(self.provenance(self.repo), (self.repo_commit, False))
        self._git(self.repo, 'config', 'status.showUntrackedFiles', 'no')
        self.assertEqual(self.provenance(self.repo), (self.repo_commit, False))
        untracked = self.repo / 'untracked.txt'
        try:
            untracked.write_text('new\n', encoding='utf-8')
            self.assertEqual(self.provenance(self.repo), (self.repo_commit, True))
        finally:
            if untracked.exists():
                untracked.unlink()
        self.assertEqual(self.provenance(self.repo), (self.repo_commit, False))

    def test_real_linked_worktree_reports_own_commit(self):
        self.assertNotEqual(self.repo_commit, self.linked_commit)
        self.assertEqual(self.provenance(self.linked), (self.linked_commit, False))
        self.assertEqual(self.provenance(self.repo), (self.repo_commit, False))

    def test_nested_export_inside_unrelated_repository_is_not_recorded(self):
        self.assertEqual(self.provenance(self.decoy / 'export'), ('NOT_RECORDED', 'NOT_RECORDED'))
        self.assertEqual(self.provenance(self.decoy), (self.decoy_commit, False))

    def test_inherited_git_overrides_are_sanitized(self):
        self.assertNotEqual(self.repo_commit, self.decoy_commit)
        overrides = {
            'GIT_DIR': str(self.decoy / '.git'),
            'GIT_WORK_TREE': str(self.decoy),
            'GIT_COMMON_DIR': str(self.decoy / '.git'),
            'GIT_INDEX_FILE': str(self.base / 'missing-index'),
            'GIT_CONFIG_PARAMETERS': "'status.showUntrackedFiles=no'",
        }
        self.assertEqual(self.provenance(self.repo, overrides), (self.repo_commit, False))
        self.assertEqual(self.provenance(self.repo, {'GIT_INDEX_FILE': str(self.base / 'empty-index')}),
                         (self.repo_commit, False))
        untracked = self.repo / 'override-untracked.txt'
        try:
            untracked.write_text('new\n', encoding='utf-8')
            self.assertEqual(self.provenance(self.repo, overrides), (self.repo_commit, True))
        finally:
            if untracked.exists():
                untracked.unlink()

    def test_real_non_repository_returns_not_recorded_without_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            outside = Path(temporary) / SENTINEL
            outside.mkdir()
            result = self.provenance(outside)
            self.assertEqual(result, ('NOT_RECORDED', 'NOT_RECORDED'))
            self.assertNotIn(SENTINEL, json.dumps(result))


if __name__ == '__main__':
    unittest.main()
