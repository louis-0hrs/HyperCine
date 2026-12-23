# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Boundary contract for fixed-function video ASICs on the CFHD sample path.

Issue #34 slice S6. The contract binds the architecture page
docs/architecture/MEDIA_ASIC_BOUNDARY.md to
tests/compatibility/asic-boundary.json and scans the product and sample roots
for the declared fixed-function encoder identifiers. Synthetic planted matches
prove the scanner is not vacuous; the frozen upstream/ reference tree is exempt.
Corpus-free, no hardware and no decoder are involved.
"""
import copy
import json
from pathlib import Path
import re
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DOC_PATH = ROOT / 'docs' / 'architecture' / 'MEDIA_ASIC_BOUNDARY.md'
RECORD_PATH = ROOT / 'tests' / 'compatibility' / 'asic-boundary.json'
SCHEMA = 'hypercine.media-asic-boundary/1'
REQUIRED_FAMILIES = ('nvenc', 'amf', 'vpl', 'videotoolbox')
REQUIRED_ROOTS = ('src', 'include', 'tools', 'benchmarks')
REQUIRED_FROZEN_ROOTS = ('upstream',)
REQUIRED_VERDICTS = {
    'cfhd_wavelet_entropy_path': 'programmable-compute-only',
    'fixed_function_asic_cfhd_routing': 'prohibited',
    'cross_vendor_asic_bitstream_identity': 'not-claimed',
}
CHUNK_BYTES = 1 << 20


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def parse_block(text, name):
    match = re.search(r'```' + re.escape(name) + r'\n(.*?)```', text, re.DOTALL)
    require(match is not None, 'missing ' + name + ' block')
    return match.group(1)


def parse_doc(text):
    require(isinstance(text, str), 'doc text is not a string')
    families = {}
    for line in parse_block(text, 'asic-boundary').splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        parts = line.split()
        require(len(parts) == 4, 'malformed asic-boundary row: ' + line)
        family, vendor, adapter, csv = parts
        require(family not in families, 'duplicate asic family: ' + family)
        identifiers = csv.split(',')
        require(all(identifiers), 'empty ASIC identifier: ' + family)
        families[family] = {'vendor': vendor, 'adapter': adapter,
                            'identifiers': identifiers}
    scope = {'scanned_roots': [], 'frozen_roots': [], 'verdicts': {}}
    seen = set()
    for line in parse_block(text, 'asic-scope').splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        parts = line.split()
        require(parts[0] in ('scanned_root', 'frozen_root', 'verdict'),
                'unknown asic-scope kind: ' + parts[0])
        require(line not in seen, 'duplicate asic-scope line: ' + line)
        seen.add(line)
        if parts[0] == 'scanned_root':
            require(len(parts) == 2, 'malformed scanned_root line: ' + line)
            scope['scanned_roots'].append(parts[1])
        elif parts[0] == 'frozen_root':
            require(len(parts) == 2, 'malformed frozen_root line: ' + line)
            scope['frozen_roots'].append(parts[1])
        else:
            require(len(parts) == 3, 'malformed verdict line: ' + line)
            require(parts[1] not in scope['verdicts'],
                    'duplicate verdict key: ' + parts[1])
            scope['verdicts'][parts[1]] = parts[2]
    return families, scope


def validate_record(record):
    require(isinstance(record, dict), 'record must be an object')
    require(record.get('schema') == SCHEMA, 'unsupported ASIC boundary schema')
    require(record.get('issue') == '#34' and record.get('slice') == 'S6',
            'ASIC boundary record must name #34 S6')
    require(record.get('doc') == 'docs/architecture/MEDIA_ASIC_BOUNDARY.md',
            'ASIC boundary record points at an unexpected doc')
    roots = record.get('scanned_roots')
    require(isinstance(roots, list) and len(roots) == len(set(roots))
            and tuple(roots) == REQUIRED_ROOTS,
            'ASIC boundary scanned roots must be exactly '
            + ', '.join(REQUIRED_ROOTS))
    frozen = record.get('frozen_exempt_roots')
    require(isinstance(frozen, list) and len(frozen) == len(set(frozen))
            and tuple(frozen) == REQUIRED_FROZEN_ROOTS,
            'ASIC boundary frozen roots must be exactly '
            + ', '.join(REQUIRED_FROZEN_ROOTS))
    require(record.get('verdicts') == REQUIRED_VERDICTS,
            'ASIC boundary verdicts differ from the required boundary')
    declared = record.get('required_families')
    require(isinstance(declared, list) and tuple(declared) == REQUIRED_FAMILIES,
            'ASIC boundary required families are incomplete')
    families = record.get('families')
    require(isinstance(families, list) and families,
            'ASIC boundary declares no families')
    seen = set()
    for item in families:
        require(isinstance(item, dict), 'malformed ASIC family entry')
        require(set(item) == {'id', 'vendor', 'adapter', 'identifiers'},
                'ASIC family entry carries unexpected fields')
        family = item['id']
        require(isinstance(family, str) and family and family not in seen,
                'duplicate or missing ASIC family id')
        seen.add(family)
        require(isinstance(item['vendor'], str) and item['vendor'],
                'ASIC family without a vendor: ' + family)
        require(isinstance(item['adapter'], str) and item['adapter'],
                'ASIC family without an adapter: ' + family)
        tokens = item['identifiers']
        require(isinstance(tokens, list) and tokens
                and all(isinstance(token, str) and token
                        and token.strip() == token
                        and not any(ch.isspace() for ch in token)
                        for token in tokens),
                'ASIC family with a malformed identifier: ' + family)
        require(len(tokens) == len(set(tokens)),
                'ASIC family with a duplicate identifier: ' + family)
    require(set(seen) == set(REQUIRED_FAMILIES),
            'ASIC boundary families must be exactly '
            + ', '.join(REQUIRED_FAMILIES))
    return record


def doc_model(families, scope):
    return {'families': {name: {'vendor': value['vendor'],
                               'adapter': value['adapter'],
                               'identifiers': list(value['identifiers'])}
                         for name, value in families.items()},
            'scanned_roots': list(scope['scanned_roots']),
            'frozen_exempt_roots': list(scope['frozen_roots']),
            'verdicts': dict(scope['verdicts'])}


def record_model(record):
    return {'families': {item['id']: {'vendor': item['vendor'],
                                     'adapter': item['adapter'],
                                     'identifiers': list(item['identifiers'])}
                         for item in record['families']},
            'scanned_roots': list(record['scanned_roots']),
            'frozen_exempt_roots': list(record['frozen_exempt_roots']),
            'verdicts': dict(record['verdicts'])}


def load_boundary(doc_text=None, record=None):
    if doc_text is None:
        doc_text = DOC_PATH.read_text(encoding='utf-8')
    if record is None:
        record = json.loads(RECORD_PATH.read_text(encoding='utf-8'))
    validate_record(record)
    families, scope = parse_doc(doc_text)
    model = doc_model(families, scope)
    require(sorted(families) == sorted(REQUIRED_FAMILIES),
            'ASIC boundary doc families must be exactly '
            + ', '.join(REQUIRED_FAMILIES))
    require(model['scanned_roots'] == list(REQUIRED_ROOTS),
            'ASIC boundary doc scanned roots must be exactly '
            + ', '.join(REQUIRED_ROOTS))
    require(model['frozen_exempt_roots'] == list(REQUIRED_FROZEN_ROOTS),
            'ASIC boundary doc frozen roots must be exactly '
            + ', '.join(REQUIRED_FROZEN_ROOTS))
    require(model['verdicts'] == REQUIRED_VERDICTS,
            'ASIC boundary doc verdicts differ from the required boundary')
    require(model == record_model(record),
            'ASIC boundary doc and compatibility record disagree')
    return record


def identifier_index(record):
    index = {}
    for item in record['families']:
        for token in item['identifiers']:
            needle = token.lower().encode('ascii')
            require(needle not in index,
                    'ASIC identifier claimed by two families: ' + token)
            index[needle] = (item['id'], token)
    return index


def scan_file(path, index):
    hits = set()
    needles = list(index)
    overlap = max(len(needle) for needle in needles) - 1
    tail = b''
    with path.open('rb') as handle:
        while True:
            chunk = handle.read(CHUNK_BYTES)
            if not chunk:
                break
            data = (tail + chunk).lower()
            for needle in needles:
                if needle in data:
                    hits.add(index[needle])
            tail = data[-overlap:] if overlap else b''
    return hits


def scan_tree(root, record):
    root = Path(root)
    index = identifier_index(record)
    frozen = tuple(record['frozen_exempt_roots'])
    findings = set()
    for base in record['scanned_roots']:
        directory = root / base
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob('*')):
            if not path.is_file() or path.is_symlink():
                continue
            relative = path.relative_to(root).as_posix()
            if any(relative == name or relative.startswith(name + '/')
                   for name in frozen):
                continue
            for family, token in scan_file(path, index):
                findings.add((relative, family, token))
    return sorted(findings)


class MediaAsicBoundary(unittest.TestCase):
    def setUp(self):
        self.doc_text = DOC_PATH.read_text(encoding='utf-8')
        self.record = json.loads(RECORD_PATH.read_text(encoding='utf-8'))

    def test_doc_and_record_agree_and_cover_required_families(self):
        record = load_boundary(self.doc_text, copy.deepcopy(self.record))
        self.assertEqual(sorted(item['id'] for item in record['families']),
                         sorted(REQUIRED_FAMILIES))
        self.assertEqual(record['scanned_roots'], list(REQUIRED_ROOTS))

    def test_repository_product_and_sample_roots_are_clean(self):
        record = load_boundary(self.doc_text, copy.deepcopy(self.record))
        self.assertEqual(scan_tree(ROOT, record), [])

    def test_planted_identifier_in_each_family_is_detected(self):
        record = load_boundary(self.doc_text, copy.deepcopy(self.record))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'src' / 'core').mkdir(parents=True)
            (root / 'src' / 'core' / 'sample_path.c').write_text(
                'int probe(void) { return NV_ENC_OpenEncodeSession(); }\n',
                encoding='utf-8')
            (root / 'include').mkdir()
            (root / 'include' / 'probe.h').write_text(
                '/* AMFCreateComponent */\n', encoding='utf-8')
            (root / 'tools').mkdir()
            (root / 'tools' / 'probe.py').write_text(
                'name = "hevc_qsv"\n', encoding='utf-8')
            (root / 'benchmarks').mkdir()
            (root / 'benchmarks' / 'probe.cpp').write_text(
                'VTCompressionSessionRef session = nullptr;\n', encoding='utf-8')
            (root / 'src' / 'core' / 'clean.cpp').write_text(
                'int clean(void) { return 0; }\n', encoding='utf-8')
            self.assertEqual(scan_tree(root, record), [
                ('benchmarks/probe.cpp', 'videotoolbox', 'VTCompressionSession'),
                ('include/probe.h', 'amf', 'AMFCreateComponent'),
                ('src/core/sample_path.c', 'nvenc', 'NV_ENC_'),
                ('tools/probe.py', 'vpl', 'hevc_qsv'),
            ])

    def test_frozen_upstream_identifier_is_exempt(self):
        record = load_boundary(self.doc_text, copy.deepcopy(self.record))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'upstream' / 'Codec').mkdir(parents=True)
            (root / 'upstream' / 'Codec' / 'demo.c').write_text(
                'NV_ENC_OpenEncodeSession();\n', encoding='utf-8')
            (root / 'src').mkdir()
            (root / 'src' / 'clean.c').write_text('int x;\n', encoding='utf-8')
            self.assertEqual(scan_tree(root, record), [])

    def test_identifier_across_chunk_boundary_is_detected(self):
        record = load_boundary(self.doc_text, copy.deepcopy(self.record))
        token = b'MFXCreateSession'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / 'src' / 'chunk.c'
            target.parent.mkdir(parents=True)
            target.write_bytes(b'a' * (CHUNK_BYTES - 4) + token + b'\n')
            self.assertEqual(scan_tree(root, record),
                             [('src/chunk.c', 'vpl', 'MFXCreateSession')])

    def test_empty_or_partial_roots_are_refused(self):
        for roots in ([], ['src'], list(REQUIRED_ROOTS) + ['docs'],
                      list(reversed(REQUIRED_ROOTS))):
            broken = copy.deepcopy(self.record)
            broken['scanned_roots'] = roots
            with self.subTest(roots=roots), self.assertRaisesRegex(
                    ValueError, 'scanned roots'):
                validate_record(broken)

    def test_missing_family_or_identifier_is_refused(self):
        broken = copy.deepcopy(self.record)
        broken['families'] = broken['families'][:-1]
        with self.assertRaisesRegex(ValueError, 'families must be exactly'):
            validate_record(broken)
        broken = copy.deepcopy(self.record)
        broken['families'][0]['identifiers'] = []
        with self.assertRaisesRegex(ValueError, 'malformed identifier'):
            validate_record(broken)
        broken = copy.deepcopy(self.record)
        broken['families'][0]['identifiers'].append('NV_ENC_')
        with self.assertRaisesRegex(ValueError, 'duplicate identifier'):
            validate_record(broken)
        broken = copy.deepcopy(self.record)
        broken['verdicts']['fixed_function_asic_cfhd_routing'] = 'allowed'
        with self.assertRaisesRegex(ValueError, 'verdicts'):
            validate_record(broken)

    def test_doc_mutation_is_refused(self):
        dropped = self.doc_text.replace(
            'videotoolbox Apple VideoToolbox VideoToolbox,VTCompressionSession,'
            'VTDecompressionSession,VTSessionCreate,'
            'VTRegisterProfessionalVideoWorkflowVideoEncoders\n', '')
        self.assertNotEqual(dropped, self.doc_text)
        with self.assertRaisesRegex(ValueError, 'families must be exactly'):
            load_boundary(dropped, copy.deepcopy(self.record))
        drifted = self.doc_text.replace('h264_nvenc,hevc_nvenc', 'h264_nvenc')
        self.assertNotEqual(drifted, self.doc_text)
        with self.assertRaisesRegex(ValueError, 'disagree'):
            load_boundary(drifted, copy.deepcopy(self.record))
        broken = self.doc_text.replace('scanned_root src\n', '')
        with self.assertRaisesRegex(ValueError, 'scanned roots'):
            load_boundary(broken, copy.deepcopy(self.record))
        missing = self.doc_text.split('```asic-boundary', 1)[0]
        with self.assertRaisesRegex(ValueError, 'missing asic-boundary block'):
            load_boundary(missing, copy.deepcopy(self.record))


if __name__ == '__main__':
    unittest.main()
