# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.

"""The #160 all-channel readiness claims must stay true of the frozen tree.

These tests do not decode anything. They pin the source-level facts the
2026-10-28 report rests on, so a rebase that silently repairs one of them shows
up as a red test instead of a stale handoff.
"""
from contextlib import redirect_stderr, redirect_stdout
from functools import partial
import importlib.util
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True

TOOL = Path(__file__).resolve().parents[1] / "tools/rca160_all_channel_contract.py"
spec = importlib.util.spec_from_file_location("rca160_all_channel_contract", TOOL)
contract = importlib.util.module_from_spec(spec)
spec.loader.exec_module(contract)
selftest_spec = importlib.util.spec_from_file_location(
    "rca160_all_channel_selftest", TOOL.with_name("rca160_all_channel_selftest.py"))
selftest = importlib.util.module_from_spec(selftest_spec)
selftest_spec.loader.exec_module(selftest)

_REPORT = None


def validated_report():
    """Derive the read-only contract report once per test process.

    The twelve read-only tests all inspect the same frozen tree; validate()
    re-runs its Git verification and source scans on every call. The first
    result is reused within this process only: the mutation and fresh-process
    controls derive the report from their own tree.
    """
    global _REPORT
    if _REPORT is None:
        _REPORT = contract.validate()
    return _REPORT


class ReleasedPredicateTests(unittest.TestCase):
    def test_released_predicate_is_the_equality_form(self):
        report = validated_report()
        self.assertEqual(report["macro"]["define_line"], 230)
        self.assertEqual(
            report["macro"]["expression"],
            "((wavelet)->band_valid_flags == (wavelet)->band_started_flags)")

    def test_strict_mask_form_survives_only_as_a_comment(self):
        report = validated_report()
        self.assertEqual(report["macro"]["strict_form_commented_at"], 229)

    def test_flag_space_is_exhausted_not_sampled(self):
        report = validated_report()
        space = report["flag_space"]
        self.assertEqual(space["pairs_examined"], 256)
        self.assertEqual(space["released_accepted"], 16)
        self.assertEqual(space["released_accepted_without_lowpass"], 8)
        self.assertIn("0xE/0xE", space["released_without_lowpass_pairs"])

    def test_strict_predicate_accepts_no_band0_absent_pair(self):
        report = validated_report()
        self.assertEqual(report["flag_space"]["strict_accepted_without_lowpass"], 0)


class GuardClassificationTests(unittest.TestCase):
    def test_all_transform_bands_valid_is_hollow(self):
        report = validated_report()
        guard = report["guards"]["AllTransformBandsValid"]
        self.assertEqual(guard["status"], "hollow")
        self.assertEqual(guard["context"], "if DEBUG || 1")

    def test_lowpass_check_is_assert_only_and_never_compiled(self):
        report = validated_report()
        guard = report["guards"]["AllLowpassBandsValid"]
        self.assertEqual(guard["status"], "assert-only")
        self.assertEqual(guard["context"], "if DEBUG")
        self.assertEqual(report["guards"]["_DEBUG_defined_in_build_files"], [])


class PublicationOrderTests(unittest.TestCase):
    def test_valid_flags_are_published_under_the_lock(self):
        report = validated_report()
        writers = report["writers"]
        self.assertEqual(len(writers["valid_flags_locks"]), 1)

    def test_started_flags_are_published_without_a_lock(self):
        report = validated_report()
        writers = report["writers"]
        self.assertEqual(writers["started_flags_locks"], [])
        self.assertEqual(writers["delayed_thread_start"], "1")

    def test_admission_decides_under_the_lock_and_rechecks_after_it(self):
        report = validated_report()
        admission = report["admission"]
        self.assertLess(admission["decision_line"], admission["unlock_line"])
        self.assertLess(admission["unlock_line"], admission["recheck_after_unlock_line"])

    def test_publication_follows_the_inverse_transform_in_both_branches(self):
        report = validated_report()
        publication = report["publication"]
        calls = publication["inverse_transform_lines"]
        publishes = publication["publish_lines"]
        self.assertEqual(len(calls), 2)
        for index, call in enumerate(calls):
            following = [n for n in publishes if n > call]
            self.assertTrue(following, "no publication follows the transform at %d" % call)
            if index + 1 < len(calls):
                later_guard = min((n for n in publication["readiness_guards"] if n > call),
                                  default=None)
                if later_guard is not None:
                    self.assertLess(following[0], later_guard)


class ScopeTests(unittest.TestCase):
    def test_temporal_and_highpass_branches_remain_ungated(self):
        report = validated_report()
        ungated = report["ungated"]
        self.assertFalse(ungated["temporal_runtime_band0_check"])
        self.assertEqual(len(ungated["frame_publish_lines"]), 2)

    def test_frozen_tree_is_untouched(self):
        report = validated_report()
        self.assertEqual(report["upstream_tree"], "clean")


class ReportReuseControls(unittest.TestCase):
    """The per-process report reuse must not mask a re-derived or changed tree."""

    def test_repeated_reads_derive_the_report_once(self):
        calls = []

        def counting_validate():
            calls.append(1)
            return {"verdict": "SYNTHETIC_CONTROL"}

        with patch.object(sys.modules[__name__], "_REPORT", None), \
                patch.object(contract, "validate", counting_validate):
            first = validated_report()
            second = validated_report()
            third = validated_report()
        self.assertEqual(len(calls), 1)
        self.assertIs(first, second)
        self.assertIs(first, third)

    def test_fresh_process_rejects_a_mutated_tree(self):
        """A fresh process must re-derive the report from its own tree.

        The same mutation the self-test applies is rejected when a new process
        imports this module with RCA160_ROOT pointing at the scratch tree; a
        cache persisted across processes, or not bound to the tree, would reuse
        the earlier green report and return 0.
        """
        entry = selftest.CASES[0]
        validated_report()
        with tempfile.TemporaryDirectory(prefix="rca160-fresh-") as temp:
            root = Path(temp)
            selftest.build_scratch(root)
            selftest.apply_mutation(root, entry, selftest.normalise)
            script = (
                "import sys\n"
                "sys.path.insert(0, sys.argv[1])\n"
                "import test_rca160_all_channel_contract as module\n"
                "module.validated_report()\n")
            result = subprocess.run(
                [sys.executable, "-B", "-c", script,
                 str(Path(__file__).resolve().parent)],
                capture_output=True, text=True, timeout=120,
                env=dict(os.environ, RCA160_ROOT=str(root),
                         PYTHONDONTWRITEBYTECODE="1"))
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(entry["expected"], result.stderr)


class FrozenTreeBindingTests(unittest.TestCase):
    """Committed upstream drift must not read as a clean frozen tree.

    ``git status --porcelain upstream/`` is empty for a change that was
    committed, so a status that reads only that output accepts a rewritten SDK.
    Each fixture pins its pristine tree before any mutation and delegates to
    the real verifier. The old probe sees neither committed edit nor addition.
    """

    @classmethod
    def setUpClass(cls):
        cls.environment = dict(os.environ, GIT_CONFIG_NOSYSTEM="1",
                               GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                    "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME",
                    "GIT_COMMITTER_EMAIL"):
            cls.environment.pop(key, None)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rca160-binding-")
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name) / "repository"
        self.repo.mkdir()
        self.git("init", "-q")
        for key, value in (("user.name", "HyperCine Test"),
                           ("user.email", "test@users.noreply.github.com"),
                           ("commit.gpgsign", "false"), ("core.autocrlf", "false"),
                           ("core.hooksPath", "disabled-test-hooks")):
            self.git("config", key, value)
        (self.repo / "upstream").mkdir()
        self.reference = self.repo / "upstream" / "reference.txt"
        self.pristine_bytes = b"frozen reference\n"
        self.reference.write_bytes(self.pristine_bytes)
        self.git("add", "--", "upstream")
        self.git("commit", "-qm", "test: synthetic frozen reference")
        tree = self.git("rev-parse", "HEAD:upstream").strip().decode("ascii")
        verifier = contract._frozen_tree_verifier()
        self.fixture_verifier = SimpleNamespace(
            verify_upstream=partial(verifier.verify_upstream, expected_tree=tree))

    def git(self, *arguments):
        result = subprocess.run(["git", "-C", str(self.repo), *arguments],
                                capture_output=True, env=self.environment, timeout=30)
        self.assertEqual(result.returncode, 0, "synthetic Git fixture command failed")
        return result.stdout

    def porcelain_probe(self):
        """The removed implementation: it reads the worktree, not the tree."""
        result = subprocess.run(
            ["git", "-C", str(self.repo), "status", "--porcelain", "upstream/"],
            capture_output=True, text=True, env=self.environment, timeout=30)
        self.assertEqual(result.returncode, 0, "synthetic Git probe failed")
        return "clean" if not result.stdout.strip() else "dirty"

    def report_status(self):
        with patch.dict(os.environ, self.environment, clear=True), \
                patch.object(contract, "_frozen_tree_verifier",
                             return_value=self.fixture_verifier):
            return contract.upstream_status(self.repo)

    def test_pristine_fixture_is_clean(self):
        self.assertEqual(self.porcelain_probe(), "clean")
        self.assertEqual(self.report_status(), "clean")

    def test_committed_modification_with_clean_status_is_not_clean(self):
        self.assertEqual(self.report_status(), "clean")
        self.reference.write_bytes(b"changed reference\n")
        self.git("add", "--", "upstream")
        self.git("commit", "-qm", "test: synthetic committed drift")
        self.assertEqual(self.porcelain_probe(), "clean")
        self.assertEqual(self.report_status(), "dirty")

    def test_committed_addition_with_clean_status_is_not_clean(self):
        self.assertEqual(self.report_status(), "clean")
        (self.repo / "upstream" / "extra.h").write_bytes(b"extra\n")
        self.git("add", "--", "upstream")
        self.git("commit", "-qm", "test: synthetic committed addition")
        self.assertEqual(self.porcelain_probe(), "clean")
        self.assertEqual(self.report_status(), "dirty")

    def test_staged_drift_is_dirty_with_pristine_worktree_bytes(self):
        self.assertEqual(self.report_status(), "clean")
        self.reference.write_bytes(b"changed reference\n")
        self.git("add", "--", "upstream")
        self.reference.write_bytes(self.pristine_bytes)
        self.assertEqual(self.report_status(), "dirty")
        self.git("restore", "--staged", "--", "upstream/reference.txt")
        self.assertEqual(self.report_status(), "clean")

    def test_uncommitted_modification_stays_dirty_until_restored(self):
        self.assertEqual(self.report_status(), "clean")
        self.reference.write_bytes(b"changed reference\n")
        self.assertEqual(self.porcelain_probe(), "dirty")
        self.assertEqual(self.report_status(), "dirty")
        self.reference.write_bytes(self.pristine_bytes)
        self.assertEqual(self.report_status(), "clean")

    def test_unavailable_git_is_non_clean_without_diagnostics(self):
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(output), \
                patch.object(subprocess, "run", side_effect=FileNotFoundError(str(self.repo))):
            self.assertEqual(self.report_status(), "dirty")
        self.assertEqual(output.getvalue(), "")

    def test_unavailable_verifier_is_non_clean_without_diagnostics(self):
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(output), \
                patch.object(contract, "_frozen_tree_verifier",
                             side_effect=FileNotFoundError(str(self.repo))):
            self.assertEqual(contract.upstream_status(self.repo), "unknown")
        self.assertEqual(output.getvalue(), "")


class SelfTestTests(unittest.TestCase):
    def apply_with_python39_path_api(self, original, entry):
        # Keep this regression effective on newer hosted Python too: Python 3.9
        # Path.write_text has no newline parameter, while Path.open does.
        write_text = Path.write_text
        path_open = Path.open
        writes = []

        def python39_write_text(path, data, encoding=None, errors=None):
            return write_text(path, data, encoding=encoding, errors=errors)

        def checked_open(path, mode="r", *args, **kwargs):
            if mode == "w":
                self.assertEqual(kwargs.get("encoding"), "utf-8")
                self.assertEqual(kwargs.get("newline"), "\n")
                writes.append(path)
            return path_open(path, mode, *args, **kwargs)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / entry["file"]
            path.write_bytes(original)
            with patch.object(Path, "write_text", python39_write_text), \
                    patch.object(Path, "open", checked_open):
                mutated, previous = selftest.apply_mutation(root, entry, selftest.normalise)
                self.assertEqual(path.read_bytes(), mutated.encode("utf-8"))
                self.assertNotIn(b"\r", path.read_bytes())
                selftest.write_lf(path, previous)
            self.assertEqual(writes, [path, path])
            self.assertEqual(path.read_bytes(), previous.encode("utf-8"))
            return mutated, previous

    def test_replacement_mutation_writes_utf8_lf_with_python39_api(self):
        entry = dict(name="replace", file="fixture.txt", old="old-é", new="new-ä", occurrences=1)
        mutated, previous = self.apply_with_python39_path_api(
            "head\r\nold-é\r\ntail\r\n".encode("utf-8"), entry)
        self.assertEqual(previous, "head\nold-é\ntail\n")
        self.assertEqual(mutated, "head\nnew-ä\ntail\n")

    def test_insert_mutation_writes_utf8_lf_with_python39_api(self):
        entry = dict(name="insert", file="fixture.txt", insert_before_each="anchor-é",
                     insert_line="insert-ä", occurrences=2)
        mutated, previous = self.apply_with_python39_path_api(
            "  anchor-é\r\n\tanchor-é\r\n".encode("utf-8"), entry)
        self.assertEqual(previous, "  anchor-é\n\tanchor-é\n")
        self.assertEqual(mutated, "  insert-ä\n  anchor-é\n\tinsert-ä\n\tanchor-é\n")

    def test_every_mutation_is_rejected_for_its_stated_reason(self):
        """The checker must disagree with the prose when the tree moves.

        Run as a subprocess because the self-test spawns one per mutation; its
        own output names each case, so a wrong-reason rejection is visible
        rather than hidden behind an aggregate exit code.
        """
        result = subprocess.run([sys.executable, str(TOOL), "--self-test"],
                                capture_output=True, text=True, timeout=600)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("RCA160-SELFTEST: PASS", result.stdout)
        self.assertNotIn("WRONG-REASON", result.stdout)
        self.assertNotIn("SURVIVED", result.stdout)


if __name__ == "__main__":
    unittest.main()
