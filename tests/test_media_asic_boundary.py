# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Boundary contract for fixed-function video ASICs on the CFHD sample path.

Issue #34 slice S6. The contract binds the architecture page
docs/architecture/MEDIA_ASIC_BOUNDARY.md to
tests/compatibility/asic-boundary.json and scans the product and sample roots
for the declared fixed-function encoder identifiers. The repository scan reads
exactly the Git-tracked files under those roots as raw bytes; synthetic
fixtures use the same scan over explicitly required root directories. Both
fail closed on absent, non-directory or symlink roots and on symlinks beneath
them. A mandatory identifier inventory per family is pinned in this test
module independently of the two editable representations; synthetic planted
matches prove the scanner is not vacuous; the frozen upstream/ reference tree
is exempt. The only allowance is an exact-text list of harmless documentation
and renderer mentions enumerated per path in the record (the asic-prose
block); each listed text masks only its own declared identifier in that file,
must still be present there, and any other occurrence in the same or another
scanned file remains a finding. Corpus-free, no hardware and no decoder are
involved.
"""
import copy
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
DOC_PATH = ROOT / 'docs' / 'architecture' / 'MEDIA_ASIC_BOUNDARY.md'
RECORD_PATH = ROOT / 'tests' / 'compatibility' / 'asic-boundary.json'
SCHEMA = 'hypercine.media-asic-boundary/1'
REQUIRED_FAMILIES = ('nvenc', 'amf', 'vpl', 'videotoolbox')
REQUIRED_IDENTIFIERS = {
    'nvenc': ('NV_ENC_', 'NVENCAPI', 'nvEncodeAPI', 'h264_nvenc',
              'hevc_nvenc', 'av1_nvenc'),
    'amf': ('AMFCreateComponent', 'AMFContext', 'amfrt_factory',
            'AMF_SURFACE', 'h264_amf', 'hevc_amf', 'av1_amf'),
    'vpl': ('MFXCreateSession', 'MFXVideoENCODE', 'mfxSession',
            'mfxFrameSurface1', 'mfxLoader', 'h264_qsv', 'hevc_qsv',
            'av1_qsv'),
    'videotoolbox': ('VideoToolbox', 'VTCompressionSession',
                     'VTDecompressionSession', 'VTSessionCreate',
                     'VTRegisterProfessionalVideoWorkflowVideoEncoders'),
}
REQUIRED_ROOTS = ('src', 'include', 'tools', 'benchmarks')
REQUIRED_FROZEN_ROOTS = ('upstream',)
REQUIRED_VERDICTS = {
    'cfhd_wavelet_entropy_path': 'programmable-compute-only',
    'fixed_function_asic_cfhd_routing': 'prohibited',
    'cross_vendor_asic_bitstream_identity': 'not-claimed',
}
CHUNK_BYTES = 1 << 20


# Independent of the editable doc/record pair. Only these six exact snippets
# may mask one occurrence each. The executable renderer has one label.
RENDERER_LABEL = ('VT denotes VideoToolbox hardware. CLI includes file I/O '
                  'and verification.')
APPROVED_PROSE = frozenset({
    ('benchmarks/public/README.md', 'VideoToolbox ProRes encode and decode'),
    ('benchmarks/public/README.md', 'Apple M2 Pro CPU / VideoToolbox'),
    ('benchmarks/public/RESEARCH.md', 'VideoToolbox ProRes hardware encode'),
    ('benchmarks/public/RESEARCH.md', 'native VideoToolbox which uses four'),
    ('benchmarks/public/generate_leaderboard.py', RENDERER_LABEL),
    ('benchmarks/public/m2-speed.md', RENDERER_LABEL),
})


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def parse_block(text, name):
    match = re.search(r'```' + re.escape(name) + r'\n(.*?)```', text, re.DOTALL)
    require(match is not None, 'missing ' + name + ' block')
    return match.group(1)


def remove_doc_identifier(text, family, token):
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        parts = stripped.split()
        if len(parts) != 4 or parts[0] != family:
            continue
        tokens = parts[3].split(',')
        if token not in tokens:
            continue
        tokens.remove(token)
        leading = line[:len(line) - len(line.lstrip())]
        ending = line[len(line.rstrip('\r\n')):]
        lines[index] = leading + ' '.join(parts[:3] + [','.join(tokens)]) + ending
        return ''.join(lines)
    raise ValueError('doc token not found: ' + family + ':' + token)


def parse_prose(text):
    mentions = []
    for line in parse_block(text, 'asic-prose').splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        parts = line.split(None, 3)
        require(len(parts) == 4, 'malformed asic-prose row: ' + line)
        path, family, identifier, snippet = parts
        mentions.append({'path': path, 'family': family,
                         'identifier': identifier, 'text': snippet})
    return mentions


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
    scope['documentation_mentions'] = parse_prose(text)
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
    identifiers_by_family = {}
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
        identifiers_by_family[family] = tokens
        require(isinstance(tokens, list) and tokens
                and all(isinstance(token, str) and token
                        and token.strip() == token
                        and not any(ch.isspace() for ch in token)
                        for token in tokens),
                'ASIC family with a malformed identifier: ' + family)
        require(len(tokens) == len(set(tokens)),
                'ASIC family with a duplicate identifier: ' + family)
        mandatory = REQUIRED_IDENTIFIERS.get(family, ())
        missing = [token for token in mandatory if token not in tokens]
        if missing:
            raise ValueError('ASIC family missing mandatory identifier: '
                             + family + ':' + missing[0])
    require(set(seen) == set(REQUIRED_FAMILIES),
            'ASIC boundary families must be exactly '
            + ', '.join(REQUIRED_FAMILIES))
    validate_mentions(record, identifiers_by_family)
    return record


def validate_mentions(record, identifiers_by_family):
    mentions = record.get('documentation_mentions')
    require(isinstance(mentions, list),
            'ASIC boundary record must list documentation mentions')
    needles = sorted({token.lower() for tokens in identifiers_by_family.values()
                      for token in tokens})
    seen = set()
    for item in mentions:
        require(isinstance(item, dict),
                'malformed ASIC documentation mention')
        require(set(item) == {'path', 'family', 'identifier', 'text'},
                'ASIC documentation mention carries unexpected fields')
        path, family = item['path'], item['family']
        identifier, text = item['identifier'], item['text']
        require(isinstance(path, str) and path and '\\' not in path
                and not path.startswith('/'),
                'malformed ASIC documentation mention path: ' + str(path))
        parts = path.split('/')
        require(len(parts) >= 2
                and all(part and part not in ('.', '..') for part in parts),
                'malformed ASIC documentation mention path: ' + path)
        require(parts[0] in record['scanned_roots'],
                'ASIC documentation mention outside scanned roots: ' + path)
        require(isinstance(family, str) and family in identifiers_by_family,
                'ASIC documentation mention names an unknown family: '
                + str(family))
        require(isinstance(identifier, str)
                and identifier in identifiers_by_family[family],
                'ASIC documentation mention names an undeclared identifier: '
                + family + ':' + str(identifier))
        require(isinstance(text, str) and text and text == text.strip()
                and '\n' not in text and '\r' not in text,
                'ASIC documentation mention text is malformed')
        lowered = text.lower()
        require(identifier.lower() in lowered,
                'ASIC documentation mention text lacks its identifier: ' + path)
        others = [needle for needle in needles
                  if needle != identifier.lower() and needle in lowered]
        if others:
            raise ValueError('ASIC documentation mention text contains '
                             'another ASIC identifier: ' + path + ':'
                             + others[0])
        key = (path, family, identifier, text)
        require(key not in seen,
                'duplicate ASIC documentation mention: ' + path + ':'
                + identifier)
        seen.add(key)
    require(seen == {(path, 'videotoolbox', 'VideoToolbox', text)
                     for path, text in APPROVED_PROSE},
            'ASIC documentation mentions disagree with approved ASIC prose')


def doc_model(families, scope):
    return {'families': {name: {'vendor': value['vendor'],
                               'adapter': value['adapter'],
                               'identifiers': list(value['identifiers'])}
                         for name, value in families.items()},
            'scanned_roots': list(scope['scanned_roots']),
            'frozen_exempt_roots': list(scope['frozen_roots']),
            'verdicts': dict(scope['verdicts']),
            'documentation_mentions': [dict(item) for item in
                                       scope['documentation_mentions']]}


def record_model(record):
    return {'families': {item['id']: {'vendor': item['vendor'],
                                     'adapter': item['adapter'],
                                     'identifiers': list(item['identifiers'])}
                         for item in record['families']},
            'scanned_roots': list(record['scanned_roots']),
            'frozen_exempt_roots': list(record['frozen_exempt_roots']),
            'verdicts': dict(record['verdicts']),
            'documentation_mentions': [dict(item) for item in
                                       record['documentation_mentions']]}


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


def checked_scanned_root(root, base):
    directory = Path(root) / base
    if directory.is_symlink():
        raise ValueError('ASIC boundary scan refuses symlink scanned root: '
                         + base)
    if not directory.exists():
        raise ValueError('ASIC boundary scan missing scanned root: ' + base)
    if not directory.is_dir():
        raise ValueError('ASIC boundary scan scanned root is not a directory: '
                         + base)
    return directory


def mention_index(record):
    # A direct scan must also reject a record that bypassed load_boundary.
    validate_record(record)
    index = {}
    for item in record['documentation_mentions']:
        index.setdefault(item['path'], []).append(
            (item['family'], item['identifier'],
             item['text'].encode('utf-8')))
    return index


def scan_masked_file(path, relative, index, mentions):
    data = path.read_bytes()
    for family, identifier, snippet in mentions:
        if snippet not in data:
            raise ValueError('stale ASIC documentation mention: ' + relative
                             + ':' + family + ':' + identifier)
        require(data.count(snippet) == 1,
                'repeated ASIC documentation mention: ' + relative + ':' + identifier)
        data = data.replace(snippet, b'\0' * len(snippet), 1)
    lower = data.lower()
    return {index[needle] for needle in index if needle in lower}


def scan_relative_files(root, relatives, record, strict_mentions=False):
    root = Path(root)
    index = identifier_index(record)
    frozen = tuple(record['frozen_exempt_roots'])
    mentions = mention_index(record)
    relatives = sorted(set(relatives))
    if strict_mentions:
        for relative in sorted(mentions):
            if relative not in relatives:
                raise ValueError(
                    'ASIC boundary documentation mention path is not scanned: '
                    + relative)
    findings = set()
    for relative in relatives:
        parts = relative.split('/')
        for depth in range(1, len(parts)):
            if root.joinpath(*parts[:depth]).is_symlink():
                raise ValueError(
                    'ASIC boundary scan refuses symlink path component: '
                    + relative)
        path = root / relative
        if path.is_symlink():
            raise ValueError('ASIC boundary scan refuses symlink: ' + relative)
        if not path.is_file():
            raise ValueError(
                'ASIC boundary scan entry is not a regular file: ' + relative)
        if any(relative == name or relative.startswith(name + '/')
               for name in frozen):
            continue
        if relative in mentions:
            hits = scan_masked_file(path, relative, index, mentions[relative])
        else:
            hits = scan_file(path, index)
        for family, token in hits:
            findings.add((relative, family, token))
    return sorted(findings)


def scan_tree(root, record):
    """Scan every regular file in explicitly required fixture roots."""
    root = Path(root)
    relatives = []
    for base in record['scanned_roots']:
        directory = checked_scanned_root(root, base)
        for dirpath, dirnames, filenames in os.walk(directory, followlinks=False):
            current = Path(dirpath)
            dirnames.sort()
            for name in dirnames:
                entry = current / name
                if entry.is_symlink():
                    raise ValueError('ASIC boundary scan refuses symlink: '
                                     + entry.relative_to(root).as_posix())
            for name in sorted(filenames):
                entry = current / name
                relative = entry.relative_to(root).as_posix()
                if entry.is_symlink():
                    raise ValueError('ASIC boundary scan refuses symlink: '
                                     + relative)
                if not entry.is_file():
                    raise ValueError(
                        'ASIC boundary scan entry is not a regular file: '
                        + relative)
                relatives.append(relative)
    return scan_relative_files(root, relatives, record)


def tracked_repository_files(root, roots):
    root = Path(root).resolve()
    top = subprocess.run(['git', '-C', str(root), 'rev-parse',
                          '--show-toplevel'], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, check=False)
    require(top.returncode == 0,
            'ASIC boundary repository scan requires a Git worktree')
    toplevel = Path(os.fsdecode(top.stdout.strip())).resolve()
    require(toplevel == root,
            'ASIC boundary repository scan root is not the Git worktree top level')
    listed = subprocess.run(['git', '-C', str(root), 'ls-files', '-z', '--',
                             *roots], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, check=False)
    require(listed.returncode == 0, 'ASIC boundary git ls-files failed')
    return sorted({os.fsdecode(raw) for raw in listed.stdout.split(b'\0') if raw})


def scan_repository(root, record):
    """Scan exactly the Git-tracked files under the required roots."""
    root = Path(root)
    for base in record['scanned_roots']:
        checked_scanned_root(root, base)
    relatives = tracked_repository_files(root, record['scanned_roots'])
    return scan_relative_files(root, relatives, record, strict_mentions=True)


def make_fixture_roots(root):
    for base in REQUIRED_ROOTS:
        (Path(root) / base).mkdir(parents=True, exist_ok=True)


class MediaAsicBoundary(unittest.TestCase):
    def setUp(self):
        self.doc_text = DOC_PATH.read_text(encoding='utf-8')
        self.record = json.loads(RECORD_PATH.read_text(encoding='utf-8'))

    def symlink(self, target, link, target_is_directory=False):
        # Creating a link needs a privilege a Windows host may not grant; the
        # synthetic symlink arms cannot run there and an error would misreport it.
        try:
            os.symlink(target, link, target_is_directory=target_is_directory)
        except OSError as error:
            if os.name == 'nt' and getattr(error, 'winerror', None) == 1314:
                self.skipTest('Windows symlink privilege is unavailable')
            raise

    def _git(self, root, *args):
        result = subprocess.run(['git', '-C', str(root), *args],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                check=False)
        self.assertEqual(result.returncode, 0, os.fsdecode(result.stderr))

    def test_doc_and_record_agree_and_cover_required_families(self):
        record = load_boundary(self.doc_text, copy.deepcopy(self.record))
        self.assertEqual(sorted(item['id'] for item in record['families']),
                         sorted(REQUIRED_FAMILIES))
        self.assertEqual(record['scanned_roots'], list(REQUIRED_ROOTS))
        self.assertEqual(set(REQUIRED_IDENTIFIERS), set(REQUIRED_FAMILIES))
        for item in record['families']:
            for token in REQUIRED_IDENTIFIERS[item['id']]:
                self.assertIn(token, item['identifiers'])

    def test_repository_product_and_sample_roots_are_clean(self):
        record = load_boundary(self.doc_text, copy.deepcopy(self.record))
        self.assertEqual(scan_repository(ROOT, record), [])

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
            make_fixture_roots(root)
            (root / 'upstream' / 'Codec').mkdir(parents=True)
            (root / 'upstream' / 'Codec' / 'demo.c').write_text(
                'NV_ENC_OpenEncodeSession();\n', encoding='utf-8')
            (root / 'src' / 'clean.c').write_text('int x;\n', encoding='utf-8')
            self.assertEqual(scan_tree(root, record), [])

    def test_identifier_across_chunk_boundary_is_detected(self):
        record = load_boundary(self.doc_text, copy.deepcopy(self.record))
        token = b'MFXCreateSession'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            make_fixture_roots(root)
            target = root / 'src' / 'chunk.c'
            target.write_bytes(b'a' * (CHUNK_BYTES - 4) + token + b'\n')
            self.assertEqual(scan_tree(root, record),
                             [('src/chunk.c', 'vpl', 'MFXCreateSession')])

    def test_every_mandatory_identifier_is_pinned(self):
        for family in REQUIRED_FAMILIES:
            for token in REQUIRED_IDENTIFIERS[family]:
                with self.subTest(family=family, token=token):
                    broken = copy.deepcopy(self.record)
                    entry = next(item for item in broken['families']
                                 if item['id'] == family)
                    entry['identifiers'].remove(token)
                    broken_doc = remove_doc_identifier(self.doc_text, family,
                                                       token)
                    with self.assertRaisesRegex(ValueError,
                                                'mandatory identifier'):
                        validate_record(broken)
                    with self.assertRaisesRegex(ValueError,
                                                'mandatory identifier'):
                        load_boundary(broken_doc, broken)
                    with self.assertRaisesRegex(ValueError, 'disagree'):
                        load_boundary(broken_doc, copy.deepcopy(self.record))
                    restored = load_boundary(self.doc_text,
                                             copy.deepcopy(self.record))
                    with tempfile.TemporaryDirectory() as directory:
                        root = Path(directory)
                        make_fixture_roots(root)
                        (root / 'src' / 'probe.c').write_text(
                            'probe = "' + token + '"\n', encoding='utf-8')
                        self.assertEqual(scan_tree(root, restored),
                                         [('src/probe.c', family, token)])

    def test_additive_identifier_must_match_and_is_scanned(self):
        extra = 'custom_asic_probe'
        record = copy.deepcopy(self.record)
        record['families'][0]['identifiers'].append(extra)
        doc = self.doc_text.replace(
            'h264_nvenc,hevc_nvenc,av1_nvenc',
            'h264_nvenc,hevc_nvenc,av1_nvenc,' + extra)
        self.assertNotEqual(doc, self.doc_text)
        loaded = load_boundary(doc, record)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            make_fixture_roots(root)
            (root / 'src' / 'probe.c').write_text(extra + '\n', encoding='utf-8')
            self.assertEqual(scan_tree(root, loaded),
                             [('src/probe.c', 'nvenc', extra)])
        with self.assertRaisesRegex(ValueError, 'disagree'):
            load_boundary(self.doc_text, copy.deepcopy(record))

    def test_missing_or_substituted_roots_fail_closed(self):
        record = load_boundary(self.doc_text, copy.deepcopy(self.record))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            make_fixture_roots(root)
            (root / 'clean.c').write_text('int x;\n', encoding='utf-8')
            self.assertEqual(scan_tree(root, record), [])
            for base in REQUIRED_ROOTS:
                original = root / base
                aside = root / (base + '-aside')
                original.rmdir()
                with self.subTest(base=base, state='missing'), \
                        self.assertRaisesRegex(ValueError,
                                               'missing scanned root'):
                    scan_tree(root, record)
                original.write_text('not a directory\n', encoding='utf-8')
                with self.subTest(base=base, state='file'), \
                        self.assertRaisesRegex(ValueError, 'not a directory'):
                    scan_tree(root, record)
                original.unlink()
                aside.mkdir()
                with self.subTest(base=base, state='symlink'):
                    self.symlink(aside, original, target_is_directory=True)
                    with self.assertRaisesRegex(ValueError,
                                                'symlink scanned root'):
                        scan_tree(root, record)
                if original.is_symlink():
                    original.unlink()
                aside.rmdir()
                original.mkdir()
            self.assertEqual(scan_tree(root, record), [])

    def test_symlink_entries_are_refused_not_skipped(self):
        record = load_boundary(self.doc_text, copy.deepcopy(self.record))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            make_fixture_roots(root)
            (root / 'src' / 'real.c').write_text(
                'NV_ENC_OpenEncodeSession();\n', encoding='utf-8')
            link = root / 'src' / 'link.c'
            self.symlink(root / 'src' / 'real.c', link)
            with self.assertRaisesRegex(ValueError, 'refuses symlink'):
                scan_tree(root, record)
            link.unlink()
            linked_dir = root / 'src' / 'linked_dir'
            self.symlink(root / 'include', linked_dir,
                         target_is_directory=True)
            with self.assertRaisesRegex(ValueError, 'refuses symlink'):
                scan_tree(root, record)
            linked_dir.unlink()
            self.assertEqual(scan_tree(root, record),
                             [('src/real.c', 'nvenc', 'NV_ENC_')])

    def test_repository_scan_is_tracked_and_scans_compiled_inputs(self):
        record = load_boundary(self.doc_text, copy.deepcopy(self.record))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._prose_fixture(root)
            (root / 'src' / 'tracked.c').write_text(
                'h264_nvenc\n', encoding='utf-8')
            (root / 'src' / 'compiled.bin').write_bytes(
                b'\x00\x01\xffhevc_nvenc\x00\x02')
            (root / 'include' / 'clean.h').write_text(
                'int clean;\n', encoding='utf-8')
            (root / 'tools' / 'clean.py').write_text(
                'print("clean")\n', encoding='utf-8')
            (root / 'benchmarks' / 'clean.cpp').write_text(
                'int clean();\n', encoding='utf-8')
            self._git(root, 'init', '-q')
            self._git(root, 'add', '-A')
            self._git(root, '-c', 'user.name=hypercine-test',
                      '-c', 'user.email=test@example.invalid',
                      '-c', 'commit.gpgsign=false', 'commit', '-q', '-m',
                      'fixture')
            expected = [
                ('src/compiled.bin', 'nvenc', 'hevc_nvenc'),
                ('src/tracked.c', 'nvenc', 'h264_nvenc'),
            ]
            self.assertEqual(scan_repository(root, record), expected)
            untracked = root / 'src' / 'untracked.c'
            untracked.write_text('av1_nvenc\n', encoding='utf-8')
            self.assertEqual(scan_repository(root, record), expected)
            untracked.unlink()
            original = root / 'tools'
            tracked_tool = original / 'clean.py'
            tracked_text = tracked_tool.read_text(encoding='utf-8')
            tracked_tool.unlink()
            original.rmdir()
            with self.assertRaisesRegex(ValueError, 'missing scanned root'):
                scan_repository(root, record)
            original.write_text('not a directory\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'not a directory'):
                scan_repository(root, record)
            original.unlink()
            aside = root / 'aside'
            aside.mkdir()
            with self.subTest(state='symlink root'):
                self.symlink(aside, original, target_is_directory=True)
                with self.assertRaisesRegex(ValueError, 'symlink scanned root'):
                    scan_repository(root, record)
            if original.is_symlink():
                original.unlink()
            aside.rmdir()
            original.mkdir()
            tracked_tool.write_text(tracked_text, encoding='utf-8')
            with self.subTest(state='tracked symlink'):
                self.symlink(root / 'include' / 'clean.h',
                             root / 'src' / 'link.h')
                self._git(root, 'add', 'src/link.h')
                self._git(root, '-c', 'user.name=hypercine-test',
                          '-c', 'user.email=test@example.invalid',
                          '-c', 'commit.gpgsign=false', 'commit', '-q', '-m',
                          'tracked symlink')
                with self.assertRaisesRegex(ValueError, 'refuses symlink'):
                    scan_repository(root, record)

    def _prose_fixture(self, root):
        make_fixture_roots(root)
        public = root / 'benchmarks' / 'public'
        public.mkdir(parents=True)
        (public / 'README.md').write_text(
            'CPU CFHD encode, VideoToolbox ProRes encode and decode, separate '
            'CLI roundtrips\n'
            '| Apple M2 Pro CPU / VideoToolbox | Native-plane research |\n',
            encoding='utf-8')
        (public / 'RESEARCH.md').write_text(
            'or VideoToolbox ProRes hardware encode and separate hardware '
            'decode; except native VideoToolbox which uses four.\n',
            encoding='utf-8')
        (public / 'generate_leaderboard.py').write_text(
            'def text():\n'
            '    return "VT denotes VideoToolbox hardware. CLI includes file '
            'I/O and verification. "\n', encoding='utf-8')
        (public / 'm2-speed.md').write_text(
            'VT denotes VideoToolbox hardware. CLI includes file I/O and '
            'verification. Each operation and profile has its own scope.\n',
            encoding='utf-8')

    def test_paired_production_exception_is_refused(self):
        path = 'src/core/encoder_capability.cpp'
        record = copy.deepcopy(self.record)
        record['documentation_mentions'].append(
            dict(path=path, family='nvenc', identifier='NV_ENC_', text='NV_ENC_'))
        marker = chr(96) * 3 + 'asic-prose'
        end = self.doc_text.index(chr(96) * 3, self.doc_text.index(marker) + len(marker))
        doc = self.doc_text[:end] + path + ' nvenc NV_ENC_ NV_ENC_\n' + self.doc_text[end:]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._prose_fixture(root)
            (root / path).parent.mkdir(parents=True)
            (root / path).write_text('NV_ENC_OpenEncodeSession();\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'approved ASIC prose'):
                scan_tree(root, load_boundary(doc, record))

    def test_paired_renderer_exception_is_refused(self):
        path = 'benchmarks/public/generate_leaderboard.py'
        record = copy.deepcopy(self.record)
        renderer = next(x for x in record['documentation_mentions'] if x['path'] == path)
        previous = renderer['text']
        renderer['text'] = 'import VideoToolbox'
        doc = self.doc_text.replace(path + ' videotoolbox VideoToolbox ' + previous,
                                    path + ' videotoolbox VideoToolbox import VideoToolbox')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._prose_fixture(root)
            (root / path).write_text('import VideoToolbox\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'approved ASIC prose'):
                scan_tree(root, load_boundary(doc, record))

    def test_repeated_renderer_literal_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._prose_fixture(root)
            generator = root / 'benchmarks/public/generate_leaderboard.py'
            with generator.open('a', encoding='utf-8') as stream:
                stream.write('    use("VT denotes VideoToolbox hardware. CLI includes file '
                             'I/O and verification.")\n')
            with self.assertRaisesRegex(ValueError, 'repeated ASIC documentation mention'):
                scan_tree(root, load_boundary(self.doc_text, self.record))

    def test_benign_benchmark_prose_and_label_mentions_pass(self):
        record = load_boundary(self.doc_text, copy.deepcopy(self.record))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._prose_fixture(root)
            self.assertEqual(scan_tree(root, record), [])

    def test_planted_asic_use_in_benchmark_and_tool_sources_still_fails(self):
        record = load_boundary(self.doc_text, copy.deepcopy(self.record))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._prose_fixture(root)
            public = root / 'benchmarks' / 'public'
            (public / 'probe.cpp').write_text(
                'VTCompressionSessionRef session = nullptr;\n', encoding='utf-8')
            generator = public / 'generate_leaderboard.py'
            generator.write_text(
                'import VideoToolbox\n' + generator.read_text(encoding='utf-8'),
                encoding='utf-8')
            (root / 'benchmarks' / 'CMakeLists.txt').write_text(
                'target_link_libraries(probe PRIVATE nvEncodeAPI)\n',
                encoding='utf-8')
            (root / 'tools' / 'probe.py').write_text(
                'name = "hevc_qsv"\n', encoding='utf-8')
            self.assertEqual(scan_tree(root, record), [
                ('benchmarks/CMakeLists.txt', 'nvenc', 'nvEncodeAPI'),
                ('benchmarks/public/generate_leaderboard.py', 'videotoolbox',
                 'VideoToolbox'),
                ('benchmarks/public/probe.cpp', 'videotoolbox',
                 'VTCompressionSession'),
                ('tools/probe.py', 'vpl', 'hevc_qsv'),
            ])

    def test_stale_or_unlisted_documentation_mention_fails(self):
        record = load_boundary(self.doc_text, copy.deepcopy(self.record))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._prose_fixture(root)
            speed = root / 'benchmarks' / 'public' / 'm2-speed.md'
            original = speed.read_bytes()
            speed.write_text(original.decode('utf-8').replace(
                'VideoToolbox', 'Apple hardware'), encoding='utf-8')
            with self.assertRaisesRegex(
                    ValueError, 'stale ASIC documentation mention'):
                scan_tree(root, record)
            speed.write_bytes(original)
            relocated = root / 'src' / 'note.txt'
            relocated.write_text(
                'VideoToolbox ProRes encode and decode\n', encoding='utf-8')
            self.assertEqual(scan_tree(root, record),
                             [('src/note.txt', 'videotoolbox', 'VideoToolbox')])

    def test_repository_scan_binds_mentions_to_tracked_files(self):
        record = load_boundary(self.doc_text, copy.deepcopy(self.record))
        paths = sorted({item['path'] for item in
                        record['documentation_mentions']})
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            make_fixture_roots(root)
            for relative in paths:
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((ROOT / relative).read_bytes())
            self._git(root, 'init', '-q')
            self._git(root, 'add', '-A')
            self._git(root, '-c', 'user.name=hypercine-test',
                      '-c', 'user.email=test@example.invalid',
                      '-c', 'commit.gpgsign=false', 'commit', '-q', '-m',
                      'fixture')
            self.assertEqual(scan_repository(root, record), [])
            speed = root / 'benchmarks' / 'public' / 'm2-speed.md'
            speed.write_text(speed.read_text(encoding='utf-8')
                             + '\nimport VideoToolbox\n', encoding='utf-8')
            self._git(root, 'add', '-A')
            self._git(root, '-c', 'user.name=hypercine-test',
                      '-c', 'user.email=test@example.invalid',
                      '-c', 'commit.gpgsign=false', 'commit', '-q', '-m',
                      'planted')
            self.assertEqual(scan_repository(root, record), [
                ('benchmarks/public/m2-speed.md', 'videotoolbox',
                 'VideoToolbox')])
            (root / paths[0]).unlink()
            self._git(root, 'rm', '-q', '--cached', paths[0])
            with self.assertRaisesRegex(
                    ValueError, 'documentation mention path is not scanned'):
                scan_repository(root, record)

    def test_documentation_mention_record_and_doc_must_agree(self):
        broken = copy.deepcopy(self.record)
        broken['documentation_mentions'] = broken['documentation_mentions'][:-1]
        with self.assertRaisesRegex(ValueError, 'disagree'):
            load_boundary(self.doc_text, broken)
        broken = copy.deepcopy(self.record)
        broken['documentation_mentions'] = []
        with self.assertRaisesRegex(ValueError, 'disagree'):
            load_boundary(self.doc_text, broken)
        line = ('benchmarks/public/m2-speed.md videotoolbox VideoToolbox VT '
                'denotes VideoToolbox hardware. CLI includes file I/O and '
                'verification.\n')
        self.assertIn(line, self.doc_text)
        dropped = self.doc_text.replace(line, '')
        self.assertNotEqual(dropped, self.doc_text)
        with self.assertRaisesRegex(ValueError, 'disagree'):
            load_boundary(dropped, copy.deepcopy(self.record))
        malformed = self.doc_text.replace(
            line, 'benchmarks/public/m2-speed.md videotoolbox\n')
        with self.assertRaisesRegex(ValueError, 'malformed asic-prose row'):
            load_boundary(malformed, copy.deepcopy(self.record))
        broken = copy.deepcopy(self.record)
        broken['documentation_mentions'][0]['identifier'] = (
            'VTCompressionSession')
        with self.assertRaisesRegex(ValueError, 'lacks its identifier'):
            validate_record(broken)
        broken = copy.deepcopy(self.record)
        broken['documentation_mentions'][0]['family'] = 'nvenc'
        with self.assertRaisesRegex(ValueError, 'undeclared identifier'):
            validate_record(broken)
        broken = copy.deepcopy(self.record)
        broken['documentation_mentions'][0]['path'] = '../README.md'
        with self.assertRaisesRegex(
                ValueError, 'malformed ASIC documentation mention path'):
            validate_record(broken)
        broken = copy.deepcopy(self.record)
        broken['documentation_mentions'][0]['path'] = 'docs/README.md'
        with self.assertRaisesRegex(ValueError, 'outside scanned roots'):
            validate_record(broken)
        broken = copy.deepcopy(self.record)
        broken['documentation_mentions'][0]['text'] = (
            'VTCompressionSession VideoToolbox')
        with self.assertRaisesRegex(ValueError, 'another ASIC identifier'):
            validate_record(broken)
        broken = copy.deepcopy(self.record)
        broken['documentation_mentions'][0]['text'] = 'Apple hardware'
        with self.assertRaisesRegex(ValueError, 'lacks its identifier'):
            validate_record(broken)
        broken = copy.deepcopy(self.record)
        broken['documentation_mentions'].append(
            copy.deepcopy(broken['documentation_mentions'][0]))
        with self.assertRaisesRegex(
                ValueError, 'duplicate ASIC documentation mention'):
            validate_record(broken)
        broken = copy.deepcopy(self.record)
        broken['documentation_mentions'][0]['extra'] = 'x'
        with self.assertRaisesRegex(ValueError, 'unexpected fields'):
            validate_record(broken)
        missing = self.doc_text.split('```asic-prose', 1)[0]
        with self.assertRaisesRegex(ValueError, 'missing asic-prose block'):
            load_boundary(missing, copy.deepcopy(self.record))

    def test_repository_scan_refuses_non_git_root(self):
        record = load_boundary(self.doc_text, copy.deepcopy(self.record))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            make_fixture_roots(root)
            with self.assertRaisesRegex(ValueError, 'Git worktree'):
                scan_repository(root, record)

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

    @unittest.skipUnless(os.name == 'nt', 'Windows symlink-privilege semantics')
    def test_only_a_denied_symlink_privilege_is_skipped(self):
        """A denied link privilege is an environment limit; any other error is not."""
        denial = OSError(13, 'symlink', 'target', 1314)
        with mock.patch.object(os, 'symlink', side_effect=denial):
            with self.assertRaises(unittest.SkipTest):
                self.symlink('target', 'link')
        for other in (OSError(2, 'symlink'),
                      OSError(13, 'symlink', 'target', 5)):
            with self.subTest(winerror=other.winerror), \
                    mock.patch.object(os, 'symlink', side_effect=other):
                try:
                    with self.assertRaises(OSError):
                        self.symlink('target', 'link')
                except unittest.SkipTest:
                    self.fail('only winerror 1314 is an environment skip')


if __name__ == '__main__':
    unittest.main()
