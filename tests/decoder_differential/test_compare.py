# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
import io
import json
import math
import struct
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from compare import (align_bgra_orientation, avi_sequence, compare, compare_bgra, digest,
                     flip_vertical, manifest_root, select_filter, summarize, unpack,
                     unpack_bgra, verified_packet)
import compare as differential


class SelectionTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.corpus = self.root/'corpus'
        self.output = self.root/'report.json'
        audit = patch.object(differential, 'audit_case', side_effect=self.record)
        run_tool = patch.object(differential, 'run', return_value='test version\n')
        self.audit = audit.start()
        self.addCleanup(audit.stop)
        self.run_tool = run_tool.start()
        self.addCleanup(run_tool.stop)

    @staticmethod
    def record(packet, width, height, label, args, **kwargs):
        return dict(label=label, stable_gopro=True, stable_ffmpeg=True,
                    planes={plane: dict(max_abs=0) for plane in ('Y', 'Cb', 'Cr')})

    def invoke_argv(self, extra):
        argv = ['compare.py', '--corpus', str(self.corpus), '--sdk-dump', 'fake-sdk',
                '--ffmpeg', 'fake-ffmpeg', '--ffprobe', 'fake-ffprobe',
                '--work', str(self.root/'work'), '--output', str(self.output)] + extra
        with patch.object(differential.sys, 'argv', argv), redirect_stdout(io.StringIO()):
            differential.main()

    def invoke(self, selector=None):
        extra = ['--skip-sequence']
        if selector is not None:
            extra += ['--only', selector]
        self.invoke_argv(extra)

    def test_bgra_repeat_failure_keeps_report(self):
        label = 'historical-flat'
        arms = dict(differential.BGRA_ARMS)
        changed_arm = 'bt709_full_neighbor'
        for unstable in (None, 'gopro', changed_arm):
            with self.subTest(unstable=unstable):
                if self.output.exists():
                    self.output.unlink()
                calls = Counter()
                sdk_frames = [bytes([16])*16, bytes([17 if unstable == 'gopro' else 16])*16]
                ffmpeg_frames = {name: [bytes([24])*16, bytes([25 if unstable == name else 24])*16]
                                 for name in arms}

                def write_repeat(name, frames, output):
                    output.write_bytes(frames[calls[name]])
                    calls[name] += 1

                def run(command):
                    if command[-1] == 'bgra':
                        write_repeat('gopro', sdk_frames, command[2])
                    else:
                        self.assertEqual(command[1:], ['-version'])
                    return 'test version\n'

                def ffmpeg_raw(args, wrapped, output, *, filters, frames, pix_fmt):
                    self.assertEqual((frames, pix_fmt), (1, 'bgra'))
                    name = next(name for name, value in arms.items() if value == filters)
                    write_repeat(name, ffmpeg_frames[name], output)

                def audit(packet, width, height, audit_label, args):
                    record = self.record(packet, width, height, audit_label, args)
                    record['bgra'] = differential.bgra_controls(self.root/'sample.cfhd', 2, 2,
                                                               self.root, args)
                    return record

                self.run_tool.side_effect = run
                self.audit.side_effect = audit
                with patch.object(differential, 'ffmpeg_raw', side_effect=ffmpeg_raw):
                    if unstable is None:
                        self.invoke(label)
                    else:
                        failure = ('gopro' if unstable == 'gopro' else f'ffmpeg-{unstable}')
                        with self.assertRaisesRegex(RuntimeError, f'^Repeated decoder output unstable: {label}-bgra-{failure}$'):
                            self.invoke(label)
                case, = json.loads(self.output.read_text(encoding='utf-8'))['cases']
                self.assertTrue(case['stable_gopro'])
                self.assertTrue(case['stable_ffmpeg'])
                bgra = case['bgra']
                self.assertEqual(bgra['gopro_stable'], unstable != 'gopro')
                self.assertEqual(bgra['gopro_repeat_hashes'], list(map(digest, sdk_frames)))
                self.assertEqual(set(bgra['arms']), set(arms))
                for name, arm in bgra['arms'].items():
                    self.assertEqual(arm['stable'], unstable != name)
                    self.assertEqual(arm['repeat_hashes'], list(map(digest, ffmpeg_frames[name])))
                    self.assertEqual(arm['planes']['B']['max_abs'], 8)

    def test_only_1080p_uses_only_selected_inputs(self):
        root = self.corpus/'low'/'1080p-16f'
        relative = 'frames/low-sequence-1920x1080/frame_0003/sdk.cfhd'
        path = root/relative
        path.parent.mkdir(parents=True)
        packet = b'synthetic selected packet'
        path.write_bytes(packet)
        sha = digest(packet)
        frame = dict(frame_index=3, width=1920, height=1080, pattern='Gradient', sdk_sha256=sha)
        artifact = dict(path=relative, byte_length=len(packet), sha256=sha)
        manifest = dict(profile=dict(quality='low'), frames=[frame], artifacts=[artifact])
        tier_manifest = json.dumps(manifest)
        (root/'manifest.json').write_text(tier_manifest, encoding='utf-8')
        # Both manifests describe valid packets for this case. Only the exact
        # tier is requested; matching geometry alone cannot distinguish them.
        legacy_packet = b'synthetic legacy packet'
        legacy_path = root.parent/relative
        legacy_path.parent.mkdir(parents=True)
        legacy_path.write_bytes(legacy_packet)
        legacy_sha = digest(legacy_packet)
        legacy_manifest = json.dumps(dict(
            profile=manifest['profile'], frames=[dict(frame, sdk_sha256=legacy_sha)],
            artifacts=[dict(artifact, byte_length=len(legacy_packet), sha256=legacy_sha)]))
        (root.parent/'manifest.json').write_text(legacy_manifest, encoding='utf-8')
        self.invoke('low-3')
        self.audit.assert_called_once()
        self.assertEqual(self.audit.call_args.args[:4], (packet, 1920, 1080, 'low-3'))
        report = json.loads(self.output.read_text(encoding='utf-8'))
        self.assertEqual(report['corpus']['inventory'], ['low-3'])
        self.assertEqual(report['cases'][0]['corpus_manifest_sha256'], digest(tier_manifest.encode('utf-8')))

    def test_only_exact_historical_label_needs_no_corpus(self):
        self.invoke('historical-gradient')
        self.audit.assert_called_once()
        self.assertEqual(self.audit.call_args.args[1:4], (128, 128, 'historical-gradient'))
        self.assertEqual(json.loads(self.output.read_text(encoding='utf-8'))['corpus']['inventory'],
                         ['historical-gradient'])

    def test_only_rejects_empty_terms_before_audit_io(self):
        for selector in ('', ' \t', ',,', 'historical-gradient,',
                         'historical-gradient, ,historical-flat'):
            with self.subTest(selector=selector), redirect_stderr(io.StringIO()) as stderr, \
                    patch.object(differential, 'manifest_root',
                                 side_effect=AssertionError('unexpected corpus lookup')) as discover:
                with self.assertRaises(SystemExit) as failure:
                    self.invoke(selector)
                self.assertEqual(failure.exception.code, 2)
                self.assertIn('--only requires nonempty case-label substrings', stderr.getvalue())
                discover.assert_not_called()
                self.audit.assert_not_called()
                self.run_tool.assert_not_called()
                self.assertFalse((self.root/'work').exists())
                self.assertFalse(self.output.exists())

    def test_only_trims_terms_and_preserves_inventory_order(self):
        self.invoke(' historical-gradient, historical-flat ')
        self.assertEqual([call.args[3] for call in self.audit.call_args_list],
                         ['historical-flat', 'historical-gradient'])
        self.assertEqual(json.loads(self.output.read_text(encoding='utf-8'))['corpus']['inventory'],
                         ['historical-flat', 'historical-gradient'])

    def test_omitting_only_runs_default_inventory(self):
        (self.root/'manifest.json').write_text('{}', encoding='utf-8')
        frames = [dict(frame_index=i, width=1920, height=1080, pattern='test') for i in (0, 3, 6)]
        with patch.object(differential, 'manifest_root', return_value=self.root), \
                patch.object(differential, 'load_manifest', return_value=dict(frames=frames)), \
                patch.object(differential, 'verified_packet', return_value=b'test'):
            self.invoke()
        expected = [f'{quality}-{i}' for quality in ('low', 'filmscan2', 'filmscan3') for i in (0, 3, 6)]
        expected += ['low-4k-flat', 'filmscan3-4k-flat', 'low-8k-flat', 'filmscan3-8k-flat',
                     'historical-flat', 'historical-gradient', 'historical-canonical', 'historical-sdk-control']
        self.assertEqual([call.args[3] for call in self.audit.call_args_list], expected)
        self.assertEqual(json.loads(self.output.read_text(encoding='utf-8'))['corpus']['inventory'], expected)

    def test_only_unmatched_refuses_without_tools_or_report(self):
        for selector in ('no-such-case', 'sequence'):
            with self.subTest(selector=selector), redirect_stderr(io.StringIO()) as stderr:
                with self.assertRaises(SystemExit) as failure:
                    self.invoke(selector)
                self.assertEqual(failure.exception.code, 2)
                self.assertIn('--only matched no enabled audit cases', stderr.getvalue())
                self.assertFalse(self.output.exists())
                self.audit.assert_not_called()
                self.run_tool.assert_not_called()

    def test_sequence_indices_rejects_malformed_terms_before_audit_io(self):
        for selector in ('', ' \t', ',,', '17,', '1,,17', '1, ,17', 'abc', '1,x',
                         '-1', '1,17,1', '1, 17, 1', '1.5'):
            with self.subTest(selector=selector), redirect_stderr(io.StringIO()) as stderr, \
                    patch.object(differential, 'manifest_root',
                                 side_effect=AssertionError('unexpected corpus lookup')) as discover:
                with self.assertRaises(SystemExit) as failure:
                    self.invoke_argv(['--sequence-indices', selector])
                self.assertEqual(failure.exception.code, 2)
                self.assertIn('--sequence-indices requires nonempty unique non-negative integer frame indices',
                              stderr.getvalue())
                discover.assert_not_called()
                self.audit.assert_not_called()
                self.run_tool.assert_not_called()
                self.assertFalse((self.root/'work').exists())
                self.assertFalse(self.output.exists())

    def test_sequence_indices_is_rejected_even_when_the_arm_does_not_run(self):
        for extra in (['--skip-sequence', '--only', 'historical-gradient'],
                      ['--only', 'historical-gradient']):
            with self.subTest(extra=extra), redirect_stderr(io.StringIO()) as stderr, \
                    patch.object(differential, 'manifest_root',
                                 side_effect=AssertionError('unexpected corpus lookup')) as discover:
                with self.assertRaises(SystemExit) as failure:
                    self.invoke_argv(extra + ['--sequence-indices', '17,,34'])
                self.assertEqual(failure.exception.code, 2)
                self.assertIn('--sequence-indices requires nonempty unique non-negative integer frame indices',
                              stderr.getvalue())
                discover.assert_not_called()
                self.audit.assert_not_called()
                self.run_tool.assert_not_called()
                self.assertFalse((self.root/'work').exists())
                self.assertFalse(self.output.exists())

    def test_sequence_indices_trims_terms_and_keeps_the_requested_order(self):
        arm = patch.object(differential, 'sequence_arm',
                           return_value=dict(decoded_frames=120, frames=[]))
        with arm as sequence:
            self.invoke_argv(['--only', 'sequence', '--sequence-indices', ' 17 , 0 '])
        self.assertEqual(sequence.call_args.args[0:2], (self.corpus, 'filmscan3'))
        self.assertEqual(sequence.call_args.args[2], 'sequence-120f')
        self.assertEqual(sequence.call_args.args[3], [17, 0])
        report = json.loads(self.output.read_text(encoding='utf-8'))
        self.assertEqual(report['corpus']['sequence_frames_decoded'], 120)

    def test_sequence_rejects_malformed_p10_before_reporting(self):
        tier = self.corpus/'filmscan3'/'sequence-120f'
        relative = 'frames/filmscan3-sequence-2x2/frame_0000/sdk.cfhd'
        path = tier/relative
        path.parent.mkdir(parents=True)
        packet = b'synthetic packet'
        path.write_bytes(packet)
        sha = digest(packet)
        frame = dict(frame_order=0, frame_index=0, width=2, height=2, pattern='test', sdk_sha256=sha)
        manifest = dict(profile=dict(quality='filmscan3'), frames=[frame],
                        artifacts=[dict(path=relative, byte_length=len(packet), sha256=sha)])
        (tier/'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        sdk = struct.pack('<8H', *([100]*8))
        ffmpeg = struct.pack('<8H', *([101]*8))
        upper_bits = struct.pack('<H', 1024) + sdk[2:]
        short = sdk[:-2]
        cases = ((None, None, None),
                 ('stateful-1', upper_bits, 'Nonzero upper six bits'),
                 ('stateful-1', short, 'Wrong p10 byte length'),
                 ('ffmpeg-selected-1.p10', upper_bits, 'Nonzero upper six bits'),
                 ('ffmpeg-selected-1.p10', short, 'unexpected length'),
                 ('independent', upper_bits, 'Nonzero upper six bits'),
                 ('independent', short, 'Wrong p10 byte length'))
        for source, malformed, error in cases:
            with self.subTest(source=source, error=error):
                if self.output.exists():
                    self.output.unlink()

                def run(command):
                    if command[1] == '--sequence':
                        out = command[3]
                        (out/'frame_0000.p10').write_bytes(malformed if source == out.name else sdk)
                    elif command[1] != '-version':
                        command[2].write_bytes(malformed if source == 'independent' else sdk)
                    return 'test version\n'

                def ffmpeg_raw(_args, _wrapped, output, **_kwargs):
                    output.write_bytes(malformed if source == output.name else ffmpeg)

                self.run_tool.side_effect = run
                with patch.object(differential, 'ffmpeg_raw', side_effect=ffmpeg_raw):
                    argv = ['--only', 'sequence', '--sequence-indices', '0']
                    if error:
                        with self.assertRaisesRegex(ValueError, error):
                            self.invoke_argv(argv)
                        self.assertFalse(self.output.exists())
                        continue
                    self.invoke_argv(argv)
                measured, = json.loads(self.output.read_text(encoding='utf-8'))['sequence']['frames']
                self.assertEqual(measured['stateful_sdk_sha256'], {'0': digest(sdk), '1': digest(sdk)})
                self.assertEqual(measured['ffmpeg_sha256'], {'0': digest(ffmpeg), '1': digest(ffmpeg)})
                self.assertEqual(measured['independent_sdk_sha256'], digest(sdk))
                self.assertTrue(measured['stateful_equals_independent'])
                self.assertTrue(measured['stateful_stable'] and measured['ffmpeg_stable'])
                self.assertEqual(measured['planes']['Y']['max_abs'], 1)

    def test_default_sequence_indices_are_unchanged(self):
        arm = patch.object(differential, 'sequence_arm',
                           return_value=dict(decoded_frames=120, frames=[]))
        with arm as sequence:
            self.invoke_argv(['--only', 'sequence'])
        self.assertEqual(sequence.call_args.args[3], list(differential.SEQUENCE_INDICES))


class MetricsTest(unittest.TestCase):
    def test_packet_provenance_rejects_changed_bytes(self):
        frame = dict(width=32, height=16, frame_index=3, sdk_sha256=digest(b'original'))
        relative = 'frames/low-sequence-32x16/frame_0003/sdk.cfhd'
        manifest = dict(profile=dict(quality='low'), artifacts=[dict(path=relative, byte_length=8, sha256=frame['sdk_sha256'])])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root/relative
            path.parent.mkdir(parents=True)
            path.write_bytes(b'original')
            self.assertEqual(verified_packet(root, manifest, frame), b'original')
            path.write_bytes(b'modified')
            with self.assertRaises(ValueError):
                verified_packet(root, manifest, frame)

    def test_little_endian_and_bounds(self):
        raw = struct.pack('<8H', 0, 1, 256, 1023, 64, 512, 255, 1000)
        self.assertEqual(list(unpack(raw, 2, 2)), [0, 1, 256, 1023, 64, 512, 255, 1000])
        for invalid in (raw[:-1], raw + b'00', struct.pack('<8H', *([1024]*8))):
            with self.assertRaises(ValueError):
                unpack(invalid, 2, 2)
        for width, height in ((0, 1), (3, 1), (2, -1), (8000, 1)):
            with self.assertRaises(ValueError):
                unpack(b'', width, height)

    def test_bgra_bounds(self):
        raw = bytes(2*2*4)
        self.assertEqual(unpack_bgra(raw, 2, 2), memoryview(raw))
        for bad in (raw[:-1], raw + b'0', bytes(8000*2*4)):
            with self.assertRaises(ValueError):
                unpack_bgra(bad, 2, 2)

    def test_known_signed_errors_and_psnr(self):
        m = summarize(Counter({-3: 1, 0: 2, 1: 1}))
        self.assertEqual(m['samples'], 4)
        self.assertEqual(m['mismatches'], 2)
        self.assertEqual(m['mean_abs'], 1)
        self.assertEqual(m['bias'], -.5)
        self.assertEqual(m['p95_abs'], 3)
        self.assertEqual(m['signed_histogram']['-3'], 1)
        self.assertAlmostEqual(m['rmse'], math.sqrt(2.5))
        self.assertAlmostEqual(m['psnr_db'], 10*math.log10(1023**2/2.5))
        self.assertIsNone(summarize(Counter({0: 10}))['psnr_db'])
        self.assertEqual(summarize(Counter({0: 95, 100: 5}))['p95_abs'], 0)
        # An 8-bit BGRA channel uses peak 255, not the p10 peak.
        self.assertAlmostEqual(summarize(Counter({1: 1}), peak=255)['psnr_db'],
                               10*math.log10(255**2))

    def test_plane_coordinates_and_group_accounting(self):
        w, h = 32, 20
        a = [512]*(w*h*2)
        b = a.copy()
        a[10*w+9] = 515
        a[w*h+3*(w//2)+7] = 0
        a[w*h+w*h//2+19*(w//2)+15] = 1023
        planes = compare(struct.pack('<%dH' % len(a), *a), struct.pack('<%dH' % len(b), *b), w, h)
        self.assertEqual(planes['Y']['first_32_differences'][0], dict(x=9, y=10, gopro=515, ffmpeg=512, delta=3))
        self.assertEqual(planes['Cb']['max_abs'], 512)
        self.assertEqual(planes['Cr']['first_32_differences'][0]['delta'], 511)
        self.assertEqual(planes['Y']['groups']['border']['interior']['mismatches'], 1)
        for plane in planes.values():
            self.assertEqual(plane['detail'], 'full')
            for bins in plane['groups'].values():
                self.assertEqual(sum(m['samples'] for m in bins.values()), plane['samples'])
                self.assertEqual(sum(m['mismatches'] for m in bins.values()), plane['mismatches'])

    def test_narrow_yuv422_border_counts_each_sample_once(self):
        w, h = 14, 20
        samples = [0] * (w*h*2)
        mid = h//2
        samples[mid*w + 6] = 1
        samples[w*h + mid*(w//2) + 3] = 1
        samples[w*h + w*h//2 + mid*(w//2) + 3] = 1
        raw = struct.pack(f'<{len(samples)}H', *samples)
        planes = compare(raw, bytes(len(raw)), w, h)
        for name, count in (('Y', w*h), ('Cb', w*h//2), ('Cr', w*h//2)):
            with self.subTest(plane=name):
                border = planes[name]['groups']['border']
                self.assertEqual(border['border']['samples'], count)
                self.assertEqual(border['border']['mismatches'], 1)
                self.assertEqual(border['interior']['samples'], 0)

    def test_narrow_bgra_border_counts_each_sample_once(self):
        w, h = 14, 20
        raw = bytearray(w*h*4)
        i = ((h//2)*w + 6)*4
        raw[i:i+4] = bytes([1, 2, 3, 4])
        for name, plane in compare_bgra(raw, bytes(len(raw)), w, h).items():
            with self.subTest(channel=name):
                border = plane['groups']['border']
                self.assertEqual(border['border']['samples'], w*h)
                self.assertEqual(border['border']['mismatches'], 1)
                self.assertEqual(border['interior']['samples'], 0)

    def test_basic_detail_is_exhaustive_and_reports_omission(self):
        w, h = 8, 4
        a = [512]*(w*h*2)
        b = a.copy()
        a[0] = 700
        original = differential.FULL_DETAIL_SAMPLES
        differential.FULL_DETAIL_SAMPLES = 8
        try:
            planes = compare(struct.pack('<%dH' % len(a), *a), struct.pack('<%dH' % len(b), *b), w, h)
        finally:
            differential.FULL_DETAIL_SAMPLES = original
        for plane in planes.values():
            self.assertEqual(plane['detail'], 'basic')
            self.assertEqual(plane['groups_omitted'], ['reference_code_bin', 'spatial_8x8'])
            self.assertNotIn('reference_code_bin', plane['groups'])
            for bins in plane['groups'].values():
                self.assertEqual(sum(m['samples'] for m in bins.values()), plane['samples'])
        self.assertEqual(planes['Y']['first_32_differences'][0],
                         dict(x=0, y=0, gopro=700, ffmpeg=512, delta=188))

    def test_bgra_channel_metrics(self):
        w, h = 2, 2
        a = bytearray(w*h*4)
        b = bytearray(w*h*4)
        a[0::4] = bytes([0, 255, 10, 10])
        a[1::4] = bytes([1, 2, 3, 4])
        a[2::4] = bytes([5, 6, 7, 8])
        a[3::4] = bytes([255]*4)
        b[3::4] = bytes([255]*4)
        channels = compare_bgra(bytes(a), bytes(b), w, h)
        self.assertEqual(set(channels), {'B', 'G', 'R', 'A'})
        self.assertEqual(channels['B']['first_32_differences'][0],
                         dict(x=1, y=0, gopro=255, ffmpeg=0, delta=255))
        self.assertEqual(channels['G']['max_abs'], 4)
        self.assertEqual(channels['R']['mismatches'], 4)
        self.assertEqual(channels['R']['max_abs'], 8)
        self.assertEqual(channels['A']['mismatches'], 0)
        self.assertEqual(channels['B']['peak'], 255)

    def test_bgra_orientation_detection(self):
        top = bytes([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16])
        bottom_up = bytes([9, 10, 11, 12, 13, 14, 15, 16, 1, 2, 3, 4, 5, 6, 7, 8])
        self.assertEqual(flip_vertical(top, 2, 2), bottom_up)
        aligned, info = align_bgra_orientation(bottom_up, top, 2, 2)
        self.assertEqual(aligned, top)
        self.assertEqual(info['selected'], 'flipped_to_top_down')
        same, info = align_bgra_orientation(top, top, 2, 2)
        self.assertEqual(same, top)
        self.assertEqual(info['selected'], 'top_down')

    def test_first_differences_bounded_and_exact(self):
        a, b = struct.pack('<128H', *([1]*128)), bytes(256)
        planes = compare(a, b, 8, 8)
        self.assertEqual(len(planes['Y']['first_32_differences']), 32)
        self.assertEqual(planes['Y']['first_32_differences'][-1]['y'], 3)
        self.assertFalse(compare(a, a, 8, 8)['Y']['first_32_differences'])

    def test_sequence_avi_header_and_chunks(self):
        packets = [b'one', b'two2', b'three']
        wrapped = avi_sequence(packets, 16, 8)
        self.assertEqual(wrapped.count(b'00dc'), 3)
        self.assertIn(struct.pack('<14I', 40000, 0, 0, 0, 3, 0, 1, 5, 16, 8, 0, 0, 0, 0), wrapped)
        self.assertIn(b'CFHD', wrapped)

    def test_select_filter(self):
        self.assertEqual(select_filter([0, 17, 119]),
                         "select='eq(n\\,0)+eq(n\\,17)+eq(n\\,119)',format=yuv422p10le")

    def test_sequence_attributes_ffmpeg_frames_in_decode_order(self):
        frames = [dict(frame_order=i, frame_index=i, width=2, height=2, pattern=str(i))
                  for i in range(3)]
        raw = [struct.pack('<8H', *([value]*8)) for value in (101, 202, 303)]

        def sdk_dump(command):
            if command[1] == '--sequence':
                for index in map(int, command[-1].split(',')):
                    (command[3]/f'frame_{index:04d}.p10').write_bytes(raw[index])
            else:
                index = int(command[1].parent.name.split('_')[1])
                command[2].write_bytes(raw[index])

        def ffmpeg(_args, _wrapped, output, *, filters, frames, **_kwargs):
            # select emits in input order regardless of the predicate's term order.
            emitted = {select_filter([0, 2]): raw[0] + raw[2], select_filter([0]): raw[0]}[filters]
            self.assertEqual(len(emitted), frames * len(raw[0]))
            output.write_bytes(emitted)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            corpus = root/'corpus'
            tier = corpus/'filmscan3'/'sequence-120f'
            artifacts = []
            for frame in frames:
                index = frame['frame_index']
                packet = bytes([index])  # SDK and FFmpeg are stubbed below.
                frame['sdk_sha256'] = digest(packet)
                relative = f'frames/filmscan3-sequence-2x2/frame_{index:04d}/sdk.cfhd'
                path = tier/relative
                path.parent.mkdir(parents=True)
                path.write_bytes(packet)
                artifacts.append(dict(path=relative, byte_length=len(packet), sha256=digest(packet)))
            manifest = dict(frames=frames, profile=dict(quality='filmscan3'), artifacts=artifacts)
            (tier/'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
            args = SimpleNamespace(work=root/'work', sdk_dump='sdk_dump')
            outputs = args.work/'sequence'
            # Neither lookalikes nor directories are generated frame files.
            sentinels = (outputs/'ffmpeg-frame-notes.p10',
                         outputs/'ffmpeg-frame-00002.p10',
                         outputs/'ffmpeg-frame-0007.p10'/'keep',
                         args.work/'ffmpeg-frame-0002.p10')
            sentinels[2].parent.mkdir(parents=True)
            for path in sentinels:
                path.write_bytes(b'keep')
            reports = []
            with patch.object(differential, 'run', side_effect=sdk_dump), \
                    patch.object(differential, 'ffmpeg_raw', side_effect=ffmpeg):
                for requested, expected in (([2, 0], [0, 2]), ([0], [0])):
                    with self.subTest(requested=requested):
                        reports.append(differential.sequence_arm(
                            corpus, 'filmscan3', 'sequence-120f', requested, args))
                        for repeat in range(2):
                            with self.subTest(repeat=repeat):
                                self.assertEqual((outputs/f'ffmpeg-selected-{repeat}.p10').read_bytes(),
                                                 b''.join(raw[i] for i in expected))
                        extracted = {path.name: path.read_bytes()
                                     for path in outputs.glob('ffmpeg-frame-*.p10')
                                     if path.is_file() and path not in sentinels}
                        self.assertEqual(extracted, {f'ffmpeg-frame-{i:04d}.p10': raw[i] for i in expected})
            for path in sentinels:
                self.assertEqual(path.read_bytes(), b'keep')
        report, reused = reports
        self.assertEqual(reused['sampled_indices'], [0])
        self.assertEqual([frame['frame_index'] for frame in reused['frames']], [0])
        by_index = {frame['frame_index']: frame for frame in report['frames']}
        self.assertEqual(set(by_index), {0, 2})
        for index, frame in by_index.items():
            with self.subTest(frame=index):
                self.assertEqual(frame['ffmpeg_sha256'], {'0': digest(raw[index]), '1': digest(raw[index])})
                self.assertTrue(all(plane['mismatches'] == 0 for plane in frame['planes'].values()))
        self.assertEqual(report['sampled_indices'], [0, 2])
        self.assertEqual([frame['frame_index'] for frame in report['frames']], [0, 2])

    def test_sequence_rejects_empty_or_duplicate_selection_before_io(self):
        for indices in ([], [0, 0]):
            with self.subTest(indices=indices), patch.object(
                    differential, 'manifest_root', side_effect=AssertionError('unexpected corpus lookup')) as discover:
                with self.assertRaisesRegex(ValueError, 'Sequence indices must be nonempty and unique'):
                    differential.sequence_arm(None, 'filmscan3', 'sequence-120f', indices, None)
                discover.assert_not_called()

    def test_sequence_refuses_out_of_range_indices_before_packet_io(self):
        frames = [dict(frame_order=i, frame_index=i, width=2, height=2) for i in range(2)]
        for manifest_frames, indices in ((frames, [-1]), (frames, [0, 2]), ([], [0])):
            with self.subTest(frame_count=len(manifest_frames), indices=indices), \
                    tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                manifest_dir = root/'corpus'/'filmscan3'/'sequence-120f'
                manifest_dir.mkdir(parents=True)
                (manifest_dir/'manifest.json').write_text(
                    json.dumps(dict(frames=manifest_frames)), encoding='utf-8')
                args = SimpleNamespace(work=root/'work')
                with patch.object(differential, 'verified_packet') as packet, \
                        patch.object(differential, 'run') as sdk, \
                        patch.object(differential, 'ffmpeg_raw') as ffmpeg:
                    with self.assertRaisesRegex(ValueError, 'Sequence sample index outside manifest'):
                        differential.sequence_arm(root/'corpus', 'filmscan3', 'sequence-120f', indices, args)
                    packet.assert_not_called()
                    sdk.assert_not_called()
                    ffmpeg.assert_not_called()
                self.assertFalse(args.work.exists())

    def test_tiered_manifest_discovery(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'quality'/'1080p-16f').mkdir(parents=True)
            (root/'quality'/'1080p-16f'/'manifest.json').write_text('{}', encoding='utf-8')
            self.assertEqual(manifest_root(root, 'quality', '1080p-16f'),
                             root/'quality'/'1080p-16f')
            (root/'legacy').mkdir()
            (root/'legacy'/'manifest.json').write_text('{}', encoding='utf-8')
            self.assertEqual(manifest_root(root, 'legacy', '1080p-16f'), root/'legacy')
            with self.assertRaises(FileNotFoundError):
                manifest_root(root, 'quality', '7680x4320-1f')


if __name__ == '__main__':
    unittest.main()
