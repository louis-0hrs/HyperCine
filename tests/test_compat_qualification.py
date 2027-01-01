# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Corpus-free controls for the compatibility qualification matrix.

The matrix is evidence, so every guard below is a way it could lie: a row that
claims identity while carrying differing pixels, a verdict that contradicts its
own measurement, a decoder that was never named, a feature without a measured
case presented as a pass, or an artifact whose bytes no longer match its
recorded digest.

Synthetic fixtures only; no retained corpus and no external decoder is needed.
"""
import atexit
import copy
import errno
import importlib.util
import inspect
import os
from unittest import mock
import pathlib
import shutil
import socket
import struct
import subprocess
import threading
import time
import json
from pathlib import Path
import sys
import tempfile
import tracemalloc
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import compat_qualification as cq
import compat_process
from compat_process import run_bounded
import process_identity
from process_identity import instance_token, observe_process_exit

# A process identifier is a DWORD on Windows and a signed 32-bit pid_t on
# Linux and macOS. Report text is bounded to this range, and its digit count
# is checked before int(), so an overlong number is never converted.
MAXIMUM_PID = 2 ** 32 - 1 if sys.platform == 'win32' else 2 ** 31 - 1

FRAME = bytes(range(256)) * 256
OTHER = bytes(reversed(bytes(range(256)))) * 256

FIXTURES = (
    ('standalone', 'flat.cfhd', FRAME),
    ('standalone', 'flat.input-p10', FRAME),
    ('standalone', 'flat.p10', FRAME),
    ('standalone', 'flat.bgra', FRAME),
    ('standalone', 'canonical.cfhd', OTHER),
    ('standalone', 'canonical.input-p10', FRAME),
    ('standalone', 'canonical.p10', OTHER),
    ('standalone', 'canonical.bgra', FRAME),
    ('standalone', 'gradient.cfhd', FRAME),
    ('standalone', 'gradient.input-p10', FRAME),
    ('standalone', 'gradient.p10', FRAME),
    ('standalone', 'gradient.bgra', FRAME),
    ('windows-oracle', 'flat.sdk-p10', FRAME),
    ('windows-oracle', 'flat.sdk-bgra', FRAME),
    ('windows-oracle', 'canonical.sdk-p10', OTHER),
    ('windows-oracle', 'canonical.sdk-bgra', FRAME),
    ('windows-oracle', 'gradient.sdk-p10', FRAME),
    ('windows-oracle', 'gradient.sdk-bgra', FRAME),
    ('windows-oracle', 'control.cfhd', FRAME),
    ('windows-oracle', 'control.sdk-p10', FRAME),
    ('macos-filmscan3', 'flat.cfhd', FRAME),
    ('macos-filmscan3', 'gradient.cfhd', FRAME),
)


def digest(payload):
    return cq.sha256_bytes(payload)


class SyntheticTree:
    """Build or mutate a fixture tree with honest or dishonestly edited digests."""

    def __init__(self, root):
        self.root = root

    def write(self, tamper=None, drop=()):
        groups = {}
        for group, name, payload in FIXTURES:
            if name in drop:
                continue
            groups.setdefault(group, []).append((name, payload))
        for group, entries in groups.items():
            directory = self.root / group
            directory.mkdir(parents=True, exist_ok=True)
            records = []
            for name, payload in entries:
                (directory / name).write_bytes(payload)
                size, sha = len(payload), digest(payload)
                if tamper and name == tamper[0]:
                    sha = tamper[1]
                records.append({'file': name, 'bytes': size, 'sha256': sha})
            (directory / 'manifest.json').write_text(json.dumps({'files': records}))
        return self.root


class PristineFixtures:
    """Derive the synthetic fixture tree, inventory and matrix once per process.

    The first read of a freshly written artifact costs about 15 ms on Windows,
    while a repeat read of the same 22 artifacts costs about 0.06 s in total.
    Rebuilding the identical tree and re-running the inventory for every
    read-only test dominated this module. Tests share the read-only tree, get
    a private deep copy of the matrix and copy the tree before writing to it.
    """

    template_builds = 0
    _template = None

    @classmethod
    def setUpClass(cls):
        if PristineFixtures._template is not None:
            return
        PristineFixtures._template = tempfile.TemporaryDirectory(
            prefix='hypercine-compat-template-')
        atexit.register(PristineFixtures._template.cleanup)
        PristineFixtures.template_builds += 1
        PristineFixtures._pristine_root = (
            Path(PristineFixtures._template.name) / 'fixtures')
        SyntheticTree(PristineFixtures._pristine_root).write()
        PristineFixtures._pristine_artifacts, PristineFixtures._pristine_payloads = (
            cq.inventory(PristineFixtures._pristine_root))
        PristineFixtures._pristine_matrix = cq.build_matrix(
            PristineFixtures._pristine_artifacts, PristineFixtures._pristine_payloads)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.scratch = Path(self.temp.name)
        self.root = PristineFixtures._pristine_root
        self.artifacts = PristineFixtures._pristine_artifacts
        self.payloads = PristineFixtures._pristine_payloads
        self.matrix = copy.deepcopy(PristineFixtures._pristine_matrix)

    def isolate_tree(self):
        """Copy the shared tree before a test writes fixtures into it."""
        root = self.scratch / 'fixtures'
        shutil.copytree(PristineFixtures._pristine_root, root,
                        copy_function=shutil.copyfile)
        self.root = root
        return root


class Inventory(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def build(self, **kwargs):
        SyntheticTree(self.root).write(**kwargs)
        return cq.inventory(self.root)

    def test_inventory_binds_roles_and_payloads(self):
        artifacts, payloads = self.build()
        self.assertEqual(artifacts['standalone/flat.input-p10']['role'],
                         'encoder_input_p10')
        self.assertEqual(artifacts['windows-oracle/control.cfhd']['role'],
                         'legacy_gopro_packet')
        self.assertEqual(payloads['standalone/flat.cfhd'], FRAME)

    def test_digest_mismatch_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            self.build(tamper=('control.cfhd', '0' * 64))
        self.assertEqual(str(caught.exception), 'artifact digest mismatch')

    def test_declared_length_mismatch_is_refused(self):
        SyntheticTree(self.root).write()
        manifest = self.root / 'standalone' / 'manifest.json'
        records = json.loads(manifest.read_text())
        for record in records['files']:
            if record['file'] == 'flat.cfhd':
                record['bytes'] = 65535
        manifest.write_text(json.dumps(records))
        with self.assertRaises(ValueError) as caught:
            cq.inventory(self.root)
        self.assertEqual(str(caught.exception), 'artifact length mismatch')

    def test_unknown_artifact_name_is_refused(self):
        SyntheticTree(self.root).write()
        manifest = self.root / 'standalone' / 'manifest.json'
        records = json.loads(manifest.read_text())
        records['files'].append({'file': 'unrelated.bin', 'bytes': 1,
                                 'sha256': '0' * 64})
        manifest.write_text(json.dumps(records))
        with self.assertRaises(ValueError) as caught:
            cq.inventory(self.root)
        self.assertEqual(str(caught.exception), 'unclassified reference artifact')

    def test_path_escape_is_refused(self):
        with self.assertRaises(ValueError):
            cq.bound_artifact(self.root, '../escape.p10', 3, '0' * 64)
        with self.assertRaises(ValueError):
            cq.bound_artifact(self.root, 'a/../../escape.p10', 3, '0' * 64)

    def test_missing_manifest_is_refused(self):
        (self.root / 'standalone').mkdir()
        with self.assertRaises(ValueError) as caught:
            cq.load_manifest(self.root / 'standalone' / 'manifest.json')
        self.assertEqual(str(caught.exception), 'missing fixture manifest')



class LiveSampleAdmission(unittest.TestCase):
    """A live decoder measurement may only consume declared fixture packets."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        SyntheticTree(self.root).write()

    def sample(self, group='standalone', name='flat.cfhd'):
        return self.root / group / name

    def payload(self, group, name):
        return {(item[0], item[1]): item[2] for item in FIXTURES}[(group, name)]

    def assert_refused(self, sample, reason):
        with self.assertRaises(ValueError) as caught:
            cq.bound_sample(sample.parent, sample.name)
        self.assertEqual(str(caught.exception), reason)

    def test_declared_packets_are_read_at_their_declared_extent(self):
        for group, name in cq.LIVE_SAMPLES:
            with self.subTest(sample=name):
                self.assertEqual(cq.bound_sample(self.root / group, name),
                                 self.payload(group, name))

    def test_committed_packets_read_at_their_pinned_digest(self):
        fixtures = Path(cq.__file__).resolve().parents[1] / 'tests' / 'fixtures'
        for group, name in cq.LIVE_SAMPLES:
            with self.subTest(sample=name):
                self.assertTrue(cq.bound_sample(fixtures / group, name))

    def test_grown_packet_is_refused_before_it_is_read(self):
        sample = self.sample()
        with open(sample, 'wb') as stream:
            stream.truncate(64 * 1024 * 1024)
        tracemalloc.start()
        try:
            self.assert_refused(sample, 'artifact length mismatch')
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        # Eight MiB is far below the 64 MiB sparse file and above the
        # interpreter's own traced allocations, so only a full read reaches it.
        self.assertLess(peak, 8 << 20, 'the whole undeclared file was buffered')

    def test_empty_packet_is_refused(self):
        sample = self.sample()
        sample.write_bytes(b'')
        self.assert_refused(sample, 'artifact length mismatch')

    def test_directory_is_refused(self):
        sample = self.sample()
        sample.unlink()
        sample.mkdir()
        self.assert_refused(sample, 'missing or linked artifact')

    def test_linked_packet_is_refused(self):
        sample = self.sample()
        target = self.root / 'standalone' / 'target.cfhd'
        target.write_bytes(FRAME)
        sample.unlink()
        try:
            os.symlink(target, sample)
        except (OSError, NotImplementedError):
            self.skipTest('this host does not create symlinks without elevation')
        self.assert_refused(sample, 'missing or linked artifact')

    def test_manifest_without_the_packet_is_refused(self):
        manifest = self.root / 'standalone' / 'manifest.json'
        records = json.loads(manifest.read_text())
        records['files'] = [record for record in records['files']
                            if record['file'] != 'flat.cfhd']
        manifest.write_text(json.dumps(records))
        self.assert_refused(self.sample(), 'fixture manifest declares no such artifact')

    def test_inadmissible_packets_are_refused_before_the_decoder_is_touched(self):
        sample = self.sample()
        sample.unlink()
        sample.mkdir()
        missing = self.root / 'missing-decoder'
        with self.assertRaises(ValueError) as caught:
            cq.live_measurements(self.root, missing, missing)
        self.assertEqual(str(caught.exception), 'missing or linked artifact')

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'POSIX FIFO control')
    def test_fifo_is_refused_without_blocking(self):
        sample = self.sample()
        sample.unlink()
        os.mkfifo(sample)
        outcome = {}

        def read():
            try:
                cq.bound_sample(sample.parent, sample.name)
            except ValueError as caught:
                outcome['reason'] = str(caught)

        thread = threading.Thread(target=read, daemon=True)
        thread.start()
        thread.join(10)
        self.assertEqual(outcome.get('reason'), 'missing or linked artifact')

    def test_cli_refuses_an_inadmissible_packet_without_echoing_it(self):
        sample = self.sample()
        sample.unlink()
        sample.mkdir()
        result = subprocess.run(
            [sys.executable, '-B', str(Path(cq.__file__)), '--fixtures',
             str(self.root), '--ffmpeg', 'ffmpeg', '--ffprobe', 'ffprobe'],
            capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 2)
        output = (result.stdout + result.stderr).decode('utf-8', 'replace')
        self.assertNotIn(str(self.root), output)
        self.assertNotIn('Traceback', output)
        self.assertEqual(result.stderr.decode('utf-8', 'replace').strip(),
                         'compat qualification failed: invalid evidence or '
                         'bounded tool failure')

    def test_live_measurement_never_reads_a_packet_unbounded(self):
        reader = inspect.getsource(cq.bound_sample)
        self.assertIn('bound_artifact(', reader)
        self.assertNotIn('read_bytes()', reader)
        measurement = inspect.getsource(cq.live_measurements)
        self.assertIn('bound_sample(', measurement)
        self.assertNotIn('read_bytes()', measurement)


class Matrix(PristineFixtures, unittest.TestCase):
    def row(self, identifier):
        return next(row for row in self.matrix['rows'] if row['id'] == identifier)

    def test_build_passes_its_own_validation(self):
        cq.validate_matrix(self.matrix)
        cq.validate_matrix(self.matrix, self.root)

    def test_identical_row_may_bind_equal_digests(self):
        row = self.row('hypercine-packet-flat')
        self.assertEqual(row['status'], cq.STATUS_IDENTITY)
        for item in row['comparisons']:
            self.assertEqual(item['metrics']['mismatches'], 0)

    def test_differing_row_is_not_an_identity(self):
        row = self.row('hypercine-packet-canonical')
        self.assertEqual(row['status'], cq.STATUS_DIFFERENCE)
        self.assertTrue(any(item['metrics']['mismatches'] > 0
                            for item in row['comparisons']))

    def test_packets_without_capture_are_not_observable(self):
        row = self.row('hypercine-metal-filmscan3-packets')
        self.assertEqual(row['status'], cq.STATUS_NOT_OBSERVABLE)
        self.assertEqual(row['comparisons'], [])

    def test_identity_claim_with_measured_error_is_refused(self):
        broken = copy.deepcopy(self.matrix)
        item = broken['rows'][0]['comparisons'][0]
        item['metrics']['mismatches'] = 12
        item['metrics']['max_error'] = 3
        with self.assertRaises(ValueError) as caught:
            cq.validate_matrix(broken)
        self.assertEqual(str(caught.exception),
                         'IDENTICAL verdict contradicts the measured error')

    def test_difference_without_measured_error_is_refused(self):
        broken = copy.deepcopy(self.matrix)
        item = broken['rows'][0]['comparisons'][0]
        item['verdict'] = cq.VERDICT_DIFFERENT
        with self.assertRaises(ValueError) as caught:
            cq.validate_matrix(broken)
        self.assertEqual(str(caught.exception),
                         'DIFFERENT verdict without a measured difference')

    def test_status_contradicting_comparisons_is_refused(self):
        broken = copy.deepcopy(self.matrix)
        broken['rows'][1]['status'] = cq.STATUS_IDENTITY
        with self.assertRaises(ValueError) as caught:
            cq.validate_matrix(broken)
        self.assertEqual(str(caught.exception),
                         'row status contradicts its comparisons')

    def test_unbound_local_decoder_is_refused(self):
        broken = copy.deepcopy(self.matrix)
        broken['rows'][0]['comparisons'].append({
            'basis': cq.BASIS_LOCAL,
            'decoder': cq.recorded_decoder('ffmpeg-cfhd', 'n8.0'),
            'capture': {'artifact': 'local/x.p10', 'sha256': digest(FRAME)},
            'against': {'artifact': 'standalone/flat.p10', 'sha256': digest(FRAME)},
            'metrics': cq.metrics(0, 0, None, 32768),
            'verdict': cq.VERDICT_IDENTICAL,
        })
        with self.assertRaises(ValueError) as caught:
            cq.validate_matrix(broken)
        self.assertEqual(
            str(caught.exception),
            'local measurement without a bound decoder executable')

    def test_committed_comparison_may_not_claim_a_binary(self):
        broken = copy.deepcopy(self.matrix)
        broken['rows'][0]['comparisons'][0]['decoder']['binary_sha256'] = '0' * 64
        with self.assertRaises(ValueError) as caught:
            cq.validate_matrix(broken)
        self.assertEqual(
            str(caught.exception),
            'committed-artifact comparison must not claim a binary digest')

    def test_identity_outside_admitted_scope_is_refused(self):
        for field, value in (('scan', 'interlaced'), ('gop', 2),
                             ('pixel_format', 'rgba10le'), ('geometry', '1920x1080')):
            broken = copy.deepcopy(self.matrix)
            broken['rows'][0]['scope'][field] = value
            with self.assertRaises(ValueError) as caught:
                cq.validate_matrix(broken)
            self.assertIn('outside the admitted scope', str(caught.exception))

    def test_self_comparison_is_refused(self):
        broken = copy.deepcopy(self.matrix)
        item = broken['rows'][0]['comparisons'][0]
        item['against'] = item['capture']
        with self.assertRaises(ValueError) as caught:
            cq.validate_matrix(broken)
        self.assertEqual(str(caught.exception),
                         'comparison compares an artifact with itself')

    def test_backlog_entry_carrying_a_verdict_is_refused(self):
        broken = copy.deepcopy(self.matrix)
        broken['backlog'][0]['status'] = cq.STATUS_IDENTITY
        with self.assertRaises(ValueError) as caught:
            cq.validate_matrix(broken)
        self.assertEqual(str(caught.exception),
                         'backlog entry carries unexpected fields')

    def test_empty_backlog_is_refused(self):
        broken = copy.deepcopy(self.matrix)
        broken['backlog'] = []
        with self.assertRaises(ValueError) as caught:
            cq.validate_matrix(broken)
        self.assertEqual(str(caught.exception), 'backlog must be enumerated')

    def test_duplicate_row_id_is_refused(self):
        broken = copy.deepcopy(self.matrix)
        broken['rows'].append(copy.deepcopy(broken['rows'][0]))
        with self.assertRaises(ValueError) as caught:
            cq.validate_matrix(broken)
        self.assertEqual(str(caught.exception), 'duplicate matrix row id')

    def test_unknown_direction_is_refused(self):
        broken = copy.deepcopy(self.matrix)
        broken['rows'][0]['direction'] = 'universal-interoperability'
        with self.assertRaises(ValueError) as caught:
            cq.validate_matrix(broken)
        self.assertEqual(str(caught.exception),
                         'unknown compatibility direction')

    def test_zero_sample_comparison_is_refused(self):
        broken = copy.deepcopy(self.matrix)
        broken['rows'][0]['comparisons'][0]['metrics']['samples'] = 0
        with self.assertRaises(ValueError) as caught:
            cq.validate_matrix(broken)
        self.assertEqual(str(caught.exception), 'comparison without samples')

    def test_tampered_packet_digest_is_refused_on_disk(self):
        broken = copy.deepcopy(self.matrix)
        broken['rows'][0]['packet']['sha256'] = '1' * 64
        with self.assertRaises(ValueError) as caught:
            cq.validate_matrix(broken, self.root)
        self.assertEqual(str(caught.exception), 'artifact digest mismatch')

    def test_mutated_packet_bytes_are_refused_on_disk(self):
        self.isolate_tree()
        (self.root / 'standalone' / 'flat.cfhd').write_bytes(OTHER)
        with self.assertRaises(ValueError) as caught:
            cq.validate_matrix(self.matrix, self.root)
        self.assertEqual(str(caught.exception), 'artifact digest mismatch')

    def test_template_is_built_once_and_tests_are_isolated(self):
        builds = PristineFixtures.template_builds
        second = type(self)('test_build_passes_its_own_validation')
        try:
            with mock.patch.object(cq, 'inventory', wraps=cq.inventory) as inventory, \
                 mock.patch.object(cq, 'build_matrix', wraps=cq.build_matrix) as build:
                second.setUp()
            self.assertEqual(inventory.call_count, 0,
                             'setUp re-inventoried the shared fixture tree')
            self.assertEqual(build.call_count, 0,
                             'setUp rebuilt the compatibility matrix')
            self.assertEqual(PristineFixtures.template_builds, builds)
            self.assertEqual(second.root, self.root)
            saved = copy.deepcopy(second.matrix['rows'][0]['comparisons'][0])
            self.matrix['rows'][0]['comparisons'][0]['metrics']['mismatches'] = 12
            self.assertEqual(second.matrix['rows'][0]['comparisons'][0], saved,
                             'a per-test matrix mutation reached another test')
            self.assertNotEqual(
                PristineFixtures._pristine_matrix['rows'][0]['comparisons'][0],
                self.matrix['rows'][0]['comparisons'][0],
                'the shared template matrix was mutated')
            original = (self.root / 'standalone/flat.cfhd').read_bytes()
            isolated = second.isolate_tree()
            self.assertNotEqual(isolated, self.root)
            (isolated / 'standalone/flat.cfhd').write_bytes(OTHER)
            self.assertEqual((self.root / 'standalone/flat.cfhd').read_bytes(), original,
                             'a per-test fixture write reached the shared template')
            with self.assertRaisesRegex(ValueError, 'artifact digest mismatch'):
                cq.validate_matrix(second.matrix, isolated)
            cq.validate_matrix(second.matrix, self.root)
        finally:
            second.doCleanups()
        self.assertEqual(PristineFixtures.template_builds, builds)


class ReplayControls(PristineFixtures, unittest.TestCase):
    row = Matrix.row
    def test_mutated_capture(self):
        self.isolate_tree()
        (self.root / 'standalone/flat.p10').write_bytes(OTHER)
        with self.assertRaisesRegex(ValueError, 'artifact digest mismatch'):
            cq.validate_matrix(self.matrix, self.root)

    def test_forged_consistent_metrics(self):
        item = self.matrix['rows'][1]['comparisons'][0]
        item['metrics']['max_error'] += 1
        with self.assertRaisesRegex(ValueError, 'comparison metrics mismatch'):
            cq.validate_matrix(self.matrix, self.root)

    def test_wrong_linkage(self):
        self.matrix['rows'][0]['comparisons'][0]['capture'] = cq.artifact_ref(
            self.artifacts, 'standalone/gradient.p10', 'committed_ffmpeg_decoded_p10')
        with self.assertRaisesRegex(ValueError, 'packet linkage mismatch'):
            cq.validate_matrix(self.matrix, self.root)

    def test_wrong_packet_role(self):
        self.matrix['rows'][0]['packet']['role'] = 'legacy_gopro_packet'
        with self.assertRaisesRegex(ValueError, 'packet role mismatch'):
            cq.validate_matrix(self.matrix, self.root)

    def test_json_scope_types(self):
        for field, value in [('gop', True), ('gop', 1.0), ('bit_depth', 10.0),
                             ('bit_depth', True), ('scan', 1), ('geometry', []),
                             ('range', None), ('chroma_siting', False), ('pixel_format', 0)]:
            broken = json.loads(json.dumps(self.matrix))
            broken['rows'][0]['scope'][field] = value
            with self.assertRaisesRegex(ValueError, 'invalid scope type: ' + field):
                cq.validate_matrix(broken, self.root)


# These controls require a process-instance token, which is provided by
# Windows creation times, Linux procfs and macOS libproc. Other platforms
# still run the command/channel controls; missing identity coverage is an
# explicit skip.
requires_process_identity = unittest.skipUnless(
    sys.platform in ('win32', 'darwin') or Path('/proc/self').is_dir(),
    'process-instance identity requires Windows, Linux procfs or macOS libproc')


class DescendantWitness:
    """A closed-pipe child must start, answer, and then lose its own socket.

    Only the disposable descendant owns the connected endpoint. The parent
    waits up to PARENT_GUARD so the readiness challenge normally completes
    before it exits, but this socket - never the parent's exit code - decides
    whether the descendant really ran. Its 30-second watchdog cannot explain
    an EOF accepted within our ten-second observation window; watchdog expiry
    also sends an explicit failure byte. Finally cleanup uses this separate
    socket, never a reaped process or recycled process-group ID.

    Both windows start at the launch recorded by command(), so a runner the
    host scheduled late is never reported as a containment failure.

    ``inherit_capture`` instead lets the descendant keep the parent's captured
    stdout/stderr open. The readiness challenge still proves the descendant
    ran; the bounded deadline then proves the runner timed out rather than
    returned, and the same socket remains the containment witness.

    This socket only ever proves the channel ended. Where an assertion
    promises a process exit, the synthetic processes report their own PID and
    that exit is observed directly by ``observe_process_exit``; an endpoint
    close alone is the cleanup signal, never an exit.
    """
    RUN_TIMEOUT = 5
    PARENT_GUARD = 2
    OBSERVATION_WINDOW = 10
    PUBLICATION_DEADLINE = 10
    ANNOUNCEMENT_DEADLINE = 10
    # The accept poll only re-checks the launch-anchored window; the window
    # itself, not this interval, bounds how long the fixture waits.
    ACCEPT_POLL = 0.1
    CLEANUP_POLL = .05

    def __init__(self, *, inherit_capture=False, answer_delay=0,
                 run_timeout=None):
        self.inherit_capture = inherit_capture
        # The descendant answers the readiness challenge after this delay, so
        # a control can hold readiness past a short poll while the fixture's
        # own channel deadline still bounds the wait.
        self.answer_delay = answer_delay
        # The one deadline this fixture reports for its whole channel.
        self.run_timeout = self.RUN_TIMEOUT if run_timeout is None else run_timeout
        self.temp = tempfile.TemporaryDirectory()
        self.marker = Path(self.temp.name) / 'ready'
        self.listener = socket.socket()
        try:
            self.listener.bind(('127.0.0.1', 0))
            self.listener.listen(1)
            self.listener.settimeout(self.run_timeout)
        except BaseException:
            self.listener.close()
            self.temp.cleanup()
            raise
        self.connection = None
        self.readiness_error = None
        self.ready = False
        self.survival_ack = False
        self.lock = threading.Lock()
        self.closing = False
        self.accepted = threading.Event()
        self.started = time.monotonic()
        # A loaded host may schedule the runner long after this fixture was
        # built. Readiness and containment windows therefore start at the
        # launch recorded by command(), never here; a control that connects
        # without command() falls back to construction.
        self.launched = None
        # Once a test asserts containment there is no further scheduling
        # delay to wait out: a fixture that was never launched falls back to
        # the construction anchor instead of waiting for command() forever.
        self.requiring_launch = False
        self.thread = threading.Thread(target=self._handshake, daemon=True)
        # A separate private channel for the synthetic parent's own lifetime.
        # The omission mutant signals only the runner's anchor, so this parent
        # can outlive its runner; it is stopped here by our own stop byte, and
        # that close is the cleanup signal. No signal is ever sent to a PID,
        # so a recycled identifier cannot be hit; where an assertion promises
        # the parent's exit, that exit is observed through its own report.
        self.stop_listener = socket.socket()
        try:
            self.stop_listener.bind(('127.0.0.1', 0))
            self.stop_listener.listen(1)
            self.stop_listener.settimeout(self.run_timeout)
        except BaseException:
            self.stop_listener.close()
            self.listener.close()
            self.temp.cleanup()
            raise
        self.parent_connection = None
        self.parent_alive = self.parent_closed = False
        self.parent_stop_attempted = False
        self.parent_pid = self.descendant_pid = None
        self.parent_identity = self.descendant_identity = None
        self.close_evidence = self.cleanup_error = None
        # Set once command() has produced a launcher: a caller may then
        # already have started a synthetic parent against this fixture,
        # even if the channel deadline expired before it reported.
        self.commanded = False
        self.parent_thread = threading.Thread(target=self._accept_parent, daemon=True)

    def __enter__(self):
        self.parent_thread.start()
        self.thread.start()
        return self

    @staticmethod
    def wait_until(predicate, seconds=2):
        deadline = time.monotonic() + seconds
        while not predicate():
            if time.monotonic() >= deadline:
                return False
            time.sleep(.01)
        return True

    @classmethod
    def wait_for_event(cls, event, deadline):
        """Wait bounded for a test-harness synchronization event.

        This is only a test-harness ordering witness. It never replaces a
        production timeout or containment assertion: its deadline is a
        separate bound, so scheduling the fixture's writer thread is not
        charged to the cleanup deadline under test. A writer that really
        hangs still fails at this bound.
        """
        while not event.is_set():
            if time.monotonic() >= deadline:
                return False
            time.sleep(cls.CLEANUP_POLL)
        return True

    @staticmethod
    def receive(connection, count, deadline):
        value = bytearray()
        while len(value) < count:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError('descendant witness deadline expired')
            connection.settimeout(remaining)
            chunk = connection.recv(count - len(value))
            if not chunk:
                break
            value.extend(chunk)
        return bytes(value)

    def _deadline(self, window):
        anchor = self.launched
        if anchor is None:
            anchor = self.started
        return anchor + window

    def report_source(self):
        """The prelude a synthetic process uses to report who it is.

        A PID alone is reused, so the process also reports the identity of
        its own instance, read through the observer's own ``instance_token``:
        one definition, so the two sides cannot disagree about the format.
        One report is one complete PID/token pair, published atomically: a
        temporary sibling is written and replaced into place, so a reader
        never sees a numeric prefix, a tokenless or a half-written report.
        The synthetic process loads only that small identity module, not this
        whole test module, so its readiness bootstrap no longer consumes the
        deadline that the inherited-pipe run also uses as its timeout.
        """
        return '''import importlib.util, os, pathlib, time

def _publish(path, text):
    path = pathlib.Path(path)
    temporary = pathlib.Path(str(path) + '.tmp')
    temporary.write_text(text, encoding='utf-8')
    deadline = time.monotonic() + 1
    while True:
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(.01)

def _report(suffix):
    spec = importlib.util.spec_from_file_location('_process_identity', %r)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    token = module.instance_token(os.getpid())
    _publish(%r + suffix, str(os.getpid()) + '\\n' + token + '\\n')
    return token
''' % (str(Path(process_identity.__file__).resolve()), str(self.marker))

    @staticmethod
    def _parse_pid(text):
        """The positive PID a report line names, or None.

        Only canonical ASCII decimal digits naming a positive number within
        this platform's representable PID range are a PID: a sign, whitespace,
        an underscore, a leading zero, a non-ASCII digit, a shorter number
        or one longer than the range is never read as one. The digit count
        is checked before conversion, so an overlong number cannot raise.
        """
        if not (text and text.isascii() and text.isdigit()):
            return None
        if len(text) > len(str(MAXIMUM_PID)):
            return None
        value = int(text)
        if value < 1 or value > MAXIMUM_PID or str(value) != text:
            return None
        return value

    @staticmethod
    def _read_text(path):
        """Read a published report, or None when it is absent or unreadable.

        Invalid UTF-8 or an unreadable file is unresolved, just like a
        missing report: it is never a malformed pair to parse and never
        an exception that escapes the cleanup wait.
        """
        try:
            return path.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            return None

    @classmethod
    def _parse_report(cls, text):
        """The complete PID/token pair a report holds, or None.

        A report is exactly one positive PID line and one instance-token
        line. A tokenless, empty, partial or otherwise malformed report is
        unresolved: it is never a PID and never an instance token.
        """
        lines = text.splitlines()
        if len(lines) != 2:
            return None
        pid = cls._parse_pid(lines[0])
        token = lines[1]
        if pid is None or not token or any(ch.isspace() for ch in token):
            return None
        return pid, token

    def reported_pid(self, suffix):
        """Read the PID a synthetic process reported, bounded and never guessed.

        Both synthetic processes publish their PID and identity before they
        announce themselves, so this is their identity rather than an
        inference from the channel. Only a canonical positive PID line is a
        reported PID; a partial, non-positive or unreadable report is
        unresolved and claims nothing: ``None`` keeps the caller from
        promising an exit it cannot observe.
        """
        path = Path(str(self.marker) + suffix)
        def reported():
            text = self._read_text(path)
            if text is None:
                return None
            lines = text.splitlines()
            return self._parse_pid(lines[0]) if lines else None
        if not self.wait_until(lambda: reported() is not None, 2):
            return None
        return reported()

    def reported_identity(self, suffix):
        """Read the instance token a synthetic process reported for itself.

        The token is published in the same atomic pair as the PID that
        names it, so a token always belongs to a reported positive PID.
        A tokenless, empty or malformed report is never a token: without
        one nothing binds the number to the started child.
        """
        path = Path(str(self.marker) + suffix)
        def reported():
            text = self._read_text(path)
            if text is None:
                return None
            report = self._parse_report(text)
            return report[1] if report is not None else None
        if not self.wait_until(lambda: reported() is not None, 2):
            return None
        return reported()

    def read_report(self, suffix):
        """Read a reported PID and instance token without waiting.

        A report is one complete pair published atomically, so it is either
        complete or absent. A tokenless, numeric-prefix, non-positive,
        undecodable or otherwise malformed report is unresolved and never
        read as a PID.
        """
        path = Path(str(self.marker) + suffix)
        text = self._read_text(path)
        if text is None:
            return None
        return self._parse_report(text)

    def read_spawn_phase(self):
        """Read the spawn phase a parent published before it spawned.

        The parent publishes this complete phase atomically before the
        spawn and the complete child record after it. Returns
        ``('pending', token)`` for a published phase, ``('absent', None)``
        when no phase was published and ``('invalid', None)`` for an
        unreadable, undecodable or malformed one; only an absent phase
        after an observed parent exit proves no spawn was started.
        """
        path = Path(str(self.marker) + '.child.state')
        try:
            text = path.read_text(encoding='utf-8')
        except FileNotFoundError:
            return 'absent', None
        except (OSError, UnicodeDecodeError):
            return 'invalid', None
        lines = text.splitlines()
        if len(lines) != 2 or lines[0] != 'spawning':
            return 'invalid', None
        token = lines[1]
        if not token or any(ch.isspace() for ch in token):
            return 'invalid', None
        return 'pending', token

    def wait_for_report(self, suffix, deadline):
        """Wait, bounded, for a synthetic process to report itself."""
        while True:
            report = self.read_report(suffix)
            if report is not None:
                return report
            if time.monotonic() >= deadline:
                return None
            time.sleep(self.CLEANUP_POLL)

    def wait_for_child_exit(self, child_pid, deadline):
        """Wait, bounded, for the descendant's own report and exit.

        The descendant publishes its own complete PID/token pair before it
        connects. Where the parent recorded the descendant's PID, the
        self-report must carry that same PID before its token is passed to
        the observer. A report that is absent, malformed or names another
        PID is unresolved within the same deadline: it is never proof of
        exit and never ends this wait early.
        """
        while True:
            descendant = self.read_report('.pid')
            if (descendant is not None
                    and (child_pid is None or descendant[0] == child_pid)):
                remaining = max(0.0, deadline - time.monotonic())
                if observe_process_exit(
                        descendant[0], min(remaining, self.CLEANUP_POLL),
                        identity=descendant[1]):
                    return
            if time.monotonic() >= deadline:
                return
            time.sleep(self.CLEANUP_POLL)

    def wait_for_started_processes(self, deadline):
        """Bound the synthetic processes a prepared ``command`` may still start.

        A control that expires the channel deadline before the descendant
        connects leaves the caller's synthetic parent and descendant
        still starting. Each publishes its complete PID/token pair into
        the marker directory before it connects, and the parent publishes
        its spawn record atomically in two phases: the pending phase
        before the spawn, and the child's PID paired with the parent's
        own token after it. Removing that directory while either is
        writing makes ``rmdir`` see an entry it could not have listed.

        Wait up to ``deadline`` for the parent's report, observe the
        parent's exit and, where the parent published a spawn phase,
        wait for the descendant's own report and exit. Only a parent
        that exited before publishing any spawn phase never spawned a
        descendant: a pending, malformed or failed spawn record is never
        read as childless, and an absent, malformed or mismatched
        descendant report is unresolved, never proof of exit. This wait
        only orders the directory removal and decides no test verdict.
        """
        if not self.commanded:
            return
        parent = self.wait_for_report('.parent', deadline)
        if parent is None:
            return
        parent_pid, parent_token = parent
        parent_exited = observe_process_exit(
            parent_pid, max(0.0, deadline - time.monotonic()),
            identity=parent_token)
        child = self.read_report('.child')
        if child is not None and child[1] == parent_token:
            self.wait_for_child_exit(child[0], deadline)
            return
        if not parent_exited:
            # The parent was still running at the bound, so a spawn may
            # still follow: only the deadline ends this wait.
            self.wait_for_child_exit(None, deadline)
            return
        phase, _ = self.read_spawn_phase()
        if child is None and phase == 'absent':
            # The parent exited before it published any pending spawn
            # phase, and a spawn only follows that phase: no child was
            # started.
            return
        # A pending or malformed spawn phase, or a record not bound to
        # this parent's instance: only the descendant's own report can
        # name it, so wait for that report within the same deadline.
        self.wait_for_child_exit(None, deadline)

    def remove_marker_directory(self, deadline):
        """Remove the marker directory, retrying inside the bound.

        A report written by a starting synthetic process after the
        directory was listed and before it was removed makes ``rmdir``
        raise a non-empty-directory error (observed hosted on Linux),
        and the directory stays because the removal stopped before it
        finished. TemporaryDirectory.cleanup() detaches its finalizer
        before removing on Python 3.9, so a second call is a silent
        no-op and leaves the directory behind; retry with shutil.rmtree
        after that first failure. Retry until the directory is gone;
        when the bound is reached the last error is raised, so a
        removal that cannot succeed is never reported as success.
        """
        try:
            self.temp.cleanup()
        except FileNotFoundError:
            return
        except OSError:
            pass
        else:
            if not os.path.exists(self.temp.name):
                return
        while True:
            try:
                shutil.rmtree(self.temp.name)
                return
            except FileNotFoundError:
                return
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(self.CLEANUP_POLL)

    def witness_channel_close(self, connection, seconds):
        """Send STOP and report whether the peer closed its own endpoint.

        Only the peer owns this endpoint, so a clean EOF, a reset or a Winsock
        abort (Windows reports a force-terminated peer as WSAECONNABORTED
        10053 on the next send or read) all mean its process released the
        socket; the evidence records whether that close came before or after
        STOP was sent. Neither is an acknowledgement: an expired observation
        window is never a close, and a timeout is never a pass.

        This is the release cleanup acts on. It proves the channel ended, not
        that the process exited, so an assertion that promises a process exit
        observes that exit directly through ``observe_process_exit``.
        """
        self.close_evidence = None
        try:
            connection.sendall(b'S')
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            self.close_evidence = 'closed before STOP'
            return True
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                if self.receive(connection, 1, deadline) == b'':
                    self.close_evidence = 'EOF after STOP'
                    return True
            except (ConnectionAbortedError, ConnectionResetError):
                self.close_evidence = 'closed after STOP'
                return True
            except socket.timeout:
                break
        return False

    def _accept_until_closing(self, listener, seconds=None, *,
                              launch_anchored=False):
        # Closing a listening socket from another thread need not interrupt
        # accept() on every platform. Keep the admission deadline, but
        # observe cleanup's closing flag within its shorter join budget.
        # For the witness listener the admission window starts at the launch
        # recorded by command(); until a launch is recorded there is no child
        # to bound, so the fixture waits for the test instead of turning a
        # scheduler delay into a readiness failure.
        deadline = None
        if not launch_anchored:
            limit = self.run_timeout if seconds is None else seconds
            deadline = time.monotonic() + limit
        while not self.closing:
            timeout = self.ACCEPT_POLL
            if launch_anchored:
                if self.launched is not None or self.requiring_launch:
                    remaining = self._deadline(self.run_timeout) - time.monotonic()
                    if remaining <= 0:
                        raise socket.timeout('witness accept deadline expired')
                    timeout = min(self.ACCEPT_POLL, remaining)
            else:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise socket.timeout('witness accept deadline expired')
                timeout = min(self.ACCEPT_POLL, remaining)
            listener.settimeout(timeout)
            try:
                return listener.accept()
            except socket.timeout:
                pass
        raise OSError('witness listener closing')

    def _handshake(self):
        try:
            connection, _ = self._accept_until_closing(
                self.listener, launch_anchored=True)
            with self.lock:
                if self.closing:
                    connection.close()
                    return
                self.connection = connection
                self.accepted.set()
            deadline = self._deadline(self.run_timeout)
            ready = self._receive_handshake(5, deadline)
            if ready is None:
                return
            if ready != b'READY':
                raise AssertionError('descendant readiness missing')
            self.connection.sendall(b'P')
            answer = self._receive_handshake(1, deadline)
            if answer is None:
                return
            if answer != b'A':
                raise AssertionError('descendant readiness challenge failed')
            self.ready = True
            self.connection.sendall(b'G')
        except Exception:
            self.readiness_error = 'descendant readiness handshake failed'

    def _receive_handshake(self, count, deadline):
        # shutdown() need not wake a recv() blocked in another thread on
        # every platform; Winsock leaves the pending read until its timeout.
        # Read in short slices so cleanup's closing flag ends the handshake
        # reader within the bounded join, keeping the original deadline.
        value = bytearray()
        while len(value) < count:
            with self.lock:
                if self.closing:
                    return None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError('descendant witness deadline expired')
            self.connection.settimeout(min(0.1, remaining))
            try:
                chunk = self.connection.recv(count - len(value))
            except socket.timeout:
                continue
            if not chunk:
                break
            value.extend(chunk)
        return bytes(value)

    def wait_for_readiness(self, test):
        """Wait on the readiness handshake itself, not a separate short poll.

        The handshake thread ends when it accepted the descendant, read its
        READY, answered the challenge and released it, or when this fixture's
        own channel deadline expired. Joining it is the causal wait, so a
        descendant that started is never reported as a launch failure because
        an unrelated poll deadline passed first; an expired channel still
        fails and names the handshake, never a silent pass.
        """
        deadline = self._deadline(self.run_timeout)
        self.thread.join(max(0.0, deadline - time.monotonic()) + 1)
        if self.readiness_error is not None:
            test.fail('descendant readiness handshake failed')
        if self.thread.is_alive():
            test.fail('descendant readiness handshake incomplete')
        test.assertTrue(self.ready, 'descendant never became ready')

    def command(self, *, hold_on_stop=False):
        # Everything the child does is bounded from this launch, so a runner
        # the host scheduled late is not reported as a containment failure.
        self.launched = time.monotonic()
        # Child stdout/stderr are closed capture pipes. The socket is its only
        # liveness witness and remains open until the child process exits.
        # The child also reports its own PID: the socket only ever shows the
        # channel closing, so its exit is read from the process itself.
        # ``hold_on_stop`` models a peer that closes its endpoint and keeps
        # running, as an aborted host socket does; only the direct exit
        # observation can tell those apart.
        self.commanded = True
        child = self.report_source() + ('''import socket, sys, time
_report('.pid')
s = socket.create_connection(('127.0.0.1', %d), timeout=5)
s.settimeout(30)
time.sleep(%r)
s.sendall(b'READY')
if s.recv(1) != b'P': sys.exit(2)
s.sendall(b'A')
if s.recv(1) != b'G': sys.exit(3)
ready = pathlib.Path(%r)
pending = ready.with_suffix('.pending')
pending.write_bytes(b'READY')
pending.replace(ready)
deadline = time.monotonic() + 30
while True:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        s.sendall(b'X')
        sys.exit(4)
    s.settimeout(remaining)
    try:
        message = s.recv(1)
    except socket.timeout:
        s.sendall(b'X')
        sys.exit(4)
    if message == b'P':
        s.sendall(b'A')
    elif message in (b'S', b''):
        %s
    else:
        sys.exit(5)
''' % (self.listener.getsockname()[1], self.answer_delay, str(self.marker),
       's.close(); time.sleep(3)' if hold_on_stop else 'sys.exit(0)'))
        flags = ['-B'] + (['-O'] if sys.flags.optimize else [])
        # The parent owns its own private stop channel, so a fixture can stop
        # it without a PID, group or the descendant's socket. It reports its
        # own PID as well, so a fixture that launched it observes that very
        # exit instead of inferring one from the channel.
        # ``inherit_capture`` instead lets the descendant keep the parent's
        # captured stdout/stderr open, so the bounded run outlives the parent.
        capture = ('' if self.inherit_capture else
                   ', stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL')
        parent = self.report_source() + ('''import socket, subprocess, sys, time
token = _report('.parent')
def _hold(stop):
    while True:
        try:
            message = stop.recv(1)
        except OSError:
            return
        if message in (b'S', b''):
            return
stop = socket.create_connection(('127.0.0.1', %d), timeout=5)
stop.settimeout(30)
stop.sendall(b'P')
# The spawn record is one complete pair published atomically in two
# phases: the pending phase is published before the spawn, so a parent
# that never published it never reached Popen, and the complete record
# pairs the descendant's PID with this parent's own instance token.
_publish(%r, 'spawning\\n' + token + '\\n')
child = subprocess.Popen([sys.executable] + %r + ['-c', %r],
    stdin=subprocess.DEVNULL%s, close_fds=True)
_publish(%r, str(child.pid) + '\\n' + token + '\\n')
# Waiting only orders the parent's exit after readiness. The witness
# socket, not this process, decides whether the descendant really
# started, so a slow child is never misreported as a launch failure.
deadline = time.monotonic() + %r
ready = pathlib.Path(%r)
while time.monotonic() < deadline:
    try:
        # The rename is briefly visible before its share handle settles;
        # reading is the only readiness check that cannot report a file
        # that Windows then refuses to open.
        if ready.read_bytes() == b'READY':
            break
    except (FileNotFoundError, PermissionError):
        pass
    time.sleep(.005)
sys.stdout.write('ready')
''' % (self.stop_listener.getsockname()[1],
       str(self.marker) + '.child.state', flags, child, capture,
       str(self.marker) + '.child', self.PARENT_GUARD, str(self.marker)))
        return [sys.executable] + flags + ['-c', parent]

    def _accept_parent(self):
        try:
            connection, _ = self._accept_until_closing(
                self.stop_listener, self.ANNOUNCEMENT_DEADLINE)
            with self.lock:
                if self.closing:
                    connection.close()
                    return
                self.parent_connection = connection
                connection.settimeout(self.ANNOUNCEMENT_DEADLINE)
            self.parent_alive = self.receive(
                connection, 1,
                time.monotonic() + self.ANNOUNCEMENT_DEADLINE) == b'P'
        except (OSError, AssertionError):
            pass

    def wait_for_parent_announcement(self, test, process=None, seconds=None):
        """Wait, bounded, for the synthetic parent to announce itself.

        The announcement is a harness synchronization step, not a cleanup
        deadline: a parent that is slow to start must not fail as though the
        channel deadline or the production check had failed. Its bound is
        ``ANNOUNCEMENT_DEADLINE`` unless ``seconds`` names another one, and
        the fixture accepts the announcement within the same bound. A
        ``process`` that already exited without announcing is an early
        exit, named at once with its status, never reported as a slow
        startup; a process still alive and silent at the bound fails as a
        delayed startup. This wait decides no process-exit claim; where an
        assertion promises the parent's exit, ``stop_parent`` observes that
        exit directly.
        """
        bound = self.ANNOUNCEMENT_DEADLINE if seconds is None else seconds
        deadline = time.monotonic() + bound
        while not (self.parent_connection is not None and self.parent_alive):
            if process is not None:
                status = process.poll()
                if status is not None:
                    test.fail('synthetic parent exited before announcing itself '
                              '(exit %s)' % status)
            if time.monotonic() >= deadline:
                test.fail('synthetic parent did not announce itself within %.2f s'
                          % bound)
            time.sleep(.01)

    def stop_parent(self, test):
        """Stop the synthetic parent through this fixture's own channel.

        A runner may leave this parent alive (the omission mutant signals only
        its anchor) or may already have terminated it. The stop byte goes over
        the private connection the parent alone opened, so a witnessed close of
        that endpoint is the release cleanup needs; no signal is ever sent to a
        PID and a read timeout is never a pass.

        That close only proves the channel ended. Where this fixture launched
        the synthetic parent, the parent reports its own PID and its exit is
        then observed directly; the peer arms below own their endpoint in this
        process and therefore claim only the close.
        """
        connection = self.parent_connection
        test.assertIsNotNone(connection, 'synthetic parent never connected')
        self.parent_thread.join(timeout=2)
        test.assertTrue(self.parent_alive, 'synthetic parent never announced itself')
        self.parent_stop_attempted = True
        self.parent_closed = self.witness_channel_close(connection, 5)
        test.assertTrue(self.parent_closed,
                        'synthetic parent endpoint did not close after STOP')
        self.parent_pid = self.reported_pid('.parent')
        if self.parent_pid is not None:
            self.parent_identity = self.reported_identity('.parent')
            test.assertIsNotNone(self.parent_identity,
                                 'synthetic parent identity not reported')
            test.assertTrue(observe_process_exit(self.parent_pid, 5,
                                                identity=self.parent_identity),
                            'synthetic parent did not exit after STOP')

    def stop_descendant(self, test):
        """Stop the ready descendant and observe its own exit.

        The stop byte closes its endpoint, which is the cleanup signal; that
        close alone is not a process exit, so the descendant's own PID is read
        from its report and its exit is observed directly within a bound.
        """
        connection = self.connection
        test.assertIsNotNone(connection, 'descendant never connected')
        if not self.witness_channel_close(connection, 2):
            test.fail('descendant endpoint did not close after STOP')
        self.descendant_pid = self.reported_pid('.pid')
        if self.descendant_pid is None:
            test.fail('descendant never reported its own process')
        self.descendant_identity = self.reported_identity('.pid')
        if self.descendant_identity is None:
            test.fail('descendant never reported its own identity')
        if not observe_process_exit(self.descendant_pid, 2,
                                    identity=self.descendant_identity):
            test.fail('descendant termination not witnessed')

    def assert_contained(self, test):
        # The run may itself consume the whole deadline, so readiness gets
        # the same bound rather than a shorter second one.
        with self.lock:
            self.requiring_launch = True
        self.thread.join(timeout=self.RUN_TIMEOUT)
        test.assertFalse(self.thread.is_alive(), 'descendant handshake incomplete')
        test.assertIsNone(self.readiness_error, 'descendant readiness missing')
        test.assertTrue(self.ready, 'descendant readiness missing')
        deadline = self._deadline(self.OBSERVATION_WINDOW)
        test.assertLess(time.monotonic(), deadline, 'descendant observation expired')
        try:
            self.connection.sendall(b'P')
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass
        try:
            reply = self.receive(self.connection, 1, min(deadline, time.monotonic() + 2))
        except (ConnectionAbortedError, ConnectionResetError):
            # Windows aborts/resets the socket on forced termination.
            reply = b''
        except socket.timeout:
            test.fail('descendant termination not witnessed')
        self.survival_ack = reply == b'A'
        test.assertLess(time.monotonic(), deadline, 'descendant observation expired')
        test.assertEqual(reply, b'', 'descendant survived cleanup')
        # The channel above only shows the descendant's endpoint closing. Its
        # own exit is observed directly, bounded by the same window.
        self.descendant_pid = self.reported_pid('.pid')
        test.assertIsNotNone(self.descendant_pid,
                             'descendant never reported its own process')
        self.descendant_identity = self.reported_identity('.pid')
        test.assertIsNotNone(self.descendant_identity,
                             'descendant never reported its own identity')
        test.assertTrue(observe_process_exit(
            self.descendant_pid, max(0.0, min(2, deadline - time.monotonic())),
            identity=self.descendant_identity),
            'descendant termination not witnessed')

    def __exit__(self, *exc):
        try:
            self.cleanup()
        except BaseException as error:
            # Cleanup must never replace the failure that brought us here: an
            # aborted peer socket, reported as WSAECONNABORTED (10053), used to
            # mask the real assertion as a stop was repeated in here.
            if exc and exc[0] is not None:
                self.cleanup_error = error
            else:
                raise

    def cleanup(self):
        with self.lock:
            self.closing = True
            connection = self.connection
        try:
            # Interrupt a pending accept/READY read before joining. No second
            # reader may compete with the handshake for the same endpoint.
            try:
                self.listener.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.listener.close()
            interrupted = self.thread.is_alive()
            if (self.parent_connection is not None and not self.parent_closed
                    and not self.parent_stop_attempted):
                try:
                    self.parent_connection.sendall(b'S')
                except OSError:
                    # Closing this endpoint is enough to release the parent.
                    pass
            if interrupted and connection is not None:
                try:
                    connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                # Keep the descriptor valid while the reader wakes from recv.
                # The finally block closes it after the bounded join.
            self.thread.join(timeout=2)
            if self.parent_connection is not None:
                self.parent_connection.close()
            try:
                self.stop_listener.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.stop_listener.close()
            self.parent_thread.join(timeout=2)
            if self.thread.is_alive():
                raise AssertionError('descendant handshake did not stop')
            # STOP is meaningful only after an acknowledged handshake. A peer
            # that already closed before READY must only be closed locally;
            # another read can raise Winsock WSAECONNABORTED (10053).
            if (connection is not None and not interrupted and self.ready
                    and self.readiness_error is None):
                try:
                    connection.settimeout(2)
                    connection.sendall(b'S')
                    try:
                        connection.shutdown(socket.SHUT_WR)
                    except OSError as error:
                        if error.errno not in (errno.ENOTCONN, 10057):
                            raise
                    deadline = time.monotonic() + 2
                    for _ in range(8):
                        if self.receive(connection, 1, deadline) == b'':
                            break
                    else:
                        raise AssertionError('descendant fixture did not stop')
                except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                    pass
        finally:
            if connection is not None:
                connection.close()
            # Closing the channel releases a descendant that is waiting on
            # it; the marker directory is then removed only after the
            # bounded wait for any synthetic process still starting and
            # after a bounded retry of the removal itself.
            wait_deadline = time.monotonic() + self.RUN_TIMEOUT
            self.wait_for_started_processes(wait_deadline)
            # The removal retry has its own bound: a process that consumed
            # the wait above still releases the handles that make rmdir
            # fail with a non-empty directory error (WinError 145) inside
            # this window instead of leaving the first error unwrapped.
            self.remove_marker_directory(time.monotonic() + self.RUN_TIMEOUT)


class ProcessControls(unittest.TestCase):
    def run_tool(self, source, **kwargs):
        from compat_process import run_bounded
        return run_bounded([sys.executable, '-c', source], **kwargs)

    def test_success(self):
        self.assertEqual(self.run_tool("print('ok')"), b'ok\n' if sys.platform != 'win32' else b'ok\r\n')

    def test_scalar_executable_and_pathlike(self):
        for executable in (sys.executable, Path(sys.executable)):
            with self.subTest(executable=type(executable).__name__):
                self.assertEqual(run_bounded(executable, timeout=5), b'')

    def test_stdin_is_empty_and_not_a_console(self):
        # Windows NUL is a character device that MSVCRT reports as a tty, so an
        # interactive child would mistake it for a console (CPython 3.14's
        # _pyrepl spins on console APIs and floods stderr past the byte cap).
        script = ("import sys\n"
                  "data = sys.stdin.buffer.read()\n"
                  "print(sys.stdin.isatty(), len(data))\n")
        expected = b'False 0\n' if sys.platform != 'win32' else b'False 0\r\n'
        self.assertEqual(self.run_tool(script, timeout=5), expected)

    def test_hanging(self):
        with self.assertRaisesRegex(ValueError, '^tool timeout$'):
            self.run_tool('import time; time.sleep(60)', timeout=0.2)

    def test_overflow(self):
        with self.assertRaisesRegex(ValueError, '^tool output limit exceeded$'):
            self.run_tool("import os;\nwhile True: os.write(1,b'x'*4096)", stdout_limit=8192)

    def test_nonzero_secret_banner(self):
        with self.assertRaisesRegex(ValueError, '^tool nonzero exit$'):
            self.run_tool("import sys; print('SECRET_BANNER_PRIVATE'); sys.exit(3)")

    def test_stderr_overflow(self):
        with self.assertRaisesRegex(ValueError, '^tool output limit exceeded$'):
            self.run_tool("import os;\nwhile True: os.write(2,b'x'*4096)", stdout_limit=8192)

    def test_discard_stdout_drains_large_output_without_retaining_it(self):
        # No output is retained. The process still has to reach clean EOF.
        script = "import os;\nfor _ in range(64): os.write(1,b'x'*65536)"
        self.assertEqual(self.run_tool(script, timeout=15, stdout_limit=4096,
                                       discard_stdout=True), b'')
        with self.assertRaisesRegex(ValueError, '^tool output limit exceeded$'):
            self.run_tool(script, timeout=15, stdout_limit=4096)

    def test_discard_stdout_keeps_stderr_bounded_and_sanitized(self):
        with self.assertRaisesRegex(ValueError, '^tool output limit exceeded$') as caught:
            self.run_tool("import os;os.write(2,b'PRIVATE_STDERR_CANARY'+b'x'*8192)",
                          timeout=5, stdout_limit=4096, discard_stdout=True)
        self.assertNotIn('PRIVATE_STDERR_CANARY', str(caught.exception))

    def test_discard_stdout_keeps_exit_and_parameter_validation(self):
        with self.assertRaisesRegex(ValueError, '^tool nonzero exit$'):
            self.run_tool("import sys;print('PRIVATE_STDOUT_CANARY');sys.exit(7)",
                          timeout=5, stdout_limit=4096, discard_stdout=True)
        with self.assertRaisesRegex(ValueError, '^invalid tool budget$'):
            self.run_tool("print('should never execute')", discard_stdout=1)

    def test_reject_any_stderr_is_opt_in_and_keeps_the_default(self):
        # The historical default stays a positive byte cap: one stderr byte
        # with a zero exit is still accepted unless the caller opts in.
        self.assertEqual(self.run_tool("import os;os.write(2,b'x')", timeout=5,
                                       stdout_limit=4096, discard_stdout=True), b'')
        with self.assertRaisesRegex(ValueError, '^tool stderr not permitted$'):
            self.run_tool("import os;os.write(2,b'x')", timeout=5, stdout_limit=4096,
                          discard_stdout=True, reject_any_stderr=True)
        with self.assertRaisesRegex(ValueError, '^invalid tool budget$'):
            self.run_tool("print('should never execute')", reject_any_stderr=1)
        with self.assertRaisesRegex(ValueError, '^tool nonzero exit$'):
            self.run_tool("import sys;sys.exit(7)", timeout=5, stdout_limit=4096,
                          discard_stdout=True, reject_any_stderr=True)

    def test_reject_any_stderr_bounds_a_flood_without_retaining_it(self):
        import tracemalloc
        body = "import os\nfor _ in range(256): os.write(2,b'x'*65536)"
        tracemalloc.start()
        try:
            with self.assertRaisesRegex(ValueError, '^tool stderr not permitted$'):
                self.run_tool(body, timeout=15, stdout_limit=67108864,
                              discard_stdout=True, reject_any_stderr=True)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        # 16 MiB is written; the policy must stop at the first chunk.
        self.assertLess(peak, 1024 * 1024)

    @requires_process_identity
    def test_discard_stdout_still_requires_descendant_pipe_eof(self):
        # Discard mode may drop the captured bytes, not the containment. The
        # descendant keeps the inherited capture pipe open after the parent
        # exits, so the bounded deadline expires. Readiness and termination
        # come from the independent socket; a sentinel observed only after a
        # fixed sleep cannot show that a child was scheduled at all.
        with DescendantWitness(inherit_capture=True) as witness:
            with self.assertRaisesRegex(ValueError, '^tool timeout$'):
                run_bounded(witness.command(), timeout=witness.RUN_TIMEOUT,
                            stdout_limit=4096, discard_stdout=True)
            witness.assert_contained(self)

    def test_discard_stdout_alone_still_requires_descendant_stdout_eof(self):
        # Isolate the discarded stdout pipe: the descendant inherits stdout
        # only, while stderr is /dev/null and reaches EOF when the parent
        # exits. A runner that treats discarded stdout as already finished
        # would succeed with the descendant still alive; the bounded deadline
        # must fire instead.
        child = "import time; time.sleep(30)"
        parent = (
            "import subprocess, sys\n"
            "subprocess.Popen([sys.executable, '-c', %r],\n"
            "    stdin=subprocess.DEVNULL, stdout=None, stderr=subprocess.DEVNULL)\n"
            "print('ready', flush=True)\n" % child)
        with self.assertRaisesRegex(ValueError, '^tool timeout$'):
            self.run_tool(parent, timeout=2.0, stdout_limit=4096,
                          discard_stdout=True)

    def test_malformed_json(self):
        with self.assertRaises(json.JSONDecodeError):
            json.loads(self.run_tool("print('{bad')"))

    def test_launch_error_sanitized(self):
        from compat_process import run_bounded
        with self.assertRaisesRegex(ValueError, '^tool launch failed$'):
            run_bounded(['MISSING_SECRET_PRIVATE_EXECUTABLE'])

    @requires_process_identity
    def test_exited_parent_grandchild_cleanup(self):
        with DescendantWitness() as witness:
            self.assertEqual(run_bounded(witness.command(), timeout=witness.RUN_TIMEOUT), b'ready')
            witness.assert_contained(self)

    def assert_strict_failure(self, runner, argv, timeout, category):
        compile(argv[-1], '<witness parent>', 'exec')
        with self.assertRaises(runner.ToolFailure) as caught:
            runner.run_bounded(argv, timeout=timeout, stdout_limit=4096,
                               discard_stdout=True, reject_any_stderr=True)
        self.assertEqual(caught.exception.primary_category, category)
        self.assertFalse(caught.exception.cleanup_failed)
        self.assertFalse(caught.exception.containment_unconfirmed)

    @requires_process_identity
    def test_strict_timeout_cleans_up_ready_descendant(self):
        with DescendantWitness() as witness:
            argv = witness.command()
            argv[-1] += '\nimport time; time.sleep(30)\n'
            self.assert_strict_failure(compat_process, argv, witness.RUN_TIMEOUT, 'tool timeout')
            witness.assert_contained(self)

    def assert_strict_stderr_failure(self, runner, witness):
        argv = witness.command()
        argv[-1] += "\nimport os\nos.write(2, b'X')\n_hold(stop)\n"
        self.assert_strict_failure(runner, argv, witness.RUN_TIMEOUT, 'tool stderr not permitted')

    @requires_process_identity
    def test_strict_stderr_cleans_up_ready_descendant(self):
        with DescendantWitness() as witness:
            self.assert_strict_stderr_failure(compat_process, witness)
            witness.assert_contained(self)

    def test_strict_timeout_without_descendant_cannot_pass_witness(self):
        with DescendantWitness() as witness:
            argv = [sys.executable, '-c', 'import time; time.sleep(30)']
            self.assert_strict_failure(compat_process, argv, witness.RUN_TIMEOUT, 'tool timeout')
            with self.assertRaisesRegex(AssertionError, 'descendant readiness missing'):
                witness.assert_contained(self)

    @requires_process_identity
    def test_cleanup_omission_is_detected(self):
        # Mutate a disposable copy of the actual runner, not a stand-in model.
        # POSIX still kills/reaps its owned anchor; Windows still assigns its
        # job. Only descendant containment is omitted. The separate witness
        # endpoint stops any surviving child even when an assertion fails.
        source = Path(compat_process.__file__).read_text(encoding='utf-8')
        old, new = (('limits.Basic.Flags = 0x2000', 'limits.Basic.Flags = 0')
                    if os.name == 'nt' else
                    ('os.killpg(anchor.pid, signal.SIGKILL)',
                     'os.kill(anchor.pid, signal.SIGKILL)'))
        self.assertEqual(source.count(old), 1, 'cleanup mutation target changed')
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'compat_process_omission.py'
            path.write_text(source.replace(old, new), encoding='utf-8')
            spec = importlib.util.spec_from_file_location('compat_process_omission', path)
            mutant = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mutant)
            for inherit_capture, discard_stdout in ((False, False), (True, False),
                                                   (True, True)):
                with self.subTest(inherit_capture=inherit_capture,
                                  discard_stdout=discard_stdout), \
                     DescendantWitness(inherit_capture=inherit_capture) as witness:
                    try:
                        if inherit_capture:
                            # The surviving descendant keeps the inherited
                            # capture pipe open, so the run itself times out;
                            # discarded stdout changes neither that deadline
                            # nor the survival this fixture witnesses.
                            with self.assertRaisesRegex(ValueError, '^tool timeout$'):
                                mutant.run_bounded(witness.command(),
                                                   timeout=witness.RUN_TIMEOUT,
                                                   discard_stdout=discard_stdout)
                        else:
                            self.assertEqual(mutant.run_bounded(witness.command(),
                                                                timeout=witness.RUN_TIMEOUT), b'ready')
                        with self.assertRaisesRegex(AssertionError, 'descendant survived cleanup'):
                            witness.assert_contained(self)
                        self.assertTrue(witness.survival_ack, 'omission must leave a live answering child')
                    finally:
                        # The omission signals only the anchor, so this parent
                        # can outlive it. Stop it through the fixture channel
                        # even when the assertion above failed, and witness
                        # both exits.
                        witness.stop_parent(self)
                        witness.stop_descendant(self)
            with DescendantWitness() as witness:
                self.assert_strict_stderr_failure(mutant, witness)
                try:
                    # This arm's anchor is force-terminated while it is alive,
                    # so a descendant that never answers is not proof of
                    # containment and no survival is demanded here: the arms
                    # above, whose anchor exits by itself, prove the mutation
                    # leaves a live answering child.
                    try:
                        witness.assert_contained(self)
                    except AssertionError as error:
                        self.assertIn('descendant survived cleanup', str(error))
                finally:
                    witness.stop_parent(self)
                    witness.stop_descendant(self)
        # Restored production code must pass the same witness immediately.
        self.test_exited_parent_grandchild_cleanup()
        self.test_inherited_pipe_descendant()
        self.test_strict_stderr_cleans_up_ready_descendant()

    def connecting_parent(self, witness):
        """A synthetic parent endpoint that announces itself, then waits."""
        peer = socket.create_connection(witness.stop_listener.getsockname(), timeout=2)
        self.addCleanup(peer.close)
        peer.sendall(b'P')
        witness.wait_for_parent_announcement(self)
        return peer

    def start_running_parent(self, witness):
        """A peer that closes its endpoint on STOP and keeps running.

        An abort inside the peer's own host software (Winsock 10053) leaves
        exactly this state: the channel is gone while the process is not.
        """
        script = witness.report_source() + ('''import socket, time
_report('.parent')
stop = socket.create_connection(('127.0.0.1', %d), timeout=5)
stop.sendall(b'P')
stop.close()
time.sleep(10)
''' % (witness.stop_listener.getsockname()[1],))
        process = subprocess.Popen([sys.executable, '-c', script],
                                   stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        self.addCleanup(process.wait, 10)
        self.addCleanup(process.kill)
        return process

    def start_delayed_parent(self, witness, delay):
        """A parent that announces itself only after ``delay``, then exits on STOP."""
        script = witness.report_source() + ('''import socket, sys, time
_report('.parent')
time.sleep(%r)
stop = socket.create_connection(('127.0.0.1', %d), timeout=5)
stop.sendall(b'P')
stop.settimeout(30)
while True:
    try:
        message = stop.recv(1)
    except OSError:
        sys.exit(0)
    if message in (b'S', b''):
        sys.exit(0)
''' % (delay, witness.stop_listener.getsockname()[1],))
        process = subprocess.Popen([sys.executable, '-c', script],
                                   stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        self.addCleanup(process.wait, 10)
        self.addCleanup(process.kill)
        return process

    @staticmethod
    def abort(peer):
        # A reset instead of a graceful FIN, as a terminated host process
        # leaves it; native Windows reports it as WSAECONNABORTED (10053).
        peer.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('ii', 1, 0))
        peer.close()

    def test_fixture_witnesses_a_parent_that_aborts_before_stop(self):
        # Old fixture: `stop_parent` accepted only ConnectionResetError, so a
        # peer released with a reset or abort raised out of the finally block.
        # This peer is owned by the test process itself, so this arm proves
        # the endpoint close it is named for and claims no process exit.
        with DescendantWitness() as witness:
            peer = self.connecting_parent(witness)
            self.abort(peer)
            witness.stop_parent(self)
            self.assertTrue(witness.parent_closed, 'endpoint close not witnessed')
            self.assertIn(witness.close_evidence,
                          ('closed before STOP', 'closed after STOP'))
            self.assertIsNone(witness.parent_pid,
                              'a test-owned peer must not be reported as a process')

    def test_fixture_witnesses_a_winsock_abort_after_stop(self):
        # The reported native traceback reads WSAECONNABORTED (10053) on the
        # read that follows STOP. The endpoint is the parent's alone, so that
        # abort is its release; the old fixture raised it out of the finally.
        with DescendantWitness() as witness:
            self.connecting_parent(witness)
            witness.receive = mock.Mock(side_effect=ConnectionAbortedError(
                10053, 'synthetic closed peer'))
            witness.stop_parent(self)
            self.assertTrue(witness.parent_closed, 'endpoint close not witnessed')
            self.assertEqual(witness.close_evidence, 'closed after STOP')

    def test_fixture_witness_does_not_infer_a_close_from_a_timeout(self):
        # A live peer that never answers STOP must stay a failure, never a pass.
        with DescendantWitness() as witness:
            self.connecting_parent(witness)
            self.assertFalse(
                witness.witness_channel_close(witness.parent_connection, 1))
            self.assertIsNone(witness.close_evidence)

    @requires_process_identity
    def test_stop_parent_requires_the_parent_process_to_exit(self):
        # Winsock WSAECONNABORTED (10053) is an abort in the peer's own host
        # software: a peer can release its endpoint and keep running. This
        # parent closes its endpoint on STOP and stays alive, exactly as the
        # review describes, so the endpoint close alone must not stand in for
        # a process exit and the direct exit observation has to fail it.
        with DescendantWitness() as witness:
            survivor = self.start_running_parent(witness)
            witness.wait_for_parent_announcement(self, process=survivor)
            with self.assertRaisesRegex(AssertionError,
                                        'synthetic parent did not exit after STOP'):
                witness.stop_parent(self)
            self.assertTrue(witness.parent_closed, 'endpoint close not witnessed')
            self.assertIsNotNone(witness.parent_pid, 'parent identity not reported')
            self.assertIsNone(survivor.poll(), 'the running parent exited on its own')

    @requires_process_identity
    def test_parent_announcement_accepts_delayed_startup(self):
        # A parent that announces after more than the former 2 s poll, but
        # inside the announcement bound, is a delayed startup and not a launch
        # failure. The whole positive observation path must still accept:
        # bounded wait, STOP, witnessed endpoint close and directly observed
        # exit.
        delay = 2.3
        with DescendantWitness() as witness:
            parent = self.start_delayed_parent(witness, delay)
            started = time.monotonic()
            witness.wait_for_parent_announcement(self, process=parent)
            self.assertGreaterEqual(time.monotonic() - started, 2.0,
                                    'the startup delay was not exercised')
            self.assertTrue(witness.parent_alive, 'parent announcement not recorded')
            witness.stop_parent(self)
            self.assertTrue(witness.parent_closed, 'endpoint close not witnessed')
            self.assertEqual(witness.close_evidence, 'EOF after STOP')
            self.assertIsNotNone(witness.parent_pid, 'parent identity not reported')

    def test_parent_announcement_reports_early_exit(self):
        # A parent that exits before announcing is an early exit, not a slow
        # startup: the wait names its status at once instead of consuming
        # the bound.
        with DescendantWitness() as witness:
            process = subprocess.Popen(
                [sys.executable, '-c', 'import sys; sys.exit(7)'],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL)
            self.addCleanup(process.wait, 10)
            self.addCleanup(process.kill)
            started = time.monotonic()
            with self.assertRaisesRegex(
                    AssertionError,
                    r'synthetic parent exited before announcing itself \(exit 7\)'):
                witness.wait_for_parent_announcement(self, process=process,
                                                     seconds=30)
            self.assertLess(time.monotonic() - started, 15,
                            'early exit must not consume the bound')

    def test_parent_announcement_bound_fails_silent_startup(self):
        # A parent still alive and silent at the bound is a delayed startup
        # that exceeded it, never reported as an early exit.
        with DescendantWitness() as witness:
            process = subprocess.Popen(
                [sys.executable, '-c', 'import time; time.sleep(30)'],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL)
            self.addCleanup(process.wait, 10)
            self.addCleanup(process.kill)
            started = time.monotonic()
            with self.assertRaisesRegex(
                    AssertionError,
                    r'synthetic parent did not announce itself within 0\.30 s'):
                witness.wait_for_parent_announcement(self, process=process,
                                                     seconds=0.3)
            self.assertGreaterEqual(time.monotonic() - started, 0.3)
            self.assertIsNone(process.poll(),
                              'the silent parent exited before the bound')

    def start_witness_parent(self, witness, *, hold_after_ready=False,
                              hold_on_stop=False):
        """Start the synthetic parent here, outside the bounded runner.

        The bounded runner reaps the descendants it can, so a control that
        needs one to outlive the run starts the same parent directly and
        waits until its descendant answers the readiness challenge.
        """
        argv = witness.command(hold_on_stop=hold_on_stop)
        if hold_after_ready:
            argv[-1] += '\n_hold(stop)\n'
        parent = subprocess.Popen(
            argv, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(parent.wait, 10)
        self.addCleanup(parent.kill)
        witness.wait_for_readiness(self)
        pid = witness.reported_pid('.pid')
        identity = witness.reported_identity('.pid')
        if pid is not None and identity is not None:
            self.addCleanup(self.wait_for_reported_exit, pid, identity)
        return parent

    def wait_for_reported_exit(self, pid, identity):
        self.assertTrue(DescendantWitness.wait_until(
            lambda: observe_process_exit(pid, 0.05, identity=identity), 10),
            'stopped descendant outlived the fixture')

    @requires_process_identity
    def test_stop_parent_observes_the_parents_own_exit(self):
        # The same endpoint close, but this parent really exits on STOP, so
        # the direct exit observation must accept it rather than fail it.
        with DescendantWitness() as witness:
            self.start_witness_parent(witness, hold_after_ready=True)
            witness.stop_parent(self)
            self.assertTrue(witness.parent_closed, 'endpoint close not witnessed')
            self.assertIsNotNone(witness.parent_pid, 'parent identity not reported')

    @requires_process_identity
    def test_stop_descendant_requires_the_descendant_process_to_exit(self):
        # This descendant closes its endpoint on STOP and keeps running, so
        # the endpoint close alone must not be read as the descendant's exit.
        with DescendantWitness() as witness:
            self.start_witness_parent(witness, hold_on_stop=True)
            with self.assertRaisesRegex(AssertionError,
                                        'descendant termination not witnessed'):
                witness.stop_descendant(self)
            self.assertEqual(witness.close_evidence, 'EOF after STOP')
            self.assertIsNotNone(witness.descendant_pid,
                                 'descendant identity not reported')

    @requires_process_identity
    def test_stop_descendant_requires_the_reported_identity(self):
        # Without the token only the number is left to read. The fixture
        # must refuse to promise an exit instead of falling back to it, so a
        # missing report is red rather than a silent PID-only observation.
        with DescendantWitness() as witness:
            self.start_witness_parent(witness, hold_after_ready=True)
            report = witness.read_report('.pid')
            self.assertIsNotNone(report,
                                 'descendant never reported its own process')
            Path(str(witness.marker) + '.pid').write_text(
                str(report[0]) + '\n', encoding='utf-8')
            with self.assertRaisesRegex(
                    AssertionError, 'descendant never reported its own identity'):
                witness.stop_descendant(self)

    @requires_process_identity
    def test_readiness_after_a_short_poll_is_accepted(self):
        # The descendant answers the challenge 3 s after it was launched:
        # beyond the fixture's former second-long poll, inside the deadline
        # this fixture reports. The handshake itself decides that it started,
        # so time spent before the answer is not a launch failure.
        with DescendantWitness(answer_delay=3, run_timeout=20) as witness:
            self.start_witness_parent(witness, hold_after_ready=True)
            self.assertTrue(witness.ready, 'readiness not reported')
            witness.stop_parent(self)
            self.assertIsNotNone(witness.parent_pid, 'parent identity not reported')

    @requires_process_identity
    def test_readiness_past_the_channel_deadline_names_the_stage(self):
        # The same wait must not turn an expired channel into a pass. Delay
        # the answer beyond the channel deadline explicitly, so the control
        # does not depend on interpreter startup taking more than 50 ms.
        # The failure must name the handshake stage rather than a bare poll.
        with DescendantWitness(answer_delay=.2, run_timeout=.05) as witness:
            with self.assertRaisesRegex(
                    AssertionError, 'descendant readiness handshake failed'):
                self.start_witness_parent(witness)

    @requires_process_identity
    def test_cleanup_waits_for_a_starting_report_before_removal(self):
        # A control that expires the channel deadline leaves the synthetic
        # parent and descendant still starting: each writes its report
        # into the marker directory before it connects. Cleanup must wait,
        # bounded, for that process to finish and exit before removing
        # the directory; removing it first races the report write and can
        # turn a passed control into an OSError from rmdir.
        witness = DescendantWitness()
        witness.command()
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        status = Path(outside.name) / 'status'
        script = witness.report_source() + ('''import os, pathlib, time
time.sleep(.2)
try:
    token = _report('.parent')
    _publish(%r, 'spawning\\n' + token + '\\n')
    _publish(%r, str(os.getpid()) + '\\n' + token + '\\n')
    _report('.pid')
    pathlib.Path(%r).write_text('ok', encoding='utf-8')
except OSError:
    pathlib.Path(%r).write_text('failed', encoding='utf-8')
''' % (str(witness.marker) + '.child.state', str(witness.marker) + '.child',
       str(status), str(status)))
        with witness:
            process = subprocess.Popen([sys.executable, '-B', '-c', script],
                                       stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL)
            self.addCleanup(process.wait, 10)
            self.addCleanup(process.kill)
        self.assertEqual(process.wait(timeout=10), 0, 'starting process failed')
        self.assertEqual(status.read_text(encoding='utf-8'), 'ok',
                         'marker directory was removed while the process reported')
        self.assertFalse(Path(witness.temp.name).exists(),
                         'marker directory survived cleanup')

    def test_cleanup_retries_a_report_written_during_removal(self):
        # A starting synthetic process can write its report after the
        # marker directory was listed and before it was removed; the
        # hosted Linux failure was OSError [Errno 39] Directory not
        # empty raised by rmdir. Cleanup must retry the removal within
        # its bound instead of failing the test that already passed.
        witness = DescendantWitness()
        self.addCleanup(witness.temp.cleanup)
        marker = os.path.normcase(os.path.abspath(str(witness.temp.name)))
        real_rmdir = os.rmdir
        injected = []
        def racing_rmdir(path, *args, **kwargs):
            if (not injected
                    and os.path.normcase(os.path.abspath(os.fspath(path))) == marker):
                injected.append(True)
                (Path(witness.temp.name) / 'late-report').write_text(
                    'late', encoding='utf-8')
            return real_rmdir(path, *args, **kwargs)
        with mock.patch('os.rmdir', side_effect=racing_rmdir):
            with witness:
                pass
        self.assertEqual(injected, [True], 'cleanup never removed the marker directory')
        self.assertFalse(Path(witness.temp.name).exists(),
                         'late report kept the marker directory alive')

    def test_cleanup_retries_windows_not_empty_error_with_its_own_bound(self):
        # The hosted Windows teardown failure was OSError [WinError 145]
        # "The directory is not empty" after the process wait. Simulate it
        # on both platforms: the first removal fails with WinError 145,
        # and the retry gets a fresh bounded window after the wait used
        # its own deadline. The directory must still be gone on success.
        witness = DescendantWitness()
        self.addCleanup(shutil.rmtree, witness.temp.name, ignore_errors=True)
        witness.RUN_TIMEOUT = .2
        witness.commanded = True
        waited = []
        def slow_wait(deadline):
            waited.append(True)
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(remaining)
        cleanup_attempts = []
        retry_attempts = []
        real_temp_rmtree = witness.temp._rmtree
        def windows_first_rmtree(path, *args, **kwargs):
            cleanup_attempts.append(path)
            if len(cleanup_attempts) == 1:
                error = OSError(145, 'The directory is not empty')
                error.winerror = 145
                raise error
            return real_temp_rmtree(path, *args, **kwargs)
        real_rmtree = shutil.rmtree
        def windows_rmtree(path, *args, **kwargs):
            retry_attempts.append(path)
            if len(retry_attempts) == 1:
                error = OSError(145, 'The directory is not empty')
                error.winerror = 145
                raise error
            return real_rmtree(path, *args, **kwargs)
        with mock.patch.object(witness, 'wait_for_started_processes',
                               side_effect=slow_wait), \
                mock.patch.object(witness.temp, '_rmtree',
                                  side_effect=windows_first_rmtree), \
                mock.patch('shutil.rmtree', side_effect=windows_rmtree):
            with witness:
                pass
        self.assertTrue(waited, 'process wait did not run')
        self.assertEqual(len(cleanup_attempts), 1,
                         'temporary directory cleanup did not run')
        self.assertEqual(len(retry_attempts), 2,
                         'removal retry did not use a fresh bounded window')
        self.assertFalse(Path(witness.temp.name).exists(),
                         'marker directory survived a transient WinError 145')

    def test_cleanup_reports_failure_when_removal_keeps_racing(self):
        # A retry that cannot remove the marker directory before its
        # bound must raise the last error instead of returning success.
        # Every rmdir attempt adds another report, so the directory
        # stays until the bound is reached.
        witness = DescendantWitness()
        self.addCleanup(shutil.rmtree, witness.temp.name, ignore_errors=True)
        marker = os.path.normcase(os.path.abspath(str(witness.temp.name)))
        real_rmdir = os.rmdir
        attempts = []
        def racing_rmdir(path, *args, **kwargs):
            if os.path.normcase(os.path.abspath(os.fspath(path))) == marker:
                attempts.append(True)
                name = 'late-report-%d' % len(attempts)
                (Path(witness.temp.name) / name).write_text('late', encoding='utf-8')
            return real_rmdir(path, *args, **kwargs)
        with mock.patch('os.rmdir', side_effect=racing_rmdir):
            with self.assertRaises(OSError):
                with witness:
                    pass
        self.assertTrue(attempts, 'cleanup never removed the marker directory')
        self.assertTrue(Path(witness.temp.name).exists(),
                        'directory disappeared before the bound')

    def report_witness(self):
        # Report-only controls never start the witness threads. Its normal
        # context exit would try to join them before they have started.
        witness = DescendantWitness()
        self.addCleanup(witness.temp.cleanup)
        self.addCleanup(witness.listener.close)
        self.addCleanup(witness.stop_listener.close)
        return witness

    def test_report_witness_closes_both_listeners(self):
        owner = type(self)()
        witness = owner.report_witness()
        # Keep both sockets alive while checking the owner's cleanup.
        with witness.listener, witness.stop_listener:
            self.assertGreaterEqual(witness.listener.fileno(), 0)
            self.assertGreaterEqual(witness.stop_listener.fileno(), 0)
            self.assertTrue(owner.doCleanups())
            self.assertEqual((witness.listener.fileno(),
                              witness.stop_listener.fileno()), (-1, -1))
            self.assertFalse(Path(witness.temp.name).exists())

    def test_read_report_requires_one_complete_positive_pair(self):
        # One report is exactly one positive PID line and one instance
        # token line. A truncated numeric prefix, a tokenless, empty,
        # signed, padded, zero, negative or non-canonical report is
        # unresolved: it is never read as a PID or as an identity.
        witness = self.report_witness()
        path = Path(str(witness.marker) + '.pid')
        cases = ('', '42', '42\n', '\n42\nwindows:x\n', '0\nwindows:x\n',
                 '-42\nwindows:x\n', '+42\nwindows:x\n', ' 42\nwindows:x\n',
                 '42 \nwindows:x\n', '4_2\nwindows:x\n', '042\nwindows:x\n',
                 '42\n\n', '42\nwindows:x\nwindows:y\n', '42\nwindows:x \n',
                 'windows:x\n42\n', '4.2\nwindows:x\n', '\u0664\u0662\nwindows:x\n')
        for text in cases:
            path.write_text(text, encoding='utf-8')
            self.assertIsNone(witness.read_report('.pid'),
                              'accepted a malformed report %r' % (text,))
        path.write_text('42\nwindows:x\n', encoding='utf-8')
        self.assertEqual(witness.read_report('.pid'), (42, 'windows:x'))

    def test_report_publication_is_a_complete_atomic_pair(self):
        # A report is published as a temporary sibling replaced into
        # place. When the replacement does not happen the complete pair
        # is never visible under the report name, so a reader sees
        # neither a numeric prefix nor a tokenless report.
        with DescendantWitness() as witness:
            script = witness.report_source() + '''import os, pathlib
def _interrupted(*args, **kwargs):
    raise OSError('publication interrupted')
os.replace = _interrupted
try:
    _report('.probe')
except OSError:
    pass
pathlib.Path(%r).write_text(str(os.getpid()), encoding='utf-8')
''' % (str(witness.marker) + '.probe.pid',)
            self.assertEqual(run_bounded([sys.executable, '-B', '-c', script],
                                         timeout=witness.RUN_TIMEOUT), b'')
            self.assertIsNone(witness.read_report('.probe'),
                              'an unreplaced report was visible as a PID')
            self.assertFalse(Path(str(witness.marker) + '.probe').exists(),
                             'a partial report was published in place')
            temporary = Path(str(witness.marker) + '.probe.tmp')
            self.assertTrue(temporary.exists(),
                            'no complete temporary sibling was written')
            report = DescendantWitness._parse_report(
                temporary.read_text(encoding='utf-8'))
            self.assertIsNotNone(report, 'the temporary sibling is not a complete pair')
            self.assertEqual(report[0],
                             int(Path(str(witness.marker) + '.probe.pid').read_text(
                                 encoding='utf-8')),
                             'the temporary sibling names another PID')

    @requires_process_identity
    def test_report_publishes_the_reported_pid_and_instance_token(self):
        # The published pair names the reporting process itself and its
        # own instance token, read through the shared definition. The
        # process writes both values while it is still alive: a reaped
        # process has no instance left to read afterwards.
        with DescendantWitness() as witness:
            pid_path = Path(str(witness.marker) + '.probe.pid')
            token_path = Path(str(witness.marker) + '.probe.token')
            script = witness.report_source() + '''import os, pathlib, sys
sys.path.insert(0, %r)
import process_identity
_report('.probe')
pathlib.Path(%r).write_text(str(os.getpid()), encoding='utf-8')
pathlib.Path(%r).write_text(
    str(process_identity.instance_token(os.getpid())), encoding='utf-8')
''' % (str(Path(process_identity.__file__).resolve().parent), str(pid_path),
       str(token_path))
            self.assertEqual(run_bounded([sys.executable, '-B', '-c', script],
                                         timeout=witness.RUN_TIMEOUT), b'')
            report = witness.read_report('.probe')
            self.assertIsNotNone(report, 'the published report is not a complete pair')
            expected_token = token_path.read_text(encoding='utf-8')
            self.assertTrue(expected_token and expected_token != 'None',
                            'the reporting process had no instance token')
            self.assertEqual(report[0],
                             int(pid_path.read_text(encoding='utf-8')),
                             'the report names another PID')
            self.assertEqual(report[1], expected_token,
                             'the report carries another identity token')

    @staticmethod
    def mocked_observation(module, calls, *, running=()):
        """Patch the observer in this test module; no PID is probed."""
        def observe(pid, seconds, *, identity=None):
            calls.append((pid, identity))
            return pid not in running
        return mock.patch.object(module, 'observe_process_exit', side_effect=observe)

    @requires_process_identity
    def test_cleanup_never_takes_a_truncated_or_mismatched_child_report(self):
        # The descendant's own report is one complete PID/token pair and
        # it must name the PID the parent recorded. A shorter numeric
        # prefix or another PID is unresolved within the deadline: its
        # token is never passed to the observer for the recorded child,
        # and the matching pair is what ends the wait.
        witness = self.report_witness()
        witness.command()
        parent_token = 'windows:parent-instance'
        child_token = 'windows:child-instance'
        child_pid = 424242
        prefix = int(str(child_pid)[:-1])
        Path(str(witness.marker) + '.parent').write_text(
            '424241\n%s\n' % parent_token, encoding='utf-8')
        Path(str(witness.marker) + '.child').write_text(
            '%d\n%s\n' % (child_pid, parent_token), encoding='utf-8')
        report = Path(str(witness.marker) + '.pid')
        report.write_text('%d\n%s\n' % (prefix, child_token), encoding='utf-8')
        calls = []
        with self.mocked_observation(sys.modules[__name__], calls):
            witness.wait_for_started_processes(time.monotonic() + 0.15)
            self.assertNotIn((child_pid, child_token), calls,
                             'a truncated PID report named the recorded child')
            self.assertNotIn((prefix, child_token), calls,
                             'a truncated PID report was observed as the child')
            report.write_text('%d\n%s\n' % (child_pid, child_token), encoding='utf-8')
            started = time.monotonic()
            witness.wait_for_started_processes(time.monotonic() + 2)
            elapsed = time.monotonic() - started
        self.assertIn((child_pid, child_token), calls,
                      'the matching child report was never observed')
        self.assertLess(elapsed, 1.0, 'the matching child report did not end the wait')

    @requires_process_identity
    def test_cleanup_never_takes_a_tokenless_child_report_for_the_child(self):
        # A child report without its instance token is never an identity
        # and never proof of exit: the number alone is not passed to the
        # observer while the same deadline still runs.
        witness = self.report_witness()
        witness.command()
        parent_token = 'windows:parent-instance'
        child_pid = 424242
        Path(str(witness.marker) + '.parent').write_text(
            '424241\n%s\n' % parent_token, encoding='utf-8')
        Path(str(witness.marker) + '.child').write_text(
            '%d\n%s\n' % (child_pid, parent_token), encoding='utf-8')
        Path(str(witness.marker) + '.pid').write_text(
            '%d\n' % child_pid, encoding='utf-8')
        calls = []
        with self.mocked_observation(sys.modules[__name__], calls):
            witness.wait_for_started_processes(time.monotonic() + 0.15)
        self.assertNotIn(child_pid, [pid for pid, _ in calls],
                          'a tokenless report was observed as the child')
        self.assertIsNone(witness.read_report('.pid'),
                          'a tokenless report was read as a PID/token pair')

    def test_malformed_or_out_of_range_pid_report_is_unresolved(self):
        # A report line is a canonical positive PID within this platform's
        # representable range, checked before conversion. Invalid UTF-8,
        # an overlong digit string and a PID above that range are
        # unresolved, never an exception and never an identity.
        witness = self.report_witness()
        path = Path(str(witness.marker) + '.pid')
        state = Path(str(witness.marker) + '.child.state')
        payloads = (
            b'42\n\xff\n',
            ('9' * 5000 + '\nwindows:x\n').encode('utf-8'),
            ('%d\nwindows:x\n' % (MAXIMUM_PID + 1)).encode('utf-8'),
        )
        with mock.patch.object(witness, 'wait_until',
                               lambda predicate, seconds=2: predicate()):
            for payload in payloads:
                with self.subTest(payload=payload[:12]):
                    path.write_bytes(payload)
                    self.assertIsNone(witness.read_report('.pid'),
                                      'accepted an unrepresentable PID report')
                    self.assertIsNone(witness.reported_pid('.pid'),
                                      'read an unrepresentable PID')
                    self.assertIsNone(witness.reported_identity('.pid'),
                                      'read an identity from an unrepresentable report')
        for payload in (b'spawning\n\xff\n', b'\xff'):
            with self.subTest(spawn_phase=payload[:12]):
                state.write_bytes(payload)
                self.assertEqual(witness.read_spawn_phase(), ('invalid', None),
                                 'an undecodable spawn phase was not invalid')

    @requires_process_identity
    def test_cleanup_bounds_a_malformed_child_report_and_removes_the_marker_directory(self):
        # Invalid UTF-8, an overlong digit string, a PID above the
        # representable range or an undecodable spawn phase is unresolved
        # within the deadline: the observer is never called for the child,
        # wait_for_started_processes raises nothing, and cleanup's finally
        # block still removes the marker directory within its bound.
        parent_token = 'windows:parent-instance'
        child_pid = 424242
        payloads = (
            ('invalid-bytes', b'424242\n\xff\n', False),
            ('overlong',
             ('9' * 5000 + '\nwindows:child-instance\n').encode('utf-8'),
             False),
            ('out-of-range',
             ('%d\nwindows:child-instance\n' % (MAXIMUM_PID + 1)).encode('utf-8'),
             False),
            ('invalid-spawn-phase', None, True),
        )
        for name, payload, spawn_phase in payloads:
            with self.subTest(case=name):
                witness = DescendantWitness()
                self.addCleanup(witness.temp.cleanup)
                witness.RUN_TIMEOUT = .3
                witness.command()
                Path(str(witness.marker) + '.parent').write_text(
                    '424241\n%s\n' % parent_token, encoding='utf-8')
                if spawn_phase:
                    # No complete child record: the undecodable spawn phase
                    # is what stands between the parent's exit and cleanup.
                    Path(str(witness.marker) + '.child.state').write_bytes(
                        b'spawning\n\xff\n')
                else:
                    Path(str(witness.marker) + '.child').write_text(
                        '%d\n%s\n' % (child_pid, parent_token), encoding='utf-8')
                    Path(str(witness.marker) + '.pid').write_bytes(payload)
                calls = []
                with self.mocked_observation(sys.modules[__name__], calls):
                    with witness:
                        started = time.monotonic()
                        witness.wait_for_started_processes(time.monotonic() + .15)
                        elapsed = time.monotonic() - started
                self.assertEqual({pid for pid, _ in calls}, {424241},
                                 'a malformed report reached the observer')
                self.assertNotIn(child_pid, [pid for pid, _ in calls],
                                 'the recorded child was observed from a malformed report')
                self.assertGreaterEqual(elapsed, .1,
                                        'a malformed report was read as an exit')
                self.assertLess(elapsed, 1.0,
                                'a malformed report ended the wait unbounded')
                self.assertIsNone(witness.cleanup_error, 'cleanup failed')
                self.assertFalse(Path(witness.temp.name).exists(),
                                 'marker directory survived cleanup')

    def assert_cleanup_observes_delayed_child(self, *, publish_spawn_record,
                                              observation_budget=None,
                                              publication_delay=0,
                                              expect_child=True):
        # The writer may be scheduled before cleanup starts. It must not
        # publish until the actual parent observation, and the child's own
        # complete report must follow an observed missing child report.
        witness = DescendantWitness()
        if observation_budget is None:
            observation_budget = witness.PUBLICATION_DEADLINE
        self.addCleanup(witness.temp.cleanup)
        self.addCleanup(witness.listener.close)
        self.addCleanup(witness.stop_listener.close)
        witness.command()
        parent_pid, parent_token = 424241, 'windows:parent-instance'
        child_pid, child_token = 424242, 'windows:child-instance'
        Path(str(witness.marker) + '.parent').write_text(
            '%d\n%s\n' % (parent_pid, parent_token), encoding='utf-8')
        phase = Path(str(witness.marker) + '.child.state')
        if not publish_spawn_record:
            phase.write_text('spawning\n%s\n' % parent_token, encoding='utf-8')

        parent_observed = threading.Event()
        spawn_published = threading.Event()
        child_pending = threading.Event()
        release_child = threading.Event()
        cancel_publication = threading.Event()
        writer_finished = threading.Event()
        writer_errors = []
        calls = []

        def publish():
            try:
                if not witness.wait_for_event(
                        parent_observed,
                        time.monotonic() + witness.PUBLICATION_DEADLINE):
                    raise AssertionError('writer never observed the parent observation')
                if publication_delay:
                    time.sleep(publication_delay)
                if publish_spawn_record:
                    phase.write_text('spawning\n%s\n' % parent_token, encoding='utf-8')
                    Path(str(witness.marker) + '.child').write_text(
                        '%d\n%s\n' % (child_pid, parent_token), encoding='utf-8')
                spawn_published.set()
                if not witness.wait_for_event(
                        release_child,
                        time.monotonic() + witness.PUBLICATION_DEADLINE):
                    raise AssertionError('cleanup never read the pending child report')
                if cancel_publication.is_set():
                    return
                Path(str(witness.marker) + '.pid').write_text(
                    '%d\n%s\n' % (child_pid, child_token), encoding='utf-8')
                writer_finished.set()
            except Exception as error:
                writer_errors.append(error)

        def observe(pid, seconds, *, identity=None):
            calls.append((pid, identity))
            if pid == parent_pid:
                self.assertEqual(identity, parent_token)
                parent_observed.set()
                self.assertTrue(
                    witness.wait_for_event(
                        spawn_published,
                        time.monotonic() + witness.PUBLICATION_DEADLINE),
                    'writer did not publish the spawn phase within %g s'
                    % witness.PUBLICATION_DEADLINE)
                return not publish_spawn_record
            return True

        read_report = witness.read_report

        def observe_report(suffix):
            report = read_report(suffix)
            if suffix == '.pid' and report is None:
                child_pending.set()
                release_child.set()
            return report

        writer = threading.Thread(target=publish, daemon=True)
        writer.start()
        self.addCleanup(writer.join, witness.PUBLICATION_DEADLINE)
        try:
            with mock.patch.object(sys.modules[__name__], 'observe_process_exit',
                                   side_effect=observe), \
                    mock.patch.object(witness, 'read_report', side_effect=observe_report):
                witness.wait_for_started_processes(
                    time.monotonic() + observation_budget)
        finally:
            if not child_pending.is_set():
                cancel_publication.set()
                release_child.set()
            writer.join(timeout=witness.PUBLICATION_DEADLINE)
        self.assertFalse(writer.is_alive(), 'publication thread did not finish')
        if expect_child:
            self.assertEqual(
                calls, [(parent_pid, parent_token), (child_pid, child_token)],
                'the matching descendant report was never observed')
        else:
            self.assertIn((parent_pid, parent_token), calls,
                          'the parent observation did not run')
        self.assertTrue(child_pending.is_set(), 'cleanup never observed a pending child')
        self.assertFalse(writer_errors, 'publication failed: %r' % writer_errors)
        self.assertTrue(writer_finished.is_set(), 'child report was not fully published')
        self.assertTrue(spawn_published.is_set(),
                        'writer did not publish the spawn phase')

    @requires_process_identity
    def test_cleanup_does_not_infer_no_child_from_a_missing_spawn_record(self):
        # The parent exited after publishing its pending spawn phase but
        # without the complete child record. Cleanup must observe the
        # descendant's own later report and that instance's exit.
        self.assert_cleanup_observes_delayed_child(publish_spawn_record=False)

    @requires_process_identity
    def test_cleanup_waits_for_a_delayed_spawn_record_and_child_report(self):
        # Both the complete spawn record and descendant report appear only
        # after cleanup began observing the parent.
        self.assert_cleanup_observes_delayed_child(publish_spawn_record=True)

    @requires_process_identity
    def test_delayed_spawn_phase_publication_is_bounded_not_immediate(self):
        # A writer that publishes after a short observation budget must
        # not turn into an immediate assertion failure: the harness waits
        # bounded for the publication, and an expired production deadline
        # still ends the descendant wait without an unbounded pass.
        self.assert_cleanup_observes_delayed_child(
            publish_spawn_record=True, observation_budget=.01,
            publication_delay=.15, expect_child=False)

    @requires_process_identity
    def test_instance_token_never_names_another_instance(self):
        # The token has to change with the instance; a token that survived a
        # handover would keep a recycled identifier looking like the child.
        child = subprocess.Popen([sys.executable, '-c',
                                   'import time; time.sleep(30)'])
        self.addCleanup(child.wait, 10)
        self.addCleanup(child.kill)
        self.assertIsNone(child.poll(), 'the child exited on its own')
        own, other = instance_token(child.pid), instance_token(os.getpid())
        self.assertIsNotNone(own, 'a live child has no identity')
        self.assertIsNotNone(other, 'the caller has no identity')
        self.assertNotEqual(own, other, 'two instances shared one token')
        # The same instance keeps its token across reads.
        self.assertEqual(own, instance_token(child.pid))
        self.assertIsNone(instance_token(2 ** 22 + 12345),
                          'an unused identifier reported an instance')

    @requires_process_identity
    def test_observe_process_exit_reads_a_recycled_identifier_as_an_exit(self):
        # A recycled identifier names another process. Another instance's
        # token must therefore be the started child's exit, while the same
        # number read without the token is the stranger's liveness - the
        # false failure this binding removes.
        stranger = subprocess.Popen([sys.executable, '-c',
                                      'import time; time.sleep(30)'])
        self.addCleanup(stranger.wait, 10)
        self.addCleanup(stranger.kill)
        self.assertIsNone(stranger.poll(), 'the stranger exited on its own')
        caller = instance_token(os.getpid())
        self.assertIsNotNone(caller, 'the caller has no identity')
        self.assertTrue(
            observe_process_exit(stranger.pid, 0.2, identity=caller),
            'a recycled identifier was read as the started child')
        self.assertFalse(observe_process_exit(stranger.pid, 0.2),
                          'the number alone was read as an exit')
        self.assertIsNone(stranger.poll(), 'the stranger exited on its own')

    @requires_process_identity
    def test_observe_process_exit_keeps_a_matching_instance_running(self):
        # The same instance, still running, is never an exit: binding the
        # identity must not turn a live child into an observed exit.
        child = subprocess.Popen([sys.executable, '-c',
                                   'import time; time.sleep(30)'])
        self.addCleanup(child.wait, 10)
        self.addCleanup(child.kill)
        self.assertIsNone(child.poll(), 'the child exited on its own')
        identity = instance_token(child.pid)
        self.assertIsNotNone(identity, 'a live child has no identity')
        self.assertFalse(
            observe_process_exit(child.pid, 0.2, identity=identity),
            'a matching instance was read as an exit')
        self.assertIsNone(child.poll(), 'the child exited on its own')

    def test_cleanup_cannot_mask_a_primary_failure(self):
        # Old `__exit__` repeated STOP on this aborted endpoint and raised
        # WSAECONNABORTED (10053), replacing the failure being unwound.
        with self.assertRaisesRegex(AssertionError, '^primary failure$'):
            with DescendantWitness() as witness:
                witness.parent_connection = mock.Mock()
                witness.parent_connection.sendall.side_effect = ConnectionAbortedError(
                    10053, 'synthetic closed peer')
                raise AssertionError('primary failure')
        self.assertIsNone(witness.cleanup_error)
        witness.parent_connection.sendall.assert_called_once_with(b'S')

    def test_cleanup_witness_rejects_eof_before_readiness(self):
        with DescendantWitness() as witness:
            with socket.create_connection(witness.listener.getsockname(), timeout=2):
                pass
            with self.assertRaisesRegex(AssertionError, 'descendant readiness missing'):
                witness.assert_contained(self)
            # Model the observed native Windows teardown read. An unsuccessful
            # handshake must not attempt this read on any platform.
            witness.receive = mock.Mock(side_effect=ConnectionAbortedError(
                10053, 'synthetic closed peer'))
        witness.receive.assert_not_called()

    def test_cleanup_witness_aborts_pending_handshake(self):
        with DescendantWitness() as witness:
            peer = socket.create_connection(witness.listener.getsockname(), timeout=2)
            self.addCleanup(peer.close)
            self.assertTrue(witness.accepted.wait(timeout=2), 'witness did not accept peer')
            # Keep the peer open without sending READY until __exit__ runs.
            # Check ownership at join even if the OS wakes recv immediately.
            join = witness.thread.join
            descriptors = []

            def observe_join(timeout):
                descriptors.append(witness.connection.fileno())
                join(timeout)

            witness.thread.join = observe_join
        self.assertFalse(witness.thread.is_alive(), 'witness reader survived cleanup')
        self.assertTrue(descriptors and descriptors[0] >= 0, 'socket closed before join')
        self.assertEqual(witness.connection.fileno(), -1)

    def test_cleanup_stops_blocked_handshake_recv_without_shutdown(self):
        # shutdown() does not wake a pending recv() on every platform, as
        # Winsock leaves the read blocked until its timeout. Cleanup must
        # still end the handshake reader within its bounded join: the
        # <=0.1 s read slices and the closing check both matter.
        witness = DescendantWitness()
        self.addCleanup(witness.temp.cleanup)
        self.addCleanup(witness.stop_listener.close)
        self.addCleanup(witness.listener.close)
        entered = threading.Event()
        class Blocking:
            timeout = 0.0
            def settimeout(self, seconds):
                self.timeout = seconds
            def recv(self, count):
                entered.set()
                time.sleep(self.timeout)
                raise socket.timeout()
        witness.connection = Blocking()
        reader = threading.Thread(
            target=witness._receive_handshake,
            args=(1, time.monotonic() + 2), daemon=True)
        reader.start()
        self.assertTrue(entered.wait(timeout=1), 'handshake reader never blocked on recv')
        with witness.lock:
            witness.closing = True
        reader.join(timeout=1)
        self.assertFalse(reader.is_alive(),
                         'handshake reader did not stop when cleanup closed')

    @requires_process_identity
    def test_inherited_pipe_descendant(self):
        # The parent exits once its descendant is ready, but that descendant
        # inherits the captured stdout/stderr, so the pipe outlives the parent.
        # The bounded deadline must expire. Readiness - observed by an
        # independent socket, not inferred from a sentinel that is simply
        # missing - is what proves the descendant really ran, and that same
        # socket witnesses its termination.
        with DescendantWitness(inherit_capture=True) as witness:
            with self.assertRaisesRegex(ValueError, '^tool timeout$'):
                run_bounded(witness.command(), timeout=witness.RUN_TIMEOUT)
            witness.assert_contained(self)

    @requires_process_identity
    def test_witness_readiness_window_starts_at_the_launch(self):
        # A loaded host may schedule this test long after its fixture was
        # built. That delay is not the child's failure: it still gets its
        # own readiness window from the launch, so a correctly contained
        # descendant is never reported as unready.
        with DescendantWitness() as witness:
            time.sleep(witness.RUN_TIMEOUT + 0.25)
            self.assertEqual(run_bounded(witness.command(),
                                         timeout=witness.RUN_TIMEOUT), b'ready')
            witness.assert_contained(self)

    @requires_process_identity
    def test_witness_observation_window_starts_at_the_launch(self):
        # The same for containment. The window is shortened here only so
        # this control pays the scheduling delay instead of ten seconds;
        # it still covers the parent's own marker wait after the launch.
        class LaunchDelayedWitness(DescendantWitness):
            OBSERVATION_WINDOW = 3.0

        with LaunchDelayedWitness() as witness:
            time.sleep(LaunchDelayedWitness.OBSERVATION_WINDOW + 0.25)
            self.assertEqual(run_bounded(witness.command(),
                                         timeout=witness.RUN_TIMEOUT), b'ready')
            witness.assert_contained(self)

    @requires_process_identity
    def test_readiness_bootstrap_loads_only_the_identity_module(self):
        # The inherited-pipe arm's run timeout is also the deadline after
        # which its job tree is terminated. Each synthetic process used to
        # compile and execute this whole test module just to report its
        # identity (measured 0.81 s import per process here), leaving only
        # about 3 s of the 5 s deadline; under controlled load the READY
        # answer arrived after the deadline and the termination was reported
        # as a readiness failure. The bootstrap must load only the shared
        # identity module, not the test or qualification modules.
        with DescendantWitness() as witness:
            executed = Path(str(witness.marker) + '.executed')
            script = witness.report_source() + '''import sys
_executed = []
def _audit(event, args):
    if event == 'exec':
        _executed.append(str(getattr(args[0], 'co_filename', '')))
sys.addaudithook(_audit)
_report('.probe')
pathlib.Path(%r).write_text('\\n'.join(_executed), encoding='utf-8')
''' % str(executed)
            self.assertEqual(run_bounded([sys.executable, '-B', '-c', script],
                                         timeout=witness.RUN_TIMEOUT), b'')
            sources = executed.read_text(encoding='utf-8').splitlines()
            self.assertNotIn(str(Path(__file__).resolve()), sources,
                             'synthetic bootstrap loaded the test module')
            self.assertNotIn(str(Path(cq.__file__).resolve()), sources,
                             'synthetic bootstrap loaded the qualification module')
            self.assertIn(str(Path(process_identity.__file__).resolve()), sources,
                          'bootstrap did not load the shared identity module')
            report = witness.read_report('.probe')
            self.assertIsNotNone(report,
                                 'bootstrap reported no complete PID/token pair')
            self.assertTrue(report[1].strip(), 'bootstrap reported no identity token')


class WindowsCleanupModelControls(unittest.TestCase):
    """Control-flow model only; real OVERLAPPED behavior needs native Windows."""
    class Stream:
        def __init__(self, number, fail=False):
            self.number, self.writer = number, number + 100
            self.fail, self.closed, self.pending = fail, False, False
            self.reads = [None]
        def read_ready(self): return self.reads.pop(0) if self.reads else None
        def close_writer(self): self.writer = None
        def cancel(self): pass
        def finish_pending(self): return not self.pending
        def close(self):
            self.closed = True
            if self.fail: raise OSError('PRIVATE_CLOSE_CANARY')

    def setUp(self):
        self.out, self.err = self.Stream(901), self.Stream(902)
        self.process = mock.Mock(_handle=123, returncode=0)
        self.process.poll.return_value = 0
        self.process.wait.return_value = 0
        self.kernel = mock.Mock()
        self.kernel.AssignProcessToJobObject.return_value = 1
        self.kernel.CloseHandle.return_value = 1
        self.kernel.TerminateJobObject.return_value = 1
        self.job = 456
        self.patches = [
            mock.patch('compat_process._windows_job', return_value=(self.kernel, self.job)),
            mock.patch('compat_process._windows_resume', return_value=True),
            mock.patch('compat_process.subprocess.Popen', return_value=self.process),
            mock.patch('compat_process._windows_open_pipe', side_effect=[self.out, self.err]),
            mock.patch('compat_process._retain_reap'),
            mock.patch('compat_process._retain_job'),
            mock.patch('compat_process._retain_io'),
        ]
        self.mocks = [p.start() for p in self.patches]
        self.addCleanup(lambda: [p.stop() for p in reversed(self.patches)])

    def execute(self): return compat_process._run_windows(['PRIVATE_ARGV_CANARY'], .2, 8)

    def test_unknown_overlapped_result_retains_buffer_and_operation(self):
        import ctypes
        pipe = object.__new__(compat_process._WindowsPipe)
        pipe.kernel = mock.Mock()
        pipe.kernel.GetOverlappedResult.return_value = 0
        pipe.handle, pipe.event = 111, 222
        pipe.pending = True
        pipe.overlap = compat_process._Overlapped()
        pipe.buffer = ctypes.create_string_buffer(4096)
        original = pipe.buffer
        with mock.patch.object(compat_process.ctypes, 'get_last_error', return_value=5, create=True):
            with self.assertRaises(OSError): pipe.read_ready()
        self.assertTrue(pipe.pending)
        self.assertIs(pipe.buffer, original)

    def test_overlapped_read_does_not_pass_ephemeral_count_pointer(self):
        pipe = object.__new__(compat_process._WindowsPipe)
        pipe.kernel = mock.Mock()
        pipe.kernel.ResetEvent.return_value = 1
        pipe.kernel.ReadFile.return_value = 0
        pipe.kernel.GetOverlappedResult.return_value = 0
        pipe.handle, pipe.event, pipe.pending = 111, 222, False
        with mock.patch.object(compat_process.ctypes, 'get_last_error', side_effect=[997, 996], create=True):
            self.assertEqual(pipe.read_ready(), b'')
        self.assertTrue(pipe.pending)
        self.assertIsNone(pipe.kernel.ReadFile.call_args.args[3])

    def test_interrupt_at_read_submission_keeps_overlapped_pinned(self):
        pipe = object.__new__(compat_process._WindowsPipe)
        pipe.kernel = mock.Mock()
        pipe.kernel.ResetEvent.return_value = 1
        pipe.kernel.ReadFile.side_effect = KeyboardInterrupt('FIRST')
        pipe.handle, pipe.event, pipe.pending = 111, 222, False
        with self.assertRaisesRegex(KeyboardInterrupt, 'FIRST'):
            pipe.read_ready()
        self.assertTrue(pipe.pending)
        self.assertIsNotNone(pipe.overlap)
        self.assertIsNotNone(pipe.buffer)

    def test_assignment_before_resume_and_explicit_pipes(self):
        def resume(process):
            self.kernel.AssignProcessToJobObject.assert_called_once_with(self.job, 123)
            return True
        self.mocks[1].side_effect = resume
        self.assertEqual(self.execute(), b'')
        kwargs = self.mocks[2].call_args.kwargs
        self.assertEqual(kwargs['creationflags'], 4)
        self.assertEqual(kwargs['stdout'], 1001)
        self.assertEqual(kwargs['stderr'], 1002)
        self.assertTrue(self.out.closed and self.err.closed)

    def test_non_console_stdin_pipe_is_passed_and_closed_after_spawn(self):
        closed = []
        with mock.patch('compat_process.os.pipe', return_value=(77, 78)), \
             mock.patch('compat_process.os.close', side_effect=closed.append):
            self.assertEqual(self.execute(), b'')
        self.assertEqual(self.mocks[2].call_args.kwargs['stdin'], 77)
        self.assertEqual(closed, [77, 78])

    def test_stdin_pipe_is_closed_when_launch_fails(self):
        self.mocks[2].side_effect = OSError('PRIVATE_LAUNCH_CANARY')
        closed = []
        with mock.patch('compat_process.os.pipe', return_value=(77, 78)), \
             mock.patch('compat_process.os.close', side_effect=closed.append):
            with self.assertRaises(compat_process.ToolFailure) as caught:
                self.execute()
        self.assertEqual(caught.exception.primary_category, 'tool launch failed')
        self.assertNotIn('PRIVATE_LAUNCH_CANARY', str(caught.exception))
        self.assertEqual(closed, [77, 78])

    def test_stdin_close_failure_still_closes_the_other_end_and_fails_closed(self):
        closed = []
        def close(fd):
            closed.append(fd)
            if fd == 77:
                raise OSError('PRIVATE_CLOSE_CANARY')
        with mock.patch('compat_process.os.pipe', return_value=(77, 78)), \
             mock.patch('compat_process.os.close', side_effect=close):
            with self.assertRaises(compat_process.ToolFailure) as caught:
                self.execute()
        self.assertTrue(caught.exception.cleanup_failed)
        self.assertNotIn('PRIVATE_CLOSE_CANARY', str(caught.exception))
        self.assertEqual(closed, [77, 78])

    def test_job_close_failure_never_returns_bytes_and_retains_owner(self):
        self.kernel.CloseHandle.return_value = 0
        with self.assertRaises(compat_process.ToolFailure) as caught: self.execute()
        self.assertTrue(caught.exception.cleanup_failed)
        self.assertTrue(caught.exception.containment_unconfirmed)
        self.kernel.TerminateJobObject.assert_called_once_with(self.job, 1)
        self.mocks[5].assert_called_once_with(self.kernel, self.job)
        self.assertTrue(self.out.closed and self.err.closed)

    def test_failed_job_close_then_success_still_refuses_output(self):
        self.kernel.CloseHandle.side_effect = [0, 1]
        with self.assertRaises(compat_process.ToolFailure) as caught: self.execute()
        self.assertTrue(caught.exception.containment_unconfirmed)
        self.kernel.TerminateJobObject.assert_called_once_with(self.job, 1)
        self.mocks[5].assert_not_called()

    def test_wait_timeout_is_sanitized_and_disposes_both(self):
        self.out.reads = [b''] * 10000
        self.err.reads = [b''] * 10000
        self.process.poll.return_value = None
        self.process.returncode = None
        self.process.wait.side_effect = subprocess.TimeoutExpired('PRIVATE_ARGV_CANARY', 1)
        with self.assertRaises(compat_process.ToolFailure) as caught: self.execute()
        self.assertNotIn('PRIVATE_ARGV_CANARY', str(caught.exception))
        self.assertTrue(caught.exception.cleanup_failed)
        self.mocks[4].assert_called_once_with(self.process)
        self.assertTrue(self.out.closed and self.err.closed)

    def test_poll_failure_still_attempts_owned_process_termination(self):
        self.process.poll.side_effect = OSError('PRIVATE_POLL_CANARY')
        with self.assertRaises(compat_process.ToolFailure) as caught: self.execute()
        self.process.kill.assert_called_once()
        self.assertNotIn('PRIVATE_POLL_CANARY', str(caught.exception))
        self.assertTrue(self.out.closed and self.err.closed)

    def test_first_close_failure_still_closes_second(self):
        self.out.fail = True
        with self.assertRaises(compat_process.ToolFailure) as caught: self.execute()
        self.assertNotIn('PRIVATE_CLOSE_CANARY', str(caught.exception))
        self.assertTrue(caught.exception.cleanup_failed)
        self.assertTrue(self.out.closed and self.err.closed)

    def test_unconfirmed_job_retained_pipe_is_bounded_and_preserves_timeout(self):
        self.out.reads = [b''] * 10000
        self.err.reads = [b''] * 10000
        self.kernel.CloseHandle.return_value = 0
        self.kernel.TerminateJobObject.return_value = 0
        start = time.monotonic()
        with self.assertRaises(compat_process.ToolFailure) as caught: self.execute()
        self.assertLess(time.monotonic() - start, 2)
        self.assertEqual(caught.exception.primary_category, 'tool timeout')
        self.assertTrue(caught.exception.cleanup_failed)
        self.assertTrue(caught.exception.containment_unconfirmed)
        self.mocks[5].assert_called_once_with(self.kernel, self.job)
        self.assertTrue(self.out.closed and self.err.closed)

    def test_pending_cancellation_failure_still_disposes_other_stream(self):
        self.out.pending = True
        self.out.reads = [b''] * 10000
        self.err.reads = [b''] * 10000
        self.out.cancel = mock.Mock(side_effect=OSError('PRIVATE_CANCEL'))
        def finish():
            self.out.pending = False
            return True
        self.out.finish_pending = finish
        with self.assertRaises(compat_process.ToolFailure) as caught:
            self.execute()
        self.assertEqual(caught.exception.primary_category, 'tool timeout')
        self.assertTrue(caught.exception.cleanup_failed)
        self.assertNotIn('PRIVATE_CANCEL', str(caught.exception))
        self.assertTrue(self.out.closed and self.err.closed)

    def test_unfinished_overlapped_operation_retains_buffer_and_handle(self):
        self.out.pending = True
        self.out.reads = [b''] * 10000
        self.err.reads = [b''] * 10000
        self.out.finish_pending = mock.Mock(return_value=False)
        ticks = [time.monotonic()]
        def clock():
            ticks[0] += .15
            return ticks[0]
        with mock.patch('compat_process.time.monotonic', side_effect=clock):
            with self.assertRaises(compat_process.ToolFailure) as caught:
                self.execute()
        self.assertTrue(caught.exception.cleanup_failed)
        self.mocks[6].assert_called_once_with(self.out)
        self.assertFalse(self.out.closed)
        self.assertTrue(self.err.closed)

    def test_assignment_refusal_never_resumes_child(self):
        self.kernel.AssignProcessToJobObject.return_value = 0
        self.process.poll.return_value = None
        with self.assertRaisesRegex(compat_process.ToolFailure, 'containment unavailable'): self.execute()
        self.mocks[1].assert_not_called()
        self.process.kill.assert_called_once()
        self.assertTrue(self.out.closed and self.err.closed)

    def test_produced_bytes_and_both_limits(self):
        self.out.reads = [b'abc', None]
        self.assertEqual(self.execute(), b'abc')

    def test_first_wait_interrupt_is_retried_then_preserved(self):
        self.out.reads = [b''] * 10000
        self.err.reads = [b''] * 10000
        self.process.poll.return_value = None
        self.process.returncode = None
        self.process.wait.side_effect = [KeyboardInterrupt('FIRST'), 0]
        with self.assertRaisesRegex(KeyboardInterrupt, 'FIRST'): self.execute()
        self.assertEqual(self.process.wait.call_count, 2)
        self.assertTrue(self.out.closed and self.err.closed)


@unittest.skipUnless(os.name == 'nt', 'native Windows pipe-cancellation gate')
class WindowsNativeCleanupControls(unittest.TestCase):
    def test_real_overlapped_pipe_pending_read_and_cancel(self):
        kernel, job = compat_process._windows_job()
        pipe = None
        try:
            pipe = compat_process._windows_open_pipe(kernel)
            self.assertIsNotNone(pipe.handle)
            self.assertIsNotNone(pipe.event)
            self.assertIsNotNone(pipe.writer)
            self.assertEqual(pipe.read_ready(), b'')
            self.assertTrue(pipe.pending)
            pipe.cancel()
            deadline = time.monotonic() + 2
            while pipe.pending and time.monotonic() < deadline:
                pipe.finish_pending()
                if pipe.pending: time.sleep(.005)
            self.assertFalse(pipe.pending, 'overlapped cancellation did not complete')
        finally:
            if pipe is not None:
                pipe.close_writer()
                if pipe.pending:
                    compat_process._retain_io(pipe)
                else:
                    pipe.close()
            self.assertTrue(kernel.CloseHandle(job))

    def test_successful_writer_close_consumes_both_owners_once(self):
        import ctypes, msvcrt
        from ctypes import wintypes as w
        kernel, job = compat_process._windows_job()
        pipe = compat_process._windows_open_pipe(kernel)
        kernel.GetHandleInformation.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
        kernel.GetHandleInformation.restype = w.BOOL
        raw, witness = msvcrt.get_osfhandle(pipe.writer), pipe.writer_witness
        try:
            pipe.close_writer()
            self.assertEqual(pipe.writer_state, 'closed')
            self.assertIsNone(pipe.writer)
            self.assertIsNone(pipe.writer_handle)
            self.assertIsNone(pipe.writer_witness)
            info = w.DWORD()
            self.assertFalse(kernel.GetHandleInformation(raw, ctypes.byref(info)))
            self.assertFalse(kernel.GetHandleInformation(witness, ctypes.byref(info)))
            pipe.close_writer()  # must not reclose either old numeric handle
        finally:
            pipe.close()
            self.assertTrue(kernel.CloseHandle(job))

    def test_setup_failure_after_crt_adoption_retains_protected_writer(self):
        import msvcrt
        from ctypes import wintypes as w
        kernel, job = compat_process._windows_job()
        kernel.SetHandleInformation.argtypes = [w.HANDLE, w.DWORD, w.DWORD]
        kernel.SetHandleInformation.restype = w.BOOL
        real_adopt = msvcrt.open_osfhandle
        owned = []
        class FailEvent:
            def __init__(self, wrapped):
                self.wrapped = wrapped
                self.CreateEventW = mock.Mock(return_value=0)
            def __getattr__(self, name): return getattr(self.wrapped, name)
        def adopt(raw, flags):
            fd = real_adopt(raw, flags)
            if not kernel.SetHandleInformation(raw, 2, 2): raise RuntimeError('protect failed')
            owned.append(raw)
            return fd
        try:
            with mock.patch.object(msvcrt, 'open_osfhandle', side_effect=adopt):
                with self.assertRaises(compat_process.ToolFailure) as caught:
                    compat_process._windows_open_pipe(FailEvent(kernel))
            self.assertTrue(caught.exception.cleanup_failed)
            self.assertEqual(len(owned), 1)
            with compat_process._OWNED_IO_LOCK:
                pipes = [p for p in compat_process._OWNED_IO if p.writer_handle == owned[0]]
            self.assertEqual(len(pipes), 1)
            self.assertTrue(kernel.SetHandleInformation(owned[0], 2, 0))
            compat_process._retry_owned_io(pipes[0])
        finally:
            if owned:
                kernel.SetHandleInformation(owned[0], 2, 0)
                with compat_process._OWNED_IO_LOCK:
                    pipes = [p for p in compat_process._OWNED_IO if p.writer_handle == owned[0]]
                for p in pipes:
                    try: compat_process._retry_owned_io(p)
                    except OSError: pass
            self.assertTrue(kernel.CloseHandle(job))

    def test_protected_writer_is_retained_and_recovered_without_fd_retry(self):
        import ctypes, msvcrt
        from ctypes import wintypes as w
        kernel, job = compat_process._windows_job()
        pipe = compat_process._windows_open_pipe(kernel)
        kernel.SetHandleInformation.argtypes = [w.HANDLE, w.DWORD, w.DWORD]
        kernel.SetHandleInformation.restype = w.BOOL
        kernel.GetHandleInformation.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
        kernel.GetHandleInformation.restype = w.BOOL
        fd = pipe.writer
        raw = msvcrt.get_osfhandle(fd)
        protected = False
        try:
            self.assertTrue(kernel.SetHandleInformation(raw, 2, 2))
            protected = True
            with self.assertRaises(compat_process.ToolFailure) as caught:
                pipe.close_writer()
            self.assertTrue(caught.exception.cleanup_failed)
            self.assertEqual(pipe.writer_state, 'retired')
            self.assertIsNone(pipe.writer)
            self.assertEqual(pipe.writer_handle, raw)
            with self.assertRaises(OSError): msvcrt.get_osfhandle(fd)
            compat_process._retain_io(pipe)
            time.sleep(.05)
            with compat_process._OWNED_IO_LOCK:
                self.assertIn(pipe, compat_process._OWNED_IO)
            unrelated_r, unrelated_w = os.pipe()
            try:
                self.assertTrue(kernel.SetHandleInformation(raw, 2, 0))
                protected = False
                compat_process._retry_owned_io(pipe)
                msvcrt.get_osfhandle(unrelated_r)
                msvcrt.get_osfhandle(unrelated_w)
            finally:
                os.close(unrelated_r); os.close(unrelated_w)
            flags = w.DWORD()
            self.assertFalse(kernel.GetHandleInformation(raw, ctypes.byref(flags)))
            self.assertIsNone(pipe.writer_witness)
            with compat_process._OWNED_IO_LOCK:
                self.assertNotIn(pipe, compat_process._OWNED_IO)
        finally:
            if protected: kernel.SetHandleInformation(raw, 2, 0)
            try: compat_process._retry_owned_io(pipe)
            finally: self.assertTrue(kernel.CloseHandle(job))

    def test_integrated_protected_writer_reports_cleanup_failure(self):
        import ctypes, msvcrt
        from ctypes import wintypes as w
        real_open = compat_process._windows_open_pipe
        pipes = []
        def open_pipe(kernel):
            pipe = real_open(kernel)
            pipes.append(pipe)
            if len(pipes) == 1:
                kernel.SetHandleInformation.argtypes = [w.HANDLE, w.DWORD, w.DWORD]
                kernel.SetHandleInformation.restype = w.BOOL
                raw = msvcrt.get_osfhandle(pipe.writer)
                if not kernel.SetHandleInformation(raw, 2, 2): raise RuntimeError('protect failed')
            return pipe
        try:
            with mock.patch('compat_process._windows_open_pipe', side_effect=open_pipe):
                with self.assertRaises(compat_process.ToolFailure) as caught:
                    run_bounded([sys.executable, '-c', "print('must-not-run')"], timeout=2)
            self.assertTrue(caught.exception.cleanup_failed)
            self.assertEqual(caught.exception.primary_category, 'tool capture failed')
            self.assertEqual(pipes[0].writer_state, 'retired')
            self.assertIsNone(pipes[0].writer)
            self.assertIsNone(pipes[1].handle)
            self.assertIsNone(pipes[1].event)
            with compat_process._OWNED_IO_LOCK:
                self.assertIn(pipes[0], compat_process._OWNED_IO)
        finally:
            if pipes:
                p = pipes[0]
                if p.writer_handle is not None:
                    p.kernel.SetHandleInformation(p.writer_handle, 2, 0)
                try: compat_process._retry_owned_io(p)
                except OSError: pass

    def test_retained_pipe_after_failed_job_close_has_outer_timeout(self):
        root = str(Path(__file__).resolve().parents[1] / 'tools')
        child = "import subprocess,sys,time;subprocess.Popen([sys.executable,'-c','import time;time.sleep(5)']);time.sleep(5)"
        script = ("import sys;sys.path.insert(0,%r);import compat_process as c;"
                  "real=c._windows_job;\n"
                  "class FailClose:\n"
                  " def __init__(self,k,j): self.k=k;self.j=j\n"
                  " def __getattr__(self,n): return getattr(self.k,n)\n"
                  " def CloseHandle(self,h): return 0 if h==self.j else self.k.CloseHandle(h)\n"
                  " def TerminateJobObject(self,h,x): return 0\n"
                  "def job():\n"
                  " k,j=real();return FailClose(k,j),j\n"
                  "c._windows_job=job\n"
                  "try: c.run_bounded([sys.executable,'-c',%r],timeout=.3)\n"
                  "except c.ToolFailure as e:\n"
                  " print(e.primary_category,e.cleanup_failed,e.containment_unconfirmed)\n"
                  "else: raise RuntimeError('unexpected success')\n") % (root, child)
        script = "import sys;print('inner-opt=%d' % sys.flags.optimize)\n" + script
        args = [sys.executable] + (['-O'] if sys.flags.optimize else []) + ['-c', script]
        result = subprocess.run(args, capture_output=True, timeout=8)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(('inner-opt=%d' % sys.flags.optimize).encode(), result.stdout)
        self.assertIn(b'tool timeout True True', result.stdout)


class WindowsJobSetupModelControls(unittest.TestCase):
    def test_failed_setup_and_raising_close_retain_job(self):
        kernel = mock.Mock()
        kernel.CreateJobObjectW.return_value = 123
        kernel.SetInformationJobObject.side_effect = OSError('PRIVATE_SETUP')
        kernel.CloseHandle.side_effect = OSError('PRIVATE_CLOSE')
        with mock.patch.object(compat_process.ctypes, 'WinDLL', return_value=kernel, create=True), \
             mock.patch('compat_process._retain_job') as retained:
            with self.assertRaises(compat_process.ToolFailure) as caught:
                compat_process._windows_job()
        retained.assert_called_once_with(kernel, 123)
        self.assertTrue(caught.exception.cleanup_failed)
        self.assertTrue(caught.exception.containment_unconfirmed)
        self.assertNotIn('PRIVATE', str(caught.exception))


class WindowsPipeSetupModelControls(unittest.TestCase):
    def test_failure_before_crt_adoption_closes_raw_owner(self):
        import types
        kernel = mock.Mock()
        kernel.CreateNamedPipeW.return_value = 111
        kernel.CreateFileW.return_value = 222
        kernel.CloseHandle.return_value = 1
        msvcrt = types.SimpleNamespace(open_osfhandle=mock.Mock())
        with mock.patch.dict(sys.modules, {'msvcrt': msvcrt}), \
             mock.patch('compat_process._duplicate_writer', side_effect=OSError('witness')):
            with self.assertRaises(OSError): compat_process._windows_open_pipe(kernel)
        msvcrt.open_osfhandle.assert_not_called()
        handles = [call.args[0] for call in kernel.CloseHandle.call_args_list]
        self.assertEqual(handles.count(222), 1)
        self.assertEqual(handles.count(111), 1)

    def test_retired_crt_slot_is_never_retried_and_raw_is_identity_checked(self):
        import types
        kernel = mock.Mock()
        kernel.CloseHandle.return_value = 1
        pipe = object.__new__(compat_process._WindowsPipe)
        pipe.kernel = kernel
        pipe.close_lock = __import__('threading').RLock()
        pipe.writer, pipe.writer_borrowed, pipe.writer_witness = 444, 222, 555
        pipe.writer_handle, pipe.writer_state, pipe.writer_retry = None, 'crt', False
        msvcrt = types.SimpleNamespace(get_osfhandle=mock.Mock(side_effect=OSError('retired')))
        with mock.patch.dict(sys.modules, {'msvcrt': msvcrt}), \
             mock.patch('compat_process.os.close', side_effect=OSError('PRIVATE_CLOSE')) as closefd:
            with self.assertRaises(compat_process.ToolFailure) as caught: pipe.close_writer()
            self.assertTrue(caught.exception.cleanup_failed)
            self.assertNotIn('PRIVATE_CLOSE', str(caught.exception))
            self.assertEqual(pipe.writer_state, 'retired')
            self.assertIsNone(pipe.writer)
            self.assertEqual(pipe.writer_handle, 222)
            with mock.patch('compat_process._same_writer', return_value=True):
                pipe.close_writer()
            closefd.assert_called_once_with(444)
        self.assertEqual([c.args[0] for c in kernel.CloseHandle.call_args_list], [222, 555])
        self.assertEqual(pipe.writer_state, 'closed')
        self.assertIsNone(pipe.writer_witness)

    def test_retired_unknown_identity_is_never_closed(self):
        import types
        kernel = mock.Mock()
        pipe = object.__new__(compat_process._WindowsPipe)
        pipe.kernel = kernel
        pipe.close_lock = __import__('threading').RLock()
        pipe.writer, pipe.writer_borrowed, pipe.writer_witness = None, None, 555
        pipe.writer_handle, pipe.writer_state, pipe.writer_retry = 222, 'retired', False
        with mock.patch.dict(sys.modules, {'msvcrt': types.SimpleNamespace()}), \
             mock.patch('compat_process._same_writer', return_value=False):
            with self.assertRaises(compat_process.ToolFailure): pipe.close_writer()
        kernel.CloseHandle.assert_not_called()
        self.assertEqual(pipe.writer_handle, 222)
        self.assertEqual(pipe.writer_witness, 555)

    def test_interrupt_during_connect_retains_pending_storage(self):
        import types
        kernel = mock.Mock()
        kernel.CreateNamedPipeW.return_value = 111
        kernel.CreateFileW.return_value = 222
        kernel.CreateEventW.return_value = 333
        kernel.ConnectNamedPipe.side_effect = KeyboardInterrupt('FIRST')
        kernel.CancelIoEx.return_value = 1
        msvcrt = types.SimpleNamespace(open_osfhandle=lambda handle, flags: 444)
        with mock.patch.dict(sys.modules, {'msvcrt': msvcrt}), \
             mock.patch.object(compat_process.os, 'O_BINARY', 0, create=True), \
             mock.patch('compat_process.os.close') as closefd, \
             mock.patch('compat_process._duplicate_writer', return_value=555), \
             mock.patch('compat_process._retain_io') as retained:
            with self.assertRaisesRegex(KeyboardInterrupt, 'FIRST'):
                compat_process._windows_open_pipe(kernel)
        closefd.assert_called_once_with(444)
        retained.assert_called_once()
        pipe = retained.call_args.args[0]
        self.assertTrue(pipe.pending)
        self.assertIsNotNone(pipe.overlap)
        self.assertEqual(pipe.handle, 111)
        self.assertEqual(pipe.event, 333)
        kernel.CancelIoEx.assert_called_once()


class ReapOwnershipControls(unittest.TestCase):
    def test_async_reap_retains_owned_object_until_wait_completes(self):
        import threading
        entered, release = threading.Event(), threading.Event()
        process = mock.Mock()
        def wait():
            entered.set()
            if not release.wait(2): raise RuntimeError('test timeout')
            return 0
        process.wait.side_effect = wait
        compat_process._retain_reap(process)
        self.addCleanup(release.set)
        self.assertTrue(entered.wait(1))
        with compat_process._OWNED_REAP_LOCK:
            self.assertIn(process, compat_process._OWNED_REAP)
        release.set()
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            with compat_process._OWNED_REAP_LOCK:
                if process not in compat_process._OWNED_REAP:
                    break
            time.sleep(.01)
        else:
            self.fail('successful reaper did not release ownership')


@unittest.skipIf(os.name == 'nt', 'POSIX anchor controls')
class PosixSupervisorControls(unittest.TestCase):
    def run_tool(self, source, **kwargs):
        return run_bounded([sys.executable, '-c', source], **kwargs)

    def test_anchor_never_reaped_before_single_group_signal(self):
        real_popen = subprocess.Popen
        real_killpg = os.killpg
        state = {'signals': 0, 'waits': 0}
        def spawn(*args, **kwargs):
            proc = real_popen(*args, **kwargs)
            original_wait = proc.wait
            def wait(*args, **kwargs):
                self.assertEqual(state['signals'], 1)
                state['waits'] += 1
                return original_wait(*args, **kwargs)
            proc.wait = wait
            proc.poll = mock.Mock(side_effect=AssertionError('anchor polled'))
            return proc
        def killpg(pid, sig):
            self.assertEqual(state['waits'], 0)
            state['signals'] += 1
            return real_killpg(pid, sig)
        with mock.patch('compat_process.subprocess.Popen', side_effect=spawn), \
             mock.patch('compat_process.os.killpg', side_effect=killpg):
            self.assertEqual(self.run_tool("print('ok')"), b'ok\n')
        self.assertEqual(state, {'signals': 1, 'waits': 1})

    def test_permission_error_retains_primary_and_reaps_anchor(self):
        actual = []
        real_popen = subprocess.Popen
        def spawn(*args, **kwargs):
            proc = real_popen(*args, **kwargs)
            actual.append(proc)
            return proc
        with mock.patch('compat_process.subprocess.Popen', side_effect=spawn), \
             mock.patch('compat_process.os.killpg', side_effect=PermissionError('PRIVATE')):
            with self.assertRaises(compat_process.ToolFailure) as caught:
                self.run_tool("import os;os.write(2,b'x'*8193)", stdout_limit=8192)
        self.assertEqual(caught.exception.primary_category, 'tool output limit exceeded')
        self.assertTrue(caught.exception.cleanup_failed)
        self.assertTrue(caught.exception.containment_unconfirmed)
        self.assertNotIn('PRIVATE', str(caught.exception))
        self.assertIsNotNone(actual[0].returncode)
        self.assertTrue(actual[0].stdout.closed)
        self.assertTrue(actual[0].stderr.closed)

    def test_permission_error_on_success_never_returns_output(self):
        with mock.patch('compat_process.os.killpg', side_effect=PermissionError('PRIVATE')):
            with self.assertRaises(compat_process.ToolFailure) as caught:
                self.run_tool("print('ok')")
        self.assertTrue(caught.exception.cleanup_failed)
        self.assertTrue(caught.exception.containment_unconfirmed)
        self.assertIsNone(caught.exception.primary_category)
        self.assertNotIn('PRIVATE', str(caught.exception))

    def test_wait_failure_and_both_closes_are_sanitized(self):
        actual = []
        real_popen = subprocess.Popen
        def spawn(*args, **kwargs):
            proc = real_popen(*args, **kwargs)
            actual.append(proc)
            real_wait = proc.wait
            def bad_wait(*args, **kwargs):
                real_wait(*args, **kwargs)
                raise subprocess.TimeoutExpired('PRIVATE_ARGV', 1)
            proc.wait = bad_wait
            return proc
        with mock.patch('compat_process.subprocess.Popen', side_effect=spawn):
            with self.assertRaises(compat_process.ToolFailure) as caught:
                self.run_tool("print('ok')")
        self.assertNotIn('PRIVATE_ARGV', str(caught.exception))
        self.assertTrue(caught.exception.cleanup_failed)
        self.assertTrue(actual[0].stdout.closed)
        self.assertTrue(actual[0].stderr.closed)

    def test_wait_first_interrupt_retries_without_second_signal(self):
        real_popen = subprocess.Popen
        real_killpg = os.killpg
        processes, calls = [], []
        def spawn(*args, **kwargs):
            proc = real_popen(*args, **kwargs)
            processes.append(proc)
            original = proc.wait
            def wait(*args, **kwargs):
                calls.append('wait')
                if calls.count('wait') == 1:
                    raise KeyboardInterrupt('FIRST')
                return original(*args, **kwargs)
            proc.wait = wait
            return proc
        def killpg(pid, sig):
            calls.append('killpg')
            return real_killpg(pid, sig)
        with mock.patch('compat_process.subprocess.Popen', side_effect=spawn), \
             mock.patch('compat_process.os.killpg', side_effect=killpg):
            with self.assertRaisesRegex(KeyboardInterrupt, 'FIRST'):
                self.run_tool("print('ok')")
        self.assertEqual(calls, ['killpg', 'wait', 'wait'])
        self.assertIsNotNone(processes[0].returncode)
        self.assertTrue(processes[0].stdout.closed)
        self.assertTrue(processes[0].stderr.closed)

    def test_repeated_wait_interrupt_retains_owner_after_budget(self):
        real_popen = subprocess.Popen
        processes, retained = [], []
        def spawn(*args, **kwargs):
            proc = real_popen(*args, **kwargs)
            processes.append(proc)
            proc.wait = mock.Mock(side_effect=KeyboardInterrupt('FIRST'))
            return proc
        def retain(proc):
            retained.append(proc)
        real_clock = time.monotonic
        ticks = [real_clock()]
        def clock():
            ticks[0] += .3
            return ticks[0]
        with mock.patch('compat_process.subprocess.Popen', side_effect=spawn), \
             mock.patch('compat_process._retain_reap', side_effect=retain), \
             mock.patch('compat_process.time.monotonic', side_effect=clock):
            with self.assertRaisesRegex(KeyboardInterrupt, 'FIRST'):
                self.run_tool("print('ok')", timeout=30)
        self.assertEqual(retained, processes)
        self.assertTrue(processes[0].stdout.closed)
        self.assertTrue(processes[0].stderr.closed)
        # Test owns this real child and reaps it explicitly after the fake.
        subprocess.Popen.wait(processes[0], timeout=5)

    def test_interrupt_during_group_signal_still_reaps_and_closes(self):
        real_popen = subprocess.Popen
        processes = []
        def spawn(*args, **kwargs):
            proc = real_popen(*args, **kwargs)
            processes.append(proc)
            return proc
        with mock.patch('compat_process.subprocess.Popen', side_effect=spawn), \
             mock.patch('compat_process.os.killpg', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_tool("print('ok')")
        self.assertIsNotNone(processes[0].returncode)
        self.assertTrue(processes[0].stdout.closed)
        self.assertTrue(processes[0].stderr.closed)

    def test_unexpected_close_exception_does_not_skip_second_close(self):
        real_popen = subprocess.Popen
        closes = []
        class Stream:
            def __init__(self, wrapped, index):
                self.wrapped, self.index = wrapped, index
            def fileno(self):
                return self.wrapped.fileno()
            def close(self):
                closes.append(self.index)
                self.wrapped.close()
                if self.index == 0:
                    raise RuntimeError('PRIVATE')
        def spawn(*args, **kwargs):
            proc = real_popen(*args, **kwargs)
            proc.stdout = Stream(proc.stdout, 0)
            proc.stderr = Stream(proc.stderr, 1)
            return proc
        with mock.patch('compat_process.subprocess.Popen', side_effect=spawn):
            with self.assertRaises(compat_process.ToolFailure) as caught:
                self.run_tool("print('ok')")
        self.assertEqual(closes, [0, 1])
        self.assertNotIn('PRIVATE', str(caught.exception))
        self.assertTrue(caught.exception.cleanup_failed)

    def test_other_group_signal_errors_remain_sanitized(self):
        for error in (ProcessLookupError('PRIVATE'), OSError('PRIVATE')):
            with self.subTest(error=type(error).__name__), \
                 mock.patch('compat_process.os.killpg', side_effect=error):
                with self.assertRaises(compat_process.ToolFailure) as caught:
                    self.run_tool("print('ok')")
                self.assertTrue(caught.exception.containment_unconfirmed)
                self.assertNotIn('PRIVATE', str(caught.exception))

    def test_individual_close_failure_still_attempts_both_streams(self):
        real_popen = subprocess.Popen
        for broken in (0, 1):
            closes = []
            class Stream:
                def __init__(self, wrapped, index):
                    self.wrapped, self.index = wrapped, index
                def fileno(self):
                    return self.wrapped.fileno()
                def close(self):
                    closes.append(self.index)
                    self.wrapped.close()
                    if self.index == broken:
                        raise OSError('PRIVATE')
            def spawn(*args, **kwargs):
                proc = real_popen(*args, **kwargs)
                proc.stdout = Stream(proc.stdout, 0)
                proc.stderr = Stream(proc.stderr, 1)
                return proc
            with self.subTest(broken=broken), mock.patch('compat_process.subprocess.Popen', side_effect=spawn):
                with self.assertRaises(compat_process.ToolFailure) as caught:
                    self.run_tool("print('ok')")
            self.assertEqual(closes, [0, 1])
            self.assertTrue(caught.exception.cleanup_failed)
            self.assertNotIn('PRIVATE', str(caught.exception))

    def test_reader_failure_preserves_category_and_cleans_up(self):
        real_popen = subprocess.Popen
        real_read = os.read
        out_fd = []
        processes = []
        def spawn(*args, **kwargs):
            proc = real_popen(*args, **kwargs)
            out_fd.append(proc.stdout.fileno())
            processes.append(proc)
            return proc
        def read(fd, length):
            if fd in out_fd:
                raise OSError('PRIVATE')
            return real_read(fd, length)
        with mock.patch('compat_process.subprocess.Popen', side_effect=spawn), \
             mock.patch('compat_process.os.read', side_effect=read):
            with self.assertRaises(compat_process.ToolFailure) as caught:
                self.run_tool("print('ok')")
        self.assertEqual(caught.exception.primary_category, 'tool capture failed')
        self.assertTrue(processes[0].stdout.closed)
        self.assertTrue(processes[0].stderr.closed)
        self.assertIsNotNone(processes[0].returncode)
        self.assertNotIn('PRIVATE', str(caught.exception))

    def test_anchor_launch_failure_is_sanitized(self):
        with mock.patch('compat_process.subprocess.Popen', side_effect=OSError('PRIVATE')):
            with self.assertRaises(compat_process.ToolFailure) as caught:
                self.run_tool('pass')
        self.assertEqual(str(caught.exception), 'tool launch failed')

    def test_unexpected_supervisor_death_is_failure(self):
        real_popen = subprocess.Popen
        def spawn(*args, **kwargs):
            proc = real_popen(*args, **kwargs)
            os.kill(proc.pid, 9)
            return proc
        with mock.patch('compat_process.subprocess.Popen', side_effect=spawn):
            with self.assertRaises(compat_process.ToolFailure):
                self.run_tool('pass', timeout=2)

    def test_supervisor_exit_after_status_is_not_success(self):
        real_popen = subprocess.Popen
        def spawn(args, **kwargs):
            fd = int(args[4])
            descendant = "import os,time;time.sleep(.3);os.close(%d);os.close(1);os.close(2);time.sleep(3)" % fd
            code = ("import os,subprocess,sys,struct;"
                    "subprocess.Popen([sys.executable,'-c',%r],pass_fds=(%d,));"
                    "os.write(%d,b'R'+struct.pack('!i',0));os.close(%d);os.close(1);os.close(2)") % (descendant, fd, fd, fd)
            return real_popen([sys.executable, '-c', code], **kwargs)
        with mock.patch('compat_process.subprocess.Popen', side_effect=spawn):
            with self.assertRaises(compat_process.ToolFailure) as caught:
                self.run_tool('pass', timeout=2)
        self.assertTrue(caught.exception.containment_unconfirmed)

    def test_supervisor_sigkill_after_status_is_not_success(self):
        real_popen = subprocess.Popen
        def spawn(args, **kwargs):
            fd = int(args[4])
            child = "import os,time;time.sleep(.3);os.close(1);os.close(2);time.sleep(3)"
            code = ("import os,subprocess,sys,struct,signal;"
                    "subprocess.Popen([sys.executable,'-c',%r]);"
                    "os.write(%d,b'R'+struct.pack('!i',0));os.close(%d);"
                    "os.kill(os.getpid(),signal.SIGKILL)") % (child, fd, fd)
            return real_popen([sys.executable, '-c', code], **kwargs)
        with mock.patch('compat_process.subprocess.Popen', side_effect=spawn):
            with self.assertRaises(compat_process.ToolFailure):
                self.run_tool('pass', timeout=2)

    def test_control_protocol_rejects_malformed_and_oversize(self):
        real_popen = subprocess.Popen
        for data in (b'', b'Q', b'Rxx', b'R' + b'x'*8):
            def spawn(args, **kwargs):
                fd = int(args[4])
                code = ("import os,signal;os.write(%d,%r);os.close(%d);"
                        "os.close(1);os.close(2);signal.pause()") % (fd, data, fd)
                return real_popen([sys.executable, '-c', code], **kwargs)
            with self.subTest(data=data), mock.patch('compat_process.subprocess.Popen', side_effect=spawn):
                with self.assertRaisesRegex(compat_process.ToolFailure, 'containment unavailable'):
                    self.run_tool('pass', timeout=2)

    def test_control_fd_not_inherited_by_tool(self):
        script = ("import os; found=[]\n"
                  "for fd in range(3,256):\n"
                  " try: os.fstat(fd);found.append(fd)\n"
                  " except OSError: pass\n"
                  "print(found)")
        self.assertEqual(self.run_tool(script), b'[]\n')

    def test_failed_group_signal_does_not_block_on_inherited_pipe(self):
        # Run under an outer hard timeout: a BufferedReader.close regression can
        # otherwise hang the suite even after its reader join timed out.
        root = str(Path(__file__).resolve().parents[1] / 'tools')
        script = ("import sys,time;sys.path.insert(0,%r);import compat_process as c;"
                  "c.os.killpg=lambda *a: (_ for _ in ()).throw(PermissionError());"
                  "start=time.monotonic();\n"
                  "try: c.run_bounded([sys.executable,'-c',%r],timeout=.1)\n"
                  "except c.ToolFailure as e: print(e.primary_category,e.cleanup_failed,round(time.monotonic()-start,1))\n") % (root, "import subprocess,sys;subprocess.Popen([sys.executable,'-c','import time;time.sleep(3)'])")
        result = subprocess.run([sys.executable, '-c', script], capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b'tool timeout True', result.stdout)


class IndependentReviewControls(PristineFixtures, unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  super().setUpClass()
  identity=cq.bound_decoder('ffmpeg-cfhd','ffmpeg version 9.0.2-essentials_build-www.gyan.dev','e'*64)
  cls._pristine_legacy=cq.build_matrix(PristineFixtures._pristine_artifacts,PristineFixtures._pristine_payloads,{'windows-oracle/control.cfhd':(identity,OTHER)})
 def test_valid_control(self): cq.validate_matrix(self.matrix,self.root)
 def test_forged_identity_metrics_refused(self):
  r=self.matrix['rows'][1]
  for c in r['comparisons']:
   c['metrics']={'psnr_db':None,'max_error':0,'mismatches':0,'samples':32768};c['verdict']='IDENTICAL'
  r['status']='QUALIFIED_IDENTITY'
  with self.assertRaisesRegex(ValueError,'comparison metrics mismatch'):cq.validate_matrix(self.matrix,self.root)
 def test_foreign_packet_capture_refused(self):
  self.matrix['rows'][0]['comparisons'][0]['capture']['artifact']='standalone/gradient.p10'
  with self.assertRaisesRegex(ValueError,'packet linkage mismatch'):cq.validate_matrix(self.matrix,self.root)
 def test_identity_bool_scope_refused(self):
  self.matrix['rows'][0]['scope']['gop']=True
  with self.assertRaisesRegex(ValueError,'invalid scope type'):cq.validate_matrix(self.matrix,self.root)
 def test_unsupported_direction_refused(self):
  self.matrix['rows'][0]['direction']='hypercine-packet-to-hypercine-decoder'
  with self.assertRaisesRegex(ValueError,'unmeasured compatibility direction'):cq.validate_matrix(self.matrix,self.root)
 def legacy_external(self):
  m=copy.deepcopy(self._pristine_legacy)
  row=next(r for r in m['rows'] if r['id']=='legacy-gopro-packet-ffmpeg-control')
  return m,row,self.payloads
 def test_template_is_shared_and_legacy_matrix_is_private(self):
  builds=PristineFixtures.template_builds
  second=type(self)('test_valid_control')
  try:
   with mock.patch.object(cq,'inventory',wraps=cq.inventory) as inventory, mock.patch.object(cq,'build_matrix',wraps=cq.build_matrix) as build:
    second.setUp()
    other=second.legacy_external()[0]
   self.assertEqual(inventory.call_count,0,'setUp or legacy_external re-inventoried the shared fixture tree')
   self.assertEqual(build.call_count,0,'setUp or legacy_external rebuilt the compatibility matrix')
   self.assertEqual(PristineFixtures.template_builds,builds)
   saved=copy.deepcopy(self.matrix['rows'][4])
   second.matrix['rows'][4]['status']='QUALIFIED_IDENTITY'
   self.assertEqual(self.matrix['rows'][4],saved,'a per-test matrix mutation reached another test')
   first=self.legacy_external()[0]
   self.assertIsNot(first,other)
   first['rows'][4]['status']='QUALIFIED_IDENTITY'
   self.assertEqual(other['rows'][4]['status'],cq.STATUS_DIFFERENCE)
   self.assertEqual(type(self)._pristine_legacy['rows'][4]['status'],cq.STATUS_DIFFERENCE)
  finally:
   second.doCleanups()
 def test_legacy_external_row_and_replay(self):
  m,row,p=self.legacy_external()
  self.assertEqual(len(m['rows']),6)
  self.assertEqual(row['direction'],'legacy-gopro-packet-to-external-decoder')
  self.assertEqual(row['status'],cq.STATUS_DIFFERENCE)
  self.assertEqual(len(row['comparisons']),1)
  item=row['comparisons'][0]
  self.assertEqual(item['basis'],cq.BASIS_LOCAL)
  self.assertEqual(item['decoder']['id'],'ffmpeg-cfhd')
  self.assertEqual(item['capture']['artifact'],'local/ffmpeg-cfhd/control.p10')
  self.assertEqual(item['against']['artifact'],'standalone/canonical.input-p10')
  self.assertEqual(item['metrics'],cq.diff_metrics(OTHER,p['standalone/canonical.input-p10'],32768))
  out=cq.validate_matrix(m,self.root);index=[r['id'] for r in m['rows']].index(row['id'])
  v=out['verification']['rows'][index]
  self.assertEqual(v['historical_status'],'MEASURED_DIFFERENCE')
  self.assertEqual(v['replay_qualification'],'NOT_OBSERVABLE')
  self.assertEqual(v['replay_status'],'NOT_REPLAY_QUALIFIED')
  self.assertEqual(v['comparisons'],['NOT_REPLAY_QUALIFIED'])
  self.assertEqual(out['rows'][index]['status'],'NOT_OBSERVABLE')
  self.assertEqual(m['rows'][3]['direction'],'legacy-gopro-packet-to-gopro-sdk-decoder')
 def test_legacy_external_wrong_bindings_refused(self):
  m,_,_=self.legacy_external();cq.validate_matrix(m,self.root)
  cases=[('direction',lambda r:r.__setitem__('direction','legacy-gopro-packet-to-gopro-sdk-decoder'),'packet linkage mismatch'),
         ('capture',lambda r:r['comparisons'][0]['capture'].__setitem__('artifact','standalone/canonical.p10'),'local capture packet linkage mismatch'),
         ('source',lambda r:r['comparisons'][0]['against'].__setitem__('artifact','windows-oracle/control.sdk-p10'),'packet linkage mismatch'),
         ('status',lambda r:r.__setitem__('status','QUALIFIED_IDENTITY'),'status contradicts')]
  for name,mutate,reason in cases:
   broken=copy.deepcopy(m);mutate(next(r for r in broken['rows'] if r['id']=='legacy-gopro-packet-ffmpeg-control'))
   with self.subTest(name=name),self.assertRaisesRegex(ValueError,reason):cq.validate_matrix(broken,self.root)
  self.assertEqual(self.legacy_external()[1]['status'],cq.STATUS_DIFFERENCE)
 def test_legacy_external_row_id_swap_refused(self):
  m,_,_=self.legacy_external()
  broken=copy.deepcopy(m)
  broken['rows'][4]['direction']=broken['rows'][3]['direction']
  broken['rows'][4]['comparisons']=copy.deepcopy(broken['rows'][3]['comparisons'])
  broken['rows'][4]['status']=cq.derive_status(broken['rows'][4]['comparisons'])
  with self.assertRaisesRegex(ValueError,'row id direction mismatch'):
   cq.validate_matrix(broken,self.root)
  self.assertEqual(self.legacy_external()[1]['direction'],'legacy-gopro-packet-to-external-decoder')
 def test_legacy_external_comparison_set_swap_refused(self):
  broken=copy.deepcopy(json.loads((Path(__file__).resolve().parent/'compatibility'/'matrix.json').read_text()))
  broken['rows'][4]['comparisons']=copy.deepcopy(broken['rows'][3]['comparisons'])
  with self.assertRaisesRegex(ValueError,'row id comparison set mismatch'):
   cq.validate_matrix(broken)
  self.assertEqual(broken['rows'][4]['direction'],'legacy-gopro-packet-to-external-decoder')
 def test_legacy_committed_comparison_required(self):
  m,_,_=self.legacy_external()
  broken=copy.deepcopy(m)
  r=next(r for r in broken['rows'] if r['id']=='legacy-gopro-packet-control')
  r['comparisons']=[c for c in r['comparisons'] if c['basis']!=cq.BASIS_COMMITTED]
  r['status']=cq.derive_status(r['comparisons'])
  with self.assertRaisesRegex(ValueError,'row id missing mandatory committed comparison'):
   cq.validate_matrix(broken,self.root)
 def test_legacy_committed_comparison_alone_validates(self):
  m,_,_=self.legacy_external()
  trimmed=copy.deepcopy(m)
  r=next(r for r in trimmed['rows'] if r['id']=='legacy-gopro-packet-control')
  r['comparisons']=[c for c in r['comparisons'] if c['basis']==cq.BASIS_COMMITTED]
  r['status']=cq.derive_status(r['comparisons'])
  out=cq.validate_matrix(trimmed,self.root)
  self.assertEqual(out['rows'][3]['replay_status'],'COMPLETE')
 def test_legacy_sdk_row_id_swap_refused(self):
  m,_,_=self.legacy_external()
  broken=copy.deepcopy(m)
  broken['rows'][3]['direction']=broken['rows'][4]['direction']
  broken['rows'][3]['comparisons']=copy.deepcopy(broken['rows'][4]['comparisons'])
  broken['rows'][3]['status']=cq.derive_status(broken['rows'][3]['comparisons'])
  with self.assertRaisesRegex(ValueError,'row id direction mismatch'):
   cq.validate_matrix(broken,self.root)
  self.assertEqual(self.legacy_external()[0]['rows'][3]['direction'],'legacy-gopro-packet-to-gopro-sdk-decoder')
 def test_packet_manifest_commit_relabel_refused(self):
  self.matrix['rows'][0]['packet']['source_commit']='1'*40
  with self.assertRaisesRegex(ValueError,'packet source commit mismatch'):cq.validate_matrix(self.matrix,self.root)
 def local_row(self):
  r=self.matrix['rows'][1];c=copy.deepcopy(r['comparisons'][0]);c['basis']='local_decoder'
  c['decoder']={'id':'ffmpeg-cfhd','version':'recorded','binary_sha256':'1'*64}
  c['capture']={'artifact':'local/ffmpeg-cfhd/canonical.p10','sha256':'2'*64}
  c['metrics']={'psnr_db':None,'max_error':0,'mismatches':0,'samples':32768};c['verdict']='IDENTICAL'
  r['comparisons']=[c];r['status']='QUALIFIED_IDENTITY'
  return c
 def test_local_fake_role_domain_psnr_refused(self):
  for field,value,reason in [('decoder','not-ffmpeg','local decoder role'),('samples',1,'sample domain'),('psnr_db',{'arbitrary':'json'},'PSNR type')]:
   c=self.local_row()
   if field=='decoder':c['decoder']['id']=value
   else:c['metrics'][field]=value
   with self.assertRaisesRegex(ValueError,reason):cq.validate_matrix(self.matrix,self.root)
 def test_local_recorded_not_replay_qualified(self):
  self.local_row();out=cq.validate_matrix(self.matrix,self.root);r=out['rows'][1]
  self.assertEqual(r['historical_status'],'QUALIFIED_IDENTITY')
  self.assertEqual(r['status'],'NOT_OBSERVABLE')
  self.assertEqual(r['replay_status'],'NOT_REPLAY_QUALIFIED')
  self.assertEqual(r['comparisons'][0]['replay_status'],'NOT_REPLAY_QUALIFIED')
 def test_cli_nonobject_evidence_sanitized(self):
  f=self.scratch/'PRIVATE_REVIEW_SENTINEL.json';f.write_text('[]')
  self.cli_refused(f)
 def cli_refused(self,f):
  command=[sys.executable]+(['-O'] if sys.flags.optimize else [])+[str(Path(cq.__file__)), '--verify',str(f),'--fixtures',str(self.root)]
  p=subprocess.run(command,capture_output=True,text=True,timeout=10)
  self.assertEqual(p.returncode,2,p.stderr)
  self.assertEqual(p.stdout,'')
  self.assertEqual(p.stderr,'compat qualification failed: invalid evidence or bounded tool failure\n')
 def test_nested_manifest_sanitized(self):
  self.isolate_tree()
  for bad in [[],{'files':[None]}, {'samples':{'bad':'shape'}}, {'files':['private']}]:
   (self.root/'standalone/manifest.json').write_text(json.dumps(bad))
   f=self.scratch/'PRIVATE_REVIEW_SENTINEL.json';f.write_text(json.dumps(self.matrix))
   self.cli_refused(f)
 def test_psnr_semantics_and_types(self):
  for value in [True,{},[],float('nan'),float('inf'),1.0]:
   c=self.local_row();c['metrics']['psnr_db']=value
   with self.assertRaisesRegex(ValueError,'PSNR'):cq.validate_matrix(self.matrix,self.root)
 def test_known_manifest_provenance(self):
  self.isolate_tree()
  f=self.root/'standalone/manifest.json';d=json.loads(f.read_text());d['encoder_commit']='a'*40;f.write_text(json.dumps(d))
  a,p=cq.inventory(self.root);m=cq.build_matrix(a,p);cq.validate_matrix(m,self.root)
  m['rows'][0]['packet']['source_commit']=None
  with self.assertRaisesRegex(ValueError,'source commit mismatch'):cq.validate_matrix(m,self.root)
 def test_local_difference_scope_refused(self):
  c=self.local_row();c['metrics']={'psnr_db':90.0,'max_error':1,'mismatches':1,'samples':32768};c['verdict']='DIFFERENT'
  self.matrix['rows'][1]['status']='MEASURED_DIFFERENCE'
  self.matrix['rows'][1]['scope']['geometry']='1920x1080'
  with self.assertRaisesRegex(ValueError,'outside the admitted scope'):cq.validate_matrix(self.matrix,self.root)
 def test_cli_machine_readable_replay(self):
  self.local_row();f=self.scratch/'matrix.json';f.write_text(json.dumps(self.matrix))
  command=[sys.executable]+(['-O'] if sys.flags.optimize else [])+[str(Path(cq.__file__)), '--verify',str(f),'--fixtures',str(self.root)]
  p=subprocess.run(command,capture_output=True,text=True,timeout=10)
  self.assertEqual(p.returncode,0,p.stderr);self.assertEqual(p.stderr,'')
  report=json.loads(p.stdout);r=report['rows'][1]
  self.assertEqual(r['historical_status'],'QUALIFIED_IDENTITY')
  self.assertEqual(r['replay_qualification'],'NOT_OBSERVABLE')
  self.assertEqual(r['comparisons'],['NOT_REPLAY_QUALIFIED'])
  self.assertNotIn(str(self.root),p.stdout)
 def test_cli_nested_row_shapes_sanitized(self):
  mutations=[('rows',[[]]),('rows',[{'id':'bad'}])]
  for field,value in mutations:
   m=copy.deepcopy(self.matrix);m[field]=value
   f=self.scratch/'PRIVATE_REVIEW_SENTINEL.json';f.write_text(json.dumps(m));self.cli_refused(f)
  for field in ['decoder','capture','against','metrics']:
   m=copy.deepcopy(self.matrix);m['rows'][0]['comparisons'][0][field]=[]
   f=self.scratch/'PRIVATE_REVIEW_SENTINEL.json';f.write_text(json.dumps(m));self.cli_refused(f)
  for field in ['artifact','sha256','role','producer','source_commit']:
   m=copy.deepcopy(self.matrix);m['rows'][0]['packet'][field]=[]
   f=self.scratch/'PRIVATE_REVIEW_SENTINEL.json';f.write_text(json.dumps(m));self.cli_refused(f)
 def test_producer_relabel_refused(self):
  self.matrix['rows'][0]['packet']['producer']='GoPro encoder'
  with self.assertRaisesRegex(ValueError,'packet producer mismatch'):cq.validate_matrix(self.matrix,self.root)
 def test_finite_mixed_output(self):
  self.assertEqual(run_bounded([sys.executable,'-c',"import os;os.write(1,b'x'*8192);os.write(2,b'y'*8192)"],stdout_limit=8192),b'x'*8192)
 def test_stderr_over_limit(self):
  with self.assertRaisesRegex(ValueError,'output limit'):run_bounded([sys.executable,'-c',"import os;os.write(2,b'x'*8193)"],stdout_limit=8192)
 def test_closed_pipe_descendant_cleanup(self):
  with DescendantWitness() as witness:
   self.assertEqual(run_bounded(witness.command(),timeout=witness.RUN_TIMEOUT),b'ready')
   witness.assert_contained(self)


class TemplateCleanupControls(unittest.TestCase):
    def test_interrupted_secondary_setup_cleans_scratch(self):
        setup = PristineFixtures.setUp
        for cls, method in (
                (Matrix, 'test_template_is_built_once_and_tests_are_isolated'),
                (IndependentReviewControls, 'test_template_is_shared_and_legacy_matrix_is_private')):
            with self.subTest(owner=cls.__name__):
                owner = cls(method)
                held = []

                def interrupt(case):
                    setup(case)
                    if case is not owner:
                        # Keep the secondary alive so finalization cannot hide a missed cleanup.
                        held.append(case)
                        self.addCleanup(case.doCleanups)
                        raise RuntimeError('interrupted secondary setup')

                result = unittest.TestResult()
                with mock.patch.object(PristineFixtures, 'setUp', interrupt):
                    unittest.TestSuite([owner]).run(result)
                self.assertEqual(result.testsRun, 1)
                self.assertEqual(len(result.errors), 1)
                self.assertIn('interrupted secondary setup', result.errors[0][1])
                self.assertEqual(len(held), 1)
                self.assertFalse(held[0].scratch.exists())
                self.assertFalse(owner.scratch.exists())


class Metrics(unittest.TestCase):
    def test_identity_is_sample_level_not_byte_level(self):
        result = cq.diff_metrics(FRAME, FRAME, cq.SAMPLE_COUNT)
        self.assertEqual(result, {'psnr_db': None, 'max_error': 0,
                                  'mismatches': 0, 'samples': cq.SAMPLE_COUNT})

    def test_single_code_value_difference_is_one_mismatch(self):
        altered = bytearray(FRAME)
        altered[0] = (altered[0] + 1) % 256
        result = cq.diff_metrics(bytes(altered), FRAME, cq.SAMPLE_COUNT)
        self.assertEqual(result['mismatches'], 1)
        self.assertEqual(result['max_error'], 1)

    def test_length_mismatch_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            cq.diff_metrics(FRAME[:-1], FRAME, cq.SAMPLE_COUNT)
        self.assertEqual(str(caught.exception), 'p10 buffer length differs')

    def test_wrong_sample_count_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            cq.diff_metrics(FRAME, FRAME, 65536)
        self.assertEqual(str(caught.exception), 'unexpected p10 sample count')


if __name__ == '__main__':
    unittest.main()
