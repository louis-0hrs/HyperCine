# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Controls for benchmarks/public/validate.py.

Not registered with CTest: `benchmarks/public/` is documentation, schema and a stdlib tool, and this
slice does not add registrations to the standalone gate inventory. Run it directly:

    python -B benchmarks/public/test_validate.py

Every refusal control below is a record that must not be published as a valid benchmark result. Each
semantic rule in the validator has one mapped control, and the mutation control removes the rule to
prove that the mapped control is what notices the missing check.
"""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
VALIDATOR = HERE / "validate.py"
SCHEMA = HERE / "schema-v1.json"
RECORD = HERE / "submissions" / "windows-ryzen9-7940hs-rtx4090-cpu-baseline.json"
ARTIFACT = "benchmarks/phase3a2c_release_candidate.json"

sys.path.insert(0, str(HERE))
import validate as validator


def load_base():
    return json.loads(RECORD.read_text(encoding="utf-8"))


class RecordTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def build(self, mutate=None, stem=None, text=None):
        record = load_base()
        if mutate is not None:
            mutate(record)
        stem = stem or record["record_id"]
        path = self.root / (stem + ".json")
        body = json.dumps(record, indent=2, allow_nan=True) if text is None else text
        path.write_bytes(body.encode("utf-8"))
        return path

    def refused(self, path, repo_root=REPO_ROOT):
        report = validator.validate(path, SCHEMA, repo_root)
        return {(rule, field) for rule, field, _message in report.errors}

    def assert_refused(self, path, rule, field):
        refused = self.refused(path)
        self.assertIn((rule, field), refused, "expected %s at %s, got %s" % (rule, field, sorted(refused)))

    def assert_accepted(self, path, repo_root=REPO_ROOT):
        refused = self.refused(path, repo_root)
        self.assertEqual(set(), refused, "expected acceptance, got %s" % (sorted(refused),))


class SchemaTest(RecordTest):
    def test_schema_is_draft_2020_12(self):
        schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
        self.assertEqual("https://json-schema.org/draft/2020-12/schema", schema["$schema"])

    def test_record_carries_exactly_the_required_root_fields(self):
        schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
        self.assertEqual(set(schema["required"]), set(load_base()))

    def test_every_schema_field_is_documented(self):
        schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
        readme = (HERE / "README.md").read_text(encoding="utf-8")
        names = set()

        def walk(node):
            if isinstance(node, dict):
                for key, value in node.get("properties", {}).items():
                    names.add(key)
                    walk(value)
                if "items" in node:
                    walk(node["items"])

        walk(schema)
        undocumented = sorted(name for name in names if name not in readme)
        self.assertEqual([], undocumented, "schema fields without a README mapping: %s" % undocumented)

    def test_every_semantic_rule_has_a_mapped_control(self):
        source = VALIDATOR.read_text(encoding="utf-8")
        controls = Path(__file__).read_text(encoding="utf-8")
        rules = sorted(set(part for part in source.split('"') if part.startswith("SEM_")))
        self.assertTrue(rules)
        unmapped = [rule for rule in rules if rule not in controls]
        self.assertEqual([], unmapped, "rules without a mapped control: %s" % unmapped)

    def test_published_record_is_accepted(self):
        self.assert_accepted(RECORD)

    def test_published_record_binds_the_committed_artifact(self):
        record = load_base()
        artifact = (REPO_ROOT / record["provenance"]["artifact_path"]).read_bytes()
        measured = validator.hashlib.sha256(artifact.replace(b"\r\n", b"\n")).hexdigest()
        self.assertEqual(record["provenance"]["artifact_sha256"], measured)


class RefusalTest(RecordTest):
    def test_file_dataset_without_sha_is_refused(self):
        def mutate(record):
            record["dataset"].update({"kind": "file", "content_sha256": None, "bytes": 65536})

        self.assert_refused(self.build(mutate), "SEM_DATASET_IDENTITY", "/dataset/content_sha256")

    def test_file_dataset_without_bytes_is_refused(self):
        def mutate(record):
            record["dataset"].update({"kind": "file", "content_sha256": "0" * 64, "bytes": None})

        self.assert_refused(self.build(mutate), "SEM_DATASET_IDENTITY", "/dataset/bytes")

    def test_record_without_any_dataset_identity_is_refused(self):
        def mutate(record):
            record["dataset"].update({"generator": None, "definition": None})

        path = self.build(mutate)
        self.assert_refused(path, "SEM_DATASET_IDENTITY", "/dataset/generator")
        self.assert_refused(path, "SEM_DATASET_IDENTITY", "/dataset/definition")

    def test_synthetic_dataset_without_generator_is_refused(self):
        def mutate(record):
            record["dataset"]["generator"] = None

        self.assert_refused(self.build(mutate), "SEM_DATASET_IDENTITY", "/dataset/generator")

    def test_synthetic_dataset_without_definition_is_refused(self):
        def mutate(record):
            record["dataset"]["definition"] = None

        self.assert_refused(self.build(mutate), "SEM_DATASET_IDENTITY", "/dataset/definition")

    def test_synthetic_dataset_may_not_carry_a_content_hash(self):
        def mutate(record):
            record["dataset"]["content_sha256"] = "a" * 64

        self.assert_refused(self.build(mutate), "SEM_DATASET_IDENTITY", "/dataset/content_sha256")

    def test_record_without_comparison_class_is_refused(self):
        def mutate(record):
            del record["environment"]["comparison_class"]

        self.assert_refused(self.build(mutate), "SCHEMA_REQUIRED", "/environment/comparison_class")

    def test_group_name_is_not_a_comparison_class(self):
        def mutate(record):
            record["environment"]["comparison_class"] = "all"

        self.assert_refused(self.build(mutate), "SEM_COMPARISON_CLASS", "/environment/comparison_class")

    def test_record_with_verification_not_performed_is_refused(self):
        def mutate(record):
            record["measurement"]["verification_performed"] = False

        self.assert_refused(self.build(mutate), "SEM_VERIFICATION_GATING", "/measurement/verification_performed")

    def test_pass_without_verified_equivalence_is_refused(self):
        def mutate(record):
            record["provenance"]["benchmark_equivalence_verified"] = False

        path = self.build(mutate)
        self.assert_refused(path, "SEM_VERIFICATION_GATING", "/measurement/verified_quality")
        self.assert_refused(path, "SEM_ARTIFACT_IDENTITY", "/provenance/benchmark_equivalence_verified")

    def test_zero_is_not_an_unknown_environment_value(self):
        def mutate(record):
            record["environment"].update(
                {
                    "cpu": "unknown",
                    "os": "",
                    "ram_bytes": 0,
                    "ac_online": -1,
                    "environment_complete": True,
                }
            )

        path = self.build(mutate)
        self.assert_refused(path, "SEM_ENVIRONMENT_COMPLETENESS", "/environment/ram_bytes")
        self.assert_refused(path, "SEM_ENVIRONMENT_COMPLETENESS", "/environment/cpu")
        self.assert_refused(path, "SEM_ENVIRONMENT_COMPLETENESS", "/environment/os")
        self.assert_refused(path, "SEM_ENVIRONMENT_COMPLETENESS", "/environment/ac_online")
        self.assert_refused(path, "SCHEMA_MINIMUM", "/environment/ram_bytes")

    def test_declared_unknown_field_must_hold_an_unknown_marker(self):
        def mutate(record):
            record["environment"]["unknown_fields"] = ["cpu"]
            record["environment"]["environment_complete"] = False

        self.assert_refused(self.build(mutate), "SEM_ENVIRONMENT_COMPLETENESS", "/environment/cpu")

    def test_complete_environment_with_unknown_marker_is_refused(self):
        def mutate(record):
            record["environment"]["cpu"] = None

        self.assert_refused(self.build(mutate), "SEM_ENVIRONMENT_COMPLETENESS", "/environment/cpu")

    def test_nan_measurement_is_refused(self):
        def mutate(record):
            record["measurement"]["mean_latency_ms"] = float("nan")

        self.assert_refused(self.build(mutate), "SEM_MEASUREMENT_FINITE", "/measurement/mean_latency_ms")

    def test_inverted_fps_spread_is_refused(self):
        def mutate(record):
            record["measurement"].update({"min_fps": 90.0, "median_fps": 63.0, "mean_fps": 64.0, "max_fps": 95.0})

        self.assert_refused(self.build(mutate), "SEM_MEASUREMENT_ORDER", "/measurement/median_fps")

    def test_mean_outside_fps_extrema_is_refused(self):
        def mutate(record):
            record["measurement"]["mean_fps"] = 100.0

        self.assert_refused(self.build(mutate), "SEM_MEASUREMENT_ORDER", "/measurement/mean_fps")

    def test_inverted_sample_bytes_is_refused(self):
        def mutate(record):
            record["measurement"].update(
                {"min_sample_bytes": 900000, "mean_sample_bytes": 1757179, "max_sample_bytes": 100000}
            )

        self.assert_refused(self.build(mutate), "SEM_MEASUREMENT_ORDER", "/measurement/mean_sample_bytes")

    def test_measured_frames_must_match_the_dataset_window(self):
        def mutate(record):
            record["measurement"]["measured_frames"] = 24

        self.assert_refused(self.build(mutate), "SEM_MEASUREMENT_FRAMES", "/measurement/measured_frames")

    def test_artifact_digest_mismatch_is_refused(self):
        def mutate(record):
            record["provenance"]["artifact_sha256"] = "0" * 64

        self.assert_refused(self.build(mutate), "SEM_ARTIFACT_IDENTITY", "/provenance/artifact_sha256")

    def test_artifact_schema_mismatch_is_refused(self):
        def mutate(record):
            record["provenance"]["artifact_schema"] = "3.1"

        self.assert_refused(self.build(mutate), "SEM_ARTIFACT_IDENTITY", "/provenance/artifact_schema")

    def test_artifact_source_commit_mismatch_is_refused(self):
        def mutate(record):
            record["provenance"]["benchmarked_source_commit"] = "f" * 40

        self.assert_refused(
            self.build(mutate), "SEM_ARTIFACT_IDENTITY", "/provenance/benchmarked_source_commit"
        )

    def test_artifact_path_outside_the_repository_is_refused(self):
        def mutate(record):
            record["provenance"]["artifact_path"] = "../outside.json"

        path = self.build(mutate)
        self.assert_refused(path, "SEM_ARTIFACT_IDENTITY", "/provenance/artifact_path")
        self.assert_refused(path, "SCHEMA_PATTERN", "/provenance/artifact_path")

    def test_missing_artifact_is_refused(self):
        def mutate(record):
            record["provenance"]["artifact_path"] = "benchmarks/absent-artifact.json"

        self.assert_refused(self.build(mutate), "SEM_ARTIFACT_IDENTITY", "/provenance/artifact_path")

    def test_undeclared_field_is_refused(self):
        def mutate(record):
            record["ranking"] = 1

        self.assert_refused(self.build(mutate), "SCHEMA_ADDITIONAL", "/ranking")

    def test_record_id_must_match_the_file_name(self):
        path = self.build(stem="renamed-record-without-matching-id")
        self.assert_refused(path, "SEM_RECORD_ID_NAME", "/record_id")

    def test_duplicate_key_is_refused(self):
        body = RECORD.read_text(encoding="utf-8").replace(
            '"record_schema":', '"record_id": "duplicate-record-id-here",\n  "record_schema":', 1
        )
        path = self.build(text=body)
        self.assert_refused(path, "SEM_DUPLICATE_KEY", "/record_id")

    def test_record_without_a_declared_limit_is_refused(self):
        def mutate(record):
            record["limits"] = []

        self.assert_refused(self.build(mutate), "SCHEMA_MIN_ITEMS", "/limits")


class PortabilityTest(RecordTest):
    def test_checkout_line_endings_do_not_change_the_verdict(self):
        lf = (REPO_ROOT / ARTIFACT).read_bytes().replace(b"\r\n", b"\n")
        crlf = lf.replace(b"\n", b"\r\n")
        self.assertNotEqual(lf, crlf)
        self.assertNotEqual(
            hashlib.sha256(crlf).hexdigest(),
            load_base()["provenance"]["artifact_sha256"],
            "a raw working-tree digest must not be the bound digest, or the scope is meaningless",
        )

        for endings, body in (("lf", lf), ("crlf", crlf)):
            with self.subTest(endings=endings):
                root = self.root / endings
                mirrored = root / ARTIFACT
                mirrored.parent.mkdir(parents=True)
                mirrored.write_bytes(body)
                self.assert_accepted(RECORD, repo_root=root)

    def test_record_bytes_may_be_crlf_too(self):
        body = RECORD.read_text(encoding="utf-8").replace("\n", "\r\n")
        path = self.build(text=body)
        self.assert_accepted(path)


class CommandLineTest(RecordTest):
    def run_cli(self, *arguments):
        completed = subprocess.run(
            [sys.executable, "-B", str(VALIDATOR)] + [str(argument) for argument in arguments],
            capture_output=True,
            text=True,
            check=False,
        )
        return completed.returncode, completed.stdout + completed.stderr

    def test_valid_record_exits_zero(self):
        code, output = self.run_cli(RECORD)
        self.assertEqual(0, code, output)
        self.assertIn("VALID windows-ryzen9-7940hs-rtx4090-cpu-baseline", output)

    def test_refused_record_exits_one_and_names_the_field(self):
        def mutate(record):
            record["environment"]["comparison_class"] = "all"

        code, output = self.run_cli(self.build(mutate))
        self.assertEqual(1, code, output)
        self.assertIn("SEM_COMPARISON_CLASS", output)
        self.assertIn("/environment/comparison_class:", output)
        self.assertEqual([], [line for line in output.splitlines() if line.startswith("VALID")])

    def test_missing_record_exits_two(self):
        with redirect_stdout(_Discard()):
            code = validator.main([str(self.root / "absent.json")])
        self.assertEqual(2, code)


class _Discard:
    def write(self, _text):
        return None

    def flush(self):
        return None


class MutationTest(RecordTest):
    MUTANTS = (
        (
            "check_dataset_identity",
            lambda record: record["dataset"].update({"kind": "file", "content_sha256": None, "bytes": 65536}),
            "SEM_DATASET_IDENTITY",
        ),
        (
            "check_measurement_order",
            lambda record: record["measurement"].update({"min_fps": 90.0, "max_fps": 95.0}),
            "SEM_MEASUREMENT_ORDER",
        ),
        (
            "check_measurement_frames",
            lambda record: record["measurement"].update({"measured_frames": 24}),
            "SEM_MEASUREMENT_FRAMES",
        ),
        (
            "check_environment_completeness",
            lambda record: record["environment"].update({"ram_bytes": 0}),
            "SEM_ENVIRONMENT_COMPLETENESS",
        ),
        (
            "check_comparison_class",
            lambda record: record["environment"].update({"comparison_class": "global"}),
            "SEM_COMPARISON_CLASS",
        ),
        (
            "check_verification_gating",
            lambda record: record["measurement"].update({"verification_performed": False}),
            "SEM_VERIFICATION_GATING",
        ),
        (
            "check_artifact_identity",
            lambda record: record["provenance"].update({"artifact_sha256": "0" * 64}),
            "SEM_ARTIFACT_IDENTITY",
        ),
        (
            "check_measurement_numbers",
            lambda record: record["measurement"].update({"mean_latency_ms": float("nan")}),
            "SEM_MEASUREMENT_FINITE",
        ),
    )

    def test_removing_a_rule_lets_its_control_record_through(self):
        for name, mutate, rule in self.MUTANTS:
            with self.subTest(rule=rule):
                path = self.build(mutate)
                rules = {applied for applied, _field in self.refused(path)}
                self.assertIn(rule, rules, "%s must notice its own control record" % name)

                with mock.patch.object(validator, name, lambda *arguments, **keywords: None):
                    mutated_rules = {applied for applied, _field in self.refused(path)}
                self.assertNotIn(
                    rule,
                    mutated_rules,
                    "%s is load-bearing: removing it must drop %s" % (name, rule),
                )

    def test_rule_functions_exist(self):
        for name, _mutate, _rule in self.MUTANTS:
            self.assertTrue(callable(getattr(validator, name, None)), "%s is missing" % name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
