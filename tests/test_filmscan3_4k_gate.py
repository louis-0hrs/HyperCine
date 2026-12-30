# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
"""Portable negative controls; these tests do not execute or qualify Metal."""
import copy
import io
import json
import re
import subprocess
import sys
from unittest.mock import patch
from pathlib import Path
import tempfile
import unittest

import validate_filmscan3_4k_ffmpeg as gate


class ParityGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cpu, self.metal = self.root / 'cpu', self.root / 'metal'
        self.frame = dict(frame_index=0, fs_rate_limiter=0, previous_sample_bytes=8,
                          sample_bytes=8, quant=[1]*36, scale=[1]*36,
                          coefficient_hash='full', coefficient_fnv64=['0'*16]*30)
        for directory in (self.cpu, self.metal):
            directory.mkdir()
            (directory / 'frame_0000.cfhd').write_bytes(b'CFHDtest')
            self.trace(directory, [self.frame])

    def trace(self, directory, frames):
        (directory / 'trace.json').write_text(json.dumps(dict(profile='filmscan3', frames=frames)))

    def test_actual_cmake_registration_requires_metal_and_cpu(self):
        source = (Path(__file__).resolve().parents[1] / 'CMakeLists.txt').read_text()
        block = re.search(r'(?s)add_test\(NAME filmscan3_metal_4k_ffmpeg_gate\b.*?'
                          r'set_tests_properties\(filmscan3_metal_4k_ffmpeg_gate\b.*?\)', source)
        self.assertIsNotNone(block, '4K gate registration missing')
        project = self.root / 'cmake'
        project.mkdir()
        (project / 'CMakeLists.txt').write_text(
            'cmake_minimum_required(VERSION 3.25)\nproject(GateContract NONE)\nenable_testing()\n'
            'set(Python3_EXECUTABLE "' + Path(sys.executable).as_posix() + '")\n'
            'foreach(name hypercine_encode_filmscan3 hypercine_encode_filmscan3_metal)\n'
            'add_executable(${name} IMPORTED)\n'
            'set_target_properties(${name} PROPERTIES IMPORTED_LOCATION "${CMAKE_CURRENT_SOURCE_DIR}/${name}")\n'
            'endforeach()\n' + block.group(0))
        build = project / 'build'
        subprocess.run(['cmake', '-S', str(project), '-B', str(build)],
                       check=True, capture_output=True)
        document = json.loads(subprocess.check_output(
            ['ctest', '--test-dir', str(build), '-C', 'Release', '--show-only=json-v1']))
        test = document['tests'][0]
        command = test['command']
        self.assertEqual(Path(command[command.index('--encoder') + 1]).name,
                         'hypercine_encode_filmscan3_metal')
        self.assertEqual(Path(command[command.index('--cpu-encoder') + 1]).name,
                         'hypercine_encode_filmscan3')
        self.assertIn('--require-metal', command)
        self.assertEqual(command[command.index('--frames') + 1], '16')
        properties = {p['name']: p['value'] for p in test['properties']}
        self.assertIn('gpu-required', properties['LABELS'])
        self.assertTrue(properties['RUN_SERIAL'])
        self.assertNotIn('SKIP_RETURN_CODE', properties)

    def test_fixture_cycle_is_deterministic_and_changes_complexity(self):
        with patch.object(gate, 'WIDTH', 32), patch.object(gate, 'HEIGHT', 8):
            sources = gate.make_inputs(self.root, 16)
            first = [p.read_bytes() for p in sources]
            self.assertEqual(len(sources), 16)
            self.assertEqual(len(set(first)), 4)
            self.assertTrue(all(len(data) == 32*8*4 for data in first))
            self.assertEqual(first[:4], first[4:8])
            repeat = self.root / 'repeat'
            repeat.mkdir()
            self.assertEqual(first, [p.read_bytes() for p in gate.make_inputs(repeat, 16)])
            with self.assertRaises(FileExistsError):
                gate.make_inputs(self.root, 16)

    def test_required_metal_rejects_missing_or_same_cpu_tool_before_encoding(self):
        base = ['gate', '--encoder', 'tool', '--ffmpeg', 'ffmpeg',
                '--ffprobe', 'ffprobe', '--require-metal']
        for options in ([], ['--cpu-encoder', 'tool']):
            with self.subTest(options=options), patch.object(sys, 'argv', base + options), \
                    patch.object(gate, 'make_inputs') as inputs, self.assertRaises(ValueError):
                gate.main()
            inputs.assert_not_called()

    def test_cpu_substitution_cannot_satisfy_required_metal(self):
        argv = ['gate', '--encoder', 'cpu-renamed-as-metal', '--cpu-encoder', 'cpu',
                '--ffmpeg', 'ffmpeg', '--ffprobe', 'ffprobe', '--require-metal']
        with patch.object(sys, 'argv', argv), \
                patch.object(gate, 'make_inputs', return_value=[self.root / 'input']), \
                patch.object(gate.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, stdout='')) as run, \
                self.assertRaisesRegex(ValueError, 'mandatory Metal device missing'):
            gate.main()
        self.assertEqual(run.call_count, 1)  # refuse before CPU comparison/decode

    def test_matching_complete_packet_and_trace(self):
        gate.compare_outputs(self.cpu, self.metal, 1)

    def test_packet_difference_reports_frame_and_first_byte(self):
        for packet, offset in ((b'CFHDtesX', 7), (b'CFHDtestX', 8), (b'', 0)):
            with self.subTest(packet=packet):
                (self.metal / 'frame_0000.cfhd').write_bytes(packet)
                with self.assertRaisesRegex(ValueError, 'frame 0.*byte %d' % offset):
                    gate.compare_outputs(self.cpu, self.metal, 1)

    def test_every_state_table_and_band_field_is_binding(self):
        for field in self.frame:
            changed = copy.deepcopy(self.frame)
            if field == 'coefficient_hash':
                changed[field] = 'off'
            elif isinstance(changed[field], list):
                changed[field][0] = '1'*16 if field == 'coefficient_fnv64' else 2
            else:
                changed[field] += 1
            self.trace(self.metal, [changed])
            with self.subTest(field=field), self.assertRaises(ValueError):
                gate.compare_outputs(self.cpu, self.metal, 1)

    def test_identical_malformed_traces_never_pass(self):
        mutations = [dict(frame_index=True), dict(fs_rate_limiter=0.0),
                     dict(previous_sample_bytes=False), dict(sample_bytes=9),
                     dict(quant=[1]*35), dict(scale=[True]*36),
                     dict(coefficient_hash='off'), dict(coefficient_fnv64=['bad']*30)]
        for mutation in mutations:
            changed = dict(self.frame, **mutation)
            for directory in (self.cpu, self.metal):
                self.trace(directory, [changed])
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                gate.compare_outputs(self.cpu, self.metal, 1)

    def test_missing_reordered_and_duplicate_frames_fail(self):
        second = dict(self.frame, frame_index=1)
        for frames in ([], [second], [self.frame, self.frame], [second, self.frame]):
            for directory in (self.cpu, self.metal):
                self.trace(directory, frames)
            with self.subTest(frames=frames), self.assertRaises(ValueError):
                gate.compare_outputs(self.cpu, self.metal, 2)

    def test_duplicate_json_keys_fail(self):
        path = self.metal / 'trace.json'
        path.write_text('{"profile":"filmscan3","frames":[],"frames":' + json.dumps([self.frame]) + '}')
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            gate.compare_outputs(self.cpu, self.metal, 1)

    def test_missing_packet_fails(self):
        (self.metal / 'frame_0000.cfhd').unlink()
        with self.assertRaises((ValueError, OSError)):
            gate.compare_outputs(self.cpu, self.metal, 1)

    def test_metal_audit_must_cover_every_frame_and_level(self):
        valid = 'Required Metal device: Test GPU\nMetal device: Test GPU; audited frames=16 levels=144 upload_ms=1\n'
        gate.require_metal_audit(valid, 16)
        for invalid in ('', 'Required Metal device: Test GPU',
                        valid.replace('frames=16', 'frames=1'),
                        valid.replace('levels=144', 'levels=143')):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                gate.require_metal_audit(invalid, 16)

    def test_native_audit_requires_one_complete_counter_row(self):
        bgra = 'Required Metal device: GPU\nMetal device: GPU; audited frames=16 levels=144\n'
        counters = 'Native Metal uploads=48 wavelets=432 readbacks=624 commands=16 buffers=41\n'
        gate.require_native_audit(bgra + counters, 16)
        for invalid in (bgra, counters, bgra + counters * 2, bgra + 'extra ' + counters,
                        bgra + counters.rstrip() + ' extra', bgra.replace('144', '9') + counters,
                        *(bgra + counters.replace(value, '0') for value in ('48', '432', '624', '16', '41'))):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                gate.require_native_audit(invalid, 16)

    def test_required_metal_replays_cpu_planes_then_decodes_all_three_packets(self):
        argv = ['gate', '--encoder', 'metal', '--cpu-encoder', 'cpu', '--require-metal',
                '--ffmpeg', 'ffmpeg', '--ffprobe', 'ffprobe']
        bgra = 'Required Metal device: GPU\nMetal device: GPU; audited frames=1 levels=9\n'
        counters = 'Native Metal uploads=3 wavelets=27 readbacks=39 commands=1 buffers=41\n'
        for failure in (None, 'native Metal counters', 'native plane size', 'packet differs', 'trace mismatch'):
            calls = []

            def encode(cmd, **kwargs):
                out = Path(cmd[-2])
                out.mkdir()
                frame = self.frame.copy()
                packet = b'CFHDtest'
                if '--reference-yuv' in cmd:
                    self.assertEqual(cmd[0], 'cpu')
                    data = b'abc' if failure == 'native plane size' else b'abcd'
                    (out / 'frame_0000.reference.yuv').write_bytes(data)
                if '--input-yuv422p10le' in cmd:
                    self.assertEqual(cmd[0], 'metal')
                    self.assertEqual(Path(cmd[-1]), calls[1] / 'frame_0000.reference.yuv')
                    if failure == 'trace mismatch':
                        frame['fs_rate_limiter'] += 1
                    if failure == 'packet differs':
                        packet = b'CFHDtesX'
                self.trace(out, [frame])
                (out / 'frame_0000.cfhd').write_bytes(packet)
                calls.append(out)
                audited = '--input-yuv422p10le' in cmd and failure != 'native Metal counters'
                return subprocess.CompletedProcess(cmd, 0, stdout=bgra + counters if audited else bgra)

            with self.subTest(failure=failure), patch('builtins.print'), patch.object(sys, 'argv', argv), \
                    patch.object(gate, 'make_inputs', return_value=[self.root / 'input']), \
                    patch.object(gate, 'EXPECTED_BYTES', 4), patch.object(gate.subprocess, 'run', side_effect=encode), \
                    patch.object(gate, 'decode', return_value=('avi', 4)) as decode, \
                    patch.object(gate, 'ffprobe_geometry', return_value=(3840, 2160, 'yuv422p10le')):
                if failure:
                    with self.assertRaisesRegex(ValueError, failure):
                        gate.main()
                    decode.assert_not_called()
                else:
                    gate.main()
                    self.assertEqual(len(set(calls)), 3)
                    self.assertEqual([call.args[-1] for call in decode.call_args_list], calls)

    def test_native_file_and_process_errors_do_not_publish_paths_or_decode(self):
        argv = ['gate', '--encoder', 'metal', '--cpu-encoder', 'cpu', '--require-metal',
                '--ffmpeg', 'ffmpeg', '--ffprobe', 'ffprobe']
        marker = 'private-plane-sentinel'
        original_stat, original_open = Path.stat, Path.open
        for failure in ('missing', 'stat', 'read', 'rejected', 'timeout'):
            calls, faults = [], []
            stdout, stderr = io.StringIO(), io.StringIO()
            child_failure = failure in ('rejected', 'timeout')

            def encode(cmd, **kwargs):
                calls.append(cmd[0])
                self.assertLessEqual(len(calls), 3 if child_failure else 2)
                if len(calls) == 3:
                    self.assertIn('--input-yuv422p10le', cmd)
                    self.assertEqual(Path(cmd[-1]).name, 'frame_0000.reference.yuv')
                    faults.append(failure)
                    if failure == 'timeout':
                        raise subprocess.TimeoutExpired(cmd + [marker], 900, output=marker, stderr=marker)
                    raise subprocess.CalledProcessError(1, cmd + [marker], output=marker, stderr=marker)
                out = Path(cmd[-2])
                out.mkdir()
                self.trace(out, [self.frame])
                (out / 'frame_0000.cfhd').write_bytes(b'CFHDtest')
                if '--reference-yuv' in cmd and failure != 'missing':
                    (out / 'frame_0000.reference.yuv').write_bytes(b'abcd')
                return subprocess.CompletedProcess(cmd, 0, stdout=(
                    'Required Metal device: GPU\nMetal device: GPU; audited frames=1 levels=9\n'))

            def stat_plane(path, *args, **kwargs):
                if failure == 'stat' and path.name.endswith('.reference.yuv'):
                    faults.append('stat')
                    raise PermissionError(13, marker, str(path))
                return original_stat(path, *args, **kwargs)

            class Unreadable(io.BytesIO):
                def read(self, size=-1):
                    faults.append('read')
                    raise OSError(5, marker, marker)

            def open_plane(path, mode='r', *args, **kwargs):
                if failure == 'read' and mode == 'rb' and path.name.endswith('.reference.yuv'):
                    return Unreadable()
                return original_open(path, mode, *args, **kwargs)

            with self.subTest(failure=failure), patch.object(sys, 'argv', argv), \
                    patch.object(sys, 'stdout', stdout), patch.object(sys, 'stderr', stderr), \
                    patch.object(gate, 'make_inputs', return_value=[self.root / marker]), \
                    patch.object(gate, 'EXPECTED_BYTES', 4), patch.object(gate.subprocess, 'run', side_effect=encode), \
                    patch.object(Path, 'stat', stat_plane), patch.object(Path, 'open', open_plane), \
                    patch.object(gate, 'decode') as decode, patch.object(gate, 'ffprobe_geometry') as probe:
                with self.assertRaises(SystemExit) as caught:
                    gate.cli()
                self.assertEqual(caught.exception.code, 1)
                self.assertEqual(calls, ['metal', 'cpu', 'metal'] if child_failure else ['metal', 'cpu'])
                self.assertEqual(faults, [] if failure == 'missing' else [failure])
                decode.assert_not_called()
                probe.assert_not_called()
                self.assertEqual(stderr.getvalue(), '')
                expected = {'timeout': 'native Metal encoder timed out',
                            'rejected': 'native Metal encoder failed'}.get(failure, 'native reference plane unavailable')
                self.assertEqual(stdout.getvalue(), 'FAIL: ' + expected + '\n')

    def test_reference_read_rechecks_extent_and_handles_short_reads(self):
        path = self.root / 'plane'
        path.write_bytes(b'abcd')
        with patch.object(gate, 'EXPECTED_BYTES', 4):
            for changed in (b'abc', b'abcde'):
                with patch.object(Path, 'open', return_value=io.BytesIO(changed)), \
                        self.assertRaisesRegex(ValueError, 'invalid native plane size'):
                    gate.check_reference_plane(path)

            class ShortReads(io.BytesIO):
                def read(self, size=-1):
                    return super().read(min(size, 2))

            with patch.object(Path, 'open', return_value=ShortReads(b'abcd')):
                gate.check_reference_plane(path)

    def test_child_command_and_io_errors_do_not_print_local_paths(self):
        for error in (OSError(5, 'read', 'private-input'),
                      subprocess.CalledProcessError(1, ['program', 'private-input'])):
            with patch.object(gate, 'main', side_effect=error), patch.object(sys, 'stdout', io.StringIO()) as out, \
                    patch.object(sys, 'stderr', io.StringIO()) as err, self.assertRaises(SystemExit) as caught:
                gate.cli()
            self.assertEqual(caught.exception.code, 1)
            self.assertEqual(err.getvalue(), '')
            self.assertEqual(out.getvalue(), 'FAIL: 4K gate I/O or child process failed\n')

    def test_wrong_decode_geometry_format_and_storage_fail(self):
        gate.check_decode(3840, 2160, 'yuv422p10le', gate.EXPECTED_BYTES)
        for values in ((1920, 1080, 'yuv422p10le', gate.EXPECTED_BYTES),
                       (3840, 2160, 'yuv422p', gate.EXPECTED_BYTES),
                       (3840, 2160, 'yuv422p10le', 0)):
            with self.subTest(values=values), self.assertRaises(ValueError):
                gate.check_decode(*values)


if __name__ == '__main__':
    unittest.main()
