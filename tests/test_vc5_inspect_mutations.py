# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
"""Backward mutations never modify the live source/worktree."""
import ast
from collections import Counter
import importlib.util
import json
from pathlib import Path
import re
import types
import unittest

path = Path(__file__).with_name('test_vc5_inspect.py')
spec = importlib.util.spec_from_file_location('contract', path)
t = importlib.util.module_from_spec(spec)
spec.loader.exec_module(t)

MUTATIONS = [
 ('blanket_failure', "        syntax = {'dialect': dialect, 'status': status, 'reason': reason, 'segments': 0, 'chunks': 0, 'prescale': None}", "        syntax = {'dialect': dialect, 'status': 'FAIL', 'reason': reason, 'segments': 0, 'chunks': 0, 'prescale': None}", 'test_refusal_classification'),
 ('default_argparse_echo', 'SafeArgumentParser(prog=', 'argparse.ArgumentParser(prog=', 'test_sanitized_parser_in_process'),
 ('lost_known_dialect', "'dialect': dialect", "'dialect': 'unknown'", 'test_known_dialect_failure'),
 ('bounded_read', 'stream.read(limit + 1)', 'stream.read()', 'test_bounded_read_request'),
 ('image_format', "require(tag != 84 or 1 <= value <= 4, 'IMAGE_FORMAT_RANGE')", 'pass', 'test_header_legality'),
 ('reference_state', "if d['state'] != 'completed':", 'if False:', 'test_reference_missing'),
 ('qualification', "elif not d['qualified']:", 'elif False:', 'test_warning_error_success_false_pass'),
 ('regular_file', "require(stat.S_ISREG(os.fstat(fd).st_mode), 'REGULAR_FILE_REQUIRED')", 'pass', 'test_nonregular_descriptor_rejected_before_read'),
 ('late_file_check',
  "        require(stat.S_ISREG(os.fstat(fd).st_mode), 'REGULAR_FILE_REQUIRED')\n        with os.fdopen(fd, 'rb', closefd=False) as stream:",
  "        with os.fdopen(fd, 'rb', closefd=False) as stream:\n            require(stat.S_ISREG(os.fstat(fd).st_mode), 'REGULAR_FILE_REQUIRED')",
  'test_nonregular_descriptor_rejected_before_read'),
 ('descriptor_close', '        os.close(fd)', '        pass', 'test_descriptor_lifetime'),
 ('descriptor_ownership', "os.fdopen(fd, 'rb', closefd=False)", "os.fdopen(fd, 'rb')", 'test_descriptor_lifetime'),
 ('directory_admission', "        require(not os.path.isdir(path), 'REGULAR_FILE_REQUIRED')", '        pass', 'test_directory_admission_is_portable'),
 ('directory_trailing_separator', 'except (PermissionError, FileNotFoundError):', 'except PermissionError:', 'test_directory_admission_is_portable'),

 ('framing', "if data[:4] != b'VC-5':", 'if False:', 'test_framing'),
 ('truncation', "require(len(data) % 4 == 0, 'TRUNCATED_SEGMENT')", 'pass', 'test_framing'),
 ('required', "    require(REQUIRED <= fields.keys(), 'MISSING_HEADER')", '    pass', 'test_header_completeness'),
 ('body', "require(chunks > 0, 'MISSING_BODY')", 'pass', 'test_header_completeness'),
 ('header_tags', "require(tag in BASE or (3 in parts and tag in IMAGE), 'HEADER_TAG')", 'pass', 'test_header_legality'),
 ('duplicate', "require(tag not in fields, 'DUPLICATE_HEADER')", 'pass', 'test_header_legality'),
 ('positive', "require(tag not in POSITIVE or value > 0, 'HEADER_RANGE')", 'pass', 'test_header_legality'),
 ('precision', "require(tag not in (101, 102, 35) or value <= 16, 'PRECISION_RANGE')", 'pass', 'test_header_legality'),
 ('channel', "require(tag != 12 or value <= 4, 'CHANNEL_RANGE')", 'pass', 'test_header_legality'),
 ('channel_state', "require(tag != 62 or (12 in fields and value < fields[12]), 'CHANNEL_STATE')", 'pass', 'test_state_bounds'),
 ('subband_state', "require(tag != 48 or (14 in fields and value < fields[14]), 'SUBBAND_STATE')", 'pass', 'test_state_bounds'),
 ('bounds', "require(end <= len(data), 'CHUNK_BOUNDS')", 'pass', 'test_chunk_bounds'),
 ('reserved', "require(tag >> 8 == 0x60, 'RESERVED_LARGE_CHUNK')", 'pass', 'test_chunk_bounds'),
 ('body_state', "require(header, 'BODY_TAG_UNSUPPORTED')", 'pass', 'test_chunk_bounds'),
 ('pattern_context', 'tag in IMAGE', '(tag in IMAGE and tag != 106)', 'test_pattern_width_context'),
 ('prescale', '(14, 12, 10)', '(0, 4, 8)', 'test_prescale_dual_unresolved'),
 ('dialect', "if mismatch and syntax['status'] != 'FAIL':", 'if False:', 'test_legacy_claim'),
 ('legacy_prefix', "if data[:4] == bytes.fromhex('00010009'):", 'if False:', 'test_legacy_unaligned_and_embedded_vc5'),
 ('legacy_verdict', "row('vc5_acceptance', 'NOT_APPLICABLE', 'LEGACY_DIALECT_NO_VC5_CLAIM')", "row('vc5_acceptance', 'PASS', 'LEGACY_DIALECT_NO_VC5_CLAIM')", 'test_legacy_unaligned_and_embedded_vc5'),
 ('optional_tag_fold', 'tag = tag if tag < 32768 else 65536 - tag', 'tag = tag', 'test_signed_required_tag_folding_documented'),
 ('parts', 'if missing:', 'if False:', 'test_missing_enabled_parts'),
 ('materials', "if not d['materials_available'] or not d['inventory_complete']:", 'if False:', 'test_reference_missing'),
 ('warnings', "d['warnings'] or d['errors']", "False or d['errors']", 'test_warning_error_success_false_pass'),
 ('errors', "d['warnings'] or d['errors']", "d['warnings'] or False", 'test_warning_error_success_false_pass'),
 ('exit', "or d['exit_code'] != 0", 'or False', 'test_warning_error_success_false_pass'),
 ('pixels', "elif not d['pixels_equal']:", 'elif False:', 'test_warning_error_success_false_pass'),
 ('input_budget', "require(type(data) is bytes and len(data) <= MAX_BYTES, 'INPUT_BUDGET')", 'pass', 'test_budgets'),
 ('segment_budget', "require(segments <= MAX_SEGMENTS, 'SEGMENT_BUDGET')", 'pass', 'test_budgets'),
 ('output_budget', "require(len(json.dumps(report)) <= MAX_OUTPUT, 'OUTPUT_BUDGET')", 'pass', 'test_budgets'),
 ('boolean', 'type(value) is int', 'isinstance(value, int)', 'test_strict_context_types'),
 ('coverage_false_pass', "row('coverage', 'UNQUALIFIED'", "row('coverage', 'PASS'", 'test_coverage_and_claims'),

 # The removals below complete the set: every require(...) site in the inspector
 # has a mutation that deletes it, including both MISSING_HEADER and both
 # INPUT_BUDGET sites. test_every_inspector_check_is_registered enforces that.
 ('context_fields', "require(type(c) is dict and set(c) == {'claim', 'acceptance_claim', 'parts', 'build_parts', 'runtime_parts', 'source', 'decoder'}, 'CONTEXT_FIELDS')", 'pass', 'test_strict_context_contract'),
 ('claim', "require(c['claim'] in ('vc5', 'legacy-cfhd', 'identify'), 'CLAIM')", 'pass', 'test_strict_context_contract'),
 ('acceptance_claim', "require(c['acceptance_claim'] in ('encoder', 'decoder'), 'ACCEPTANCE_CLAIM')", 'pass', 'test_strict_context_contract'),
 ('parts_contract', "require(type(v) is list and len(v) <= len(PARTS) and all(integer(x, 1, 10) and x in PARTS for x in v) and len(set(v)) == len(v), 'PARTS')", 'pass', 'test_strict_context_types'),
 ('part1_required', "require(1 in c['parts'], 'PART1_REQUIRED')", 'pass', 'test_strict_context_types'),
 ('source_fields', "require(type(s) is dict and set(s) == {'commit', 'tree', 'dirty', 'build_sha256', 'executable_sha256'}, 'SOURCE_FIELDS')", 'pass', 'test_source_field_set_is_exact'),
 ('source_identity', "require(identity(s['commit'], 40) and identity(s['tree'], 40) and type(s['dirty']) is bool and identity(s['build_sha256'], 64) and identity(s['executable_sha256'], 64), 'SOURCE_IDENTITY')", 'pass', 'test_strict_context_contract'),
 ('decoder_fields', "require(type(d) is dict and set(d) == {'state', 'qualified', 'executable_sha256', 'version_id', 'configuration_sha256', 'warnings', 'errors', 'exit_code', 'pixel_format', 'output_sha256', 'materials_available', 'inventory_complete', 'pixels_equal'}, 'DECODER_FIELDS')", 'pass', 'test_strict_context_contract'),
 ('decoder_state', "require(d['state'] in ('not_run', 'completed', 'unavailable') and type(d['qualified']) is bool, 'DECODER_STATE')", 'pass', 'test_strict_context_types'),
 ('decoder_boolean', "require(type(d[k]) is bool, 'DECODER_BOOLEAN')", 'pass', 'test_strict_context_contract'),
 ('decoder_counts', "require(integer(d['warnings'], 0, 1000000) and integer(d['errors'], 0, 1000000), 'DECODER_COUNTS')", 'pass', 'test_strict_context_types'),
 ('decoder_exit', "require(d['exit_code'] is None or integer(d['exit_code'], -255, 255), 'DECODER_EXIT')", 'pass', 'test_strict_context_types'),
 ('pixel_format', "require(d['pixel_format'] in ('unknown', 'rg48', 'b64a', 'byr4', 'nv12', 'yuv422p10le'), 'PIXEL_FORMAT')", 'pass', 'test_strict_context_types'),
 ('decoder_identity', "require(d[k] is None or identity(d[k], 64), 'DECODER_IDENTITY')", 'pass', 'test_strict_context_types'),
 ('decoder_version', "require(d['version_id'] is None or (isinstance(d['version_id'], str) and re.fullmatch('[A-Za-z0-9_.-]{1,64}', d['version_id']) is not None), 'DECODER_VERSION')", 'pass', 'test_strict_context_contract'),
 ('completed_identity', "require(d['exit_code'] is not None and all(d[k] is not None for k in ('executable_sha256', 'configuration_sha256', 'output_sha256', 'version_id')) and d['pixel_format'] != 'unknown', 'COMPLETED_IDENTITY')", 'pass', 'test_strict_context_contract'),
 ('empty_input', "require(len(data) >= 4, 'TRUNCATED_FRAMING')", 'pass', 'test_framing'),
 ('header_before_chunks', "                require(REQUIRED <= fields.keys(), 'MISSING_HEADER')", '                pass', 'test_header_checked_before_chunk_structure'),
 ('read_budget', "require(len(content) <= limit, 'INPUT_BUDGET')", 'pass', 'test_nonregular_and_bounded_file'),
 ('duplicate_json_key', "require(k not in result, 'DUPLICATE_JSON_KEY')", 'pass', 'test_duplicate_context_key'),

 # Report re-derivation receipt checks and their strict JSON type comparison.
 ('report_object', "require(type(document) is dict, 'REPORT_OBJECT')", 'pass', 'test_report_rederivation_refuses_doctored_claims'),
 ('report_budget', "require(len(encoded) <= MAX_OUTPUT, 'REPORT_BUDGET')", 'pass', 'test_report_rederivation_refuses_doctored_claims'),
 ('report_rederivation', "require(encoded == canonical_json(evidence(data, context)), 'REPORT_REDERIVATION_MISMATCH')", 'pass', 'test_report_rederivation_refuses_doctored_claims'),
 ('report_serialization', "raise Refusal('REPORT_BUDGET') from None", 'pass', 'test_report_serialization_failure_is_a_budget_refusal'),
 ('report_json', "raise Refusal('REPORT_JSON') from None", 'pass', 'test_report_json_refusals_in_process'),
 ('cli_arguments', "require(args.input is not None and args.context is not None, 'CLI_ARGUMENTS')", 'pass', 'test_cli_arguments_refused_before_file_access'),

 # The two direct raise sites are checks too: the registry scans both, and a
 # silently accepted invalid argument must not exit 2 through a later file error.
 ('unknown_framing', "raise Refusal('UNKNOWN_FRAMING')", 'pass', 'test_framing'),
 ('argument_error', "raise Refusal('CLI_ARGUMENTS')", 'pass', 'test_cli_arguments_refused_with_existing_files'),

 # Evidence classification and CLI contract. The registry above covers refusal
 # sites; these checks are not refusals, and the CLI exit mapping is only
 # observable in process because a mutant is never written to the tool file.
 ('unknown_dialect', " and syntax['dialect'] != 'unknown'", '', 'test_unknown_dialect_is_not_a_claim_failure'),
 ('mismatch_after_failure', "if mismatch and syntax['status'] != 'FAIL':", 'if mismatch:', 'test_claim_mismatch_keeps_demonstrated_reason'),
 ('legacy_refusal_dialect', "else 'legacy-cfhd' if data[:4] == bytes.fromhex('00010009') else 'unknown'", "else 'unknown'", 'test_legacy_dialect_named_on_refusal_path'),
 ('ledger_edition', "'edition': EDITIONS[p]", "'edition': '2017'", 'test_edition_ledger_matches_inventory'),
 ('acceptance_class', "'VC5_BITSTREAM_CONFORMANCE' if context['acceptance_claim'] == 'encoder' else 'VC5_DECODER_CONFORMANCE'", "'VC5_DECODER_CONFORMANCE'", 'test_acceptance_class_names_claim'),
 ('coverage_reason', "'reason': 'PARTIAL_SYNTAX_ONLY' if p in (1, 3) else 'NOT_IMPLEMENTED'", "'reason': 'NOT_IMPLEMENTED'", 'test_coverage_reason_distinguishes_implemented_parts'),
 ('exit_fail', "return 1 if report['verdict'] == 'FAIL' else", "return 1 if report['verdict'] == 'BLOCKED' else", 'test_exit_code_matches_verdict'),
 ('exit_blocked', "else 2 if report['verdict'] == 'BLOCKED' else 3", "else 2 if report['verdict'] == 'FAIL' else 3", 'test_exit_code_matches_verdict'),
 ('refusal_verdict', '"error":"INSPECTION_REFUSED","verdict":"BLOCKED"', '"error":"INSPECTION_REFUSED","verdict":"PASS"', 'test_refusal_report_verdict_is_blocked'),
 ('recursion', "except (OSError, ValueError, TypeError, RecursionError):", "except (OSError, ValueError, TypeError):", 'test_deeply_nested_context_is_refused'),

 # Restoring the old Python-equality comparison must make the type-strict
 # re-derivation controls red; it rewrites the comparison instead of removing it.
 ('report_python_equality', "require(encoded == canonical_json(evidence(data, context)), 'REPORT_REDERIVATION_MISMATCH')", "require(document == evidence(data, context), 'REPORT_REDERIVATION_MISMATCH')", 'test_report_rederivation_rejects_nested_type_substitutions'),
]


def mutation_span(source, before):
    """Resolve one exact target; indentation selects a complete source line."""
    if not before:
        raise ValueError('empty mutation target')
    matches = []
    offset = 0
    for line in source.splitlines(keepends=True):
        if line.rstrip('\r\n') == before:
            matches.append(offset)
        offset += len(line)
    if not matches:
        matches = [match.start() for match in re.finditer(re.escape(before), source)]
    if len(matches) != 1:
        raise ValueError('mutation target must identify exactly one source site')
    return matches[0], matches[0] + len(before)


def mutate(source, before, after):
    start, end = mutation_span(source, before)
    return source[:start] + after + source[end:]


def refusal_sites(source):
    """Identify individual literal refusal statements by their AST spans."""
    tree = ast.parse(source)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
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
        call = node.value if isinstance(node, ast.Expr) else node.exc if isinstance(node, ast.Raise) else None
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
            continue
        if isinstance(node, ast.Expr) and call.func.id == 'require':
            code = call.args[1] if len(call.args) == 2 else None
            kind = 'require'
        elif isinstance(node, ast.Raise) and call.func.id == 'Refusal':
            parent = parents.get(node)
            while parent is not None and not isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
                parent = parents.get(parent)
            if parent is not None and parent.name == 'require':
                continue  # The shared helper forwards its caller's literal code.
            code = call.args[0] if len(call.args) == 1 else None
            kind = 'raise'
        else:
            continue
        if not isinstance(code, ast.Constant) or not isinstance(code.value, str):
            raise ValueError('refusal site needs a literal code')
        span = (offset(node.lineno, node.col_offset), offset(node.end_lineno, node.end_col_offset))
        sites[span] = (node.lineno, node.col_offset, node.end_lineno, node.end_col_offset, kind, code.value)
    return sites


def validate_registry(source, mutations):
    if len({name for name, _, _, _ in mutations}) != len(mutations):
        raise ValueError('mutation names must be unique')
    sites = refusal_sites(source)
    registered = Counter()
    for _, before, after, _ in mutations:
        start, end = mutation_span(source, before)
        span = (start + len(before) - len(before.lstrip()), end - len(before) + len(before.rstrip()))
        if span in sites and after.strip() == 'pass':
            registered[sites[span]] += 1
    if registered != Counter(sites.values()):
        raise ValueError('each refusal source site must be registered exactly once')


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
    original = t.v
    try:
        t.v = module
        result = ControlResult()
        t.InspectorTests(name).run(result)
        return result
    finally:
        t.v = original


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

    @staticmethod
    def json_parsing_recurses():
        """True where deep JSON nesting overflows the interpreter's recursion."""
        try:
            json.loads('['*10000, object_pairs_hook=dict)
        except RecursionError:
            return True
        except ValueError:
            return False
        return False

    def test_every_inspector_check_is_registered(self):
        validate_registry(t.TOOL.read_text(), MUTATIONS)

    def test_registry_rejects_duplicate_and_missing_same_code_site(self):
        outer = next(item for item in MUTATIONS if item[0] == 'required')
        duplicate = [(name, outer[1], outer[2], test) if name == 'header_before_chunks'
                     else (name, before, after, test) for name, before, after, test in MUTATIONS]
        with self.assertRaisesRegex(ValueError, 'each refusal source site'):
            validate_registry(t.TOOL.read_text(), duplicate)

    def test_registry_rejects_new_unregistered_site(self):
        source = t.TOOL.read_text() + "\nrequire(True, 'UNREGISTERED_CONTROL')\n"
        with self.assertRaisesRegex(ValueError, 'each refusal source site'):
            validate_registry(source, MUTATIONS)

    def test_ambiguous_target_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'exactly one source site'):
            mutate(t.TOOL.read_text(), "require(REQUIRED <= fields.keys(), 'MISSING_HEADER')", 'pass')

    def test_missing_header_sites_fail_independently(self):
        source = t.TOOL.read_text()
        for name, before, after, test in MUTATIONS:
            if name not in ('required', 'header_before_chunks'):
                continue
            with self.subTest(mutation=name):
                changed = mutate(source, before, after)
                remaining = [site for site in refusal_sites(changed).values() if site[-1] == 'MISSING_HEADER']
                self.assertEqual(len(remaining), 1)
                module = self.module(changed)
                require_caught(run_control(module, test), name)

    def test_result_rejects_crashes_empty_skips_and_survivors(self):
        class Probe(unittest.TestCase):
            def causal(self): self.assertEqual('expected', 'changed')
            def crash(self): raise RuntimeError('accidental control crash')
            def skip(self): self.skipTest('not executed')
            def survive(self): pass
            def mixed(self):
                with self.subTest(): self.assertEqual('expected', 'changed')
                raise RuntimeError('crash after assertion')
            def mutant_assertion(self):
                exec(compile("raise AssertionError('mutant crashed')", '<in-memory-mutant>', 'exec'), {})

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
        original = t.v
        source = t.TOOL.read_text()
        recursive = self.json_parsing_recurses()
        validate_registry(source, MUTATIONS)
        self.assert_baselines(original)
        for name, before, after, test in MUTATIONS:
            with self.subTest(mutation=name):
                if name == 'recursion' and not recursive:
                    self.skipTest('recursion removal is equivalent for this JSON parser')
                module = self.module(mutate(source, before, after))
                result = run_control(module, test)
                require_caught(result, name)
                print(f'CAUGHT {name} assertions={len(result.failures)} errors={len(result.errors)}')
        self.assertIs(t.v, original)
        self.assertEqual(t.TOOL.read_text(), source)
        self.assert_baselines(original)


if __name__ == '__main__':
    unittest.main()
