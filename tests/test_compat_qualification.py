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
import copy
import errno
import importlib.util
import os
from unittest import mock
import pathlib
import socket
import struct
import subprocess
import threading
import time
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import compat_qualification as cq
import compat_process
from compat_process import run_bounded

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


class Matrix(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        SyntheticTree(self.root).write()
        self.artifacts, self.payloads = cq.inventory(self.root)
        self.matrix = cq.build_matrix(self.artifacts, self.payloads)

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
        (self.root / 'standalone' / 'flat.cfhd').write_bytes(OTHER)
        with self.assertRaises(ValueError) as caught:
            cq.validate_matrix(self.matrix, self.root)
        self.assertEqual(str(caught.exception), 'artifact digest mismatch')


class ReplayControls(unittest.TestCase):
    setUp = Matrix.setUp
    row = Matrix.row
    def test_mutated_capture(self):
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


PROCESS_SYNCHRONIZE = 0x00100000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

# These controls require a process-instance token, which is provided by
# Windows creation times, Linux procfs and macOS libproc. Other platforms
# still run the command/channel controls; missing identity coverage is an
# explicit skip.
requires_process_identity = unittest.skipUnless(
    sys.platform in ('win32', 'darwin') or Path('/proc/self').is_dir(),
    'process-instance identity requires Windows, Linux procfs or macOS libproc')


def boot_token():
    """Name this boot, so a start time is never read across boots.

    A start time is counted from the boot, so the same number comes back
    after a reboot and could name another instance; the boot identifier
    keeps an earlier boot apart from a later one.
    """
    try:
        identifier = Path('/proc/sys/kernel/random/boot_id').read_text(
            encoding='utf-8', errors='replace').strip()
    except OSError:
        identifier = ''
    return identifier.split('-')[0] or 'unknown'


def _windows_creation_token(kernel, handle):
    """Read the creation time of the process object ``handle`` names."""
    import ctypes
    from ctypes import wintypes
    created, exited, kernel_time, user_time = (wintypes.FILETIME()
                                              for _ in range(4))
    if not kernel.GetProcessTimes(handle, ctypes.byref(created),
                                  ctypes.byref(exited),
                                  ctypes.byref(kernel_time),
                                  ctypes.byref(user_time)):
        raise ctypes.WinError(ctypes.get_last_error())
    return 'windows:%08x%08x' % (created.dwHighDateTime & 0xffffffff,
                                 created.dwLowDateTime & 0xffffffff)


DARWIN_PROC_PIDTBSDINFO = 3
_DARWIN_ENTRY_READER = None


def _darwin_entry_reader():
    """Load libproc and its process-table entry, once per process."""
    import ctypes
    import ctypes.util

    class ProcBsdInfo(ctypes.Structure):
        """struct proc_bsdinfo from sys/proc_info.h."""

        _fields_ = [
            ('pbi_flags', ctypes.c_uint32),
            ('pbi_status', ctypes.c_uint32),
            ('pbi_xstatus', ctypes.c_uint32),
            ('pbi_pid', ctypes.c_uint32),
            ('pbi_ppid', ctypes.c_uint32),
            ('pbi_uid', ctypes.c_uint32),
            ('pbi_gid', ctypes.c_uint32),
            ('pbi_ruid', ctypes.c_uint32),
            ('pbi_rgid', ctypes.c_uint32),
            ('pbi_svuid', ctypes.c_uint32),
            ('pbi_svgid', ctypes.c_uint32),
            ('rfu_1', ctypes.c_uint32),
            ('pbi_comm', ctypes.c_char * 16),
            ('pbi_name', ctypes.c_char * 32),
            ('pbi_nfiles', ctypes.c_uint32),
            ('pbi_pgid', ctypes.c_uint32),
            ('pbi_pjobc', ctypes.c_uint32),
            ('e_tdev', ctypes.c_uint32),
            ('e_tpgid', ctypes.c_uint32),
            ('pbi_nice', ctypes.c_int32),
            ('pbi_start_tvsec', ctypes.c_uint64),
            ('pbi_start_tvusec', ctypes.c_uint64),
        ]

    library = ctypes.CDLL(ctypes.util.find_library('proc')
                          or '/usr/lib/libproc.dylib', use_errno=True)
    library.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int,
                                     ctypes.c_uint64, ctypes.c_void_p,
                                     ctypes.c_int]
    library.proc_pidinfo.restype = ctypes.c_int
    return ctypes, ProcBsdInfo, library


def _darwin_bsd_info(pid):
    """Read libproc's process-table entry for ``pid``.

    ``None`` means no process owns the identifier at all, which is already
    its exit: a reaped child and a retired process both read that way. Any
    other refusal - no permission to inspect the process - raises instead,
    so an entry that could not be read is never taken for an exit.
    """
    global _DARWIN_ENTRY_READER
    if _DARWIN_ENTRY_READER is None:
        _DARWIN_ENTRY_READER = _darwin_entry_reader()
    ctypes, entry_type, library = _DARWIN_ENTRY_READER
    entry = entry_type()
    filled = library.proc_pidinfo(pid, DARWIN_PROC_PIDTBSDINFO, 0,
                                  ctypes.byref(entry), ctypes.sizeof(entry))
    if filled == ctypes.sizeof(entry):
        return entry
    error = ctypes.get_errno()
    if error == errno.ESRCH:
        return None
    raise OSError(error, os.strerror(error))


def instance_token(pid):
    """Report which process instance owns ``pid``, or ``None`` if none does.

    An identifier is reused, so the number alone never names the process
    that was started. The token below changes as soon as the identifier is
    handed to another process: Linux pairs this boot with the start time of
    the entry, Windows uses the creation time, macOS reads the start time
    through libproc. ``None`` means no process holds the number at all,
    which is already its exit. Where the platform exposes no such source
    the token is empty, and the caller is then told to claim no binding
    rather than guess one.
    """
    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL,
                                      wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [
            ctypes.POINTER(wintypes.FILETIME)] * 4
        kernel.GetProcessTimes.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            # 87: no process object for this identifier, so nothing owns it.
            return None if ctypes.get_last_error() == 87 else ''
        try:
            return _windows_creation_token(kernel, handle)
        finally:
            kernel.CloseHandle(handle)
    if sys.platform == 'darwin':
        # macOS reports the start time as an absolute wall-clock reading
        # through libproc, so it needs no boot token: another instance
        # inherits neither that start time nor this boot. A process we may
        # not inspect reports no token, so no binding is claimed.
        try:
            entry = _darwin_bsd_info(pid)
        except OSError:
            return ''
        if entry is None:
            return None
        return 'darwin:%s:%s' % (entry.pbi_start_tvsec, entry.pbi_start_tvusec)
    if not Path('/proc/self').is_dir():
        return ''
    entry = Path('/proc') / str(pid) / 'stat'
    try:
        fields = entry.read_text(encoding='utf-8', errors='replace').rsplit(
            ')', 1)[1].split()
    except FileNotFoundError:
        return None
    # The fields after the command name start at field 3, so the start time
    # (field 22) is index 19; a short entry is never read as a token.
    if len(fields) < 20:
        return ''
    return 'linux:%s:%s' % (boot_token(), fields[19])


def linux_process_fields(pid):
    """Read the field list of a Linux process entry.

    ENOENT (the entry was reaped) and ESRCH (the pid resolved and the task
    then disappeared before its stat was generated) both mean the process
    object is gone, so they are reported as no fields. Every other read
    failure is an unknown answer and so is a malformed or truncated entry:
    those raise instead of answering, so no caller can read an unreadable
    entry as a termination it cannot prove.
    """
    entry = Path('/proc') / str(pid) / 'stat'
    try:
        text = entry.read_text(encoding='utf-8', errors='replace')
    except (FileNotFoundError, ProcessLookupError):
        return None
    parts = text.rsplit(')', 1)
    fields = parts[1].split() if len(parts) == 2 else []
    # A valid entry always carries its start time, so a shorter list proves
    # neither liveness nor termination.
    if len(fields) < 20:
        raise ValueError('unparsable /proc/%d/stat entry' % pid)
    return fields


def wait_for_linux_process_exit(pid, deadline, identity=None):
    """Report whether the Linux process entry ``pid`` names has exited."""
    while True:
        fields = linux_process_fields(pid)
        # Losing the process object is the one observed exit.
        if fields is None:
            return True
        # The entry is re-read every pass, so a token that changed proves
        # the identifier was handed to another process: the started child
        # owns the number no longer and has exited.
        if identity and (
                'linux:%s:%s' % (boot_token(), fields[19]) != identity):
            return True
        # An exited child can briefly remain an unreaped zombie: that state
        # is an exit even while its entry is listed.
        if fields[0] in ('Z', 'X'):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)


def observe_process_exit(pid, seconds, *, identity=None):
    """Report whether the started process that owns ``pid`` has exited.

    An endpoint closing is not a process exit: a peer can abort its own socket
    in its host software (Winsock WSAECONNABORTED, 10053) and keep running,
    and even a clean EOF only proves the channel closed. This reads the
    process's own state instead, and never signals an identifier.

    ``identity`` is the token the started process reported for itself (see
    ``instance_token``), so the number is never taken at face value: once
    the identifier is handed to another process, that recycled number is the
    started child's exit, never a stranger's liveness and never a
    stranger's end. Without the token only the number is left, so every
    assertion that promises a process exit passes one. An expired window is
    never an exit, and losing the process object is the one observed exit.
    An unreadable or malformed entry is neither: it refuses to answer
    rather than reporting a termination it cannot prove.
    """
    deadline = time.monotonic() + seconds
    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL,
                                      wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [
            ctypes.POINTER(wintypes.FILETIME)] * 4
        kernel.GetProcessTimes.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(PROCESS_SYNCHRONIZE
                                    | PROCESS_QUERY_LIMITED_INFORMATION,
                                    False, pid)
        if not handle:
            # 87: the process object is gone, so the process has exited.
            return ctypes.get_last_error() == 87
        try:
            # The handle names one process object, so its creation time
            # cannot change while the handle is held: another token means
            # the identifier now belongs to a stranger, and the started
            # child is gone. Waiting on the handle this check just
            # cleared is then a wait on that very child.
            if identity and _windows_creation_token(kernel, handle) != identity:
                return True
            remaining = max(0, int((deadline - time.monotonic()) * 1000))
            return kernel.WaitForSingleObject(handle, remaining) == 0
        finally:
            kernel.CloseHandle(handle)
    if Path('/proc/self').is_dir():
        return wait_for_linux_process_exit(pid, deadline, identity)
    if sys.platform == 'darwin':
        while True:
            current = instance_token(pid)
            # libproc reports a reaped and a retired process as no process
            # at all, so a missing entry is the observed exit. A token
            # that changed proves the identifier was handed to another
            # process: the started child owns the number no longer.
            if current is None:
                return True
            if identity and current and current != identity:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)
    while True:
        # Where this platform exposes no identity, the token is empty and
        # only the number is left to read.
        if identity:
            current = instance_token(pid)
            if current is not None and current != identity:
                return True
        try:
            # Signal 0 delivers nothing; it only proves the PID still exists.
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except OSError:
            return False
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)


class DescendantWitness:
    """A closed-pipe child must start, answer, and then lose its own socket.

    Only the disposable descendant owns the connected endpoint. The parent
    waits up to PARENT_GUARD so the readiness challenge normally completes
    before it exits, but this socket - never the parent's exit code - decides
    whether the descendant really ran. Its 30-second watchdog cannot explain
    an EOF accepted within our ten-second observation window; watchdog expiry
    also sends an explicit failure byte. Finally cleanup uses this separate
    socket, never a reaped process or recycled process-group ID.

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

    def report_source(self):
        """The prelude a synthetic process uses to report who it is.

        A PID alone is reused, so the process also reports the identity of
        its own instance, read through the observer's own ``instance_token``:
        one definition, so the two sides cannot disagree about the format.
        The identity file is written before the PID file, so a reader that
        waits for the PID never sees an identity that is still missing.
        """
        return '''import importlib.util, os, pathlib

def _report(suffix):
    spec = importlib.util.spec_from_file_location('_qualification', %r)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    token = module.instance_token(os.getpid())
    pathlib.Path(%r + suffix + '.id').write_text(token)
    pathlib.Path(%r + suffix).write_text(str(os.getpid()))
''' % (str(Path(__file__).resolve()), str(self.marker), str(self.marker))

    def reported_pid(self, suffix):
        """Read the PID a synthetic process reported, bounded and never guessed.

        Both synthetic processes write their own PID before they announce
        themselves, so this is their identity rather than an inference from
        the channel. Without a report nothing is claimed: ``None`` keeps the
        caller from promising an exit it cannot observe.
        """
        path = Path(str(self.marker) + suffix)
        def reported():
            try:
                return int(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                return None
        if not self.wait_until(lambda: reported() is not None, 2):
            return None
        return reported()

    def reported_identity(self, suffix):
        """Read the instance token a synthetic process reported for itself.

        The token is written before the PID that names it, so a PID on disk
        always has its identity next to it. An empty report is never a
        token: without one nothing binds the number to the started child.
        """
        path = Path(str(self.marker) + suffix + '.id')
        def reported():
            try:
                return path.read_text(encoding='utf-8').strip() or None
            except OSError:
                return None
        if not self.wait_until(lambda: reported() is not None, 2):
            return None
        return reported()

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

    def _accept_until_closing(self, listener):
        # Closing a listening socket from another thread need not interrupt
        # accept() on every platform. Keep the original admission deadline,
        # but observe cleanup's closing flag within its shorter join budget.
        deadline = time.monotonic() + self.run_timeout
        while not self.closing:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise socket.timeout('witness accept deadline expired')
            listener.settimeout(min(0.1, remaining))
            try:
                return listener.accept()
            except socket.timeout:
                pass
        raise OSError('witness listener closing')

    def _handshake(self):
        try:
            connection, _ = self._accept_until_closing(self.listener)
            with self.lock:
                if self.closing:
                    connection.close()
                    return
                self.connection = connection
                self.accepted.set()
            deadline = self.started + self.run_timeout
            if self.receive(self.connection, 5, deadline) != b'READY':
                raise AssertionError('descendant readiness missing')
            self.connection.sendall(b'P')
            if self.receive(self.connection, 1, deadline) != b'A':
                raise AssertionError('descendant readiness challenge failed')
            self.ready = True
            self.connection.sendall(b'G')
        except Exception:
            self.readiness_error = 'descendant readiness handshake failed'

    def wait_for_readiness(self, test):
        """Wait on the readiness handshake itself, not a separate short poll.

        The handshake thread ends when it accepted the descendant, read its
        READY, answered the challenge and released it, or when this fixture's
        own channel deadline expired. Joining it is the causal wait, so a
        descendant that started is never reported as a launch failure because
        an unrelated poll deadline passed first; an expired channel still
        fails and names the handshake, never a silent pass.
        """
        self.thread.join(self.run_timeout + 1)
        if self.readiness_error is not None:
            test.fail('descendant readiness handshake failed')
        if self.thread.is_alive():
            test.fail('descendant readiness handshake incomplete')
        test.assertTrue(self.ready, 'descendant never became ready')

    def command(self, *, hold_on_stop=False):
        # Child stdout/stderr are closed capture pipes. The socket is its only
        # liveness witness and remains open until the child process exits.
        # The child also reports its own PID: the socket only ever shows the
        # channel closing, so its exit is read from the process itself.
        # ``hold_on_stop`` models a peer that closes its endpoint and keeps
        # running, as an aborted host socket does; only the direct exit
        # observation can tell those apart.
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
_report('.parent')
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
child = subprocess.Popen([sys.executable] + %r + ['-c', %r],
    stdin=subprocess.DEVNULL%s, close_fds=True)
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
''' % (self.stop_listener.getsockname()[1], flags, child, capture,
       self.PARENT_GUARD, str(self.marker)))
        return [sys.executable] + flags + ['-c', parent]

    def _accept_parent(self):
        try:
            connection, _ = self._accept_until_closing(self.stop_listener)
            with self.lock:
                if self.closing:
                    connection.close()
                    return
                self.parent_connection = connection
                connection.settimeout(self.run_timeout)
            self.parent_alive = self.receive(
                connection, 1, time.monotonic() + self.run_timeout) == b'P'
        except (OSError, AssertionError):
            pass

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
        self.thread.join(timeout=self.RUN_TIMEOUT)
        test.assertFalse(self.thread.is_alive(), 'descendant handshake incomplete')
        test.assertIsNone(self.readiness_error, 'descendant readiness missing')
        test.assertTrue(self.ready, 'descendant readiness missing')
        deadline = self.started + self.OBSERVATION_WINDOW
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
                connection.close()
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
            self.temp.cleanup()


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
        self.assertTrue(DescendantWitness.wait_until(
            lambda: witness.parent_connection is not None and witness.parent_alive),
            'fixture did not accept the synthetic parent')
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
            self.assertTrue(DescendantWitness.wait_until(
                lambda: witness.parent_connection is not None and witness.parent_alive),
                'fixture did not accept the running parent')
            with self.assertRaisesRegex(AssertionError,
                                        'synthetic parent did not exit after STOP'):
                witness.stop_parent(self)
            self.assertTrue(witness.parent_closed, 'endpoint close not witnessed')
            self.assertIsNotNone(witness.parent_pid, 'parent identity not reported')
            self.assertIsNone(survivor.poll(), 'the running parent exited on its own')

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
        if pid is not None:
            self.addCleanup(self.wait_for_reported_exit, pid,
                            witness.reported_identity('.pid'))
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
            Path(str(witness.marker) + '.pid.id').unlink()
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
        self.assertFalse(witness.thread.is_alive(), 'witness reader survived cleanup')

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


class ProcessExitObservationControls(unittest.TestCase):
    """Injected /proc answers for the Linux process-exit observation.

    The real arm needs procfs and a real unreadable entry to answer each of
    these cases; these controls pin every answer it has to distinguish
    without depending on this host's platform or on a fault it cannot create.
    """

    # The fields after the command name, start time (index 19) last.
    LIVE = 'S 1 4242 4242 0 -1 4194560 0 0 0 0 0 0 0 0 20 0 1 0 4242'
    # One complete entry exactly as procfs reports it.
    ENTRY = '4242 (python) ' + LIVE

    def read_entry(self, call=linux_process_fields, *, answer=None, error=None):
        """Read one entry through ``call`` with an injected /proc answer."""
        with mock.patch.object(Path, 'read_text', return_value=answer,
                               side_effect=error):
            return call(4242)

    def observe(self, wait=wait_for_linux_process_exit, module=None, *,
                fields=None, identity=None, seconds=0.05):
        """Run the wait loop with an injected entry reader."""
        module = sys.modules[__name__] if module is None else module

        def read(pid):
            return fields

        with mock.patch.object(module, 'linux_process_fields', read), \
                mock.patch.object(module, 'boot_token', return_value='BOOT'):
            return wait(4242, time.monotonic() + seconds, identity)

    def test_missing_entry_is_the_exit(self):
        self.assertIsNone(self.read_entry(
            error=FileNotFoundError(2, 'No such file or directory')))

    def test_reaped_task_is_the_exit(self):
        self.assertIsNone(self.read_entry(
            error=ProcessLookupError(3, 'No such process')))

    def test_unreadable_entry_is_not_an_exit(self):
        # EACCES is an unknown answer: it must not read as a termination.
        with self.assertRaises(PermissionError):
            self.read_entry(error=PermissionError(13, 'Permission denied'))

    def test_io_failure_is_not_an_exit(self):
        with self.assertRaises(OSError):
            self.read_entry(error=OSError(errno.EIO, 'Input/output error'))

    def test_unparsable_entry_is_not_an_exit(self):
        with self.assertRaisesRegex(ValueError, 'unparsable'):
            self.read_entry(answer='4242 python S 1 4242')

    def test_short_entry_is_not_an_exit(self):
        with self.assertRaisesRegex(ValueError, 'unparsable'):
            self.read_entry(answer='4242 (python) S 1 4242')

    def test_complete_entry_keeps_its_state_and_start_time(self):
        fields = self.read_entry(answer=self.ENTRY)
        self.assertEqual(fields[0], 'S')
        self.assertEqual(fields[19], '4242')

    def test_live_entry_keeps_running(self):
        self.assertFalse(self.observe(fields=self.LIVE.split()))

    def test_zombie_entry_is_the_exit(self):
        self.assertTrue(self.observe(fields=self.LIVE.replace('S ', 'Z ', 1).split()))

    def test_reaped_zombie_state_is_the_exit(self):
        self.assertTrue(self.observe(fields=self.LIVE.replace('S ', 'X ', 1).split()))

    def test_changed_start_time_is_the_exit(self):
        self.assertTrue(self.observe(fields=self.LIVE.split(),
                                    identity='linux:BOOT:1'))

    def test_matching_start_time_keeps_running(self):
        self.assertFalse(self.observe(fields=self.LIVE.split(),
                                     identity='linux:BOOT:4242'))

    def test_lost_process_object_is_the_exit(self):
        self.assertTrue(self.observe(fields=None))

    def mutant(self, old, new):
        source = Path(__file__).read_text(encoding='utf-8')
        self.assertEqual(source.count(old), 1, 'mutation target changed')
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / 'compat_qualification_mutant.py'
        path.write_text(source.replace(old, new), encoding='utf-8')
        spec = importlib.util.spec_from_file_location(
            'compat_qualification_mutant', path)
        mutant = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mutant)
        return mutant

    def test_broad_catch_mutant_is_not_accepted(self):
        # Reverting the two kernel exit errnos to every OSError/IndexError
        # makes an unreadable entry answer "exited" instead of refusing.
        mutant = self.mutant('except (FileNotFoundError, '
                             'ProcessLookupError):',
                             'except (OSError, IndexError):')
        with self.assertRaises(AssertionError):
            with self.assertRaises(PermissionError):
                self.read_entry(mutant.linux_process_fields,
                                error=PermissionError(13, 'Permission denied'))
        with mock.patch.object(Path, 'read_text',
                               side_effect=PermissionError(13, 'Permission denied')):
            self.assertTrue(mutant.wait_for_linux_process_exit(
                4242, time.monotonic() + 0.05))

    def test_short_fields_mutant_is_not_accepted(self):
        # Reporting a truncated entry as no entry makes a malformed read
        # the observed exit instead of a refusal.
        mutant = self.mutant(
            'raise ValueError(' + repr('unparsable /proc/%d/stat entry')
            + ' % pid)', 'return None')
        with self.assertRaises(AssertionError):
            with self.assertRaisesRegex(ValueError, 'unparsable'):
                self.read_entry(mutant.linux_process_fields,
                                answer='4242 (python) S 1 4242')
        with mock.patch.object(Path, 'read_text',
                               return_value='4242 (python) S 1 4242'):
            self.assertTrue(mutant.wait_for_linux_process_exit(
                4242, time.monotonic() + 0.05))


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


class IndependentReviewControls(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.root=SyntheticTree(pathlib.Path(self.tmp.name)).write()
  a,p=cq.inventory(self.root);self.matrix=cq.build_matrix(a,p)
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
  f=self.root/'PRIVATE_REVIEW_SENTINEL.json';f.write_text('[]')
  self.cli_refused(f)
 def cli_refused(self,f):
  command=[sys.executable]+(['-O'] if sys.flags.optimize else [])+[str(Path(cq.__file__)), '--verify',str(f),'--fixtures',str(self.root)]
  p=subprocess.run(command,capture_output=True,text=True,timeout=10)
  self.assertEqual(p.returncode,2,p.stderr)
  self.assertEqual(p.stdout,'')
  self.assertEqual(p.stderr,'compat qualification failed: invalid evidence or bounded tool failure\n')
 def test_nested_manifest_sanitized(self):
  for bad in [[],{'files':[None]}, {'samples':{'bad':'shape'}}, {'files':['private']}]:
   (self.root/'standalone/manifest.json').write_text(json.dumps(bad))
   f=self.root/'PRIVATE_REVIEW_SENTINEL.json';f.write_text(json.dumps(self.matrix))
   self.cli_refused(f)
 def test_psnr_semantics_and_types(self):
  for value in [True,{},[],float('nan'),float('inf'),1.0]:
   c=self.local_row();c['metrics']['psnr_db']=value
   with self.assertRaisesRegex(ValueError,'PSNR'):cq.validate_matrix(self.matrix,self.root)
 def test_known_manifest_provenance(self):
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
  self.local_row();f=self.root/'matrix.json';f.write_text(json.dumps(self.matrix))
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
   f=self.root/'PRIVATE_REVIEW_SENTINEL.json';f.write_text(json.dumps(m));self.cli_refused(f)
  for field in ['decoder','capture','against','metrics']:
   m=copy.deepcopy(self.matrix);m['rows'][0]['comparisons'][0][field]=[]
   f=self.root/'PRIVATE_REVIEW_SENTINEL.json';f.write_text(json.dumps(m));self.cli_refused(f)
  for field in ['artifact','sha256','role','producer','source_commit']:
   m=copy.deepcopy(self.matrix);m['rows'][0]['packet'][field]=[]
   f=self.root/'PRIVATE_REVIEW_SENTINEL.json';f.write_text(json.dumps(m));self.cli_refused(f)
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
