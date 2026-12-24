# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Regression checks for false-green CI results, independent of a codec build."""
import copy
from pathlib import Path, PureWindowsPath, PurePosixPath
import re
import shutil
import tempfile
import hashlib
import json
import fnmatch
import subprocess
import unittest
from unittest.mock import patch
if __package__:
    from . import run_standalone as runner
else:
    import run_standalone as runner

REQUIRED = runner.REQUIRED
registered_tests = runner.registered_tests
completed_tests = runner.completed_tests
required_tests = runner.required_tests
validate_architecture = runner.validate_architecture
invalidate_results = runner.invalidate_results
main = runner.main


class CompatibilityCommandTests(unittest.TestCase):
    def test_windows_path_separators_case_and_identity(self):
        root = PureWindowsPath('C:/Work/Project')
        python = 'C:/Python/python.exe'
        names = {
            'compat_qualification_matrix': [python, '-B', 'C:/Work/Project/tests/test_compat_qualification.py'],
            'compat_qualification_matrix_optimized': [python, '-B', '-O', 'C:/Work/Project/tests/test_compat_qualification.py'],
            'compat_qualification_committed_matrix': [python, '-B', 'C:/Work/Project/tools/compat_qualification.py',
                '--verify', 'C:/Work/Project/tests/compatibility/matrix.json', '--fixtures', 'C:/Work/Project/tests/fixtures'],
        }
        document = {'tests': [{'name': n, 'command': c[:]} for n, c in names.items()]}
        # Windows semantics are case-insensitive, and separators can differ.
        runner.validate_compat_commands(document, root, r'c:\python\PYTHON.EXE', PureWindowsPath)
        for index, position, value in ((0, 0, 'D:/Python/python.exe'),
                (0, 2, 'C:/Work/Other/tests/test_compat_qualification.py'),
                (1, 2, '-b'), (2, 3, '--VERIFY'),
                (2, 4, 'D:/Work/Project/tests/compatibility/matrix.json'),
                (2, 6, '/' + '/other/share/tests/fixtures')):
            with self.subTest(index=index, position=position):
                changed = {'tests': [{'name': t['name'], 'command': t['command'][:]} for t in document['tests']]}
                changed['tests'][index]['command'][position] = value
                with self.assertRaises(ValueError):
                    runner.validate_compat_commands(changed, root, python, PureWindowsPath)
        # POSIX retains case-sensitive identity and does not translate backslashes.
        self.assertNotEqual(PurePosixPath('/A/test'), PurePosixPath('/a/test'))
        self.assertNotEqual(PurePosixPath('/A/test'), PurePosixPath(r'/A\test'))

    def test_actual_command_contract_mutations(self):
        root = Path(__file__).resolve().parent.parent
        python = '/test/python'
        specs = {
            'compat_qualification_matrix': [python, '-B', str(root / 'tests/test_compat_qualification.py')],
            'compat_qualification_matrix_optimized': [python, '-B', '-O', str(root / 'tests/test_compat_qualification.py')],
            'compat_qualification_committed_matrix': [python, '-B', str(root / 'tools/compat_qualification.py'),
                '--verify', str(root / 'tests/compatibility/matrix.json'), '--fixtures', str(root / 'tests/fixtures')],
        }
        document = {'tests': [{'name': n, 'command': c[:]} for n, c in specs.items()]}
        runner.validate_compat_commands(document, root, python)
        for index, position in ((0, 1), (1, 2), (2, 2), (2, 3), (2, 4), (2, 5)):
            with self.subTest(index=index, position=position):
                changed = {'tests': [{'name': t['name'], 'command': t['command'][:]} for t in document['tests']]}
                changed['tests'][index]['command'][position] = 'incorrect'
                with self.assertRaises(ValueError):
                    runner.validate_compat_commands(changed, root, python)
        for item in document['tests']:
            with self.subTest(missing=item['name']), self.assertRaises(ValueError):
                runner.validate_compat_commands({'tests': [t for t in document['tests'] if t is not item]}, root, python)


class RequiredCommandFixtureAttributeBindingTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]
    ATTRIBUTES = {
        'tests/fixtures/standalone/.gitattributes': (
            182,
            'cc54db0db2ea7fa049fc761c1da605129da5decfa8618e1eab56585e8538041f',
            6,
            4,
        ),
        'tests/fixtures/windows-oracle/.gitattributes': (
            171,
            'db9d3401567330bcffa47df21c6f3be85a932eba8423553a924364023d9a1ed7',
            5,
            3,
        ),
        'tests/fixtures/macos-filmscan3/.gitattributes': (
            99,
            '539fda03ae33c52753506eec15457129b74c4c781d55cd8ed5ad9131a7e56b27',
            3,
            1,
        ),
    }
    RULES = {
        'tests/fixtures/standalone': (
            ('*.cfhd', 'binary'), ('*.p10', 'binary'),
            ('*.input-p10', 'binary'), ('*.bgra', 'binary'),
        ),
        'tests/fixtures/windows-oracle': (
            ('*.cfhd', 'binary'), ('*.sdk-p10', 'binary'),
            ('*.sdk-bgra', 'binary'),
        ),
        'tests/fixtures/macos-filmscan3': (('*.cfhd', '-text'),),
    }
    DIRECTIVES = {'binary': 7, '-text': 1}
    DECLARATIONS = {
        'tests/fixtures/standalone': (12, 0, 0),
        'tests/fixtures/windows-oracle': (8, 0, 0),
        'tests/fixtures/macos-filmscan3': (0, 2, 9),
    }
    PATTERN_HITS = {
        ('tests/fixtures/standalone', '*.cfhd'): 3,
        ('tests/fixtures/standalone', '*.p10'): 3,
        ('tests/fixtures/standalone', '*.input-p10'): 3,
        ('tests/fixtures/standalone', '*.bgra'): 3,
        ('tests/fixtures/windows-oracle', '*.cfhd'): 1,
        ('tests/fixtures/windows-oracle', '*.sdk-p10'): 4,
        ('tests/fixtures/windows-oracle', '*.sdk-bgra'): 3,
        ('tests/fixtures/macos-filmscan3', '*.cfhd'): 2,
    }
    SHARED = {'flat.cfhd': 2, 'gradient.cfhd': 2}
    LFS_PREFIX = b'version https://git-lfs.github.com/spec/'

    @classmethod
    def parse_attribute_lines(cls, relative, data):
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError as error:
            raise ValueError('Fixture attribute file is not UTF-8: ' + relative) from error
        if not text.endswith('\n'):
            raise ValueError('Fixture attribute file is not newline terminated: ' + relative)
        lines = text.splitlines()
        header = 0
        for line in lines:
            if not line.startswith('#'):
                break
            header += 1
        if header != 2:
            raise ValueError('Fixture attribute header drift: ' + relative)
        rules = []
        seen = set()
        for line in lines[header:]:
            if line.startswith('#'):
                raise ValueError('Fixture attribute header drift: ' + relative)
            tokens = line.split()
            if len(tokens) != 2:
                raise ValueError('Fixture attribute line drift: ' + relative)
            pattern, directive = tokens
            if (not pattern.startswith('*') or '/' in pattern or '\\' in pattern
                    or any(character.isspace() for character in pattern)):
                raise ValueError('Fixture attribute pattern drift: ' + relative)
            if directive not in cls.DIRECTIVES:
                raise ValueError('Fixture attribute directive drift: ' + relative)
            if pattern in seen:
                raise ValueError('Fixture attribute duplicate pattern: ' + relative)
            seen.add(pattern)
            rules.append((pattern, directive))
        return tuple(rules)

    @classmethod
    def check_attribute_file(cls, root, relative, byte_length, digest, line_count, pattern_count):
        parts = relative.split('/')
        if (not relative or relative.startswith('/') or '\\' in relative
                or any(part in ('', '.', '..') for part in parts)):
            raise ValueError('Fixture attribute path drift: ' + relative)
        path = root.joinpath(*parts)
        if not path.is_file():
            raise ValueError('Fixture attribute file is missing: ' + relative)
        raw = path.read_bytes()
        if cls.LFS_PREFIX in raw:
            raise ValueError('Fixture attribute file is a Git LFS pointer: ' + relative)
        data = raw.replace(b'\r\n', b'\n')
        if not data:
            raise ValueError('Fixture attribute file is empty: ' + relative)
        if len(data) != byte_length:
            raise ValueError('Fixture attribute size mismatch: ' + relative)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError('Fixture attribute digest mismatch: ' + relative)
        try:
            decoded = data.decode('utf-8')
        except UnicodeDecodeError as error:
            raise ValueError('Fixture attribute file is not UTF-8: ' + relative) from error
        if len(decoded.splitlines()) != line_count:
            raise ValueError('Fixture attribute line count mismatch: ' + relative)
        rules = cls.parse_attribute_lines(relative, data)
        if len(rules) != pattern_count:
            raise ValueError('Fixture attribute pattern count mismatch: ' + relative)
        return rules

    @classmethod
    def check_rules(cls, rules_by_dir, expected):
        if len(rules_by_dir) != 3 or set(rules_by_dir) != set(expected):
            raise ValueError('Fixture attribute rule directory drift')
        ordered = []
        for directory in sorted(expected):
            rules = tuple(rules_by_dir[directory])
            if rules != tuple(expected[directory]):
                raise ValueError('Fixture attribute rules differ: ' + directory)
            ordered.extend(rules)
        if len(ordered) != 8:
            raise ValueError('Fixture attribute pattern count drift')
        directives = {}
        for _pattern, directive in ordered:
            directives[directive] = directives.get(directive, 0) + 1
        if directives != cls.DIRECTIVES:
            raise ValueError('Fixture attribute directive drift')
        if len({pattern for pattern, _directive in ordered}) != 6:
            raise ValueError('Fixture attribute pattern token drift')

    @classmethod
    def check_coverage(cls, rules_by_dir, payloads_by_dir):
        if len(rules_by_dir) != 3 or set(rules_by_dir) != set(cls.RULES):
            raise ValueError('Fixture payload attribute coverage directory drift')
        if len(payloads_by_dir) != 3 or set(payloads_by_dir) != set(cls.RULES):
            raise ValueError('Fixture payload attribute coverage directory drift')
        counts = {}
        total = 0
        for directory in sorted(cls.RULES):
            rules = tuple(rules_by_dir[directory])
            for name in tuple(payloads_by_dir[directory]):
                hits = [pattern for pattern, _directive in rules
                        if fnmatch.fnmatchcase(name, pattern)]
                if len(hits) != 1:
                    raise ValueError('Fixture payload attribute coverage drift: '
                                     + directory + ':' + name)
                key = (directory, hits[0])
                counts[key] = counts.get(key, 0) + 1
                total += 1
        declared = {(directory, pattern)
                    for directory in cls.RULES
                    for pattern, _directive in rules_by_dir[directory]}
        if len(declared) != 8 or set(counts) != declared:
            raise ValueError('Fixture payload attribute coverage pattern drift')
        if counts != cls.PATTERN_HITS:
            raise ValueError('Fixture payload attribute coverage hit drift')
        if total != 22:
            raise ValueError('Fixture payload attribute coverage count drift')
        sizes = {directory: len(tuple(payloads_by_dir[directory]))
                 for directory in cls.RULES}
        expected_sizes = {
            directory: files + samples
            for directory, (files, samples, _sources) in cls.DECLARATIONS.items()
        }
        if sizes != expected_sizes:
            raise ValueError('Fixture payload attribute coverage count drift')
        if sum(counts.values()) != 22:
            raise ValueError('Fixture payload attribute coverage count drift')
        return counts

    @staticmethod
    def check_no_overreach(root, rules_by_dir, payloads_by_dir):
        expected = {
            'tests/fixtures/standalone': 14,
            'tests/fixtures/windows-oracle': 10,
            'tests/fixtures/macos-filmscan3': 4,
        }
        if (len(rules_by_dir) != 3 or set(rules_by_dir) != set(expected)
                or len(payloads_by_dir) != 3 or set(payloads_by_dir) != set(expected)):
            raise ValueError('Fixture payload attribute file inventory drift')
        total_files = 0
        matched_total = 0
        unmatched_total = 0
        for directory in sorted(expected):
            entries = sorted(entry for entry in (root / directory).iterdir()
                             if entry.is_file())
            files = [entry.name for entry in entries]
            if len(files) != expected[directory]:
                raise ValueError('Fixture payload attribute file inventory drift: '
                                 + directory)
            total_files += len(files)
            patterns = [pattern for pattern, _directive in rules_by_dir[directory]]
            matched = {name for name in files
                       if any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns)}
            declared = set(payloads_by_dir[directory])
            if matched != declared:
                raise ValueError('Fixture payload attribute match set drift: '
                                 + directory)
            unmatched = set(files) - matched
            if unmatched != {'manifest.json', '.gitattributes'}:
                raise ValueError('Fixture payload attribute match set drift: '
                                 + directory)
            matched_total += len(matched)
            unmatched_total += len(unmatched)
        if total_files != 28 or matched_total != 22 or unmatched_total != 6:
            raise ValueError('Fixture payload attribute file inventory drift')
        return total_files, matched_total, unmatched_total

    @staticmethod
    def manifest_payloads(manifest):
        if not isinstance(manifest, dict):
            raise ValueError('Fixture manifest is not a JSON object')
        files = tuple(entry.get('file') for entry in manifest.get('files', ()))
        samples = tuple(entry.get('file') for entry in manifest.get('samples', ()))
        sources = tuple(entry.get('path') for entry in manifest.get('sources', ()))
        for name in files + samples + sources:
            if not isinstance(name, str):
                raise ValueError('Fixture manifest payload is not a string')
        return files, samples, sources

    def test_three_fixture_attribute_files_pin_eight_payload_patterns(self):
        self.assertEqual(len(self.ATTRIBUTES), 3)
        total_bytes = 0
        total_lines = 0
        comment_lines = 0
        pattern_count = 0
        directives = {}
        tokens = set()
        cfhd = 0
        rules_by_dir = {}
        per_file = []
        for relative, (byte_length, digest, line_count, patterns) in self.ATTRIBUTES.items():
            with self.subTest(attribute=relative):
                path = self.root / relative
                self.assertTrue(path.is_file())
                raw = path.read_bytes()
                self.assertTrue(raw)
                self.assertNotIn(self.LFS_PREFIX, raw)
                rules = self.check_attribute_file(self.root, relative, byte_length,
                                                  digest, line_count, patterns)
                rules_by_dir[relative.rsplit('/', 1)[0]] = rules
                self.assertEqual(len(rules), patterns)
                per_file.append(len(rules))
                total_bytes += byte_length
                total_lines += line_count
                comment_lines += 2
                pattern_count += len(rules)
                for pattern, directive in rules:
                    directives[directive] = directives.get(directive, 0) + 1
                    tokens.add(pattern)
                if any(pattern == '*.cfhd' for pattern, _directive in rules):
                    cfhd += 1
        self.assertEqual(total_bytes, 452)
        self.assertEqual(total_lines, 14)
        self.assertEqual(comment_lines, 6)
        self.assertEqual(pattern_count, 8)
        self.assertEqual(per_file, [4, 3, 1])
        self.assertEqual(directives, self.DIRECTIVES)
        self.assertEqual(len(tokens), 6)
        self.assertEqual(cfhd, 3)
        self.check_rules(rules_by_dir, self.RULES)

    def test_every_declared_payload_has_exactly_one_matching_attribute_pattern(self):
        rules_by_dir = {directory: tuple(rules)
                        for directory, rules in self.RULES.items()}
        payloads_by_dir = {}
        sources_by_dir = {}
        declarations = 0
        declared_files = 0
        declared_samples = 0
        declared_sources = 0
        all_payloads = []
        for directory in self.RULES:
            with self.subTest(manifest=directory):
                manifest = json.loads(
                    (self.root / directory / 'manifest.json').read_text())
                files, samples, sources = self.manifest_payloads(manifest)
                self.assertEqual((len(files), len(samples), len(sources)),
                                 self.DECLARATIONS[directory])
                declarations += len(files) + len(samples) + len(sources)
                declared_files += len(files)
                declared_samples += len(samples)
                declared_sources += len(sources)
                payloads_by_dir[directory] = files + samples
                sources_by_dir[directory] = sources
                all_payloads.extend(files + samples)
        self.assertEqual(len(payloads_by_dir), 3)
        self.assertEqual((declared_files, declared_samples, declared_sources),
                         (20, 2, 9))
        self.assertEqual(declarations, 31)
        self.assertEqual({directory: len(names)
                          for directory, names in payloads_by_dir.items()},
                         {'tests/fixtures/standalone': 12,
                          'tests/fixtures/windows-oracle': 8,
                          'tests/fixtures/macos-filmscan3': 2})
        self.assertEqual(len(all_payloads), 22)
        self.assertEqual(len(set(all_payloads)), 20)
        occurrences = {}
        for name in all_payloads:
            occurrences[name] = occurrences.get(name, 0) + 1
        self.assertEqual(sum(occurrences.values()), 22)
        self.assertEqual({name for name, count in occurrences.items() if count == 2},
                         set(self.SHARED))
        self.assertTrue(all(count == self.SHARED.get(name, 1)
                            for name, count in occurrences.items()))
        counts = self.check_coverage(rules_by_dir, payloads_by_dir)
        self.assertEqual(counts, self.PATTERN_HITS)
        self.assertEqual(len(counts), 8)
        self.assertEqual(sum(counts.values()), 22)
        by_token = {}
        for (_directory, pattern), hits in counts.items():
            by_token[pattern] = by_token.get(pattern, 0) + hits
        self.assertEqual(by_token, {
            '*.cfhd': 6, '*.p10': 3, '*.input-p10': 3, '*.bgra': 3,
            '*.sdk-p10': 4, '*.sdk-bgra': 3,
        })
        files_total, matched_total, unmatched_total = self.check_no_overreach(
            self.root, rules_by_dir, payloads_by_dir)
        self.assertEqual((files_total, matched_total, unmatched_total), (28, 22, 6))
        self.assertEqual(sum(len(names) for names in sources_by_dir.values()), 9)
        for directory, sources in sources_by_dir.items():
            rules = rules_by_dir[directory]
            for source in sources:
                self.assertFalse(
                    any(fnmatch.fnmatchcase(source, pattern)
                        for pattern, _directive in rules), source)

    def test_attribute_rule_drift_is_refused(self):
        root = self.root
        rules = {directory: list(entries)
                 for directory, entries in self.RULES.items()}
        payloads_by_dir = {}
        for directory in self.RULES:
            manifest = json.loads((root / directory / 'manifest.json').read_text())
            files, samples, _sources = self.manifest_payloads(manifest)
            payloads_by_dir[directory] = list(files + samples)
        refused = 0

        def check_refused(callback, label):
            nonlocal refused
            refused += 1
            with self.subTest(case=label), self.assertRaises(ValueError) as caught:
                callback()
            message = str(caught.exception)
            self.assertTrue(message.startswith('Fixture '), message)
            self.assertNotIn(str(root), message)
            for fragment in ('/home/', '/tmp/', '/Users/', '/private/'):
                self.assertNotIn(fragment, message)

        def rules_copy():
            return {directory: list(entries)
                    for directory, entries in self.RULES.items()}

        def drop_pattern(changed, directory, pattern):
            changed[directory] = [rule for rule in changed[directory]
                                  if rule[0] != pattern]

        def rename_pattern(changed, directory, old, new):
            changed[directory] = [(new, directive) if pattern == old
                                  else (pattern, directive)
                                  for pattern, directive in changed[directory]]

        def change_directive(changed, directory, pattern, directive):
            changed[directory] = [(p, directive) if p == pattern else (p, d)
                                  for p, d in changed[directory]]

        def reverse_rules(changed, directory):
            changed[directory] = list(reversed(changed[directory]))

        def refuse_rules(label, callback):
            changed = rules_copy()
            callback(changed)
            check_refused(lambda: self.check_rules(changed, self.RULES), label)

        before = refused
        refuse_rules('extra standalone pattern',
                     lambda r: r['tests/fixtures/standalone'].append(('*.bin', 'binary')))
        refuse_rules('removed standalone bgra',
                     lambda r: drop_pattern(r, 'tests/fixtures/standalone', '*.bgra'))
        refuse_rules('renamed standalone input pattern',
                     lambda r: rename_pattern(r, 'tests/fixtures/standalone',
                                              '*.input-p10', '*.input'))
        refuse_rules('duplicate windows oracle cfhd',
                     lambda r: r['tests/fixtures/windows-oracle'].append(
                         ('*.cfhd', 'binary')))
        refuse_rules('standalone binary to text',
                     lambda r: change_directive(r, 'tests/fixtures/standalone',
                                                '*.cfhd', 'text'))
        refuse_rules('macos text to binary',
                     lambda r: change_directive(r, 'tests/fixtures/macos-filmscan3',
                                                '*.cfhd', 'binary'))
        refuse_rules('reversed standalone rules',
                     lambda r: reverse_rules(r, 'tests/fixtures/standalone'))
        self.assertEqual(refused - before, 7)

        header = (
            '# Copyright (c) 2026 HyperCine Contributors.',
            '# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.',
        )
        body = (
            '*.cfhd binary', '*.p10 binary',
            '*.input-p10 binary', '*.bgra binary',
        )

        def attribute_bytes(lines):
            return ('\n'.join(lines) + '\n').encode('utf-8')

        relative = 'tests/fixtures/standalone/.gitattributes'
        syntax_cases = (
            ('three tokens', header + body + ('*.cfhd binary eol=crlf',)),
            ('unknown directive', header + tuple(
                line.replace('*.bgra binary', '*.bgra diff') for line in body)),
            ('third comment', header + ('# additional comment',) + body),
            ('blank line', header + body[:3] + ('',) + body[3:]),
            ('slash pattern', header + tuple(
                line.replace('*.cfhd binary',
                             'tests/fixtures/standalone/*.cfhd binary')
                for line in body)),
        )
        before = refused
        for label, lines in syntax_cases:
            check_refused(lambda lines=lines: self.parse_attribute_lines(
                relative, attribute_bytes(lines)), 'syntax ' + label)
        self.assertEqual(refused - before, 5)

        def refuse_coverage_rules(label, callback):
            changed = rules_copy()
            callback(changed)
            check_refused(lambda: self.check_coverage(changed, payloads_by_dir), label)

        before = refused
        refuse_coverage_rules('ambiguous sdk bgra',
                              lambda r: r['tests/fixtures/windows-oracle'].append(
                                  ('*.bgra', 'binary')))
        refuse_coverage_rules('unused macos pattern',
                              lambda r: r['tests/fixtures/macos-filmscan3'].append(
                                  ('*.h', 'binary')))
        refuse_coverage_rules('removed macos cfhd',
                              lambda r: drop_pattern(r, 'tests/fixtures/macos-filmscan3',
                                                     '*.cfhd'))

        def refuse_coverage_payloads(label, callback):
            changed = {directory: list(names)
                       for directory, names in payloads_by_dir.items()}
            callback(changed)
            check_refused(lambda: self.check_coverage(rules, changed), label)

        refuse_coverage_payloads('removed declared flat bgra',
                                 lambda p: p['tests/fixtures/standalone'].remove(
                                     'flat.bgra'))
        refuse_coverage_payloads('extra declared cfhd',
                                 lambda p: p['tests/fixtures/standalone'].append(
                                     'extra.cfhd'))
        self.assertEqual(refused - before, 5)

        before = refused
        with tempfile.TemporaryDirectory() as directory:
            tree = Path(directory)
            healthy = {attribute: (root / attribute).read_bytes()
                       for attribute in self.ATTRIBUTES}
            for attribute, data in healthy.items():
                target = tree.joinpath(*attribute.split('/'))
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)

            def bind(attribute):
                byte_length, digest, line_count, pattern_count = self.ATTRIBUTES[attribute]
                return self.check_attribute_file(tree, attribute, byte_length,
                                                 digest, line_count, pattern_count)

            def write(attribute, data):
                tree.joinpath(*attribute.split('/')).write_bytes(data)

            for attribute in self.ATTRIBUTES:
                bind(attribute)

            oracle_attributes = 'tests/fixtures/windows-oracle/.gitattributes'
            standalone_attributes = 'tests/fixtures/standalone/.gitattributes'
            tree.joinpath(*oracle_attributes.split('/')).unlink()
            check_refused(lambda: bind(oracle_attributes),
                          'missing windows oracle attributes')
            write(oracle_attributes, healthy[oracle_attributes])

            swap = healthy[standalone_attributes].replace(
                b'*.bgra binary', b'*.bgrA binary')
            self.assertEqual(len(swap), len(healthy[standalone_attributes]))
            write(standalone_attributes, swap)
            check_refused(lambda: bind(standalone_attributes),
                          'swapped standalone bgra directive')
            write(standalone_attributes, healthy[standalone_attributes])

            write(standalone_attributes, healthy[standalone_attributes][:-1])
            check_refused(lambda: bind(standalone_attributes),
                          'truncated standalone newline')
            write(standalone_attributes, healthy[standalone_attributes])

            write(standalone_attributes, b'')
            check_refused(lambda: bind(standalone_attributes),
                          'empty standalone attributes')
            write(standalone_attributes, healthy[standalone_attributes])

            write(standalone_attributes,
                  b'version https://git-lfs.github.com/spec/v1\n')
            check_refused(lambda: bind(standalone_attributes),
                          'LFS pointer attributes')
            write(standalone_attributes, healthy[standalone_attributes])

            self.assertEqual(bind(standalone_attributes),
                             self.RULES['tests/fixtures/standalone'])
            self.assertEqual(bind(oracle_attributes),
                             self.RULES['tests/fixtures/windows-oracle'])
        self.assertEqual(refused - before, 5)
        self.assertEqual(refused, 22)


class Vc5CommandBindingTests(unittest.TestCase):
    def platforms(self):
        return (
            (PurePosixPath, PurePosixPath('/Work/Project'), '/test/python',
             PurePosixPath('/Work/Build')),
            (PureWindowsPath, PureWindowsPath('C:/Work/Project'), 'C:/Python/python.exe',
             PureWindowsPath(r'C:\Work\Build')),
        )

    @staticmethod
    def vc5_document(root, python, encoder):
        def command(filename, optimized, *extra):
            return ([python, '-B'] + (['-O'] if optimized else [])
                    + [str(root / 'tests' / filename)] + list(extra))
        specs = {
            'test_vc5_inspect': (command('test_vc5_inspect.py', False), 30),
            'test_vc5_inspect_optimized': (command('test_vc5_inspect.py', True), 30),
            'test_vc5_inspect_mutations': (command('test_vc5_inspect_mutations.py', False), 30),
            'test_vc5_inspect_mutations_optimized': (command('test_vc5_inspect_mutations.py', True), 30),
            'test_vc5_synthetic_ledger': (command('test_vc5_synthetic_ledger.py', False), 120),
            'test_vc5_synthetic_ledger_optimized': (command('test_vc5_synthetic_ledger.py', True), 120),
            'test_vc5_artifact_scan': (command('test_vc5_artifact_scan.py', False), 30),
            'test_vc5_artifact_scan_optimized': (command('test_vc5_artifact_scan.py', True), 30),
            'test_vc5_artifact_scan_mutations': (command('test_vc5_artifact_scan_mutations.py', False), 45),
            'test_vc5_artifact_scan_mutations_optimized': (command('test_vc5_artifact_scan_mutations.py', True), 45),
            'test_vc5_artifact_scan_encoder': (command('test_vc5_artifact_scan_encoder.py', False, str(encoder)), 30),
            'test_vc5_artifact_scan_encoder_optimized': (command('test_vc5_artifact_scan_encoder.py', True, str(encoder)), 30),
        }
        return {'tests': [{'name': name, 'command': line,
                           'properties': [{'name': 'LABELS',
                                           'value': ['validation', 'vc5-structure']},
                                          {'name': 'TIMEOUT', 'value': float(timeout)}]}
                          for name, (line, timeout) in specs.items()]}

    def test_vc5_commands_and_properties_are_bound(self):
        for path_class, root, python, build in self.platforms():
            name = 'hypercine_encode_smoke.exe' if path_class is PureWindowsPath else 'hypercine_encode_smoke'
            encoder = path_class(build) / name
            with self.subTest(path_class=path_class.__name__):
                document = self.vc5_document(root, python, encoder)
                # An unrelated CTest entry must not matter to the VC-5 binding.
                document['tests'].append({'name': 'unrelated_contract', 'command': ['true']})
                runner.validate_vc5_commands(document, root, python, build, path_class)
                # Windows identity ignores case and separators; POSIX keeps both.
                if path_class is PureWindowsPath:
                    runner.validate_vc5_commands(document, r'c:\work\PROJECT',
                        r'c:\python\PYTHON.EXE', r'c:\work\build', path_class)
                else:
                    with self.assertRaises(ValueError):
                        runner.validate_vc5_commands(document, PurePosixPath('/work/project'),
                                                     python, build, path_class)

    def test_vc5_command_binding_mutations_are_rejected(self):
        for path_class, root, python, build in self.platforms():
            name = 'hypercine_encode_smoke.exe' if path_class is PureWindowsPath else 'hypercine_encode_smoke'
            encoder = path_class(build) / name
            document = self.vc5_document(root, python, encoder)
            for index, test in enumerate(document['tests']):
                entry_name = test['name']
                optimized = entry_name.endswith('_optimized')
                encoder_entry = entry_name.startswith('test_vc5_artifact_scan_encoder')
                file_position = 3 if optimized else 2
                option_positions = (1, 2) if optimized else (1,)

                def check(label, mutate):
                    changed = copy.deepcopy(document)
                    mutate(changed['tests'])
                    with self.subTest(name=entry_name, label=label), \
                         self.assertRaisesRegex(ValueError, entry_name):
                        runner.validate_vc5_commands(changed, root, python, build, path_class)

                for position in option_positions:
                    def wrong_option(tests, position=position):
                        token = tests[index]['command'][position]
                        tests[index]['command'][position] = '-O' if token == '-B' else '-B'
                    check('option', wrong_option)
                check('file', lambda tests: tests[index]['command'].__setitem__(
                    file_position, str(path_class(tests[index]['command'][file_position]).with_name('test_wrong.py'))))
                for labels in (['validation'], ['validation', 'unknown-label'],
                               ['validation', 'vc5-structure', 'extra']):
                    check('label', lambda tests, labels=labels: tests[index]['properties'][0].__setitem__('value', labels))
                timeout = test['properties'][1]['value']
                check('timeout-int', lambda tests: tests[index]['properties'][1].__setitem__('value', int(timeout) + 1))
                check('timeout-float', lambda tests: tests[index]['properties'][1].__setitem__('value', timeout + 0.5))
                if encoder_entry:
                    target = path_class(test['command'][-1])
                    check('encoder-name', lambda tests: tests[index]['command'].__setitem__(
                        len(tests[index]['command']) - 1, str(target.with_name('other' + target.suffix))))
                    check('encoder-directory', lambda tests: tests[index]['command'].__setitem__(
                        len(tests[index]['command']) - 1,
                        str(target.parent.parent / 'Other' / target.name)))
                check('duplicate', lambda tests: tests.append(copy.deepcopy(tests[index])))
                check('missing', lambda tests: tests.pop(index))

    def test_runner_calls_vc5_binding_before_ctest(self):
        source = (Path(__file__).resolve().parent / 'run_standalone.py').read_text()
        call = source.index('validate_vc5_commands(document, Path')
        line = source[call:source.index('\n', call)]
        self.assertIn("cache['_Python3_EXECUTABLE'], build)", line)
        self.assertLess(call, source.index("(build / 'registered-tests.json').write_text"))
        self.assertLess(call, source.index('ctest_execution_command(ctest, parallel_jobs, junit)'))


class Vc5NameInventoryTests(unittest.TestCase):
    @staticmethod
    def document_and_encoder(path_class, root, python, build):
        name = 'hypercine_encode_smoke.exe' if path_class is PureWindowsPath else 'hypercine_encode_smoke'
        encoder = path_class(build) / name
        return Vc5CommandBindingTests.vc5_document(root, python, encoder)

    def test_thirteenth_vc5_registration_is_refused(self):
        for path_class, root, python, build in Vc5CommandBindingTests().platforms():
            document = self.document_and_encoder(path_class, root, python, build)
            for extra in ('test_vc5_extra', 'test_vc5_artifact_scan_extra',
                          'test_vc5_artifact_scan_encoder_extra'):
                changed = copy.deepcopy(document)
                changed['tests'].append({'name': extra, 'command': ['true']})
                with self.subTest(path_class=path_class.__name__, extra=extra), \
                     self.assertRaisesRegex(ValueError,
                                            r'^unexpected VC-5 CTest registration: ' + extra + r'$'):
                    runner.validate_vc5_commands(changed, root, python, build, path_class)
            missing = copy.deepcopy(document)
            missing['tests'] = [test for test in missing['tests']
                                if test['name'] != 'test_vc5_inspect']
            with self.subTest(path_class=path_class.__name__, missing='test_vc5_inspect'), \
                 self.assertRaisesRegex(ValueError,
                                        r'^missing/duplicate VC-5 CTest registration: test_vc5_inspect$'):
                runner.validate_vc5_commands(missing, root, python, build, path_class)

    def test_unrelated_extra_ctest_is_still_allowed(self):
        for path_class, root, python, build in Vc5CommandBindingTests().platforms():
            document = self.document_and_encoder(path_class, root, python, build)
            document['tests'].append({'name': 'unrelated_contract', 'command': ['true']})
            with self.subTest(path_class=path_class.__name__):
                runner.validate_vc5_commands(document, root, python, build, path_class)


class Vc5InventoryTests(unittest.TestCase):
    root = Path(__file__).resolve().parent.parent

    @staticmethod
    def vc5_document(root):
        encoder = root / 'build' / 'hypercine_encode_smoke'
        return Vc5CommandBindingTests.vc5_document(root, '/test/python', encoder)

    def source_copy(self, temp):
        source = Path(temp) / 'source'
        for entry in runner.vc5_inventory_entries(self.root, 'cmake'):
            relative = Path(entry).relative_to(self.root)
            target = source / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.root / relative, target)
        guard = source / 'cmake' / 'vc5_contract_inventory.cmake'
        guard.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.root / 'cmake' / 'vc5_contract_inventory.cmake', guard)
        return source

    def test_command_closure_equals_inventory(self):
        document = self.vc5_document(self.root)
        test_files = runner.vc5_command_test_files(document, self.root)
        closure = runner.vc5_contract_closure(test_files, self.root)
        inventory = set(runner.vc5_inventory_entries(self.root, 'cmake'))
        self.assertEqual(len(test_files), 6)
        self.assertTrue(test_files <= inventory)
        self.assertTrue(all(Path(path).parent == self.root / 'tests' for path in test_files))
        self.assertEqual(len(closure), 9)
        self.assertEqual(closure, inventory)
        runner.validate_vc5_inventory(document, self.root, 'cmake')

    def test_inventory_entry_removed_or_added_refused(self):
        names = [Path(entry).relative_to(self.root).as_posix()
                 for entry in runner.vc5_inventory_entries(self.root, 'cmake')]
        self.assertEqual(len(names), 9)
        cases = [(name, 'removed') for name in names]
        cases += [('tests/test_vc5_extra.py', 'added'),
                  ('tests/test_vc5_unknown.py', 'unknown')]
        for name, label in cases:
            with self.subTest(name=name, label=label), tempfile.TemporaryDirectory() as temp:
                source = self.source_copy(temp)
                guard = source / 'cmake' / 'vc5_contract_inventory.cmake'
                text = guard.read_text(encoding='utf-8')
                if label == 'removed':
                    self.assertEqual(text.count(name), 1)
                    changed = text.replace(name, ' ')
                else:
                    changed = text.replace('set(HYPERCINE_VC5_CONTRACT_FILES',
                                           'set(HYPERCINE_VC5_CONTRACT_FILES ' + name, 1)
                guard.write_text(changed, encoding='utf-8')
                document = self.vc5_document(source)
                with self.assertRaisesRegex(ValueError, name.replace('.', r'\.')):
                    runner.validate_vc5_inventory(document, source, 'cmake')

    def test_command_pointing_at_uninventoried_test_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            source = self.source_copy(temp)
            document = self.vc5_document(source)
            target = document['tests'][0]
            self.assertEqual(target['name'], 'test_vc5_inspect')
            target['command'][2] = str(source / 'tests' / 'test_vc5_extra.py')
            with self.assertRaisesRegex(ValueError, 'tests/test_vc5_extra.py'):
                runner.validate_vc5_inventory(document, source, 'cmake')

    def test_inventory_comes_from_single_cmake_source(self):
        ledger = (self.root / 'tests' / 'test_vc5_synthetic_ledger.py').read_text(encoding='utf-8')
        self.assertNotIn('guarded_files', ledger)
        self.assertIn('vc5_inventory_entries', ledger)
        for name in ('tests/test_vc5_inspect.py', 'tests/test_vc5_inspect_mutations.py',
                     'tests/test_vc5_artifact_scan.py',
                     'tests/test_vc5_artifact_scan_mutations.py',
                     'tests/test_vc5_artifact_scan_encoder.py'):
            self.assertNotIn(name, ledger, name)
        first = runner.vc5_inventory_entries(self.root, 'cmake')
        second = runner.vc5_inventory_entries(self.root, 'cmake')
        self.assertEqual(len(first), 9)
        self.assertEqual(first, second)


class GateSelfBindingTests(unittest.TestCase):
    root = Path(__file__).resolve().parent.parent

    @staticmethod
    def gate_document(path_class, root, python):
        return {'tests': [{
            'name': 'standalone_gate_guardrails',
            'command': [str(python), '-B',
                        str(path_class(root) / 'ci' / 'test_standalone_gate.py')],
            'properties': [{'name': 'LABELS', 'value': ['validation', 'gate-integrity']},
                           {'name': 'TIMEOUT', 'value': 60}]}]}

    def test_gate_guardrails_command_and_properties_are_bound(self):
        name = 'standalone_gate_guardrails'
        for path_class, root, python in (
                (PurePosixPath, PurePosixPath('/Work/Project'), '/test/python'),
                (PureWindowsPath, PureWindowsPath('C:/Work/Project'), 'C:/Python/python.exe')):
            with self.subTest(path_class=path_class.__name__):
                document = self.gate_document(path_class, root, python)
                document['tests'].append({'name': 'unrelated_contract', 'command': ['true']})
                runner.validate_gate_guardrails(document, root, python, path_class)
                if path_class is PureWindowsPath:
                    runner.validate_gate_guardrails(document, r'c:\work\PROJECT',
                                                   r'c:\python\PYTHON.EXE', path_class)
                else:
                    with self.assertRaises(ValueError):
                        runner.validate_gate_guardrails(document, PurePosixPath('/work/project'),
                                                       python, path_class)
                mutations = {
                    'option': lambda tests: tests[0]['command'].__setitem__(1, '-O'),
                    'file': lambda tests: tests[0]['command'].__setitem__(
                        2, str(path_class(root) / 'ci' / 'test_other.py')),
                    'labels-missing': lambda tests: tests[0]['properties'][0].__setitem__(
                        'value', ['validation']),
                    'labels-extra': lambda tests: tests[0]['properties'][0].__setitem__(
                        'value', ['validation', 'gate-integrity', 'extra']),
                    'labels-unknown': lambda tests: tests[0]['properties'][0].__setitem__(
                        'value', ['validation', 'unknown-label']),
                    'timeout-int': lambda tests: tests[0]['properties'][1].__setitem__('value', 61),
                    'timeout-float': lambda tests: tests[0]['properties'][1].__setitem__('value', 60.5),
                    'duplicate': lambda tests: tests.append(copy.deepcopy(tests[0])),
                    'missing': lambda tests: tests.pop(0),
                }
                for label, mutate in mutations.items():
                    changed = copy.deepcopy(document)
                    mutate(changed['tests'])
                    with self.subTest(path_class=path_class.__name__, label=label), \
                         self.assertRaisesRegex(ValueError, name):
                        runner.validate_gate_guardrails(changed, root, python, path_class)

    def test_gate_source_presence_guard_is_fail_closed(self):
        runner_source = (Path(__file__).resolve().parent / 'run_standalone.py').read_text(encoding='utf-8')
        call = runner_source.index('validate_gate_guardrails(document, Path')
        line = runner_source[call:runner_source.index('\n', call)]
        self.assertIn("cache['_Python3_EXECUTABLE'])", line)
        self.assertLess(runner_source.index('validate_vc5_commands(document, Path'), call)
        self.assertLess(runner_source.index('validate_vc5_inventory(document, Path'), call)
        self.assertLess(call, runner_source.index("(build / 'registered-tests.json').write_text"))
        self.assertLess(call, runner_source.index('ctest_execution_command(ctest, parallel_jobs, junit)'))
        cmake = (self.root / 'CMakeLists.txt').read_text(encoding='utf-8')
        self.assertEqual(cmake.count('add_test(NAME standalone_gate_guardrails '), 1)
        registration = cmake.split('add_test(NAME standalone_gate_guardrails', 1)[1]
        registration = registration.split('set_tests_properties(standalone_gate_guardrails', 1)[0]
        self.assertIn('COMMAND "${Python3_EXECUTABLE}" -B', registration)
        self.assertIn('"${CMAKE_CURRENT_SOURCE_DIR}/ci/test_standalone_gate.py"', registration)
        properties = cmake.split('set_tests_properties(standalone_gate_guardrails', 1)[1].split(')', 1)[0]
        self.assertIn('LABELS "validation;gate-integrity"', properties)
        self.assertIn('TIMEOUT 60', properties)
        guard = cmake.split('# Issue #303 S9:', 1)[1].split('add_test(NAME standalone_gate_guardrails', 1)[0]
        for filename in ('ci/run_standalone.py', 'ci/test_standalone_gate.py'):
            self.assertIn('"${PROJECT_SOURCE_DIR}/' + filename + '"', guard)
        self.assertIn('if(NOT EXISTS "${guard_file}" OR IS_DIRECTORY "${guard_file}")', guard)
        self.assertIn('message(FATAL_ERROR "Required standalone gate source missing: ${guard_file}")', guard)


class RequiredCommandBindingTests(unittest.TestCase):
    root = Path(__file__).resolve().parent.parent

    @staticmethod
    def platforms():
        return (
            (PurePosixPath, PurePosixPath('/Work/Project'), '/test/python',
             PurePosixPath('/Work/Build'),
             {'ffmpeg': PurePosixPath('/Tools/ffmpeg/bin/ffmpeg'),
              'ffprobe': PurePosixPath('/Tools/ffmpeg/bin/ffprobe'),
              'cmake': PurePosixPath('/Tools/cmake/bin/cmake')}),
            (PureWindowsPath, PureWindowsPath('C:/Work/Project'), 'C:/Python/python.exe',
             PureWindowsPath('C:/Work/Build'),
             {'ffmpeg': PureWindowsPath('C:/Tools/ffmpeg/bin/ffmpeg.exe'),
              'ffprobe': PureWindowsPath('C:/Tools/ffmpeg/bin/ffprobe.exe'),
              'cmake': PureWindowsPath('C:/Tools/cmake/bin/cmake.exe')}),
        )

    @staticmethod
    def required_document(path_class, root, python, build, tools):
        expected = runner.required_expected_commands(root, python, build, path_class, tools)
        tests = [{'name': name, 'command': list(spec['command']),
                  'properties': [{'name': 'LABELS', 'value': list(spec['labels'])},
                                 {'name': 'TIMEOUT', 'value': float(spec['timeout'])}]}
                 for name, spec in expected.items()]
        for name, (labels, timeout) in runner.COMPAT_COMMAND_PROPERTIES.items():
            tests.append({'name': name, 'command': ['true'],
                          'properties': [{'name': 'LABELS', 'value': list(labels)},
                                         {'name': 'TIMEOUT', 'value': float(timeout)}]})
        return {'tests': tests}

    @staticmethod
    def entry(document, name):
        matches = [test for test in document['tests'] if test['name'] == name]
        if len(matches) != 1:
            raise AssertionError(name)
        return matches[0]

    @staticmethod
    def property(entry, name):
        for prop in entry['properties']:
            if prop['name'] == name:
                return prop
        raise AssertionError(name)

    def test_required_commands_and_properties_are_bound(self):
        for path_class, root, python, build, tools in self.platforms():
            with self.subTest(path_class=path_class.__name__):
                document = self.required_document(path_class, root, python, build, tools)
                document['tests'].append({'name': 'unrelated_contract', 'command': ['true']})
                runner.validate_required_commands(document, root, python, build, path_class, tools)
                if path_class is PureWindowsPath:
                    upper_tools = {key: path_class(str(value).upper())
                                   for key, value in tools.items()}
                    runner.validate_required_commands(document, r'c:\work\PROJECT',
                                                      r'c:\python\PYTHON.EXE', r'c:\work\build',
                                                      path_class, upper_tools)
                else:
                    with self.assertRaises(ValueError):
                        runner.validate_required_commands(document, PurePosixPath('/work/project'),
                                                          python, build, path_class, tools)

    def test_required_command_binding_mutations_are_rejected(self):
        # Representative names cover every mutation class and each command
        # shape (Python options, source files, build targets, embedded
        # -D paths and the compatibility label/timeout pair).
        names = (
            'cuda_output_dir_platform_contract', 'test_compare_sdk_oracle_optimized',
            'filmscan3_geometry_reference_p10', 'filmscan3_fixture_integrity',
            'filmscan3_autonomous_manifest', 'standalone_oracle_fixtures',
            'cpu_isa_selection', 'rgb444_rg48_allocation_failure',
            'windows_reference_report_artifact', 'qualification_report_contract',
        ) + tuple(runner.COMPAT_COMMAND_PROPERTIES)
        for path_class, root, python, build, tools in self.platforms():
            document = self.required_document(path_class, root, python, build, tools)
            templates = {name: spec[0] for name, spec in runner.REQUIRED_COMMAND_SPECS.items()}

            def check(name, label, mutate):
                changed = {'tests': [copy.deepcopy(self.entry(document, name))
                                     if test['name'] == name else test
                                     for test in document['tests']]}
                mutate(changed)
                with self.subTest(path_class=path_class.__name__, name=name,
                                  label=label), \
                     self.assertRaisesRegex(ValueError, re.escape(name)):
                    runner.validate_required_commands(changed, root, python, build,
                                                      path_class, tools)

            for name in names:
                entry = self.entry(document, name)
                for index, template in enumerate(templates.get(name, ())):
                    if template in ('-B', '-O'):
                        def wrong_option(changed, index=index, name=name):
                            entry = self.entry(changed, name)
                            token = entry['command'][index]
                            entry['command'][index] = '-O' if token == '-B' else '-B'
                        check(name, 'option', wrong_option)
                    if '{target:' in template:
                        def wrong_target(changed, index=index, name=name):
                            entry = self.entry(changed, name)
                            entry['command'][index] = re.sub(
                                r'([^/\\=]+?)(\.exe)?$',
                                lambda match: 'other' + (match.group(2) or ''),
                                entry['command'][index])
                        check(name, 'target', wrong_target)
                    if '{source}/' in template and re.search(r'\.[A-Za-z0-9]+$', template):
                        def wrong_file(changed, index=index, name=name):
                            entry = self.entry(changed, name)
                            entry['command'][index] = re.sub(
                                r'([^/\\]+?)(\.[A-Za-z0-9]+)$', r'other\2',
                                entry['command'][index])
                        check(name, 'file', wrong_file)
                labels = list(self.property(entry, 'LABELS')['value'])
                timeout = self.property(entry, 'TIMEOUT')['value']
                for label, value in (
                        ('labels-missing', labels[1:]),
                        ('labels-extra', labels + ['extra']),
                        ('labels-unknown', ['unknown-label'] + labels[1:])):
                    check(name, label, lambda changed, value=value, name=name:
                          self.property(self.entry(changed, name), 'LABELS').__setitem__('value', value))
                for label, value in (
                        ('timeout-int', int(timeout) + 1),
                        ('timeout-float', timeout + 0.5),
                        ('timeout-bool', True),
                        ('timeout-string', str(int(timeout)))):
                    check(name, label, lambda changed, value=value, name=name:
                          self.property(self.entry(changed, name), 'TIMEOUT').__setitem__('value', value))
                check(name, 'duplicate', lambda changed, name=name: changed['tests'].append(
                    copy.deepcopy(self.entry(changed, name))))
                def missing(changed, name=name):
                    changed['tests'].remove(self.entry(changed, name))
                check(name, 'missing', missing)

    def test_required_timeouts_match_cmake_registration(self):
        # The hosted standalone gate compares the registered CTest TIMEOUT with
        # REQUIRED_COMMAND_SPECS before any test runs; a one-sided CMake change
        # fails all three full-decode jobs at once. Bind both at source level.
        cmake = (Path(__file__).resolve().parent.parent / 'CMakeLists.txt').read_text(encoding='utf-8')
        registered = {}
        for block in re.findall(r'set_tests_properties\((.*?)\)', cmake, re.S):
            tokens = block.split()
            if 'PROPERTIES' not in tokens:
                continue
            split = tokens.index('PROPERTIES')
            properties = tokens[split + 1:]
            for index, token in enumerate(properties):
                if token == 'TIMEOUT' and index + 1 < len(properties):
                    value = properties[index + 1]
                    self.assertTrue(value.isdigit(), value)
                    for name in tokens[:split]:
                        registered[name] = int(value)
        specs = {name: spec[2] for name, spec in runner.REQUIRED_COMMAND_SPECS.items()}
        specs.update({name: spec[2] for name, spec in runner.VC5_TEST_SPECS.items()})
        specs.update({name: timeout
                      for name, (_, timeout) in runner.COMPAT_COMMAND_PROPERTIES.items()})
        compared = 0
        for name, timeout in sorted(specs.items()):
            if name not in registered:
                continue
            compared += 1
            self.assertEqual(registered[name], timeout, name)
        self.assertGreaterEqual(compared, 120)
        for name in ('test_generation_control', 'test_generation_control_optimized'):
            self.assertEqual(registered[name], 300)

    def test_required_command_coverage_and_runner_order(self):
        already = (set(runner.VC5_TEST_SPECS) | {'standalone_gate_guardrails'}
                   | set(runner.COMPAT_COMMAND_PROPERTIES))
        remaining = set(runner.REQUIRED) - already
        self.assertEqual(len(runner.REQUIRED_COMMAND_SPECS), 141)
        self.assertEqual(set(runner.REQUIRED_COMMAND_SPECS), remaining)
        # The four Git-fixture contracts measured 103-295 s on Windows, so
        # their ceiling is 900 s rather than the 60 s static tier.
        for name in ('test_rca160_all_channel_contract', 'original_descale_review_contract',
                     'gop2_reference_inventory_integrity', 'gop2_stage_seal_contract'):
            self.assertEqual(runner.REQUIRED_COMMAND_SPECS[name][2], 900)
        path_class, root, python, build, tools = self.platforms()[0]
        document = self.required_document(path_class, root, python, build, tools)
        with patch.object(runner, 'REQUIRED', runner.REQUIRED | {'unbound_required_contract'}):
            with self.assertRaisesRegex(ValueError, 'unbound_required_contract'):
                runner.validate_required_commands(document, root, python, build,
                                                  path_class, tools)
        source = (Path(__file__).resolve().parent / 'run_standalone.py').read_text(encoding='utf-8')
        call = source.index('validate_required_commands(document, Path')
        self.assertLess(source.index('validate_gate_guardrails(document, Path'), call)
        self.assertLess(call, source.index("(build / 'registered-tests.json').write_text"))
        self.assertLess(call, source.index('ctest_execution_command(ctest, parallel_jobs, junit)'))
        segment = source[call:source.index("if cache.get('HYPERCINE_SCALAR_ORACLE_ROOT')", call)]
        for key in ("cache['_Python3_EXECUTABLE']", "cache['HYPERCINE_FFMPEG_EXECUTABLE']",
                    "cache['HYPERCINE_FFPROBE_EXECUTABLE']",
                    "cache.get('CMAKE_COMMAND', 'cmake')"):
            self.assertIn(key, segment)


class SanitizerParallelPilotTests(unittest.TestCase):
    def test_parallelism_is_bounded_and_fail_closed(self):
        self.assertEqual(runner.ctest_parallel_jobs('1'), 1)
        self.assertEqual(runner.ctest_parallel_jobs('2'), 2)
        for invalid in ('', '0', '3', '4', '-1', '1.5', 'auto', None, 2, True):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                runner.ctest_parallel_jobs(invalid)

    def test_parallel_command_retains_required_fail_closed_options(self):
        original = ['ctest', '--test-dir', 'build', '-C', 'Release']
        command = runner.ctest_execution_command(original, 2, 'results.xml')
        self.assertEqual(command, original + ['--parallel', '2', '--output-on-failure',
                                              '--no-tests=error', '--output-junit', 'results.xml'])
        self.assertEqual(original, ['ctest', '--test-dir', 'build', '-C', 'Release'])

    def test_workflow_uses_bounded_two_slots_on_non_mac_lanes(self):
        workflow = (Path(__file__).resolve().parents[1] /
                    '.github/workflows/ci-standalone.yml').read_text()
        self.assertIn("HYPERCINE_STANDALONE_CTEST_JOBS: '2'", workflow)
        self.assertIn('python ci/test_ci_performance.py', workflow)
        self.assertIn('python ci/ci_performance.py prepare-linux --install', workflow)
        self.assertIn("ctest_execution_command(ctest, parallel_jobs, junit)",
                      (Path(__file__).resolve().parent / 'run_standalone.py').read_text())


class StandaloneGateTests(unittest.TestCase):
    def test_p7_audit_registrations_are_mandatory(self):
        for name in ('p7_plane_contract', 'p7_json_contract', 'p7_public_sdk_fixture'):
            with self.subTest(name=name):
                self.assertIn(name, REQUIRED)
                with self.assertRaises(ValueError):
                    registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_vc5_inspector_registrations_are_mandatory(self):
        for name in ('test_vc5_inspect', 'test_vc5_inspect_optimized',
                     'test_vc5_inspect_mutations', 'test_vc5_inspect_mutations_optimized'):
            self.assertIn(name, REQUIRED)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_vc5_artifact_scan_registrations_are_mandatory(self):
        for name in ('test_vc5_artifact_scan', 'test_vc5_artifact_scan_optimized',
                     'test_vc5_artifact_scan_mutations', 'test_vc5_artifact_scan_mutations_optimized',
                     'test_vc5_artifact_scan_encoder', 'test_vc5_artifact_scan_encoder_optimized'):
            self.assertIn(name, REQUIRED)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_vc5_synthetic_ledger_registrations_are_mandatory(self):
        for name in ('test_vc5_synthetic_ledger', 'test_vc5_synthetic_ledger_optimized'):
            self.assertIn(name, REQUIRED)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_dialect_capability_proof_registration_is_required(self):
        name = 'dialect_capability_proof'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_public_cpu_wavelet_bounds_are_binding(self):
        name = 'wavelet_cpu_bounds'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_frozen_reference_and_its_negative_controls_are_mandatory(self):
        for missing in ('upstream_immutable', 'upstream_immutable_guardrails'):
            self.assertIn(missing, REQUIRED)
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, missing):
                registered_tests({'tests': [{'name': name} for name in REQUIRED
                                            if name != missing]})

    def test_output_safety_gates_are_mandatory(self):
        for name in ('filmscan3_output_safety', 'filmscan3_output_transaction',
                     'p6_output_cli_integration', 'p6_output_ownership_contract',
                     'p6_output_ownership_optimized', 'filmscan3_cli_4k_ffmpeg_gate'):
            self.assertIn(name, REQUIRED)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_internal_backend_session_gates_are_binding(self):
        for name in ('encoder_backend_selection_contract', 'encoder_backend_session_packets',
                     'encoder_wire_request_normal', 'encoder_wire_request_optimized',
                     'encoder_move_ownership',
                     'encoder_profile_session_matrix', 'overbitrate_hysteresis_sdk_sequence'):
            self.assertIn(name, REQUIRED)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_native_planes_source_domain_gates_are_binding(self):
        # #259: both modes must stay registered, or a GPU-native request answered
        # by BGRA/CPU could be reintroduced without any gate noticing.
        for name in ('encoder_native_planes_normal', 'encoder_native_planes_optimized'):
            self.assertIn(name, REQUIRED)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_windows_evidence_snapshot_gates_are_mandatory(self):
        for name in ('windows_sdk_corpus_contract', 'windows_sdk_snapshot_contract',
                     'windows_sdk_snapshot_optimized'):
            self.assertIn(name, REQUIRED)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_missing_optimized_acceptance_fails(self):
        name = 'optimized_standalone_acceptance'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_rgb444_plane_allocation_failure_is_mandatory(self):
        name = 'rgb444_allocation_failure'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_profile_enter_contract_is_mandatory(self):
        # #46: the shared six-profile calculator is the encoder's only table
        # producer; dropping the registration must not stay green.
        name = 'profile_enter_contract'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_missing_reference_decode_contract_fails(self):
        self.assertIn('reference_decode_contract', REQUIRED)
        with self.assertRaises(ValueError):
            registered_tests({'tests': [{'name': n} for n in REQUIRED
                                       if n != 'reference_decode_contract']})

    def test_each_simd_registration_is_mandatory(self):
        for missing in ('wavelet_simd_exact', 'wavelet_simd_packets'):
            self.assertIn(missing, REQUIRED)
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, missing):
                registered_tests({'tests': [{'name': name} for name in REQUIRED
                                            if name != missing]})

    def test_metal_cache_truth_matches_cmake(self):
        # CMake's variable truth rules also apply to BOOL cache entries.
        values = ('ON', 'TRUE', 'YES', 'Y', '1', '2', '0.0', 'custom',
                  'on', 'true', 'yes', '', '0', 'OFF', 'NO', 'FALSE',
                  'N', 'IGNORE', 'NOTFOUND', 'device-NOTFOUND', 'off',
                  'false', 'device-notfound')
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 'truth.cmake'
            script.write_text('if(HYPERCINE_ENABLE_METAL)\n'
                              'message(STATUS "METAL_ENABLED")\n'
                              'else()\nmessage(STATUS "METAL_DISABLED")\nendif()\n')
            for value in values:
                with self.subTest(value=value):
                    result = subprocess.run(['cmake',
                        '-DHYPERCINE_ENABLE_METAL:BOOL=' + value, '-P', str(script)],
                        check=True, capture_output=True, text=True)
                    enabled = 'METAL_ENABLED' in result.stdout
                    required = required_tests({'HYPERCINE_ENABLE_METAL': value})
                    self.assertEqual('filmscan3_metal_required' in required, enabled)
                    inventory = {'tests': [{'name': name} for name in REQUIRED]}
                    if enabled:
                        with self.assertRaises(ValueError):
                            registered_tests(inventory, required)
                    else:
                        self.assertEqual(registered_tests(inventory, required), REQUIRED)

    def test_every_baseline_registration_is_binding(self):
        for omitted in REQUIRED:
            with self.subTest(omitted=omitted), self.assertRaises(ValueError):
                registered_tests({'tests': [{'name': n} for n in REQUIRED - {omitted}]})

    def test_encoder_capability_and_isa_gates_are_mandatory(self):
        gates = ('encoder_capability_contract', 'filmscan3_geometry_budget',
                 'wavelet_isa_session_policy', 'wavelet_isa_parallel_sessions',
                 'neon_wavelet_bitexact', 'neon_inverse_wavelet_bitexact',
                 'neon_concurrency_contract', 'filmscan3_cg709_neon')
        for missing in gates:
            self.assertIn(missing, REQUIRED)
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, missing):
                registered_tests({'tests': [{'name': name} for name in REQUIRED
                                            if name != missing]})

    def test_backend_capability_matrix_registration_is_required(self):
        name = 'backend_capability_matrix'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_backend_capability_selection_registration_is_required(self):
        name = 'backend_capability_selection'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_backend_capability_refusals_registration_is_required(self):
        name = 'backend_capability_refusals'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_backend_capability_gates_require_exit_zero_and_marker(self):
        # #653: PASS_REGULAR_EXPRESSION alone makes CTest ignore a failing exit
        # code once the marker matches. The registrations must run the wrapper
        # that prints the marker only after exit 0 and a marker hit, and must
        # keep the marker property it checks.
        root = Path(__file__).resolve().parent.parent
        cmake_text = (root / 'CMakeLists.txt').read_text()
        self.assertTrue((root / 'cmake' / 'require_success_marker.cmake').is_file())
        gates = (
            ('backend_capability_matrix', 'test_backend_capability_matrix',
             'CAPABILITY-MATRIX PASS'),
            ('backend_capability_selection', 'test_backend_capability_selection',
             'CAPABILITY-SELECTION PASS'),
            ('backend_capability_refusals', 'test_backend_capability_refusals',
             'CAPABILITY-REFUSALS PASS'),
        )
        for name, target, marker in gates:
            with self.subTest(name=name):
                block = cmake_text.split(f'add_test(NAME {name}', 1)[1]
                block = block.split(f'set_tests_properties({name}', 1)[0]
                self.assertIn('require_success_marker.cmake', block)
                self.assertIn(f'-DTEST_EXECUTABLE=$<TARGET_FILE:{target}>', block)
                self.assertIn(f'-DTEST_MARKER={marker}', block)
                self.assertNotIn(f'COMMAND {target}', block)
                properties = cmake_text.split(f'set_tests_properties({name}', 1)[1]
                properties = properties.split(')', 1)[0]
                self.assertIn(f'PASS_REGULAR_EXPRESSION "{marker}"', properties)

    def test_marker_wrapper_rejects_exit_one_even_with_marker(self):
        # Real negative controls for the wrapper itself. CMake -P is the child so
        # the test stays portable and needs no codec build. A child that exits 1
        # after printing the marker, or exits 0 without the marker, must fail;
        # on failure the marker must be redacted so PASS_REGULAR_EXPRESSION on
        # the outer CTest registration cannot match a failed child.
        cmake = shutil.which('cmake')
        self.assertIsNotNone(cmake, 'cmake is required to verify the marker wrapper')
        root = Path(__file__).resolve().parent.parent
        wrapper = root / 'cmake' / 'require_success_marker.cmake'
        marker = 'CAPABILITY-MATRIX PASS'
        cases = (
            ('success',
             'execute_process(COMMAND "${CMAKE_COMMAND}" -E echo '
             '"CAPABILITY-MATRIX PASS")\n', True),
            ('exit-one-with-marker',
             'execute_process(COMMAND "${CMAKE_COMMAND}" -E echo '
             '"CAPABILITY-MATRIX PASS")\n'
             'message(FATAL_ERROR "forced exit 1")\n', False),
            ('exit-zero-without-marker',
             'execute_process(COMMAND "${CMAKE_COMMAND}" -E echo '
             '"something else")\n', False),
        )
        for label, script, success in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as temp:
                fake = Path(temp) / 'fake_gate.cmake'
                fake.write_text(script, encoding='utf-8')
                result = subprocess.run(
                    [cmake, f'-DTEST_EXECUTABLE={cmake}',
                     f'-DTEST_ARGUMENTS=-P;{fake}', f'-DTEST_MARKER={marker}',
                     '-DTEST_NAME=negative-control', '-P', str(wrapper)],
                    capture_output=True, text=True, timeout=60)
                output = result.stdout + result.stderr
                if success:
                    self.assertEqual(result.returncode, 0, output)
                    # CMake message() writes to stderr; CTest's marker property
                    # matches the combined stdout/stderr output.
                    self.assertIn(marker, output)
                else:
                    self.assertNotEqual(result.returncode, 0, output)
                    self.assertNotIn(marker, output)

    def test_metal_4k_gate_invokes_mandatory_metal_binary(self):
        # Reviewable source guard: otherwise a green FFmpeg 4K decode could be CPU-only.
        cmake = (Path(__file__).resolve().parent.parent / 'CMakeLists.txt').read_text()
        gate = cmake.split('add_test(NAME filmscan3_metal_4k_ffmpeg_gate', 1)[1]
        gate = gate.split('set_tests_properties(filmscan3_metal_4k_ffmpeg_gate', 1)[0]
        self.assertIn('--encoder $<TARGET_FILE:hypercine_encode_filmscan3_metal>', gate)
        self.assertNotIn('--encoder $<TARGET_FILE:hypercine_encode_filmscan3>', gate)
        self.assertIn('HYPERCINE_METAL_AUDIT=1', cmake)

    def test_cuda_session_gate_is_gpu_required_and_inside_cuda_block(self):
        # #259 step 2. The strict standalone inventory deliberately refuses a
        # CUDA-on tree, so this registration cannot be expressed as a REQUIRED
        # entry: it is checked at the source instead. Losing the gate, moving it
        # out of the CUDA block, or making it skippable must fail here.
        cmake = (Path(__file__).resolve().parent.parent / 'CMakeLists.txt').read_text()
        registration = 'add_test(NAME encoder_cuda_session_packets COMMAND test_encoder_cuda_session)'
        self.assertIn(registration, cmake)
        properties = cmake.split('set_tests_properties(encoder_cuda_session_packets', 1)[1]
        properties = properties.split(')', 1)[0]
        self.assertIn('gpu-required', properties)
        self.assertIn('RUN_SERIAL TRUE', properties)
        self.assertNotIn('SKIP_RETURN_CODE', properties)
        # The gate must sit in the CUDA branch, not in the shared standalone block.
        cuda_block = cmake.split('# Issue #259 step 2: the same capability-gated session', 1)
        self.assertEqual(len(cuda_block), 2, 'CUDA session gate lost its CUDA guard')
        self.assertTrue(cuda_block[0].rstrip().endswith('if(HYPERCINE_ENABLE_CUDA)'))
        block = cuda_block[1].split('endif()', 1)[0]
        self.assertIn(registration, block)

    def test_cuda_profile_measurement_is_gpu_required_and_guarded(self):
        cmake = (Path(__file__).resolve().parent.parent / 'CMakeLists.txt').read_text()
        block = cmake.split('# Issue #259 step 2: the same capability-gated session', 1)[1].split('endif()', 1)[0]
        registration = 'add_test(NAME encoder_cuda_profile_matrix COMMAND test_encoder_cuda_profile_matrix)'
        self.assertIn(registration, block)
        properties = block.split('set_tests_properties(encoder_cuda_profile_matrix', 1)[1].split(')', 1)[0]
        self.assertIn('gpu-required', properties)
        self.assertIn('RUN_SERIAL TRUE', properties)
        self.assertNotIn('SKIP_RETURN_CODE', properties)

    def test_metal_enabled_requires_all_existing_metal_gates(self):
        cache = {'HYPERCINE_ENABLE_METAL': 'ON'}
        required = required_tests(cache)
        metal = {'filmscan3_metal_required', 'filmscan3_metal_autonomous_manifest',
                 'filmscan3_metal_sequence_manifest', 'filmscan3_metal_external_decode',
                 'filmscan3_metal_4k_ffmpeg_gate', 'filmscan3_metal_4k_encoder',
                 'filmscan3_metal_multisession', 'filmscan3_metal_geometry_matrix',
                 'encoder_metal_session_packets', 'encoder_metal_profile_matrix'}
        self.assertEqual(required - REQUIRED, metal)
        for omitted in metal:
            with self.subTest(omitted=omitted), self.assertRaises(ValueError):
                registered_tests({'tests': [{'name': n} for n in required - {omitted}]}, required)
        self.assertEqual(required_tests({'HYPERCINE_ENABLE_METAL': 'OFF'}), REQUIRED)

    def test_configured_original_corpora_are_binding(self):
        for key, expected in (
            ('HYPERCINE_REFERENCE_CORPUS_ROOT', {'windows_reference_binaries', 'filmscan3_actual_tier_a'}),
            ('HYPERCINE_FS3_SEQUENCE_ROOT', {'filmscan3_actual_sequence'}),
        ):
            cache = {key: 'corpus'}
            required = required_tests(cache)
            self.assertEqual(required - REQUIRED, expected)
            with self.assertRaises(ValueError):
                registered_tests({'tests': [{'name': n} for n in REQUIRED]}, required)
            cache['HYPERCINE_ENABLE_METAL'] = 'ON'
            metal_required = required_tests(cache)
            for name in expected - {'windows_reference_binaries'}:
                self.assertIn(name.replace('filmscan3_', 'filmscan3_metal_'), metal_required)
        self.assertEqual(required_tests({}), REQUIRED)

    def test_apple_target_must_match_declared_native_architecture(self):
        for architecture in ('', 'x86_64', 'arm64;x86_64', 'arm64e'):
            with self.subTest(architecture=architecture), self.assertRaises(ValueError):
                validate_architecture({'CMAKE_OSX_ARCHITECTURES': architecture}, 'Darwin', 'arm64')
        validate_architecture({'CMAKE_OSX_ARCHITECTURES': 'arm64'}, 'Darwin', 'arm64')
        validate_architecture({}, 'Linux', 'x86_64')
        validate_architecture({}, 'Windows', 'x86_64')

    def test_failed_preflight_removes_stale_pass_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            build = Path(directory)
            names = ('standalone-gate.json', 'standalone-results.xml', 'registered-tests.json')
            for name in names:
                (build / name).write_text('stale PASS')
            (build / 'diagnostic.log').write_text('retain diagnostics')
            with patch('sys.argv', ['run_standalone.py', '--build-dir', str(build),
                                    '--system', 'Darwin', '--machine', 'arm64']), \
                 patch.object(runner.platform, 'system', return_value='Linux'), \
                 self.assertRaises(ValueError):
                main()
            self.assertTrue(all(not (build / name).exists() for name in names))
            self.assertTrue((build / 'diagnostic.log').exists())
            invalidate_results(build)  # Also safe before any results exist.

    def test_windows_qualification_contracts_are_required(self):
        for name in ('qualification_report_contract', 'cuda_output_dir_platform_contract',
                     'windows_reference_process_contract'):
            self.assertIn(name, REQUIRED)
            with self.assertRaises(ValueError):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_unit_only_inventory_fails(self):
        with self.assertRaises(ValueError):
            registered_tests({'tests': [{'name': 'standalone_color'}]})

    def test_missing_external_decode_fails(self):
        with self.assertRaises(ValueError):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != 'standalone_external_decode']})

    def test_missing_gop2_integrity_fails(self):
        self.assertIn('gop2_reference_inventory_integrity', REQUIRED)
        with self.assertRaises(ValueError):
            registered_tests({'tests': [{'name': n} for n in REQUIRED
                                       if n != 'gop2_reference_inventory_integrity']})

    def test_missing_gop2_stage_contract_fails(self):
        self.assertIn('gop2_original_stage_contract', REQUIRED)
        with self.assertRaises(ValueError):
            registered_tests({'tests': [{'name': n} for n in REQUIRED
                                       if n != 'gop2_original_stage_contract']})
    def test_rgb444_probe_is_mandatory(self):
        # A green full suite must never silently omit the structural RGB444 gate.
        name = 'rgb444_packet_probe'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_rgb444_p12_quality_registrations_are_mandatory(self):
        # #37: losing the measured p12 table would let the encoder fall back to
        # the p10 YUV quantizers without any failing test.
        for name in ('rgb444_p12_quality_table', 'rgb444_p12_quality_pin'):
            self.assertIn(name, REQUIRED)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_rgb444_p12_reference_registration_is_mandatory(self):
        # #17 S2: losing the synthetic reference would let the pinned hashes,
        # geometry and G/R/B source mapping vanish from the standalone gate.
        name = 'rgb444_p12_reference'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_rgba4444_identity_registration_is_mandatory(self):
        # #18: losing the identity gate would let a three-plane packet be
        # labelled RGBA_4444 from the tag alone, with the decoder's downgrade
        # asserted nowhere.
        name = 'rgba4444_family_identity'
        self.assertIn(name, REQUIRED)
        with self.assertRaisesRegex(ValueError, name):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_descale_contract_registrations_are_mandatory(self):
        # #144: the oracle grades a later C++ unit, and the mutation harness
        # is what shows its rules are load-bearing instead of compared with a
        # same-author alternative. Losing either registration would restore
        # exactly the gap slice 1 exists to close.
        for name in ('spatial_descale_contract', 'spatial_descale_contract_optimized',
                     'spatial_descale_contract_mutations',
                     'spatial_descale_contract_mutations_optimized'):
            with self.subTest(name=name):
                self.assertIn(name, REQUIRED)
                with self.assertRaisesRegex(ValueError, name):
                    registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_both_geometry_checks_must_be_registered(self):
        for name in ('extreme_geometry_c0_arithmetic', 'extreme_geometry_c0_report'):
            self.assertIn(name, REQUIRED)
            with self.subTest(name=name), self.assertRaises(ValueError):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_real_report_artifact_registration_is_mandatory(self):
        name = 'windows_reference_report_artifact'
        self.assertIn(name, REQUIRED)
        with self.assertRaises(ValueError):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_public_report_provenance_registration_is_mandatory(self):
        name = 'windows_reference_report_provenance'
        self.assertIn(name, REQUIRED)
        with self.assertRaises(ValueError):
            registered_tests({'tests': [{'name': n} for n in REQUIRED if n != name]})

    def test_complete_inventory(self):
        self.assertEqual(registered_tests({'tests': [{'name': n} for n in REQUIRED]}), REQUIRED)

    def test_rg48_contract_registrations_are_mandatory(self):
        for missing in ('rgb444_frame_storage', 'rgb444_frame_rejection',
                        'rgb444_rg48_import', 'rgb444_rg48_rejection',
                        'rgb444_rg48_replay_contract',
                        'rgb444_rg48_allocation_failure'):
            self.assertIn(missing, REQUIRED)
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != missing]})

    def test_merged_scalar_and_gop2_inventory_is_mandatory(self):
        # A merge that drops either lane must fail even if its other tests pass.
        merged = {'gop2_original_stage_contract', 'gop2_reference_inventory_integrity',
                  'scalar_inverse_arithmetic', 'scalar_inverse_rejection',
                  'scalar_inverse_vectors', 'scalar_inverse_replay_contract'}
        merged |= {'scalar_inverse_graph_workers_' + str(w) for w in (1, 2, 4, 16)}
        self.assertTrue(merged <= REQUIRED)
        for missing in sorted(merged):
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, missing):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != missing]})

    def test_each_shared_contract_registration_is_mandatory(self):
        # These contracts are registered through hypercine_register_sdk_free_contracts()
        # or the merged P4 geometry block; dropping any single registration must
        # fail the gate, not shrink it back to the old green inventory.
        for missing in ('test_reference_release_inventory', 'test_compare_sdk_oracle',
                        'test_compare_sdk_oracle_optimized',
                        'test_generation_control', 'test_generation_control_optimized',
                        'test_rca159_witness_contract',
                        'filmscan3_geometry_reference_p10'):
            self.assertIn(missing, REQUIRED)
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                registered_tests({'tests': [{'name': n} for n in REQUIRED if n != missing]})

    def check_xml(self, xml, names, expect_error):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'result.xml'
            path.write_text(xml)
            if expect_error:
                with self.assertRaises(ValueError):
                    completed_tests(path, names)
            else:
                self.assertEqual(completed_tests(path, names), len(names))

    def test_skipped_disabled_failed_or_missing_results_fail(self):
        for body in ('<skipped/>', '<failure/>', '<error/>'):
            self.check_xml('<testsuite><testcase name="decode" status="run">'+body+'</testcase></testsuite>', {'decode'}, True)
        self.check_xml('<testsuite><testcase name="decode" status="notrun"/></testsuite>', {'decode'}, True)
        self.check_xml('<testsuite/>', {'decode'}, True)
        self.check_xml('<testsuite><testcase name="decode" status="run"/><testcase name="decode" status="run"/></testsuite>', {'decode'}, True)

    def test_windows_autocrlf_preserves_pinned_reference_bytes(self):
        root = Path(__file__).resolve().parents[1]
        provenance = json.loads((root/'tests/reference_corpus/import_provenance.json').read_text())
        # load_manifest verifies these two imported manifests and the generator.
        # The schema has since evolved for the quality exporter (PR #27).
        manifests = {'tests/reference_corpus/manifest.json',
                     'tests/reference_corpus/phase3a_1080p_120_manifest.json'}
        files = [f for f in provenance['files'] if f['path'] in manifests]
        self.assertEqual({f['path'] for f in files}, manifests)
        files += [provenance['portable_generator']]
        with tempfile.TemporaryDirectory() as directory:
            prefix = Path(directory).as_posix() + '/'
            subprocess.run(['git', '-c', 'core.autocrlf=true', 'checkout-index',
                            '--prefix=' + prefix, '--'] + [f['path'] for f in files],
                           cwd=root, check=True)
            for record in files:
                data = (Path(directory)/record['path']).read_bytes()
                self.assertEqual(hashlib.sha256(data).hexdigest(), record['sha256'], record['path'])

    def test_completed_pass(self):
        self.check_xml('<testsuite><testcase name="decode" status="run"/></testsuite>', {'decode'}, False)


if __name__ == '__main__':
    unittest.main()
