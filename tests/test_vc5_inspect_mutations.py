# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
"""Backward mutations never modify the live source/worktree."""
import importlib.util
import io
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
 ('blanket_failure', "'status': status", "'status': 'FAIL'", 'test_refusal_classification'),
 ('default_argparse_echo', 'SafeArgumentParser(prog=', 'argparse.ArgumentParser(prog=', 'test_sanitized_parser_in_process'),
 ('lost_known_dialect', "'dialect': dialect", "'dialect': 'unknown'", 'test_known_dialect_failure'),
 ('bounded_read', 'stream.read(limit + 1)', 'stream.read()', 'test_bounded_read_request'),
 ('image_format', "require(tag != 84 or 1 <= value <= 4, 'IMAGE_FORMAT_RANGE')", 'pass', 'test_header_legality'),
 ('reference_state', "if d['state'] != 'completed':", 'if False:', 'test_reference_missing'),
 ('qualification', "elif not d['qualified']:", 'elif False:', 'test_warning_error_success_false_pass'),
 ('regular_file', "require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), 'REGULAR_FILE_REQUIRED')", 'pass', 'test_nonregular_descriptor_rejected_before_read'),

 ('framing', "if data[:4] != b'VC-5':", 'if False:', 'test_framing'),
 ('truncation', "require(len(data) % 4 == 0, 'TRUNCATED_SEGMENT')", 'pass', 'test_framing'),
 ('required', "require(REQUIRED <= fields.keys(), 'MISSING_HEADER')", 'pass', 'test_header_completeness'),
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
 ('source_fields', "require(type(s) is dict and set(s) == {'commit', 'tree', 'dirty', 'build_sha256', 'executable_sha256'}, 'SOURCE_FIELDS')", 'pass', 'test_strict_context_types'),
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
]


class MutationTests(unittest.TestCase):
    CHECK = r"(?:require\(.*, |raise Refusal\()'([A-Z0-9_]+)'\)"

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
        source = t.TOOL.read_text()
        codes = re.findall(self.CHECK + r"\r?$", source, re.MULTILINE)
        # A call spanning lines would be invisible to the scan above, so count it.
        self.assertEqual(source.count('require(') - 1 + source.count("raise Refusal('"),
                         len(codes), 'a require or raise call spans lines')
        registered = [code for _, before, _, _ in MUTATIONS
                      for code in re.findall(self.CHECK, before)]
        self.assertEqual(sorted(codes), sorted(registered))

    def test_backward_mutations(self):
        original = t.v
        source = t.TOOL.read_text()
        recursive = self.json_parsing_recurses()
        try:
            for name, before, after, test in MUTATIONS:
                with self.subTest(mutation=name):
                    self.assertIn(before, source)
                    module = types.ModuleType('mutant')
                    module.__file__ = str(t.TOOL)
                    exec(compile(source.replace(before, after), '<in-memory-mutant>', 'exec'), module.__dict__)
                    t.v = module
                    result = unittest.TextTestRunner(stream=io.StringIO()).run(t.InspectorTests(test))
                    if name == 'recursion' and not recursive:
                        # An interpreter whose JSON parser is iterative never
                        # raises the exception this clause catches, so removing
                        # it cannot be observed. Report that, never a catch.
                        print('SKIP '+name)
                        continue
                    self.assertFalse(result.wasSuccessful(), name+' survived')
                    print('CAUGHT '+name)
        finally:
            t.v = original


if __name__ == '__main__':
    unittest.main()
