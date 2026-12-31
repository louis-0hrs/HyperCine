# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Portable controls. Run with python3 -B tests/compatibility/test_metal_picture.py."""
import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import metal_picture as audit


class MetalPicture(unittest.TestCase):
    def test_committed_inputs(self):
        packets = audit.packets()
        self.assertEqual(list(map(len, packets)), [185648, 315720])
        for bad in (packets[1], packets[0][:-1], packets[0] + b'x',
                    packets[0][:-1] + bytes([packets[0][-1] ^ 1])):
            with self.assertRaises(ValueError):
                audit.verify(bad, audit.CASES[0]['packet'])

    def test_bgra_layout(self):
        # Bottom-up rows, alpha ignored. Sample chroma at the first pixel in each pair.
        red, blue = bytes((0, 0, 255, 7)), bytes((255, 0, 0, 81))
        white, black = bytes([255] * 4), bytes(4)
        src = blue + white + black + red
        expected = [64, 250, 127, 939, 512, 959, 512, 471]
        self.assertEqual(list(audit.components(audit.convert(src, 2, 2))), expected)
        self.assertEqual(audit.convert(src, 2, 2),
                         audit.convert(blue[:3] + b'X' + src[4:], 2, 2))
        for bad in (src[:-1], src + b'x'):
            with self.assertRaises(ValueError):
                audit.convert(bad, 2, 2)

    def test_component_metrics(self):
        # Y values at opposite ends, then Cb and Cr. Cross a byte boundary.
        src = bytes.fromhex('ff00 0000 0100 ff03 2c01 2c01 8403 8403')
        dst = bytes.fromhex('0001 0000 0100 fe03 2c01 2c01 8503 8603')
        self.assertEqual(audit.metrics(src, dst, 4), ((2, 1, 2), (0, 0, 0), (2, 2, 5)))
        self.assertEqual(audit.metrics(src, src, 4), ((0, 0, 0),) * 3)
        swapped = src[:8] + src[12:] + src[8:12]
        self.assertEqual(audit.metrics(src, swapped, 4)[1:], ((2, 600, 720000),) * 2)
        for bad in (dst[2:], dst + b'x', b'\x00\x04' + dst[2:]):
            for a, b in ((bad, src), (src, bad)):
                with self.assertRaises(ValueError):
                    audit.metrics(a, b, 4)

    def test_repeat_and_order(self):
        with patch.object(audit, 'PICTURE_BYTES', 64):
            sizes = (1, 4, 16, 64)
            cases, frames = [], []
            for i in range(2):
                parts = [bytes([4 * i + j]) * n for j, n in enumerate(sizes)]
                cases.append({'levels': tuple(audit.digest(b) for b in parts)})
                frames.append(b''.join(parts))
            with patch.object(audit, 'CASES', cases):
                pair = b''.join(frames)
                self.assertEqual(audit.unpack(pair * 2), [b'\x03' * 64, b'\x07' * 64])
                for bad in (pair, pair * 2 + b'x', pair * 2 + pair, pair + pair[:-1] + b'x',
                            (frames[1] + frames[0]) * 2, (pair[:8] + b'x' + pair[9:]) * 2):
                    with self.assertRaises(ValueError):
                        audit.unpack(bad)

    def test_exact_manifest_on_lf_and_crlf(self):
        src = (audit.FIXTURES / 'manifest.json').read_bytes().replace(b'\r\n', b'\n')
        expected = audit.packets()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for case, packet in zip(audit.CASES, expected):
                (root / case['name']).write_bytes(packet)
            with patch.object(audit, 'FIXTURES', root):
                path = root / 'manifest.json'
                for doc in (src, src.replace(b'\n', b'\r\n')):
                    path.write_bytes(doc)
                    self.assertEqual(audit.packets(), expected)
                for doc in (src + b' ', src.replace(b'\n', b'\r\n', 1), src.replace(b'\n', b'\r')):
                    path.write_bytes(doc)
                    with self.assertRaises(ValueError):
                        audit.packets()

    def test_wrong_output_does_not_pass_as_native(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for bad in (b'', b'x', b'\0' * 64):
                with patch.object(audit, 'executable', return_value=Path('probe')), \
                        patch.object(audit, 'run_bounded', return_value=bad) as child:
                    with self.assertRaises(ValueError):
                        audit.native(root, [b'a', b'b'], 'probe', 'pin')
                    self.assertTrue(child.call_args.kwargs['reject_any_stderr'])
                    self.assertEqual(child.call_args.kwargs['stdout_limit'], 44064000)

    def test_external_decoder_scope_and_stability(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            case = {'capture': audit.digest(b'picture')}
            with patch.object(audit, 'executable', return_value=Path('ffmpeg')), \
                    patch.object(audit, 'run_bounded', side_effect=[b'picture', b'changed']) as child:
                with self.assertRaises(ValueError):
                    audit.interop(root, b'packet', case, 'ffmpeg', 'pin')
                self.assertEqual(child.call_count, 2)
                for call, count in zip(child.call_args_list, ('1', '4')):
                    command = call.args[0]
                    before, after = command[:command.index('-i')], command[command.index('-i')+2:]
                    self.assertEqual(before[before.index('-threads:v')+1], count)
                    self.assertEqual(after[after.index('-threads:v')+1], '1')
                    self.assertEqual(after[after.index('-pix_fmt')+1], '+yuv422p10le')
                    self.assertEqual(call.kwargs['stdout_limit'], 8294400)
                    self.assertTrue(call.kwargs['reject_any_stderr'])

    def test_fail_closed(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            fake = root / 'private-sentinel'
            fake.write_bytes(b'wrong')
            with patch.dict(os.environ, {'HYPERCINE_QUALITY_ORACLE_ROOT': str(root)}):
                with self.assertRaises((ValueError, OSError)):
                    audit.retained()
                (root / 'TRANSFER_SHA256.tsv').write_bytes(b'wrong')
                with self.assertRaises(ValueError):
                    audit.retained()
            args = ['--native', str(fake), '0' * 64]
            for bad in (args, args[:-1], args + ['extra'], ['--unknown'] + args[1:]):
                out, err = io.StringIO(), io.StringIO()
                with patch.object(audit, 'run_bounded') as child, \
                        contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual(audit.main(bad), 1)
                    child.assert_not_called()
                self.assertEqual((out.getvalue(), err.getvalue()), ('Metal picture check failed.\n', ''))


if __name__ == '__main__':
    unittest.main()
