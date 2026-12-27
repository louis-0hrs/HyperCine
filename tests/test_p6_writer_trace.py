#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Synthetic main-entry controls; copied packets are NOT encoder qualification."""
import copy
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import p6_writer_parity as gate


class WriterTraceContract(unittest.TestCase):
    def trace(self):
        return {'frames': [dict(frame_index=i, quant=[1]*36, scale=[2]*36,
                                fs_rate_limiter=4, previous_sample_bytes=0)
                           for i in range(2)]}

    def invoke(self, document, rejected=False, tamper=False):
        with tempfile.TemporaryDirectory() as tmp:
            # Resolve the test-owned container once (macOS commonly exposes
            # its temporary directory through the /var system alias).
            root=Path(tmp).resolve();corpus=root/'corpus';work=root/'work'
            base=corpus/'filmscan3'/'1080p-16f'
            frames=[];packets=[]
            for i in range(2):
                folder=base/'frames'/'filmscan3-sequence-1920x1080'/('frame_%04d'%i)
                folder.mkdir(parents=True)
                data=bytes([i+1])*32;packets.append(data)
                (folder/'input.bgra').write_bytes(bytes([i+3])*64)
                (folder/'sdk.cfhd').write_bytes(data)
                frames.append(dict(frame_index=i,input_byte_length=64,
                    input_sha256=gate.sha_file(folder/'input.bgra'),
                    sdk_byte_length=len(data),sdk_sha256=gate.sha_file(folder/'sdk.cfhd'),
                    metadata_mask_ranges=[],pattern='synthetic',quant=[1]*36,scale=[2]*36))
            (base/'manifest.json').write_text(json.dumps({'frames':frames}))
            records=['%s\t%d\t%s'%(p.relative_to(corpus).as_posix(),p.stat().st_size,gate.sha_file(p))
                     for p in sorted(corpus.rglob('*')) if p.is_file()]
            (corpus/'TRANSFER_SHA256.tsv').write_text('\n'.join(records)+'\n',encoding='ascii')
            def emit(command, **kwargs):
                directory=work/'filmscan3'/'samples';directory.mkdir(parents=True)
                (directory/'trace.json').write_text(json.dumps(document))
                for i,data in enumerate(packets):
                    if tamper and i==1:data=bytes([99])+data[1:]
                    (directory/('frame_%04d.cfhd'%i)).write_bytes(data)
                return mock.Mock(returncode=0,stderr='')
            argv=['gate','--corpus',str(corpus),'--work',str(work),
                  '--encoder',str(root/'synthetic-encoder'),'--profiles','filmscan3',
                  '--max-frames','2','--report',str(root/'report.json')]
            # Real CLI, files, hashes, transfer index and trace JSON. Only the
            # encoder and CFHD parsing/normalization are stand-ins. No goldens.
            with mock.patch.object(sys,'argv',argv), \
                 mock.patch.object(gate.subprocess,'run',side_effect=emit) as encoder, \
                 mock.patch.object(gate.sample,'parse_sample',return_value={}) as parse, \
                 mock.patch.object(gate.sample,'normalized_sample',side_effect=lambda data,*args:data), \
                 contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
                if rejected:
                    with self.assertRaisesRegex(SystemExit,'trace frames .*do not match requested'):
                        gate.main()
                    parse.assert_not_called()
                    self.assertFalse((root/'report.json').exists())
                else:
                    self.assertEqual(gate.main(),1 if tamper else 0)
                    report=json.loads((root/'report.json').read_text())
                    self.assertEqual(report['status'],'FAIL' if tamper else 'PASS')
                    result=report['profiles']['filmscan3']
                    self.assertEqual(result['traced_frames'],2)
                    self.assertEqual(result['all_normalized_equal'],not tamper)
                    self.assertEqual(parse.call_count,4)
                encoder.assert_called_once()

    def test_sequence_state_and_dispatch_checks_are_independent(self):
        frame = {"fs_rate_limiter": 20, "previous_sample_bytes": 1024}
        hashes = ["0123456789abcdef"] * 30
        actual = dict(frame, fs_overbitrate=0, sample_bytes=2048,
                      cuda_spatial_launches=6, coefficient_hash="full", coefficient_fnv64=hashes)
        def checks(trace):
            return gate._sequence_checks(frame, trace, 1024, 2048, hashes)

        self.assertTrue(all(checks(actual).values()))
        for field, value, key in [
                ("fs_rate_limiter", 19, "limiter_equal"),
                ("previous_sample_bytes", 0, "previous_bytes_equal"),
                ("fs_overbitrate", False, "overbitrate_zero"),
                ("sample_bytes", 2049, "sample_bytes_equal"),
                ("cuda_spatial_launches", 5, "cuda_launches_equal"),
                ("coefficient_fnv64", hashes[:-1], "band_hashes_equal")]:
            with self.subTest(field=field):
                self.assertEqual([name for name, ok in checks(dict(actual, **{field: value})).items()
                                  if not ok], [key])
        # Even a trace agreeing with the archive must link to the actual prior packet.
        self.assertFalse(gate._sequence_checks(frame, actual, 1023, 2048, hashes)["previous_bytes_equal"])

    def test_sequence_rejects_incomplete_selection(self):
        with self.assertRaisesRegex(SystemExit, 'exactly 120 archived frames'):
            gate._sequence_oracle([{}] * 119)
        with self.assertRaisesRegex(SystemExit, '--max-frames 120'):
            gate._run(mock.Mock(require_filmscan3_sequence=True, require_windows_cuda=True,
                                profiles='filmscan3', geometry='sequence-120f', max_frames=119))

    def test_valid_integer_trace_reaches_comparison(self):
        self.invoke(self.trace())

    def test_packet_divergence_remains_failure(self):
        self.invoke(self.trace(),tamper=True)

    def test_boolean_indices_rejected_before_comparison(self):
        for i in (0,1):
            trace=self.trace();trace['frames'][i]['frame_index']=bool(i)
            with self.subTest(index=i):self.invoke(trace,rejected=True)

    def test_float_indices_rejected_before_comparison(self):
        for i in (0,1):
            trace=self.trace();trace['frames'][i]['frame_index']=float(i)
            with self.subTest(index=i):self.invoke(trace,rejected=True)

    def test_missing_null_and_string_indices(self):
        for value in (None,'0'):
            trace=self.trace();trace['frames'][0]['frame_index']=value
            with self.subTest(value=value):self.invoke(trace,rejected=True)
        trace=self.trace();del trace['frames'][0]['frame_index']
        self.invoke(trace,rejected=True)

    def test_malformed_frame_shapes(self):
        for value in (None,False,0,'frame',[]):
            trace=self.trace();trace['frames'][0]=value
            with self.subTest(value=value):self.invoke(trace,rejected=True)

    def test_malformed_frame_lists(self):
        for value in (None,False,0,'frames',{}, {'frame_index':0}):
            with self.subTest(value=value):self.invoke({'frames':value},rejected=True)

    def test_malformed_documents_and_missing_frames(self):
        for value in (None,False,0,'frames',[],{}):
            with self.subTest(value=value):self.invoke(value,rejected=True)

    def test_truncated_extra_reordered_and_duplicate_indices(self):
        for indices in ([0],[0,1,2],[1,0],[0,0]):
            trace=self.trace();trace['frames']=[dict(copy.deepcopy(trace['frames'][0]),frame_index=i)
                                              for i in indices]
            with self.subTest(indices=indices):self.invoke(trace,rejected=True)


_SENTINEL = 'SYNTHETIC_PRIVATE_TRACE_VALUE'
_HASHES = ['0123456789abcdef'] * 30
_PACKET = b'synthetic packet, not CFHD'


def _strict_fixture_worker():
    """Run the CLI in a child with synthetic inputs at the encoder boundary."""
    fixture, *argv = sys.argv[2:]
    fixture = Path(fixture)
    oracle = gate._sequence_oracle
    # The synthetic index pins tiny inputs. Exercise the real sequence oracle
    # too, substituting only the declared byte size for its geometry check.
    def compact_oracle(frames):
        return oracle([dict(frame, input_byte_length=8294400) for frame in frames])

    def emit(command, **kwargs):
        if (fixture / 'interrupt').exists():
            raise KeyboardInterrupt
        directory = Path(command[-121])
        directory.mkdir()
        (directory / 'trace.json').write_bytes((fixture / 'trace.json').read_bytes())
        for i in range(120):
            (directory / ('frame_%04d.cfhd' % i)).write_bytes(_PACKET)
        return mock.Mock(returncode=7 if (fixture / 'abort').exists() else 0,
                         stdout=_SENTINEL, stderr=_SENTINEL)

    sys.argv = ['p6_writer_parity.py', *argv]
    with mock.patch.object(gate, 'WINDOWS_CUDA_INDEX_SHA256',
                           gate.sha_file(Path(argv[1]) / 'TRANSFER_SHA256.tsv')), \
         mock.patch.object(gate, '_sequence_oracle', side_effect=compact_oracle), \
         mock.patch.object(gate.subprocess, 'run', side_effect=emit), \
         mock.patch.object(gate.sample, 'parse_sample', return_value={}), \
         mock.patch.object(gate.sample, 'normalized_sample', side_effect=lambda data, *args: data):
        return gate.main()


class StrictWriterPublication(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name).resolve()
        cls.corpus = cls.root / 'corpus'
        base = cls.corpus / 'filmscan3' / 'sequence-120f'
        frames, rows = [], []
        packet_hash = gate.sha_bytes(_PACKET)
        for i in range(120):
            folder = base / 'frames' / 'filmscan3-sequence-1920x1080' / ('frame_%04d' % i)
            folder.mkdir(parents=True)
            data = bytes([i]) * 64
            (folder / 'input.bgra').write_bytes(data)
            for name in ('sdk.cfhd', 'cuda.cfhd'):
                (folder / name).write_bytes(_PACKET)
            row = dict(frame_index=i, fs_rate_limiter={0: 4, 1: 0, 11: 20}.get(i, 2),
                       previous_sample_bytes=len(_PACKET) if i else 0, quant=[1]*36, scale=[1]*36)
            frames.append(dict(row, frame_order=i, width=1920, height=1080, pitch=7680,
                               pattern='synthetic', metadata_mask_ranges=[],
                               input_byte_length=len(data), input_sha256=gate.sha_bytes(data),
                               sdk_byte_length=len(_PACKET), sdk_sha256=packet_hash,
                               cuda_byte_length=len(_PACKET), cuda_sha256=packet_hash,
                               cuda_normalized_sha256=packet_hash, sdk_normalized_sha256=packet_hash,
                               bands=[dict(channel=j//10, subband=j%10, cuda_coeff_fnv64=digest,
                                           sdk_coeff_fnv64=digest) for j, digest in enumerate(_HASHES)]))
            rows.append(dict(row, fs_overbitrate=0, sample_bytes=len(_PACKET), cuda_spatial_launches=6,
                             coefficient_hash='full', coefficient_fnv64=_HASHES))
        cls.trace = dict(profile='filmscan3', cuda_sm=86, frames=rows)
        (base / 'manifest.json').write_text(json.dumps({'frames': frames}), encoding='ascii')
        records = ['%s\t%d\t%s' % (p.relative_to(cls.corpus).as_posix(), p.stat().st_size, gate.sha_file(p))
                   for p in sorted(cls.corpus.rglob('*')) if p.is_file()]
        (cls.corpus / 'TRANSFER_SHA256.tsv').write_text('\n'.join(records) + '\n', encoding='ascii')

    def invoke(self, trace, diagnostic=None, mismatch=False, abort=None):
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            root = Path(tmp)
            (root / 'trace.json').write_text(trace if isinstance(trace, str) else json.dumps(trace),
                                             encoding='ascii')
            if abort:
                (root / abort).touch()
            report = root / 'work' / 'report.json'
            flags = ['-O'] if sys.flags.optimize else []
            run = subprocess.run([sys.executable, '-B', *flags, str(Path(__file__).resolve()),
                                  '--strict-fixture-worker', str(root), '--corpus', str(self.corpus),
                                  '--work', str(report.parent), '--report', str(report),
                                  '--encoder', str(root / 'synthetic-encoder'), '--profiles', 'filmscan3',
                                  '--geometry', 'sequence-120f', '--max-frames', '120',
                                  '--require-windows-cuda', '--require-filmscan3-sequence'],
                                 capture_output=True, text=True, timeout=30)
            body = report.read_text(encoding='utf-8') if report.exists() else ''
            for text in (run.stdout, run.stderr, body):
                self.assertNotIn(_SENTINEL, text)
                self.assertNotIn('Traceback', text)
            self.assertEqual(run.returncode, int(bool(diagnostic) or mismatch), run.stderr)
            if diagnostic:
                self.assertIn(diagnostic, run.stderr)
                self.assertNotIn('wrote complete', run.stdout)
                self.assertFalse(report.exists())
                return
            receipt = json.loads(body)
            self.assertEqual(receipt['status'], 'FAIL' if mismatch else 'PASS')
            result = receipt['profiles']['filmscan3']
            self.assertEqual(len(result['frames']), 120)
            self.assertTrue(result['all_tables_match'])
            self.assertTrue(all(r['windows_cuda_normalized_equal'] for r in result['frames']))
            expected = 119 if mismatch else 120
            self.assertEqual(result['sequence_checks']['limiter_equal'], expected)
            self.assertTrue(all(count == 120 for key, count in result['sequence_checks'].items()
                                if key != 'limiter_equal'))
            self.assertEqual(result['frames'][11]['writer_limiter'], 19 if mismatch else 20)
            self.assertIn('limiter_equal %d/120' % expected, run.stdout)

    def test_strict_valid_and_numeric_limiter_mismatch(self):
        self.invoke(self.trace)
        trace = copy.deepcopy(self.trace)
        trace['frames'][11]['fs_rate_limiter'] = 19
        self.invoke(trace, mismatch=True)

    def reject_trace(self, trace, diagnostic):
        samples = mock.Mock(spec=gate.Directory)
        samples.read.return_value = json.dumps(trace).encode('ascii')
        sequence = {'band_hashes': [_HASHES] * len(self.trace['frames'])}
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with self.assertRaisesRegex(SystemExit, diagnostic) as error:
                gate._read_trace(samples, 'filmscan3', self.trace['frames'], sequence)
        self.assertNotIn(_SENTINEL, out.getvalue())
        self.assertNotIn(_SENTINEL, err.getvalue())
        self.assertNotIn(_SENTINEL, str(error.exception))
        samples.read.assert_called_once_with('trace.json', gate.MAX_TRACE_BYTES)

    def test_strict_malformed_and_missing_rate_fields(self):
        for field in ('fs_rate_limiter', 'previous_sample_bytes', 'fs_overbitrate'):
            for value in (_SENTINEL, {'value': _SENTINEL}, False, 0.0, None):
                with self.subTest(field=field, kind=type(value).__name__):
                    trace = copy.deepcopy(self.trace)
                    trace['frames'][-1][field] = value
                    self.reject_trace(trace, 'invalid encoder trace field ' + field)
            with self.subTest(field=field, kind='missing'):
                trace = copy.deepcopy(self.trace)
                del trace['frames'][-1][field]
                self.reject_trace(trace, 'invalid encoder trace field ' + field)

    def test_strict_malformed_quant_and_scale(self):
        for field in ('quant', 'scale'):
            for value in ([1]*35 + [True], [1]*35 + [1.0], [1]*35, [1]*37, _SENTINEL):
                with self.subTest(field=field, value=value):
                    trace = copy.deepcopy(self.trace)
                    trace['frames'][-1][field] = value
                    self.reject_trace(trace, 'invalid encoder trace field ' + field)

    def test_strict_malformed_audit_evidence(self):
        for field, value, diagnostic in (
                ('sample_bytes', True, 'invalid encoder trace field sample_bytes'),
                ('cuda_spatial_launches', 6.0, 'invalid encoder trace field cuda_spatial_launches'),
                ('coefficient_fnv64', _HASHES[:-1] + [_SENTINEL], 'invalid encoder trace band hashes')):
            with self.subTest(field=field):
                trace = copy.deepcopy(self.trace)
                trace['frames'][-1][field] = value
                self.reject_trace(trace, diagnostic)
        self.reject_trace(dict(self.trace, cuda_sm=86.0), 'requires an SM86 CUDA audit trace')

    def test_strict_late_trace_and_envelope_refused_without_report(self):
        for field, value, diagnostic in (
                ('fs_rate_limiter', False, 'invalid encoder trace field fs_rate_limiter'),
                ('quant', [1]*35, 'invalid encoder trace field quant'),
                ('coefficient_fnv64', _HASHES[:-1] + [_SENTINEL], 'invalid encoder trace band hashes')):
            with self.subTest(field=field):
                trace = copy.deepcopy(self.trace)
                trace['frames'][-1][field] = value
                self.invoke(trace, diagnostic)
        self.invoke(dict(self.trace, cuda_sm=86.0), 'requires an SM86 CUDA audit trace')

    def test_strict_invalid_json_and_aborts_publish_no_report(self):
        self.invoke('{"frames": ["' + _SENTINEL + '", ?', 'invalid encoder trace JSON')
        self.invoke('{"private":1,"private":"' + _SENTINEL + '"}', 'invalid encoder trace JSON')
        self.invoke(self.trace, 'encoder failed for filmscan3 (exit 7)', abort='abort')
        self.invoke(self.trace, 'replay interrupted', abort='interrupt')


if __name__=='__main__':
    if sys.argv[1:2] == ['--strict-fixture-worker']:
        sys.exit(_strict_fixture_worker())
    unittest.main()
