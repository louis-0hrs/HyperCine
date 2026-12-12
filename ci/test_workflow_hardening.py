#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
"""Negative controls for ci/workflow_hardening.py (issue #460).

A hardening gate that only ever prints OK proves nothing. Each test below
takes the real workflow texts, applies exactly one mutation that would make a
pinned action, a token permission or a job budget unsafe, and requires the
verifier to report the specific rule that covers it. The unmodified copy must
stay clean, so a rule that fires on everything is caught too.

A workflow reaches a third-party action through its own composite action, so
one test class judges `.github/actions/` the same way and one requires a clean
composite action not to relax any workflow rule.

Run standalone (no CI needed):  python3 ci/test_workflow_hardening.py
Under unittest:                 python3 -m unittest ci.test_workflow_hardening
Both also have to pass under `python3 -O`; the verifier must never depend on
an `assert` statement for a refusal.

PyYAML is required by the verifier itself. A missing PyYAML is reported as a
skip here, never as a pass.
"""

from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import workflow_hardening as wh  # noqa: E402

YAML_AVAILABLE = wh.yaml is not None
BASE = wh.load_texts()
PINS = wh.load_pins()

CHECKOUT = "11d5960a326750d5838078e36cf38b85af677262"
ARTIFACT = "ea165f8d65b6e75b540449e92b4886f43607fa02"
SRC = "ci-cpu.yml"


def texts() -> dict[str, str]:
    return dict(BASE)


def rules(findings: list[wh.Finding]) -> set[str]:
    return {finding.rule for finding in findings}


@unittest.skipUnless(YAML_AVAILABLE, "PyYAML is required by the verifier")
class PinRules(unittest.TestCase):
    def assert_rule(self, expected: str, files: dict[str, str]) -> None:
        caught = rules(wh.verify(files, PINS))
        self.assertIn(expected, caught, f"{expected} did not fire; got {sorted(caught)}")

    def replace(self, old: str, new: str, name: str = SRC) -> dict[str, str]:
        files = texts()
        self.assertIn(old, files[name])
        files[name] = files[name].replace(old, new, 1)
        return files

    def test_repository_workflows_hold(self) -> None:
        self.assertEqual(wh.check_repository(), [])

    def test_mutable_major_tag_is_refused(self) -> None:
        files = self.replace(f"actions/checkout@{CHECKOUT} # v4.4.0", "actions/checkout@v4")
        self.assert_rule("H1", files)

    def test_branch_reference_is_refused(self) -> None:
        files = self.replace(f"actions/checkout@{CHECKOUT} # v4.4.0", "actions/checkout@main")
        self.assert_rule("H1", files)

    def test_short_sha_is_refused(self) -> None:
        files = self.replace(CHECKOUT, CHECKOUT[:12])
        self.assert_rule("H1", files)

    def test_uppercase_sha_is_refused(self) -> None:
        files = self.replace(CHECKOUT, CHECKOUT.upper())
        self.assert_rule("H1", files)

    def test_unlisted_action_is_refused(self) -> None:
        files = self.replace(
            f"actions/checkout@{CHECKOUT} # v4.4.0",
            f"example/not-audited@{CHECKOUT} # v4.4.0",
        )
        self.assert_rule("H4", files)

    def test_pin_drift_is_refused(self) -> None:
        files = self.replace(CHECKOUT, ARTIFACT)
        self.assert_rule("H2", files)

    def test_missing_version_comment_is_refused(self) -> None:
        files = self.replace(f"actions/checkout@{CHECKOUT} # v4.4.0", f"actions/checkout@{CHECKOUT}")
        self.assert_rule("H3", files)

    def test_wrong_version_comment_is_refused(self) -> None:
        files = self.replace(f"actions/checkout@{CHECKOUT} # v4.4.0",
                             f"actions/checkout@{CHECKOUT} # v4.3.1")
        self.assert_rule("H3", files)

    def test_local_action_reference_is_allowed(self) -> None:
        files = self.replace(f"actions/checkout@{CHECKOUT} # v4.4.0", "./.github/actions/build")
        self.assertEqual(wh.verify(files, PINS,
                                  composite(f"actions/checkout@{CHECKOUT} # v4.4.0")), [])

    def test_each_mutation_restores_a_clean_contract(self) -> None:
        """The mutation is the cause: restore the original text and it holds."""
        mutations = (
            (f"actions/checkout@{CHECKOUT} # v4.4.0", "actions/checkout@v4"),
            (CHECKOUT, ARTIFACT),
            (f"actions/checkout@{CHECKOUT} # v4.4.0", f"actions/checkout@{CHECKOUT}"),
        )
        for old, new in mutations:
            with self.subTest(mutation=new):
                self.assertTrue(wh.verify(self.replace(old, new), PINS))
                self.assertEqual(wh.verify(texts(), PINS), [])


@unittest.skipUnless(YAML_AVAILABLE, "PyYAML is required by the verifier")
class PermissionAndBudgetRules(unittest.TestCase):
    def synthetic(self, permissions: str, timeout: str,
                  job_permissions: str = "") -> dict[str, str]:
        pin = f"actions/checkout@{CHECKOUT} # v4.4.0"
        body = [
            "name: Synthetic",
            "on:",
            "  push:",
            permissions,
            "jobs:",
            "  build:",
            "    runs-on: ubuntu-24.04",
            timeout,
            job_permissions,
            "    steps:",
            f"      - uses: {pin}",
            "",
        ]
        return {"synthetic.yml": "\n".join(line for line in body if line != "")}

    def assert_rule(self, expected: str, files: dict[str, str]) -> None:
        caught = rules(wh.verify(files, PINS))
        self.assertIn(expected, caught, f"{expected} did not fire; got {sorted(caught)}")

    def test_read_only_permissions_and_bound_timeout_hold(self) -> None:
        files = self.synthetic("permissions:\n  contents: read", "    timeout-minutes: 10")
        self.assertEqual(wh.verify(files, PINS), [])

    def test_missing_permissions_is_refused(self) -> None:
        files = self.synthetic("# no permissions block", "    timeout-minutes: 10")
        self.assert_rule("H5", files)

    def test_write_permission_is_refused(self) -> None:
        files = self.synthetic("permissions:\n  contents: write", "    timeout-minutes: 10")
        self.assert_rule("H6", files)

    def test_empty_permissions_block_is_refused(self) -> None:
        files = self.synthetic("permissions: {}", "    timeout-minutes: 10")
        self.assert_rule("H5", files)

    def test_permissions_without_contents_read_are_refused(self) -> None:
        files = self.synthetic("permissions:\n  actions: read", "    timeout-minutes: 10")
        self.assert_rule("H5", files)

    def test_read_all_shorthand_is_refused(self) -> None:
        files = self.synthetic("permissions: read-all", "    timeout-minutes: 10")
        self.assert_rule("H5", files)

    def test_job_level_write_is_refused(self) -> None:
        """A job-level block replaces the top-level one, so it can re-grant write."""
        files = self.synthetic("permissions:\n  contents: read", "    timeout-minutes: 10",
                               "    permissions:\n      contents: write")
        self.assert_rule("H6", files)

    def test_job_level_read_only_is_allowed(self) -> None:
        files = self.synthetic("permissions:\n  contents: read", "    timeout-minutes: 10",
                               "    permissions:\n      contents: read")
        self.assertEqual(wh.verify(files, PINS), [])

    def test_none_permission_is_refused(self) -> None:
        files = self.synthetic("permissions:\n  contents: none", "    timeout-minutes: 10")
        self.assert_rule("H6", files)

    def test_missing_timeout_is_refused(self) -> None:
        files = self.synthetic("permissions:\n  contents: read", "# no timeout")
        self.assert_rule("H7", files)

    def test_timeouts_outside_the_bound_are_refused(self) -> None:
        for minutes in ("0", "1", "121", "999", "'10'", "10.5", "true"):
            with self.subTest(minutes=minutes):
                files = self.synthetic("permissions:\n  contents: read",
                                       f"    timeout-minutes: {minutes}")
                caught = rules(wh.verify(files, PINS))
                if minutes == "1":
                    self.assertNotIn("H8", caught)
                else:
                    self.assertIn("H8", caught)

    def test_each_mutation_restores_a_clean_contract(self) -> None:
        clean = self.synthetic("permissions:\n  contents: read", "    timeout-minutes: 10")
        for broken in (
            self.synthetic("# no permissions block", "    timeout-minutes: 10"),
            self.synthetic("permissions:\n  contents: write", "    timeout-minutes: 10"),
            self.synthetic("permissions:\n  contents: read", "# no timeout"),
        ):
            with self.subTest(broken=broken):
                self.assertTrue(wh.verify(broken, PINS))
                self.assertEqual(wh.verify(clean, PINS), [])


@unittest.skipUnless(YAML_AVAILABLE, "PyYAML is required by the verifier")
class FailClosed(unittest.TestCase):
    def test_unmodellable_documents_are_refused(self) -> None:
        documents = {
            "list.yml": "- just\n- a list\n",
            "empty.yml": "",
            "jobs.yml": "permissions:\n  contents: read\njobs:\n  build: scalar\n",
            "steps.yml": "permissions:\n  contents: read\njobs:\n  build:\n    timeout-minutes: 10"
                        "\n    steps: scalar\n",
        }
        for name, text in documents.items():
            with self.subTest(name=name):
                caught = rules(wh.verify({name: text}, PINS))
                self.assertIn("H9", caught)

    def test_raw_and_parsed_uses_disagree_fails_closed(self) -> None:
        """A `uses:` line inside a run block is not a step; the mismatch stops us."""
        text = (
            "permissions:\n  contents: read\njobs:\n  build:\n    timeout-minutes: 10\n"
            "    steps:\n      - name: print\n        run: |\n"
            f"          uses: actions/checkout@{CHECKOUT} # v4.4.0\n"
        )
        caught = rules(wh.verify({"synthetic.yml": text}, PINS))
        self.assertIn("H9", caught)

    def test_unusable_manifest_never_passes(self) -> None:
        documents = {
            "schema": "not json",
            "empty": "{}",
            "no-schema": '{"actions": {}, "timeouts": {"min_minutes": 1, "max_minutes": 9}}',
            "tag-sha": '{"schema": 1, "actions": {"actions/checkout": '
                       '{"version": "v4.4.0", "sha": "v4"}}, '
                       '"timeouts": {"min_minutes": 1, "max_minutes": 9}}',
            "bad-version": '{"schema": 1, "actions": {"actions/checkout": '
                           '{"version": "v4", "sha": "' + CHECKOUT + '"}}, '
                           '"timeouts": {"min_minutes": 1, "max_minutes": 9}}',
            "empty-bound": '{"schema": 1, "actions": {"actions/checkout": '
                           '{"version": "v4.4.0", "sha": "' + CHECKOUT + '"}}, '
                           '"timeouts": {"min_minutes": 10, "max_minutes": 10}}',
        }
        with tempfile.TemporaryDirectory() as directory:
            for name, document in documents.items():
                path = os.path.join(directory, name + ".json")
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(document)
                with self.subTest(name=name), self.assertRaises(SystemExit):
                    wh.load_pins(path)

    def test_findings_never_echo_an_untrusted_value(self) -> None:
        marker = "PRIVATE_TOKEN_460"
        files = dict(BASE)
        files[SRC] = files[SRC].replace(
            f"actions/checkout@{CHECKOUT} # v4.4.0",
            f"actions/checkout@{CHECKOUT} # {marker}",
            1,
        )
        findings = wh.verify(files, PINS)
        self.assertTrue(findings)
        rendered = "\n".join(finding.describe() for finding in findings)
        self.assertNotIn(marker, rendered)
        self.assertNotIn(os.path.abspath(os.curdir), rendered)


COMPOSITE = ".github/actions/build/action.yml"


def composite(uses: str) -> dict[str, str]:
    """One local composite action definition that references `uses`."""
    return {
        COMPOSITE: (
            "name: build\n"
            "description: local composite action\n"
            "runs:\n"
            "  using: composite\n"
            "  steps:\n"
            "    - name: setup\n"
            f"      uses: {uses}\n"
        )
    }


@unittest.skipUnless(YAML_AVAILABLE, "PyYAML is required by the verifier")
class CompositeActionRules(unittest.TestCase):
    """A workflow can reach a third-party action through its own composite action.

    The workflow reference is `./.github/actions/build`, which is this
    repository's code and is skipped; the action that definition runs is not.
    """

    def assert_rule(self, expected: str, files: dict[str, str]) -> None:
        caught = rules(wh.verify(BASE, PINS, files))
        self.assertIn(expected, caught, f"{expected} did not fire; got {sorted(caught)}")

    def test_audited_pin_inside_a_composite_action_holds(self) -> None:
        self.assertEqual(
            wh.verify(BASE, PINS, composite(f"actions/checkout@{CHECKOUT} # v4.4.0")), []
        )

    def test_mutable_tag_inside_a_composite_action_is_refused(self) -> None:
        self.assert_rule("H1", composite("actions/checkout@v4"))

    def test_short_sha_inside_a_composite_action_is_refused(self) -> None:
        self.assert_rule("H1", composite(f"actions/checkout@{CHECKOUT[:12]} # v4.4.0"))

    def test_pin_drift_inside_a_composite_action_is_refused(self) -> None:
        self.assert_rule("H2", composite(f"actions/checkout@{ARTIFACT} # v4.4.0"))

    def test_missing_comment_inside_a_composite_action_is_refused(self) -> None:
        self.assert_rule("H3", composite(f"actions/checkout@{CHECKOUT}"))

    def test_unlisted_action_inside_a_composite_action_is_refused(self) -> None:
        self.assert_rule("H4", composite(f"example/not-audited@{CHECKOUT} # v1.0.0"))

    def test_local_reference_inside_a_composite_action_is_allowed(self) -> None:
        """Nested local steps require a unique admitted definition too."""
        actions = composite("./.github/actions/nested/other")
        actions[".github/actions/nested/other/action.yaml"] = composite(
            f"actions/checkout@{CHECKOUT} # v4.4.0")[COMPOSITE]
        self.assertEqual(wh.verify(BASE, PINS, actions), [])

    def test_unmodellable_composite_action_is_refused(self) -> None:
        for text in ("- a list\n", "", "runs:\n  using: composite\n",
                     "runs: composite\n"):
            with self.subTest(text=text):
                caught = rules(wh.verify(BASE, PINS, {"action.yml": text}))
                self.assertIn("H9", caught)

    def test_raw_and_parsed_uses_disagree_inside_a_composite_action(self) -> None:
        text = (
            "name: build\nruns:\n  using: composite\n  steps:\n"
            "    - name: print\n      shell: bash\n      run: |\n"
            f"          uses: actions/checkout@{CHECKOUT} # v4.4.0\n"
        )
        caught = rules(wh.verify(BASE, PINS, {"action.yml": text}))
        self.assertIn("H9", caught)

    def test_a_composite_action_cannot_exempt_the_workflows(self) -> None:
        """Adding one clean local action must not relax any workflow rule."""
        clean = composite(f"actions/checkout@{CHECKOUT} # v4.4.0")
        self.assertEqual(wh.verify(BASE, PINS, clean), [])
        broken_workflows = dict(BASE)
        broken_workflows[SRC] = broken_workflows[SRC].replace(
            f"actions/checkout@{CHECKOUT} # v4.4.0", "actions/checkout@v4", 1
        )
        caught = rules(wh.verify(broken_workflows, PINS, clean))
        self.assertIn("H1", caught)

    def test_each_mutation_restores_a_clean_contract(self) -> None:
        broken = (
            composite("actions/checkout@v4"),
            composite(f"actions/checkout@{ARTIFACT} # v4.4.0"),
            composite(f"actions/checkout@{CHECKOUT}"),
            composite(f"example/not-audited@{CHECKOUT} # v1.0.0"),
        )
        for files in broken:
            with self.subTest(files=files):
                self.assertTrue(wh.verify(BASE, PINS, files))
                self.assertEqual(
                    wh.verify(BASE, PINS, composite(f"actions/checkout@{CHECKOUT} # v4.4.0")), []
                )

    def test_repository_scan_reads_the_action_directory(self) -> None:
        """A new composite action is discovered from disk, not declared anywhere."""
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "build")
            os.mkdir(path)
            with open(os.path.join(path, "action.yml"), "w", encoding="utf-8") as handle:
                handle.write(composite("actions/checkout@v4")[COMPOSITE])
            found = wh.check_repository(wh.WORKFLOW_DIR, wh.PINS_PATH, directory)
            self.assertIn("H1", rules(found))
            self.assertEqual(
                wh.check_repository(wh.WORKFLOW_DIR, wh.PINS_PATH,
                                    os.path.join(directory, "absent")), [])


@unittest.skipUnless(YAML_AVAILABLE, "PyYAML is required by the verifier")
class LocalActionAdmission(unittest.TestCase):
    def workflow(self, reference):
        files = dict(BASE)
        files[SRC] = files[SRC].replace(
            f"actions/checkout@{CHECKOUT} # v4.4.0", reference, 1)
        return files

    def test_outside_canonical_tree_is_refused_even_when_definition_is_known(self):
        definition = composite(f"actions/checkout@{CHECKOUT} # v4.4.0")[COMPOSITE]
        for reference in ("./ci/example-action", "./actions/build"):
            with self.subTest(reference=reference):
                actions = {reference[2:] + "/action.yml": definition}
                self.assertIn("H10", rules(wh.verify(self.workflow(reference), PINS, actions)))

    def test_missing_definition_is_refused(self):
        self.assertIn("H10", rules(wh.verify(self.workflow("./.github/actions/build"), PINS)))

    def test_two_definition_names_are_ambiguous(self):
        actions = composite(f"actions/checkout@{CHECKOUT} # v4.4.0")
        actions[COMPOSITE[:-3] + "yaml"] = actions[COMPOSITE]
        self.assertIn("H10", rules(wh.verify(self.workflow("./.github/actions/build"), PINS, actions)))

    def test_noncanonical_path_segments_are_refused(self):
        for tail in ("../other", "nested/../../ci", "./build", "build/", "nested//build",
                     "nested\\build", "${{ inputs.action }}"):
            with self.subTest(tail=tail):
                reference = "./.github/actions/" + tail
                actions = {reference[2:] + "/action.yml": composite(
                    f"actions/checkout@{CHECKOUT} # v4.4.0")[COMPOSITE]}
                self.assertIn("H10", rules(wh.verify(self.workflow(reference), PINS, actions)))

    def test_nested_escape_or_missing_definition_is_refused(self):
        for reference in ("./ci/example-action", "./.github/actions/missing",
                          "./.github/actions/../outside"):
            with self.subTest(reference=reference):
                actions = composite(reference)
                self.assertIn("H10", rules(wh.verify(
                    self.workflow("./.github/actions/build"), PINS, actions)))

    def test_noncomposite_definition_is_not_admitted(self):
        actions = composite(f"actions/checkout@{CHECKOUT} # v4.4.0")
        actions[COMPOSITE] = actions[COMPOSITE].replace("using: composite", "using: node20")
        self.assertIn("H9", rules(wh.verify(self.workflow("./.github/actions/build"), PINS, actions)))

    def test_on_disk_outside_reference_fails_and_in_tree_reference_passes(self):
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workflows = root / ".github" / "workflows"
            actions = root / ".github" / "actions"
            workflows.mkdir(parents=True)
            outside = root / "ci" / "example-action"
            outside.mkdir(parents=True)
            (outside / "action.yml").write_text(composite("actions/checkout@v4")[COMPOSITE])
            workflow = workflows / SRC
            workflow.write_text(self.workflow("./ci/example-action")[SRC])
            self.assertIn("H10", rules(wh.check_repository(str(workflows), wh.PINS_PATH, str(actions))))
            build = actions / "build"
            build.mkdir(parents=True)
            (build / "action.yml").write_text(composite(
                f"actions/checkout@{CHECKOUT} # v4.4.0")[COMPOSITE])
            workflow.write_text(self.workflow("./.github/actions/build")[SRC])
            self.assertEqual(wh.check_repository(str(workflows), wh.PINS_PATH, str(actions)), [])
            (build / "action.yml").write_text(composite("./ci/example-action")[COMPOSITE])
            self.assertIn("H10", rules(wh.check_repository(str(workflows), wh.PINS_PATH, str(actions))))


@unittest.skipUnless(YAML_AVAILABLE, "PyYAML is required by the verifier")
class UnusableInputStatus(unittest.TestCase):
    def test_unusable_input_exits_2(self) -> None:
        documents = {"missing": None, "not-json": "not json"}
        with tempfile.TemporaryDirectory() as directory:
            for name, document in documents.items():
                path = os.path.join(directory, name + ".json")
                if document is not None:
                    with open(path, "w", encoding="utf-8") as handle:
                        handle.write(document)
                noise = io.StringIO()
                with contextlib.redirect_stderr(noise):
                    with self.subTest(name=name), self.assertRaises(SystemExit) as caught:
                        wh.load_pins(path)
                self.assertEqual(caught.exception.code, 2)
                self.assertIn("unusable", noise.getvalue())


if __name__ == "__main__":
    unittest.main()
