# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Positive and negative controls for the corpus-free #321 ledger."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / 'tools' / 'issue321_ledger.py'
EVIDENCE = ROOT / 'docs' / 'evidence'
RECEIPTS = (
    'issue321-independent-replay-20261031.json',
    'issue321-independent-validation-20261031.json',
    'issue321-native-validation-20261030.json',
    'issue321-origin-inspection-20261031.json',
    'issue321-path-normalization-20261031.json',
    'issue321-retained-archive-20261030.json',
    'issue321-retained-provenance-20261030.json',
    'issue321-retained-replay-20261102.json',
    'issue321-toolchain-drift-20261102.json',
    'issue321-toolchain-validation-20261102.json',
    'issue321-windows-corpus.json',
)


def digest(data):
    return hashlib.sha256(data.replace(b'\r\n', b'\n')).hexdigest()


def mutate(path, change):
    document = json.loads(path.read_text(encoding='utf-8'))
    change(document)
    path.write_text(json.dumps(document, indent=2) + '\n', encoding='utf-8')


class LedgerContract(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def run_tool(self, evidence, output, check=False, optimized=False):
        command = [sys.executable, '-B']
        if optimized:
            command.append('-O')
        command += [str(TOOL), '--evidence', str(evidence),
                    '--output', str(output)]
        if check:
            command.append('--check')
        return subprocess.run(command, cwd=str(ROOT), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True)

    def copy_evidence(self):
        directory = Path(tempfile.mkdtemp(dir=str(self.root))) / 'evidence'
        directory.mkdir()
        for name in RECEIPTS:
            shutil.copyfile(EVIDENCE / name, directory / name)
        return directory

    def generate(self, evidence=EVIDENCE, output=None, **kwargs):
        target = output if output is not None else self.root / 'ledger.json'
        result = self.run_tool(evidence, target, **kwargs)
        return result, target

    def test_positive_ledger_preserves_statuses_and_identity(self):
        result, output = self.generate()
        self.assertEqual(result.returncode, 0, result.stderr)
        ledger = json.loads(output.read_text(encoding='utf-8'))
        self.assertEqual(ledger['schema'],
                         'hypercine.issue321.qualification_ledger.v1')
        self.assertEqual(ledger['evidence_files'], 11)
        self.assertIn('never proves correctness',
                      ledger['hash_identity_invariant'])
        self.assertIn('never rewritten as PASS', ledger['status_invariant'])
        rows = {row['id']: row for row in ledger['rows']}
        self.assertGreater(len(rows), 40)
        for row in ledger['rows']:
            name = Path(row['source']).name
            self.assertIn(name, RECEIPTS)
            self.assertTrue(row['source'].startswith('docs/evidence/'))
            data = (EVIDENCE / name).read_bytes()
            self.assertEqual(row['source_sha256'], digest(data))
        self.assertEqual(rows['origin-inspection-20261031.'
                              'historical-source-to-binary']['status'],
                         'NOT_ESTABLISHED')
        self.assertEqual(rows['toolchain-drift-20261102.'
                              'historical-compiler-identity']['status'],
                         'NOT_ESTABLISHED')
        self.assertEqual(rows['toolchain-drift-20261102.'
                              'current-compiler-probe']['status'],
                         'TOOLCHAIN_VERSION_DRIFT')
        self.assertEqual(rows['windows-corpus.corpus-historic-build-inputs']
                         ['status'], 'UNPROVEN')
        self.assertEqual(rows['windows-corpus.corpus-playback-framerate']
                         ['status'], 'NOT_MEASURED')
        self.assertEqual(rows['windows-corpus.corpus-ctest-execution']
                         ['status'], 'UNQUALIFIED')
        self.assertEqual(rows['windows-corpus.corpus-rate-limiter-state']
                         ['status'], 'INFERRED_FROM_TRACE')
        self.assertEqual(rows['windows-corpus.'
                              'corpus-skipped-ffmpeg_oracle_qualification']
                         ['status'], 'UNQUALIFIED')
        self.assertEqual(rows['path-normalization-20261031.'
                              'hosted-ci-not-rerun']['status'], 'NOT_RUN')
        self.assertEqual(rows['windows-corpus.'
                              'corpus-independent-bitstream-correctness']
                         ['status'], 'UNQUALIFIED')
        for row in ledger['rows']:
            if row['claim_class'] in (
                    'retained_record_assertion', 'historical_evidence',
                    'inferred_or_unobservable_state',
                    'scheduler_unstable_unqualified'):
                self.assertNotIn(row['status'],
                                 ('PASS',
                                  'PASS_FULL_SHA256_AND_LENGTH_READBACK'))
        self.assertEqual(
            {row['separation'] for row in ledger['rows']},
            {'record_origin', 'packet_semantics', 'pixel_semantics',
             'state_evidence', 'temporal_scope'})
        text = output.read_text(encoding='utf-8')
        self.assertNotIn('golden/', text)
        self.assertNotIn('2026-10-30-issue321-retained-build-provenance', text)
        self.assertNotIn(str(self.root), text)
        self.assertNotIn('HYPERCINE_GOLDEN_DIR', text)

    def test_second_run_and_check_are_byte_identical(self):
        first, first_path = self.generate(output=self.root / 'one.json')
        second, second_path = self.generate(output=self.root / 'two.json')
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(first_path.read_bytes(), second_path.read_bytes())
        check = self.run_tool(EVIDENCE, first_path, check=True)
        self.assertEqual(check.returncode, 0, check.stderr)

    def test_optimized_interpreter_produces_the_same_bytes(self):
        normal, normal_path = self.generate(output=self.root / 'normal.json')
        optimized, optimized_path = self.generate(
            output=self.root / 'optimized.json', optimized=True)
        self.assertEqual(normal.returncode, 0, normal.stderr)
        self.assertEqual(optimized.returncode, 0, optimized.stderr)
        self.assertEqual(normal_path.read_bytes(),
                         optimized_path.read_bytes())

    def test_lf_and_crlf_receipts_derive_the_same_ledger(self):
        lf = self.copy_evidence()
        crlf = self.copy_evidence()
        for name in RECEIPTS:
            data = (EVIDENCE / name).read_bytes().replace(b'\r\n', b'\n')
            (lf / name).write_bytes(data)
            (crlf / name).write_bytes(data.replace(b'\n', b'\r\n'))
        lf_result, lf_path = self.generate(evidence=lf,
                                           output=self.root / 'lf.json')
        crlf_result, crlf_path = self.generate(evidence=crlf,
                                               output=self.root / 'crlf.json')
        self.assertEqual(lf_result.returncode, 0, lf_result.stderr)
        self.assertEqual(crlf_result.returncode, 0, crlf_result.stderr)
        self.assertEqual(lf_path.read_bytes(), crlf_path.read_bytes())
        check = self.run_tool(crlf, lf_path, check=True)
        self.assertEqual(check.returncode, 0, check.stderr)

    def test_crlf_formatted_ledger_passes_check(self):
        result, output = self.generate()
        self.assertEqual(result.returncode, 0, result.stderr)
        crlf = self.root / 'crlf-ledger.json'
        crlf.write_bytes(output.read_bytes().replace(b'\n', b'\r\n'))
        check = self.run_tool(EVIDENCE, crlf, check=True)
        self.assertEqual(check.returncode, 0, check.stderr)

    def test_missing_receipt_is_rejected(self):
        evidence = self.copy_evidence()
        (evidence / 'issue321-retained-archive-20261030.json').unlink()
        result, _ = self.generate(evidence=evidence)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('missing evidence receipt',
                      result.stderr)
        self.assertIn('issue321-retained-archive-20261030.json', result.stderr)

    def test_unknown_test_result_is_rejected(self):
        evidence = self.copy_evidence()
        mutate(evidence / 'issue321-native-validation-20261030.json',
               lambda doc: doc['tests'][0].__setitem__('result', 'MAYBE'))
        result, _ = self.generate(evidence=evidence)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('unknown status', result.stderr)
        self.assertIn('MAYBE', result.stderr)

    def test_unknown_receipt_status_is_rejected(self):
        evidence = self.copy_evidence()
        mutate(evidence / 'issue321-toolchain-drift-20261102.json',
               lambda doc: doc.__setitem__('status', 'PROBABLY_FINE'))
        result, _ = self.generate(evidence=evidence)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('unknown status', result.stderr)

    def test_historical_receipt_cannot_be_upgraded_to_pass(self):
        for name, field in (
                ('issue321-origin-inspection-20261031.json',
                 'historical_source_to_binary'),
                ('issue321-toolchain-drift-20261102.json',
                 'historical_compiler_identity')):
            with self.subTest(receipt=name):
                evidence = self.copy_evidence()
                mutate(evidence / name,
                       lambda doc: doc.__setitem__(field, 'PASS'))
                result, _ = self.generate(evidence=evidence)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('cannot carry PASS', result.stderr)

    def test_removed_limitation_is_rejected(self):
        evidence = self.copy_evidence()
        mutate(evidence / 'issue321-windows-corpus.json',
               lambda doc: doc['limitations'].remove(
                   'Compiler, flags, link inputs, pristine source used by '
                   'historic build are unproven.'))
        result, _ = self.generate(evidence=evidence)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('missing limitation', result.stderr)

    def test_tampered_source_is_rejected_by_check(self):
        evidence = self.copy_evidence()
        result, output = self.generate(evidence=evidence)
        self.assertEqual(result.returncode, 0, result.stderr)
        with (evidence / 'issue321-windows-corpus.json').open('ab') as stream:
            stream.write(b'\n')
        check = self.run_tool(evidence, output, check=True)
        self.assertNotEqual(check.returncode, 0)
        self.assertIn('source SHA-256 mismatch', check.stderr)
        self.assertIn('issue321-windows-corpus.json', check.stderr)

    def test_tampered_ledger_sha_is_rejected_by_check(self):
        evidence = self.copy_evidence()
        result, output = self.generate(evidence=evidence)
        self.assertEqual(result.returncode, 0, result.stderr)
        ledger = json.loads(output.read_text(encoding='utf-8'))
        ledger['rows'][0]['source_sha256'] = '0' * 64
        output.write_text(json.dumps(ledger, indent=2, sort_keys=True) + '\n',
                          encoding='ascii')
        check = self.run_tool(evidence, output, check=True)
        self.assertNotEqual(check.returncode, 0)
        self.assertIn('source SHA-256 mismatch', check.stderr)

    def test_pass_upgrade_in_ledger_is_rejected_by_check(self):
        evidence = self.copy_evidence()
        result, output = self.generate(evidence=evidence)
        self.assertEqual(result.returncode, 0, result.stderr)
        ledger = json.loads(output.read_text(encoding='utf-8'))
        target = next(row for row in ledger['rows']
                      if row['claim_class'] == 'historical_evidence')
        target['status'] = 'PASS'
        output.write_text(json.dumps(ledger, indent=2, sort_keys=True) + '\n',
                          encoding='ascii')
        check = self.run_tool(evidence, output, check=True)
        self.assertNotEqual(check.returncode, 0)
        self.assertIn('cannot promote', check.stderr)

    def test_missing_output_for_check_is_rejected(self):
        result = self.run_tool(EVIDENCE, self.root / 'absent.json', check=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('ledger output is missing', result.stderr)


if __name__ == '__main__':
    unittest.main()
