# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
"""Scanner backward mutations never modify the live source or worktree."""
import ast
from collections import Counter
import importlib.util
from pathlib import Path
import re
import types
import unittest

path = Path(__file__).with_name('test_vc5_artifact_scan.py')
spec = importlib.util.spec_from_file_location('contract', path)
t = importlib.util.module_from_spec(spec)
spec.loader.exec_module(t)

MUTATIONS = [
    ('regular_file',
     "require(stat.S_ISREG(info.st_mode), 'NONREGULAR_ENTRY')",
     'pass', 'test_nonregular_and_symlink_entries_refused'),
    ('root_directory',
     "require(stat.S_ISDIR(root_info.st_mode), 'ROOT_UNAVAILABLE')",
     'pass', 'test_root_unavailable_refused'),
    ('empty_tree', "require(names, 'EMPTY_TREE')",
     'pass', 'test_empty_tree_is_blocked'),
    ('artifact_budget', "require(len(names) <= MAX_ARTIFACTS, 'ARTIFACT_BUDGET')",
     'pass', 'test_scan_budgets_refuse_before_read'),
    ('eager_enumeration',
     "        with contextlib.closing(os.scandir(root)) as iterator:\n"
     "            names = []\n"
     "            for entry in iterator:\n"
     "                names.append(entry.name)\n"
     "                require(len(names) <= MAX_ARTIFACTS, 'ARTIFACT_BUDGET')",
     "        names = os.listdir(root)\n"
     "        require(len(names) <= MAX_ARTIFACTS, 'ARTIFACT_BUDGET')",
     'test_bounded_enumeration_stops_at_sentinel'),
    ('path_budget', "require(len(os.fsencode(path)) <= MAX_PATH_BYTES, 'PATH_BUDGET')",
     'pass', 'test_scan_budgets_refuse_before_read'),
    ('symlink', "require(not stat.S_ISLNK(entry_info.st_mode), 'SYMLINK_ENTRY')",
     'pass', 'test_nonregular_and_symlink_entries_refused'),
    ('input_budget', "require(info.st_size <= MAX_FILE_BYTES, 'INPUT_BUDGET')",
     'pass', 'test_scan_budgets_refuse_before_read'),
    ('total_budget', "require(total + info.st_size <= MAX_TOTAL_BYTES, 'TOTAL_BUDGET')",
     'pass', 'test_scan_budgets_refuse_before_read'),
    ('input_changed', "require(len(data) == info.st_size, 'INPUT_CHANGED')",
     'pass', 'test_input_changed_refused'),
    ('output_budget',
     "require(len(json.dumps(report, sort_keys=True, separators=(',', ':'))) <= MAX_REPORT,\n"
     "            'OUTPUT_BUDGET')",
     'pass', 'test_report_is_private_and_bounded'),
    ('priority',
     "        verdict = next((x for x in PRIORITY\n"
     "                        if any(row['verdict'] == x for row in rows)), None)",
     "        verdict = rows[0]['verdict']",
     'test_verdict_priority_and_exit_code'),
    ('empty_reason',
     "        verdict, reason = 'BLOCKED', 'EMPTY_SCAN'",
     "        verdict, reason = 'BLOCKED', 'NO_QUALIFIED_EVIDENCE'",
     'test_empty_scan_is_blocked_not_pass'),
    ('no_pass',
     "            verdict, reason = 'BLOCKED', 'NO_QUALIFIED_EVIDENCE'",
     "            verdict, reason = 'PASS', 'REASON_PASS'",
     'test_verdict_priority_and_exit_code'),
    ('reason_precedence',
     "            reason = next(row['reason']\n"
     "                          for row in sorted(rows, key=lambda row: row['ordinal'])\n"
     "                          if row['verdict'] == verdict)",
     "            reason = rows[0]['reason']",
     'test_verdict_priority_and_exit_code'),
    ('exit_mapping', "'UNQUALIFIED': 3", "'UNQUALIFIED': 2",
     'test_verdict_priority_and_exit_code'),
    ('duplicate_context_hook', 'object_pairs_hook=vc5_inspect.unique_object',
     'object_pairs_hook=None', 'test_duplicate_scan_context_keys_are_refused'),
]


def mutation_span(source, before):
    """Resolve one unique target substring; ambiguity and absence are errors."""
    if not before:
        raise ValueError('empty mutation target')
    matches = [match.start() for match in re.finditer(re.escape(before), source)]
    if len(matches) != 1:
        raise ValueError('mutation target must identify exactly one source site')
    return matches[0], matches[0] + len(before)


def mutate(source, before, after):
    start, end = mutation_span(source, before)
    return source[:start] + after + source[end:]


def refusal_sites(source):
    """Identify individual literal require(...) sites by their AST spans."""
    tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))

    def offset(line, byte_column):
        # AST columns count UTF-8 bytes; mutation offsets count characters.
        prefix = lines[line - 1].encode('utf-8')[:byte_column].decode('utf-8')
        return offsets[line - 1] + len(prefix)

    sites = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
            continue
        call = node.value
        if not isinstance(call.func, ast.Name) or call.func.id != 'require':
            continue
        code = call.args[1] if len(call.args) == 2 else None
        if not isinstance(code, ast.Constant) or not isinstance(code.value, str):
            raise ValueError('refusal site needs a literal code')
        span = (offset(node.lineno, node.col_offset),
                offset(node.end_lineno, node.end_col_offset))
        sites[span] = (node.lineno, node.col_offset, node.end_lineno,
                       node.end_col_offset, code.value)
    return sites


def semantic_spans(source, mutations):
    spans = []
    for name, before, after, _ in mutations:
        if after.strip() == 'pass':
            continue
        start, end = mutation_span(source, before)
        spans.append((start, end, name))
    if len({(start, end) for start, end, _ in spans}) != len(spans):
        raise ValueError('semantic mutation targets must be distinct')
    return spans


def validate_registry(source, mutations):
    if len({name for name, _, _, _ in mutations}) != len(mutations):
        raise ValueError('mutation names must be unique')
    sites = refusal_sites(source)
    registered = Counter()
    for _, before, after, _ in mutations:
        start, end = mutation_span(source, before)
        span = (start + len(before) - len(before.lstrip()),
                end - len(before) + len(before.rstrip()))
        if span in sites and after.strip() == 'pass':
            registered[sites[span]] += 1
    if registered != Counter(sites.values()):
        raise ValueError('each refusal source site must be registered exactly once')
    semantic_spans(source, mutations)


class ControlResult(unittest.TestResult):
    """Distinguish a control's assertion from an assertion raised by a mutant."""
    def __init__(self):
        super().__init__()
        self.unexpected_assertions = 0

    def record_assertion(self, err):
        trace = err[2]
        while trace is not None and trace.tb_next is not None:
            trace = trace.tb_next
        allowed = {path.resolve(), Path(unittest.case.__file__).resolve()}
        if trace is None or Path(trace.tb_frame.f_code.co_filename).resolve() not in allowed:
            self.unexpected_assertions += 1

    def addFailure(self, test, err):
        self.record_assertion(err)
        super().addFailure(test, err)

    def addSubTest(self, test, subtest, err):
        if err is not None and issubclass(err[0], test.failureException):
            self.record_assertion(err)
        super().addSubTest(test, subtest, err)


def run_control(module, name):
    original = t.s
    try:
        t.s = module
        result = ControlResult()
        t.ArtifactScanTests(name).run(result)
        return result
    finally:
        t.s = original


def require_caught(result, name):
    counts = (f'tests={result.testsRun} assertions={len(result.failures)} '
              f'errors={len(result.errors)} skips={len(result.skipped)} '
              f'unexpected_assertions={result.unexpected_assertions}')
    if (result.testsRun != 1 or result.errors or result.skipped or result.expectedFailures
            or result.unexpectedSuccesses or result.unexpected_assertions):
        raise AssertionError(name + ': invalid mutation evidence; ' + counts)
    if not result.failures:
        raise AssertionError(name + ' survived; ' + counts)


class MutationTests(unittest.TestCase):

    def test_every_scanner_check_is_registered(self):
        validate_registry(t.TOOL.read_text(), MUTATIONS)

    def test_registry_rejects_duplicate_and_missing_same_code_site(self):
        outer = next(item for item in MUTATIONS if item[0] == 'root_directory')
        duplicate = [(name, outer[1], outer[2], test) if name == 'artifact_budget'
                     else (name, before, after, test)
                     for name, before, after, test in MUTATIONS]
        with self.assertRaisesRegex(ValueError, 'each refusal source site'):
            validate_registry(t.TOOL.read_text(), duplicate)

    def test_registry_rejects_new_unregistered_site(self):
        source = t.TOOL.read_text() + "\nrequire(True, 'UNREGISTERED_CONTROL')\n"
        with self.assertRaisesRegex(ValueError, 'each refusal source site'):
            validate_registry(source, MUTATIONS)

    def test_ambiguous_and_missing_targets_are_rejected(self):
        source = t.TOOL.read_text()
        with self.assertRaisesRegex(ValueError, 'exactly one source site'):
            mutate(source, 'require(', 'pass')
        with self.assertRaisesRegex(ValueError, 'exactly one source site'):
            mutate(source, "require(NO_SUCH_CONDITION, 'NONE')", 'pass')

    def test_semantic_targets_must_be_distinct(self):
        outer = next(item for item in MUTATIONS if item[0] == 'priority')
        duplicate = [(name, outer[1], outer[2], test) if name == 'empty_reason'
                     else (name, before, after, test)
                     for name, before, after, test in MUTATIONS]
        with self.assertRaisesRegex(ValueError, 'semantic mutation targets must be distinct'):
            validate_registry(t.TOOL.read_text(), duplicate)

    def test_result_rejects_crashes_empty_skips_and_survivors(self):
        class Probe(unittest.TestCase):
            def causal(self):
                self.assertEqual('expected', 'changed')

            def crash(self):
                raise RuntimeError('accidental control crash')

            def skip(self):
                self.skipTest('not executed')

            def survive(self):
                pass

            def mixed(self):
                with self.subTest():
                    self.assertEqual('expected', 'changed')
                raise RuntimeError('crash after assertion')

            def mutant_assertion(self):
                exec(compile("raise AssertionError('mutant crashed')",
                             '<in-memory-mutant>', 'exec'), {})

        caught = ControlResult()
        Probe('causal').run(caught)
        require_caught(caught, 'causal')
        for name in ('crash', 'skip', 'survive', 'mixed', 'mutant_assertion'):
            with self.subTest(result=name):
                result = ControlResult()
                Probe(name).run(result)
                with self.assertRaises(AssertionError):
                    require_caught(result, name)
        empty = ControlResult()
        unittest.TestSuite().run(empty)
        with self.assertRaisesRegex(AssertionError, 'tests=0'):
            require_caught(empty, 'empty')

    @staticmethod
    def module(source):
        module = types.ModuleType('mutant')
        module.__file__ = str(t.TOOL)
        exec(compile(source, '<in-memory-mutant>', 'exec'), module.__dict__)
        return module

    def assert_baselines(self, module):
        for test in sorted({test for _, _, _, test in MUTATIONS}):
            result = run_control(module, test)
            self.assertEqual(result.testsRun, 1, test)
            self.assertFalse(result.failures or result.errors or result.skipped
                             or result.expectedFailures or result.unexpectedSuccesses, test)

    def test_backward_mutations(self):
        original = t.s
        source = t.TOOL.read_text()
        validate_registry(source, MUTATIONS)
        available = t.symlinks_available()
        self.assert_baselines(original)
        for name, before, after, test in MUTATIONS:
            with self.subTest(mutation=name):
                if name in ('symlink', 'root_directory') and not available:
                    self.skipTest('this host does not create symlinks without elevation')
                module = self.module(mutate(source, before, after))
                result = run_control(module, test)
                require_caught(result, name)
                print(f'CAUGHT {name} assertions={len(result.failures)} errors={len(result.errors)}')
        self.assertIs(t.s, original)
        self.assertEqual(t.TOOL.read_text(), source)
        self.assert_baselines(original)


if __name__ == '__main__':
    unittest.main()
