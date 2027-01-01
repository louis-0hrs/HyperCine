# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Exercise the mapped rule removals in the shipped descale oracle.

The oracle in `test_spatial_descale_contract.py` picks an alternative rule
through `Rules` to prove that its own *vectors* distinguish that rule. That
control is written by the same author as the rule it checks, so it cannot show
that the shipped rule is executed at all: an oracle whose rounding term is
silently dropped still passes a comparison against a `Rules(rounding=0)` copy
that drops the same term.

These mutations therefore edit the oracle's **own source text**, in memory, one
rule statement at a time, and require the test that pins that rule to fail. The
worktree file is never written; the unmodified source is checked as a positive
control before and after.
"""

import importlib.util
from pathlib import Path
import types
import unittest

PATH = Path(__file__).with_name('test_spatial_descale_contract.py')
MUTANT_FILE = '<in-memory-mutant>'
spec = importlib.util.spec_from_file_location('descale_contract', PATH)
t = importlib.util.module_from_spec(spec)
spec.loader.exec_module(t)

# (rule, source text, replacement, test class, test that must fail)
MUTATIONS = (
    ('even_sign',
     'value = sat(before - after)',
     'value = sat(after - before)',
     'DocumentedContract', 'test_even_lane_sign_and_rounding'),
    ('rounding',
     'value = sat(value + rules.rounding) >> rules.shift',
     'value = sat(value + 0) >> rules.shift',
     'RuleFalsifiability', 'test_every_rule_breaks_its_own_vector'),
    ('shift',
     'value = sat(value + rules.rounding) >> rules.shift',
     'value = sat(value + rules.rounding) >> 2',
     'RuleFalsifiability', 'test_every_rule_breaks_its_own_vector'),
    ('interior',
     'value = sat(value + rules.rounding) >> rules.shift',
     'value = (value + rules.rounding) >> rules.shift',
     'DocumentedContract', 'test_positive_overflow_stays_in_the_int16_lane'),
    ('restore',
     'return sat(2 * value)',
     'return sat(value)',
     'RuleFalsifiability', 'test_every_rule_breaks_its_own_vector'),
    ('border',
     'return sat(2 * low16(even)), sat(2 * low16(odd))',
     'return sat(2 * sat(even)), sat(2 * sat(odd))',
     'DocumentedContract', 'test_x0_inserts_low16_bits_before_saturated_doubling'),
    ('post',
     'post = last - (last % 8)',
     'post = width',
     'DocumentedContract', 'test_pinned_post_column'),
    ('tail_dispatch',
     "return horizontal_point(low, high, column, Rules(interior='wide'))",
     'return horizontal_point(low, high, column)',
     'DocumentedContract', 'test_horizontal_dispatch_at_fast_tail_boundary'),
    ('anchor',
     'anchor = len(lowlow) - rules.anchor',
     'anchor = len(lowlow) - 2',
     'DocumentedContract', 'test_bottom_anchor_is_h1_not_h2'),
    ('vertical',
     '        center = row\n',
     '        center = row + 1\n',
     'DocumentedContract', 'test_vertical_lowpass_lags_highpass'),
    ('vertical_highpass',
     ' - highlow[row]) >> 1',
     ' - highlow[row - 1]) >> 1',
     'DocumentedContract', 'test_vertical_interior_first_and_last_highpass'),
    # The right border has no Rules switch; its scale restore is pinned by the
    # one test that asserts both the doubled and the saturated result.
    ('right_border',
     'return sat(even << 1), sat(odd << 1)',
     'return sat(even), sat(odd)',
     'DocumentedContract', 'test_right_border_restores_scale_once'),
)


def span(source, before):
    """Resolve one exact target; an ambiguous target is refused, not guessed."""
    if not before:
        raise ValueError('empty mutation target')
    if source.count(before) != 1:
        raise ValueError('mutation target must identify exactly one source site')
    start = source.index(before)
    return start, start + len(before)


def mutate(source, before, after):
    start, end = span(source, before)
    return source[:start] + after + source[end:]


def load(source):
    mutant = types.ModuleType('descale_mutant')
    mutant.__file__ = str(PATH)
    exec(compile(source, MUTANT_FILE, 'exec'), mutant.__dict__)
    return mutant


class MappedResult(unittest.TestResult):
    """Separate the mapped assertion from a crash inside the mutant."""

    def __init__(self):
        super().__init__()
        self.mapped = 0
        self.foreign = 0

    def record(self, err):
        trace = err[2]
        while trace is not None and trace.tb_next is not None:
            trace = trace.tb_next
        name = None if trace is None else trace.tb_frame.f_code.co_filename
        if name in (MUTANT_FILE, unittest.case.__file__):
            self.mapped += 1
        else:
            self.foreign += 1

    def addFailure(self, test, err):
        self.record(err)
        super().addFailure(test, err)

    def addSubTest(self, test, subtest, err):
        if err is not None:
            self.record(err)
        super().addSubTest(test, subtest, err)


def run_module(module, name=None):
    """Run one method of a module's own test class, or the whole module."""
    case = unittest.TestSuite()
    if name is None:
        case.addTests(unittest.defaultTestLoader.loadTestsFromModule(module))
    else:
        cls, method = name
        case.addTest(getattr(module, cls)(method))
    result = MappedResult()
    case.run(result)
    return result


def describe(result):
    return (f'tests={result.testsRun} failures={len(result.failures)} '
            f'errors={len(result.errors)} skips={len(result.skipped)}')


def require_green(result, name):
    if (result.errors or result.failures or result.skipped
            or result.expectedFailures or result.unexpectedSuccesses
            or result.testsRun < 1):
        raise AssertionError(name + ' is not green as the positive control; '
                             + describe(result))


def require_caught(result, name):
    if result.errors or result.skipped or result.expectedFailures or result.unexpectedSuccesses:
        raise AssertionError(name + ' produced invalid evidence, not an assertion; '
                             + describe(result))
    if result.testsRun != 1:
        raise AssertionError(name + ' did not run exactly one mapped test; '
                             + describe(result))
    if not result.failures:
        raise AssertionError(name + ' survived its own removal; ' + describe(result))
    if result.foreign or not result.mapped:
        raise AssertionError(name + ' failed outside the mutated oracle; '
                             + describe(result))


class Registration(unittest.TestCase):
    def test_every_rule_has_a_mutation(self):
        rules = {name for name, _, _, _, _ in MUTATIONS}
        self.assertTrue(set(t.Rules.__dataclass_fields__) <= rules, rules)

    def test_mutation_names_are_unique(self):
        names = [name for name, _, _, _, _ in MUTATIONS]
        self.assertEqual(len(names), len(set(names)))

    def test_every_target_is_exact_and_changes_the_source(self):
        source = PATH.read_text()
        for name, before, after, cls, method in MUTATIONS:
            with self.subTest(rule=name):
                self.assertNotEqual(before, after)
                changed = mutate(source, before, after)
                self.assertNotEqual(changed, source)
                self.assertTrue(hasattr(t, cls), cls)
                self.assertTrue(callable(getattr(getattr(t, cls), method, None)), method)

    def test_ambiguous_target_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'exactly one source site'):
            mutate(PATH.read_text(), 'value = ', 'value = ')

    def test_rule_states_are_the_documented_set(self):
        rules = t.Rules()
        self.assertEqual(set(t.Rules.__dataclass_fields__),
                         {'rounding', 'shift', 'interior', 'restore', 'border',
                          'post', 'vertical', 'anchor'})
        self.assertEqual(rules, t.SOURCE)


class RuleLoadBearing(unittest.TestCase):
    def test_baseline_is_the_shipped_oracle(self):
        source = PATH.read_text()
        require_green(run_module(t), 'shipped oracle')
        for _, _, _, cls, method in MUTATIONS:
            with self.subTest(mapped=method):
                require_green(run_module(t, (cls, method)), method)
        self.assertEqual(PATH.read_text(), source)

    def test_every_rule_removal_is_caught(self):
        source = PATH.read_text()
        for name, before, after, cls, method in MUTATIONS:
            with self.subTest(rule=name):
                mutant = load(mutate(source, before, after))
                result = run_module(mutant, (cls, method))
                require_caught(result, name)
                print(f'CAUGHT {name} mapped_to={cls}.{method} '
                      f'failures={len(result.failures)}')
        self.assertEqual(PATH.read_text(), source)
        # The positive control must still pass unchanged after the run.
        require_green(run_module(t), 'shipped oracle after mutations')

    def test_rejected_evidence_is_not_counted_as_caught(self):
        class Probe(unittest.TestCase):
            def crash(self):
                raise RuntimeError('control crashed instead of asserting')

            def survive(self):
                pass

        for method in ('crash', 'survive'):
            with self.subTest(method=method):
                result = MappedResult()
                Probe(method).run(result)
                with self.assertRaises(AssertionError):
                    require_caught(result, method)
        empty = MappedResult()
        with self.assertRaisesRegex(AssertionError, 'did not run exactly one'):
            require_caught(empty, 'empty')


if __name__ == '__main__':
    unittest.main()
