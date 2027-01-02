#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Real temporary-Git controls; the repository's upstream/ is never modified."""
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import check_upstream_immutable as checker
else:
    import check_upstream_immutable as checker

FROZEN_UPSTREAM_TREE = checker.FROZEN_UPSTREAM_TREE
verify_upstream = checker.verify_upstream

# Original SDK commit whose root tree is FROZEN_UPSTREAM_TREE. The verifier's
# docstring names it and the documents below quote it; this is the commit
# identity the documentation must keep, not a second independent tree pin.
# test_documented_baseline_matches_the_verifier_commit requires that copy in
# the verifier docstring to agree with this one.
FROZEN_UPSTREAM_BASELINE = '11574d0295771edccadd17af14af74a539f924c7'
# Every maintained document that states the reference identity as current
# project context. A rotation cannot be found by scanning for the right value,
# so each carrier is named here and checked for the pins it quotes.
DOCUMENTED_PINS = {
    "docs/validation/CPU_HOST_PICTURE.md": (FROZEN_UPSTREAM_BASELINE,),
    'README.md': (FROZEN_UPSTREAM_BASELINE,),
    'AGENTS.md': (FROZEN_UPSTREAM_BASELINE,),
    'THIRD_PARTY_NOTICES.md': (FROZEN_UPSTREAM_BASELINE,),
    'docs/CUDA_PHASE1.md': (FROZEN_UPSTREAM_BASELINE,),
    'docs/EXTREME_RESOLUTION_17K_FEASIBILITY.md': (FROZEN_UPSTREAM_BASELINE,),
    'docs/FFMPEG_VS_GOPRO_DECODER.md': (FROZEN_UPSTREAM_BASELINE,),
    'docs/NEXT_INVERSE_STAGE_144.md': (FROZEN_UPSTREAM_TREE,
                                       FROZEN_UPSTREAM_BASELINE),
    'docs/REFERENCE_BASELINE.md': (FROZEN_UPSTREAM_BASELINE,),
    'docs/REFERENCE_CINEFORM_FORMAT_F1.md': (FROZEN_UPSTREAM_BASELINE,),
    'docs/REFERENCE_CINEFORM_FORMAT_F2.md': (FROZEN_UPSTREAM_BASELINE,),
    'docs/REFERENCE_CINEFORM_FORMAT_MATRIX.md': (FROZEN_UPSTREAM_BASELINE,),
    'docs/SCALAR_INVERSE_STAGE_144.md': (FROZEN_UPSTREAM_TREE,
                                        FROZEN_UPSTREAM_BASELINE),
    'docs/SMALL_CHROMA_ORACLE.md': (FROZEN_UPSTREAM_BASELINE,),
    'docs/UPSTREAM.md': (FROZEN_UPSTREAM_BASELINE,),
    'docs/validation/FORMAT_CORPUS_LEDGER_20261215.md': (FROZEN_UPSTREAM_BASELINE,),
    'docs/SAFETY_ACCEPTANCE_364.md': (FROZEN_UPSTREAM_TREE,),
    'docs/validation/frozen_reference_gates_363.md': (FROZEN_UPSTREAM_TREE,
                                                     FROZEN_UPSTREAM_BASELINE),
}
# Receipts record the identity a run actually used; they are frozen evidence,
# not current statements, so they keep the value they were written with instead
# of being updated when the pin moves. Classify each reviewed receipt explicitly:
# a directory may also contain current policy, so no directory is exempt.
RECEIPT_DOCUMENTS = frozenset({
    'docs/FUNDAMENTAL_SAFETY_AUDIT_20261111.md',
    'docs/ISSUE321_WINDOWS_CORPUS_VERIFICATION.md',
    'docs/SAFETY_CONTINUATION_20261112.md',
    'docs/SDK_GOLDENS_REFRESH_46.md',
    'docs/validation/CLAIM_APPROVAL_BOUNDARY_111.md',
    'docs/validation/DESCALE_CONTRACT_ORACLE_144_20261214.md',
    'docs/validation/DESCALE_UNIT_144_20261215.md',
    'docs/validation/GENERATION_BUDGET_144_20261217.md',
    'docs/validation/CHAIN_CANCELLATION_144_20261217.md',
    'docs/validation/TEMPORAL_ATTACHMENT_144_20261217.md',
    'docs/validation/GOP2_ISSUE189.md',
    'docs/validation/GOP2_ISSUE189_PHASEB.md',
    'docs/validation/INVENTORY_CLASS_BLOB_IDENTITY_374_20261212.md',
    'docs/validation/INVENTORY_CLASS_BUDGET_374_20261211.md',
    'docs/validation/INVENTORY_CLASS_CEILING_374_20261212.md',
    'docs/validation/INVENTORY_CLASS_TRACE_374_20261212.md',
    'docs/validation/ISSUE321_HANDOFF_20261214.md',
    'docs/validation/ISSUE321_INDEPENDENT_RECHECK_20261031.md',
    'docs/validation/ISSUE321_LEDGER_20261214.md',
    'docs/validation/ISSUE363_DOCUMENTED_BASELINE_20261213.md',
    'docs/validation/ISSUE383_EDGES_CASE_20261211.md',
    'docs/validation/ISSUE383_PERSISTENT_REPEAT_20261214.md',
    'docs/validation/ISSUE383_QUALITY_MATRIX_20261211.md',
    'docs/validation/ISSUE383_WINDOWS_NATIVE_20261211.md',
    'docs/validation/ISSUE429_LAUNCH_MARGIN_REVIEW_20261213.md',
    'docs/validation/ISSUE429_WINDOWS_LAUNCH_TIMING_20261212.md',
    'docs/validation/OUTPUT_OWNERSHIP_367_S5_20261216.md',
    'docs/validation/RGB444_SAMPLE_BOUNDS_364_20261211.md',
    # S5 native qualification reports one 2026-12-16 Windows run at source
    # 5778a97; the frozen tree it quotes (837528ef...) is the identity that
    # run verified, not a restated current policy, so the value stays frozen.
    'docs/validation/S5_NATIVE_QUALIFICATION_364_20261216.md',
    'docs/validation/SCALAR_INVERSE_WINDOWS_REVIEW_144.md',
    'docs/validation/SDK_GAP_CORPUS_SNAPSHOT_364_20261210.md',
    'docs/validation/WINDOWS_FS3_STAGES_20261230.md',
    'docs/validation/WINDOWS_PROFILE_REFERENCE_PLAN_20261027.md',
    'docs/validation/WINDOWS_QUALIFICATION_20261027.md',
    'docs/validation/WINDOWS_REFERENCE_BOUNDS_364_20261211.md',
    'docs/validation/early_immutable_preflight_363_20261214.md',
    'docs/validation/frozen_reference_gates_363_windows_20261209.md',
    'docs/validation/reference_decode_bounded_read_364_20261210.md',
    'tests/reference_rgb444/README.md',
})
# C/C++ sources that state the reference commit as current identity. They
# compile it into binaries or write it into generated evidence, so a rotated
# verifier pin leaves them emitting the old identity; the tracked-markdown scan
# cannot see a compiled literal. Each carrier is named here and checked for the
# commit it states, and an unregistered ninth source fails the discovery rule.
COMPILED_PIN_CARRIERS = {
    'benchmarks/benchmark_codec.cpp': (FROZEN_UPSTREAM_BASELINE,),
    'src/core/standalone_codebook.h': (FROZEN_UPSTREAM_BASELINE,),
    'tests/windows_reference_process.cpp': (FROZEN_UPSTREAM_BASELINE,),
    'tools/format_corpus_export.cpp': (FROZEN_UPSTREAM_BASELINE,),
    'tools/format_corpus_probe.cpp': (FROZEN_UPSTREAM_BASELINE,),
    'tools/gop2_reference_export.cpp': (FROZEN_UPSTREAM_BASELINE,),
    'tools/gop2_stage_extract.cpp': (FROZEN_UPSTREAM_BASELINE,),
    'tools/reference_corpus_export.cpp': (FROZEN_UPSTREAM_BASELINE,),
}
COMPILED_PIN_EXTENSIONS = ('.c', '.cc', '.cpp', '.cxx', '.cu', '.cuh',
                           '.h', '.hpp')
# Tracked Python sources that state a reference pin. They assert or emit the
# identity from code, so neither the tracked-markdown scan nor the compiled
# registry can see them. Whether a source checks the pin or writes it into
# generated evidence, a stale value is wrong, so each must state the current
# pins it is registered with; a newly quoted pin must be classified too.
PYTHON_PIN_CARRIERS = {
    "tools/observe_cpu_host_picture_sdk.py": (FROZEN_UPSTREAM_TREE,),
    'ci/build_rca159_evidence.py': (FROZEN_UPSTREAM_BASELINE,),
    'tests/decoder_differential/compare.py': (FROZEN_UPSTREAM_BASELINE,),
    'tests/test_windows_reference_process.py': (FROZEN_UPSTREAM_BASELINE,),
    'tests/validate_windows_reference_process.py': (FROZEN_UPSTREAM_BASELINE,),
    'tools/gop2_reference_inventory.py': (FROZEN_UPSTREAM_BASELINE,),
    'tools/inspect_issue321_origin.py': (FROZEN_UPSTREAM_BASELINE,),
    'tools/prepare_gop2_stage_sdk.py': (FROZEN_UPSTREAM_BASELINE,
                                       FROZEN_UPSTREAM_TREE),
    'tools/sdk_gap_corpus.py': (FROZEN_UPSTREAM_BASELINE,),
    'tools/verify_windows_sdk_corpus.py': (FROZEN_UPSTREAM_BASELINE,),
}
# The verifier module and this control define and compare the pins; they are
# the source of truth the registered carriers are held to, not registrations.
# DocumentedPinTests holds the verifier docstring to FROZEN_UPSTREAM_BASELINE
# and its tree constant is what verify_upstream enforces.
PYTHON_PIN_SOURCES = ('ci/check_upstream_immutable.py',
                      'ci/test_upstream_immutable.py')
HEX40 = re.compile(r'\b[0-9a-f]{40}\b')


def missing_pins(text, pins):
    tokens = set(HEX40.findall(text))
    return [pin for pin in pins if pin not in tokens]


def quoted_reference_pins(text):
    """Reference pins a source states, in registry order.

    `missing_pins` only answers whether a registered pin is absent, so a
    carrier that keeps its pin and also states another reference pin passes
    both that check and the unregistered-file scan. Comparing the whole
    quoted tuple with the registered one rejects a dropped and an extra pin
    instead of matching one constructed rotation constant.
    """
    tokens = set(HEX40.findall(text))
    return tuple(pin for pin in (FROZEN_UPSTREAM_BASELINE, FROZEN_UPSTREAM_TREE)
                 if pin in tokens)


def documented_baseline_mismatches(docstring, expected):
    """Commits the verifier docstring names, unless they are exactly `expected`.

    FROZEN_UPSTREAM_BASELINE restates the commit identity the verifier's
    docstring names. Rotating either copy alone would leave the documented
    carriers checked against a stale commit while the verifier names the new one,
    so a disagreement is reported rather than settled in either direction.
    """
    tokens = HEX40.findall(docstring or '')
    return [] if tokens == [expected] else tokens or ['no documented commit']


def tracked_names(root):
    # Rebuilding the native Windows environment with putenv can drop empty
    # GIT_CONFIG_VALUE_n entries. Pass the complete Python mapping to Git,
    # including the index selected by temporary fixtures.
    listing = subprocess.run(['git', '-C', str(root), 'ls-files', '-z'],
                             capture_output=True, check=True, env=os.environ.copy(),
                             timeout=30).stdout
    return (raw.decode('utf-8') for raw in listing.split(b'\0') if raw)


def unregistered_carriers(root):
    """Markdown that quotes a reference pin without being classified above."""
    carriers = []
    for name in tracked_names(root):
        if (not name.endswith('.md') or name.startswith('upstream/')
                or name in DOCUMENTED_PINS or name in RECEIPT_DOCUMENTS):
            continue
        tokens = set(HEX40.findall((root / name).read_text(encoding='utf-8')))
        if tokens & {FROZEN_UPSTREAM_TREE, FROZEN_UPSTREAM_BASELINE}:
            carriers.append(name)
    return carriers


def unregistered_compiled_carriers(root):
    """C/C++ sources that quote a reference pin without being classified above."""
    carriers = []
    for name in tracked_names(root):
        if (not name.endswith(COMPILED_PIN_EXTENSIONS)
                or name.startswith('upstream/') or name in COMPILED_PIN_CARRIERS):
            continue
        tokens = set(HEX40.findall((root / name).read_text(encoding='utf-8')))
        if tokens & {FROZEN_UPSTREAM_TREE, FROZEN_UPSTREAM_BASELINE}:
            carriers.append(name)
    return carriers


def unregistered_python_carriers(root):
    """Python sources that quote a reference pin without being classified above."""
    carriers = []
    for name in tracked_names(root):
        if (not name.endswith('.py') or name.startswith('upstream/')
                or name in PYTHON_PIN_CARRIERS or name in PYTHON_PIN_SOURCES):
            continue
        tokens = set(HEX40.findall((root / name).read_text(encoding='utf-8')))
        if tokens & {FROZEN_UPSTREAM_TREE, FROZEN_UPSTREAM_BASELINE}:
            carriers.append(name)
    return carriers


class FrozenUpstreamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Build one synthetic seed, then copy it into a private per-test repo.
        # Windows Git process startup made 26 identical init/config/commit
        # sequences exceed the existing 120-second CTest deadline. No tested
        # mutation or verifier invocation is shared, cached or omitted.
        cls.seed_temp = tempfile.TemporaryDirectory(prefix='frozen-reference-seed-')
        cls.addClassCleanup(cls.seed_temp.cleanup)
        cls.seed = Path(cls.seed_temp.name) / 'repository'
        cls.seed.mkdir()
        cls.fixture_env = dict(os.environ, GIT_CONFIG_NOSYSTEM='1',
                               GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT='0')
        for key in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR',
                    'GIT_OBJECT_DIRECTORY', 'GIT_ALTERNATE_OBJECT_DIRECTORIES',
                    'GIT_AUTHOR_NAME', 'GIT_AUTHOR_EMAIL', 'GIT_COMMITTER_NAME',
                    'GIT_COMMITTER_EMAIL'):
            cls.fixture_env.pop(key, None)
        def seed_git(*args):
            return subprocess.run(['git', '-C', str(cls.seed), *args],
                                  capture_output=True, env=cls.fixture_env,
                                  timeout=30, check=True).stdout
        seed_git('init', '-q')
        for key, value in (('user.name', 'HyperCine Test'),
                           ('user.email', 'test@users.noreply.github.com'),
                           ('commit.gpgsign', 'false'), ('core.autocrlf', 'false'),
                           ('core.hooksPath', 'disabled-test-hooks')):
            seed_git('config', key, value)
        (cls.seed / 'upstream').mkdir()
        (cls.seed / 'upstream' / 'reference.txt').write_bytes(b'frozen reference\n')
        seed_git('add', '--', 'upstream')
        seed_git('commit', '-qm', 'test: synthetic frozen reference')
        cls.pristine = seed_git('rev-parse', 'HEAD').strip().decode()
        cls.tree = seed_git('rev-parse', 'HEAD:upstream').strip().decode()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name) / 'repository'
        # copytree copies Git objects/index/config; it does not create a linked
        # worktree, alternate object store or hard links to the shared seed.
        shutil.copytree(self.seed, self.repo)
        self.env = self.fixture_env.copy()
        self.source = self.repo / 'upstream' / 'reference.txt'

    def git(self, *args, repo=None, input_data=None, env=None):
        result = subprocess.run(['git', '-C', str(repo or self.repo), *args],
                                input=input_data, capture_output=True,
                                env=self.env if env is None else env, timeout=30)
        self.assertEqual(result.returncode, 0, 'synthetic Git fixture command failed')
        return result.stdout

    def verify(self, repo=None):
        with patch.object(os, 'environ', self.env):
            return verify_upstream(repo or self.repo, expected_tree=self.tree)

    def test_fixture_copy_cannot_mutate_seed_bytes_or_index(self):
        seed_source = self.seed / 'upstream' / 'reference.txt'
        seed_index = self.seed / '.git' / 'index'
        original_source = seed_source.read_bytes()
        original_index = seed_index.read_bytes()
        self.source.write_bytes(b'changed private fixture\n')
        self.git('add', '--', 'upstream')
        self.assertEqual(seed_source.read_bytes(), original_source)
        self.assertEqual(seed_index.read_bytes(), original_index)
        with self.assertRaisesRegex(ValueError, 'upstream index'):
            self.verify()

    def test_carrier_scans_use_fixture_index_with_empty_git_config(self):
        # Only the explicit child environment selects this second, real index.
        # An inherited process environment would scan the original index instead.
        env = self.env.copy()
        env['GIT_INDEX_FILE'] = str(self.repo / '.git' / 'alternate-index')
        slot = int(env.get('GIT_CONFIG_COUNT', '0'))
        env['GIT_CONFIG_COUNT'] = str(slot + 1)
        env[f'GIT_CONFIG_KEY_{slot}'] = 'hypercine.empty'
        env[f'GIT_CONFIG_VALUE_{slot}'] = ''
        cases = [('policy.md', unregistered_carriers),
                 ('policy.cpp', unregistered_compiled_carriers),
                 ('policy.py', unregistered_python_carriers)]
        for name, _ in cases:
            (self.repo / name).write_text(FROZEN_UPSTREAM_BASELINE + '\n', encoding='utf-8')
        subprocess.run(['git', '-C', str(self.repo), 'add', '--', *(name for name, _ in cases)],
                       capture_output=True, check=True, env=env, timeout=30)
        with patch.object(os, 'environ', env):
            for name, scan in cases:
                with self.subTest(name=name):
                    self.assertEqual(scan(self.repo), [name])
        self.assertEqual(self.git('ls-files', '-z'), b'upstream/reference.txt\0')

    def test_clean_reference_passes(self):
        self.assertEqual(self.verify(), self.tree)

    def test_real_repository_matches_production_pin(self):
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(verify_upstream(root), FROZEN_UPSTREAM_TREE)

    def test_committed_modification_with_clean_status_fails(self):
        self.source.write_bytes(b'changed reference\n')
        self.git('add', '--', 'upstream')
        self.git('commit', '-qm', 'test: synthetic committed drift')
        self.assertEqual(self.git('status', '--porcelain', '--', 'upstream/'), b'')
        with self.assertRaisesRegex(ValueError, 'committed upstream tree'):
            self.verify()

    def test_committed_addition_fails(self):
        (self.repo / 'upstream' / 'extra.h').write_bytes(b'extra\n')
        self.git('add', '--', 'upstream')
        self.git('commit', '-qm', 'test: synthetic addition')
        with self.assertRaisesRegex(ValueError, 'committed upstream tree'):
            self.verify()

    def test_committed_deletion_fails(self):
        self.git('rm', '--', 'upstream/reference.txt')
        self.git('commit', '-qm', 'test: synthetic deletion')
        with self.assertRaises(ValueError):
            self.verify()

    def test_staged_modification_fails_even_if_worktree_restored(self):
        self.source.write_bytes(b'changed reference\n')
        self.git('add', '--', 'upstream')
        self.source.write_bytes(b'frozen reference\n')
        with self.assertRaisesRegex(ValueError, 'upstream index'):
            self.verify()

    def test_staged_addition_fails(self):
        (self.repo / 'upstream' / 'extra.h').write_bytes(b'extra\n')
        self.git('add', '--', 'upstream')
        with self.assertRaisesRegex(ValueError, 'upstream index'):
            self.verify()

    def test_staged_deletion_fails(self):
        self.git('rm', '--cached', '--', 'upstream/reference.txt')
        with self.assertRaisesRegex(ValueError, 'upstream index'):
            self.verify()

    def test_unstaged_modification_fails(self):
        self.source.write_bytes(b'changed reference\n')
        with self.assertRaisesRegex(ValueError, 'worktree bytes'):
            self.verify()

    def test_unstaged_deletion_fails(self):
        self.source.unlink()
        with self.assertRaisesRegex(ValueError, 'worktree is incomplete'):
            self.verify()

    def test_untracked_addition_fails(self):
        (self.repo / 'upstream' / 'extra.h').write_bytes(b'extra\n')
        with self.assertRaisesRegex(ValueError, 'untracked files'):
            self.verify()

    def test_ignored_addition_fails(self):
        (self.repo / '.gitignore').write_text('upstream/extra.h\n')
        (self.repo / 'upstream' / 'extra.h').write_bytes(b'extra\n')
        self.assertEqual(self.git('status', '--porcelain', '--', 'upstream/'), b'')
        with self.assertRaisesRegex(ValueError, 'untracked files'):
            self.verify()

    def test_ignorecase_cannot_hide_a_distinct_extra_file(self):
        extra = self.repo / 'upstream' / 'REFERENCE.TXT'
        if extra.exists():
            self.skipTest('filesystem cannot store both case variants')
        self.git('config', 'core.ignorecase', 'true')
        extra.write_bytes(b'new shadow file\n')
        self.assertEqual(self.git('ls-files', '--others', '-z', '--', 'upstream/'), b'')
        with self.assertRaisesRegex(ValueError, 'untracked files'):
            self.verify()

    def test_assume_unchanged_cannot_hide_modified_bytes(self):
        self.git('update-index', '--assume-unchanged', '--', 'upstream/reference.txt')
        self.source.write_bytes(b'changed reference\n')
        self.assertEqual(self.git('status', '--porcelain', '--', 'upstream/'), b'')
        with self.assertRaisesRegex(ValueError, 'worktree bytes'):
            self.verify()

    def test_skip_worktree_cannot_hide_modified_bytes(self):
        self.git('update-index', '--skip-worktree', '--', 'upstream/reference.txt')
        self.source.write_bytes(b'changed reference\n')
        self.assertEqual(self.git('status', '--porcelain', '--', 'upstream/'), b'')
        with self.assertRaisesRegex(ValueError, 'worktree bytes'):
            self.verify()

    def test_replace_object_cannot_hide_committed_drift(self):
        self.source.write_bytes(b'changed reference\n')
        self.git('add', '--', 'upstream')
        self.git('commit', '-qm', 'test: synthetic hidden drift')
        changed = self.git('rev-parse', 'HEAD').strip().decode()
        self.git('replace', changed, self.pristine)
        self.assertEqual(self.git('rev-parse', 'HEAD:upstream').strip().decode(), self.tree)
        with self.assertRaisesRegex(ValueError, 'committed upstream tree'):
            self.verify()

    def test_legitimate_crlf_checkout_passes(self):
        self.git('config', 'core.autocrlf', 'true')
        self.source.unlink()
        self.git('checkout-index', '--force', '--', 'upstream/reference.txt')
        self.assertIn(b'\r\n', self.source.read_bytes())
        self.assertEqual(self.verify(), self.tree)

    def test_original_crlf_blob_is_not_reinterpreted_as_lf(self):
        # The real SDK pin itself contains CRLF blobs. core.autocrlf must not
        # reinterpret an already byte-identical original file as a changed one.
        self.source.write_bytes(b'frozen reference\r\n')
        self.git('add', '--', 'upstream')
        self.git('commit', '-qm', 'test: synthetic original CRLF reference')
        self.tree = self.git('rev-parse', 'HEAD:upstream').strip().decode()
        self.git('config', 'core.autocrlf', 'true')
        raw = self.git('hash-object', '--no-filters', 'upstream/reference.txt')
        cleaned = self.git('hash-object', 'upstream/reference.txt')
        self.assertNotEqual(raw, cleaned)
        self.assertEqual(self.verify(), self.tree)

    def test_binary_newline_changes_are_not_normalized(self):
        self.source.write_bytes(b'binary\0reference\n')
        self.git('add', '--', 'upstream')
        self.git('commit', '-qm', 'test: synthetic binary reference')
        self.tree = self.git('rev-parse', 'HEAD:upstream').strip().decode()
        self.source.write_bytes(b'binary\0reference\r\n')
        with self.assertRaisesRegex(ValueError, 'worktree bytes'):
            self.verify()

    def test_clean_filter_cannot_conceal_drift_and_is_never_executed(self):
        canary = self.repo / 'filter-was-executed'
        driver = self.repo / 'restore-filter.py'
        driver.write_text('import sys\nfrom pathlib import Path\n'
                          'sys.stdin.buffer.read()\n'
                          'Path(sys.argv[1]).write_text("executed")\n'
                          'sys.stdout.buffer.write(b"frozen reference\\n")\n')
        command = ' '.join(shlex.quote(Path(part).as_posix())
                           for part in (sys.executable, driver, canary))
        self.git('config', 'filter.restore.clean', command)
        (self.repo / '.gitattributes').write_text('upstream/reference.txt filter=restore\n')
        self.source.write_bytes(b'changed reference\n')
        # A real Git diff is falsely clean because the filter emits the original.
        self.assertEqual(self.git('diff', 'HEAD', '--', 'upstream/'), b'')
        self.assertTrue(canary.exists())
        canary.unlink()
        with self.assertRaisesRegex(ValueError, 'worktree bytes'):
            self.verify()
        self.assertFalse(canary.exists(), 'the verifier must not execute clean filters')
        self.source.write_bytes(b'frozen reference\n')
        self.assertEqual(self.verify(), self.tree)
        self.assertFalse(canary.exists(), 'even a successful gate must not run filters')

    @unittest.skipUnless(os.name == 'posix', 'native executable bits require POSIX')
    def test_assume_unchanged_cannot_hide_executable_mode_drift(self):
        self.git('config', 'core.filemode', 'true')
        self.git('update-index', '--assume-unchanged', '--', 'upstream/reference.txt')
        self.source.chmod(self.source.stat().st_mode | 0o111)
        with self.assertRaisesRegex(ValueError, 'executable mode'):
            self.verify()

    def shallow_clone(self):
        # Git 2.45's local-clone protection refuses a source repository with an
        # active core.hooksPath (the fixture sets a deliberately unused one).
        # The source is a test-owned temporary repository; use Git's documented
        # opt-out for this clone only. Other Git versions ignore the variable.
        clone = Path(self.temp.name) / 'shallow'
        clone_env = dict(self.env, GIT_CLONE_PROTECTION_ACTIVE='false')
        self.git('clone', '-q', '--depth=1', self.repo.as_uri(), str(clone), env=clone_env)
        return clone

    def test_shallow_checkout_needs_no_original_commit(self):
        (self.repo / 'unrelated.txt').write_bytes(b'other commit\n')
        self.git('add', '--', 'unrelated.txt')
        self.git('commit', '-qm', 'test: unrelated descendant')
        clone = self.shallow_clone()
        self.assertEqual(self.git('rev-parse', '--is-shallow-repository', repo=clone).strip(), b'true')
        self.assertEqual(self.verify(clone), self.tree)

    def test_shallow_clone_fixture_passes_local_clone_protection_opt_out(self):
        calls = []
        def recording_run(command, *args, **kwargs):
            calls.append((list(command), kwargs.get('env')))
            return subprocess.CompletedProcess(command, 0, b'', b'')
        with patch.object(subprocess, 'run', side_effect=recording_run):
            self.shallow_clone()
        self.assertEqual(len(calls), 1)
        command, env = calls[0]
        self.assertIn('clone', command)
        self.assertEqual(env.get('GIT_CLONE_PROTECTION_ACTIVE'), 'false')
        self.assertNotIn('GIT_CLONE_PROTECTION_ACTIVE', self.env)

    def test_unresolved_index_fails(self):
        blob = self.git('rev-parse', 'HEAD:upstream/reference.txt').strip()
        self.git('update-index', '--force-remove', '--', 'upstream/reference.txt')
        self.git('update-index', '--index-info', input_data=(
            b'100644 ' + blob + b' 1\tupstream/reference.txt\n' +
            b'100644 ' + blob + b' 2\tupstream/reference.txt\n'))
        with self.assertRaisesRegex(ValueError, 'upstream index'):
            self.verify()

    def test_nonrepository_fails(self):
        # A runner may put its temp directory inside another checkout.
        # Point Git at an existing empty directory so it cannot discover
        # a parent. GIT_DIR takes one path even if it contains os.pathsep.
        for parent in (Path(self.temp.name), self.repo):
            with self.subTest(inside_fixture=parent == self.repo):
                empty = parent / 'empty'
                empty.mkdir()
                self.env['GIT_DIR'] = str(empty.resolve())
                with self.assertRaisesRegex(ValueError, 'Git verification failed'):
                    self.verify(empty)

    def test_nested_invocation_cannot_verify_another_root(self):
        with self.assertRaisesRegex(ValueError, 'repository root'):
            self.verify(self.repo / 'upstream')

    def test_missing_git_fails_closed(self):
        with patch.object(checker.subprocess, 'run', side_effect=FileNotFoundError), \
             self.assertRaisesRegex(ValueError, 'Git verification unavailable'):
            self.verify()


class DocumentedPinTests(unittest.TestCase):
    """A rotated reference pin must not survive silently in the documentation."""

    def test_documented_baseline_matches_the_verifier_commit(self):
        self.assertEqual(
            documented_baseline_mismatches(checker.__doc__, FROZEN_UPSTREAM_BASELINE),
            [], 'the documented baseline disagrees with the verifier docstring')

    def test_a_rotation_of_either_copy_is_reported(self):
        # The two copies are only useful if one can be rotated without the
        # other: a new commit in the docstring and an old constant would make
        # the documents pass while the verifier names a different SDK commit.
        rotated_docstring = (checker.__doc__ or '').replace(
            FROZEN_UPSTREAM_BASELINE, '0' * 40)
        self.assertEqual(
            documented_baseline_mismatches(rotated_docstring, FROZEN_UPSTREAM_BASELINE),
            ['0' * 40])
        self.assertEqual(documented_baseline_mismatches(checker.__doc__, '1' * 40),
                         [FROZEN_UPSTREAM_BASELINE])
        self.assertEqual(documented_baseline_mismatches(
            'commits %s and %s' % (FROZEN_UPSTREAM_BASELINE, '2' * 40),
            FROZEN_UPSTREAM_BASELINE), [FROZEN_UPSTREAM_BASELINE, '2' * 40])
        self.assertEqual(documented_baseline_mismatches(None, FROZEN_UPSTREAM_BASELINE),
                         ['no documented commit'])

    def test_every_carrier_states_the_verifier_pins(self):
        root = Path(__file__).resolve().parents[1]
        missing = ['%s: %s' % (name, pin)
                   for name, pins in DOCUMENTED_PINS.items()
                   for pin in missing_pins((root / name).read_text(encoding='utf-8'), pins)]
        self.assertEqual(missing, [], 'documented reference pin is stale')

    def test_a_rotation_in_each_carrier_is_reported(self):
        # The list is only discriminating if a rotation in any named document's
        # own text is reported, so rotate the pin in the document itself rather
        # than in a synthetic copy of one line.
        root = Path(__file__).resolve().parents[1]
        for name, pins in DOCUMENTED_PINS.items():
            text = (root / name).read_text(encoding='utf-8')
            self.assertEqual(missing_pins(text, pins), [], name)
            for pin in pins:
                rotated = text.replace(pin, '0' * 40)
                self.assertEqual(missing_pins(rotated, pins), [pin], name)

    def test_a_new_carrier_must_be_registered(self):
        # An unregistered document that quotes the pin is how the earlier
        # three-document list went stale; adding one must fail until named.
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(unregistered_carriers(root), [],
                         'register the new document or classify it as a receipt')

    def test_receipt_directories_do_not_exempt_current_policy(self):
        # A new current statement beside a dated receipt is still a new
        # carrier. Use a real Git index so the discovery rule itself is tested.
        repository = Path(__file__).resolve().parents[1]
        historical_name = 'docs/validation/SCALAR_INVERSE_WINDOWS_REVIEW_144.md'
        historical_bytes = (repository / historical_name).read_bytes()
        self.assertIn(historical_name, RECEIPT_DOCUMENTS)
        historical_tokens = set(HEX40.findall(historical_bytes.decode('utf-8')))
        visible_historical = [historical_name] if historical_tokens & {
            FROZEN_UPSTREAM_BASELINE, FROZEN_UPSTREAM_TREE} else []
        policy_names = sorted(prefix + 'current-reference-policy.md' for prefix in
                              ('benchmarks/', 'docs/evidence/',
                               'docs/validation/', 'tests/'))
        environment = dict(os.environ, GIT_CONFIG_NOSYSTEM='1',
                           GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT='0')
        for key in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR',
                    'GIT_OBJECT_DIRECTORY', 'GIT_ALTERNATE_OBJECT_DIRECTORIES'):
            environment.pop(key, None)
        with tempfile.TemporaryDirectory(prefix='reference-policy-') as temporary:
            root = Path(temporary)
            subprocess.run(['git', '-C', str(root), 'init', '-q'],
                           capture_output=True, check=True, env=environment, timeout=30)
            historical = root / historical_name
            historical.parent.mkdir(parents=True, exist_ok=True)
            historical.write_bytes(historical_bytes)
            for name in policy_names:
                policy = root / name
                policy.parent.mkdir(parents=True, exist_ok=True)
                policy.write_text('# Current policy\n' + FROZEN_UPSTREAM_BASELINE + '\n',
                                  encoding='utf-8')
            subprocess.run(['git', '-C', str(root), 'add', '--',
                            historical_name, *policy_names], capture_output=True,
                           check=True, env=environment, timeout=30)
            with patch.object(os, 'environ', environment):
                self.assertEqual(unregistered_carriers(root), policy_names)
                # Classifying a current carrier means naming its expected pin.
                with patch.dict(DOCUMENTED_PINS,
                                {name: (FROZEN_UPSTREAM_BASELINE,) for name in policy_names}):
                    self.assertEqual(unregistered_carriers(root), [])
                # The receipt is exempt because of its reviewed identity,
                # not because of its directory or a rewritten historical pin.
                with patch(__name__ + '.RECEIPT_DOCUMENTS',
                           RECEIPT_DOCUMENTS - {historical_name}):
                    self.assertEqual(unregistered_carriers(root),
                                     sorted(policy_names + visible_historical))
                self.assertEqual(unregistered_carriers(root), policy_names)
            self.assertEqual(historical.read_bytes(), historical_bytes)


class CompiledPinTests(unittest.TestCase):
    """A compiled state of the reference pin must not survive its rotation.

    The documented-pin control reads tracked markdown. These carriers compile
    or write the same commit into binaries and generated evidence, where a
    rotated verifier pin leaves the old identity behind unseen.
    """

    def setUp(self):
        self.root = Path(__file__).resolve().parents[1]

    def carrier_text(self, name):
        return (self.root / name).read_text(encoding='utf-8')

    def test_every_compiled_carrier_states_the_verifier_baseline(self):
        missing = ['%s: %s' % (name, pin)
                   for name, pins in COMPILED_PIN_CARRIERS.items()
                   for pin in missing_pins(self.carrier_text(name), pins)]
        self.assertEqual(missing, [], 'compiled reference pin is stale')

    def test_a_compiled_rotation_is_reported(self):
        # The registry is only discriminating if a rotation in any named
        # source's own literal is reported, so rotate it in the carrier.
        for name, pins in COMPILED_PIN_CARRIERS.items():
            text = self.carrier_text(name)
            self.assertEqual(missing_pins(text, pins), [], name)
            for pin in pins:
                rotated = text.replace(pin, '0' * 40)
                self.assertEqual(missing_pins(rotated, pins), [pin], name)

    def test_every_compiled_carrier_states_exactly_its_registered_pins(self):
        # A registered carrier may not also state a reference pin it is not
        # classified with: that passes the missing-pin control above and the
        # unregistered-file scan, because the file itself is registered.
        mismatched = ['%s: %s != %s' % (name, quoted, tuple(pins))
                      for name, pins in sorted(COMPILED_PIN_CARRIERS.items())
                      for quoted in [quoted_reference_pins(self.carrier_text(name))]
                      if quoted != tuple(pins)]
        self.assertEqual(mismatched, [],
                         'compiled carrier pin set is stale or unclassified')

    def test_a_new_compiled_carrier_must_be_registered(self):
        self.assertEqual(unregistered_compiled_carriers(self.root), [],
                         'register the new source or stop compiling the pin')


class PythonPinTests(unittest.TestCase):
    """A Python state of the reference pin must not survive its rotation.

    The documented-pin control reads tracked markdown and the compiled control
    reads C/C++ sources; neither sees a Python module that asserts or emits the
    same commit into generated evidence. Whether a source checks the pin or
    writes it, a stale value is wrong, so every registered source must state
    exactly the reference pins it is classified with.
    """

    def setUp(self):
        self.root = Path(__file__).resolve().parents[1]

    def carrier_text(self, name):
        return (self.root / name).read_text(encoding='utf-8')

    def test_every_python_carrier_states_the_reference_pins(self):
        tested = [(name, quoted_reference_pins(self.carrier_text(name)))
                  for name in sorted(PYTHON_PIN_CARRIERS)]
        self.assertEqual(tested, sorted(PYTHON_PIN_CARRIERS.items()),
                         'python reference pin is stale or unclassified')

    def test_a_python_rotation_is_reported(self):
        for name, pins in PYTHON_PIN_CARRIERS.items():
            text = self.carrier_text(name)
            for pin in pins:
                rotated = text.replace(pin, '0' * 40)
                self.assertEqual(missing_pins(rotated, (pin,)), [pin], name)

    def test_a_new_python_carrier_must_be_registered(self):
        self.assertEqual(unregistered_python_carriers(self.root), [],
                         'register the new source or stop quoting the pin')


if __name__ == '__main__':
    unittest.main()
