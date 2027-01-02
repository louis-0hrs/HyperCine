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

import csv
import copy
import io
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
import generate_leaderboard as generate_tables
import neon_sessions
import phase3a2c
import research
import studies
import windows_sessions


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


class SourceBinding(RecordTest):
    def test_metric_changes_with_valid_hash(self):
        for field in phase3a2c.METRICS:
            with self.subTest(field=field):
                path = self.build(lambda r: r["measurement"].update({field: r["measurement"][field] + 1}))
                self.assert_refused(path, "SEM_SOURCE_ROW", "/measurement/" + field)

    def test_scaled_fps_with_unchanged_artifact(self):
        def scale(record):
            for key in ("min_fps", "mean_fps", "median_fps", "max_fps"):
                record["measurement"][key] *= 2

        path = self.build(scale)
        self.assert_refused(path, "SEM_SOURCE_ROW", "/measurement/median_fps")
        with mock.patch.object(validator, "check_artifact_identity", return_value=None):
            self.assert_accepted(path)

    def test_context_is_bound(self):
        for group, key, value in (
                ("environment", "cpu", "Another CPU"), ("environment", "gpu_model", "Another GPU"),
                ("environment", "logical_processors", 42), ("environment", "ram_bytes", 4096),
                ("environment", "os", "Another OS"), ("environment", "ac_online", 0),
                ("build", "compiler_version", "99"), ("build", "config", "Debug"),
                ("dataset", "unique_cycle", 99), ("codec", "quality", "FilmScan1"),
                ("measurement", "trials", 7), ("measurement", "verification_frames", 12),
                ("measurement", "graph_mode", True), ("measurement", "slot_count", 2),
                ("measurement", "first_measured_logical_frame_index", 5),
                ("build", "nvidia_driver", "0.0"), ("environment", "vram_bytes", 4096)):
            with self.subTest(group=group, key=key):
                path = self.build(lambda r: r[group].update({key: value}))
                self.assert_refused(path, "SEM_SOURCE_ROW", "/" + group + "/" + key)

    def test_other_valid_mode_is_not_a_substitute(self):
        path = self.build(lambda r: r["measurement"].update(input_mode="DeviceInput"))
        self.assert_refused(path, "SEM_SOURCE_ROW", "/measurement/median_fps")

    def test_class_excludes_hardware_and_includes_contract(self):
        record = load_base()
        expected = phase3a2c.comparison_class(record)
        record["environment"].update(cpu="Different CPU", gpu_model="Different GPU")
        self.assertEqual(expected, phase3a2c.comparison_class(record))
        for group, key in (("measurement", "input_mode"), ("measurement", "slot_count"),
                           ("codec", "operation"), ("codec", "quality"), ("dataset", "generator")):
            other = load_base()
            other[group][key] = "changed"
            self.assertNotEqual(expected, phase3a2c.comparison_class(other))

    def check_cli(self, raw, expected_rule):
        path = self.root / ARTIFACT
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        digest = hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()
        record = self.build(lambda r: r["provenance"].update(artifact_sha256=digest))
        output = io.StringIO()
        # Pin the mutant itself so a digest mismatch cannot mask the refusal.
        with mock.patch.object(phase3a2c, "DIGEST", digest), redirect_stdout(output):
            self.assertEqual(1, validator.main([str(record), "--repo-root", str(self.root)]))
        self.assertIn(expected_rule, output.getvalue())
        self.assertNotIn("Traceback", output.getvalue())

    def test_strict_hash_valid_artifacts(self):
        for raw in (b'{"a":1,"a":2}', b'{"a":{"x":1,"x":1}}', b'{"x":NaN}',
                    b'{"x":Infinity}', b'{"x":-Infinity}', b'{"x":1e999}',
                    b'[]', b'null', b'{"x":', b'{"x":"\xff"}'):
            with self.subTest(raw=raw):
                self.check_cli(raw, "SEM_ARTIFACT_IDENTITY")

    def test_duplicate_in_complete_artifact(self):
        raw = (REPO_ROOT / ARTIFACT).read_bytes()
        first = raw.index(b"{") + 1
        duplicate = raw[:first] + b'"canonical":true,' + raw[first:]
        self.check_cli(duplicate, "SEM_ARTIFACT_IDENTITY")

    def test_parent_change_after_read(self):
        path = self.root / ARTIFACT
        path.parent.mkdir()
        path.write_bytes(b'{"a":1}')
        original = validator._inspect
        calls = 0

        def changed_parent(name, directory=False):
            nonlocal calls
            identity = original(name, directory)
            if directory:
                calls += 1
                if calls == 2:
                    return identity[:1] + (identity[1] + 1,) + identity[2:]
            return identity

        with mock.patch.object(validator, "_inspect", side_effect=changed_parent):
            with self.assertRaisesRegex(ValueError, "changed"):
                validator.artifact_snapshot(self.root, ARTIFACT)

    def test_missing_ambiguous_malformed_and_wrong_rows(self):
        original, _ = validator.artifact_snapshot(REPO_ROOT, ARTIFACT)
        match = phase3a2c.one(original["headline_summary"], resolution="1080p",
                              input_mode=phase3a2c.MODES[0])
        for replacement in ([], [match, match], [None], [dict(match, median_fps=99)],
                            [dict(match, measured_frames=7)], [dict(match, input_mode="DeviceInput")]):
            with self.subTest(replacement=str(replacement)[:60]):
                raw = json.dumps(dict(original, headline_summary=replacement)).encode()
                self.check_cli(raw, "SEM_SOURCE_ROW")

    def test_one_open_and_limit(self):
        original = validator.os.open
        with mock.patch.object(validator.os, "open", wraps=original) as opened:
            _, digest = validator.artifact_snapshot(REPO_ROOT, ARTIFACT)
        self.assertEqual(phase3a2c.DIGEST, digest)
        self.assertEqual(1, opened.call_count)
        with mock.patch.object(validator, "MAX_ARTIFACT_BYTES", 16):
            self.assert_refused(RECORD, "SEM_ARTIFACT_IDENTITY", "/provenance/artifact_path")

    def test_unsafe_paths(self):
        for relative in ("outside.json", "benchmarks/../outside.json", "/outside.json",
                         "benchmarks\\outside.json", "benchmarks/file.json:stream",
                         "benchmarks//file.json", "benchmarks/a/./file.json"):
            with self.subTest(relative=relative):
                with self.assertRaises(ValueError):
                    validator.artifact_snapshot(self.root, relative)

    def test_link_and_parent_link(self):
        target = self.root / "outside"
        target.mkdir()
        (target / "source.json").write_bytes(b"{}")
        directory = self.root / "benchmarks"
        try:
            directory.symlink_to(target, target_is_directory=True)
        except OSError as error:
            self.skipTest("symlinks unavailable: %s" % error)
        with self.assertRaisesRegex(ValueError, "links"):
            validator.artifact_snapshot(self.root, "benchmarks/source.json")
        if sys.platform == "win32":
            directory.rmdir()
        else:
            directory.unlink()
        directory.mkdir()
        (directory / "source.json").symlink_to(target / "source.json")
        with self.assertRaisesRegex(ValueError, "links"):
            validator.artifact_snapshot(self.root, "benchmarks/source.json")

    def test_replacement_after_inspection(self):
        path = self.root / ARTIFACT
        path.parent.mkdir()
        path.write_bytes(b'{"a":1}')
        replacement = self.root / "replacement"
        replacement.write_bytes(b'{"a":2}')
        original = validator.os.open

        def replace_before_open(name, flags):
            replacement.replace(name)
            return original(name, flags)

        with mock.patch.object(validator.os, "open", side_effect=replace_before_open):
            with self.assertRaisesRegex(ValueError, "changed"):
                validator.artifact_snapshot(self.root, ARTIFACT)


class Database(RecordTest):
    def test_historical_rates_with_legacy_float_sum(self):
        def legacy_sum(values):
            total = 0
            for value in values:
                total += value
            return total

        with mock.patch.object(research, "sum", legacy_sum, create=True):
            result = generate_tables.outputs()["m2-speed.csv"]
        self.assertEqual(result, (HERE / "m2-speed.csv").read_text(encoding="utf-8"))

    def test_offline_writers_use_utf8_lf(self):
        import import_phase3a2c as importer
        for module, attribute, expected in ((importer, "SUBMISSIONS", importer.records()),
                                            (generate_tables, "HERE", generate_tables.outputs())):
            with mock.patch.object(module, attribute, self.root):
                for flag in ("--write", "--check"):
                    with mock.patch.object(sys, "argv", ["tool", flag]):
                        module.main()
            for name, body in expected.items():
                self.assertEqual((self.root / name).read_bytes(), body.encode("utf-8"))
                self.assertNotIn("\r", body)

    def test_duplicate_source_and_record_id(self):
        self.build()
        self.build(lambda r: r.update(record_id="another-record"))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            generate_tables.submissions(self.root)
        self.build(stem="copied-record")
        with self.assertRaisesRegex(ValueError, "SEM_RECORD_ID"):
            generate_tables.submissions(self.root)

    def test_deterministic_outputs_and_separate_classes(self):
        first = generate_tables.outputs()
        self.assertEqual(first, generate_tables.outputs())
        self.assertEqual(16, len(first))
        rows = list(csv.DictReader(io.StringIO(first["windows.csv"])))
        self.assertEqual(12, len(rows))
        self.assertEqual(12, len({r["Class"] for r in rows}))
        self.assertEqual({"FilmScan3"}, {r["Quality"] for r in rows})
        self.assertNotIn("ProRes", first["windows.csv"])
        self.assertNotIn("BGRA", first["m2-speed.csv"])
        metal = list(csv.DictReader(io.StringIO(first["metal-4k.csv"])))
        self.assertEqual(8, len(metal))
        self.assertEqual({"CPU NEON", "Metal"}, {r["Path"] for r in metal})
        self.assertEqual(4, len({r["Class"] for r in metal}))
        self.assertEqual([2] * 4, sorted(
            sum(r["Class"] == label for r in metal) for label in {r["Class"] for r in metal}))
        self.assertEqual({"3840"}, {r["Width"] for r in metal})
        controls = list(csv.DictReader(io.StringIO(first["metal-4k-controls.csv"])))
        self.assertEqual(8, len(controls))
        self.assertEqual(8, len({r["Class"] for r in controls}))
        self.assertEqual({"E2E serial, hash-off diagnostic",
                          "Overlap pipeline slot (not E2E)"}, {r["Scope"] for r in controls})
        kernel = list(csv.DictReader(io.StringIO(first["wavelet-kernel.csv"])))
        self.assertEqual(12, len(kernel))
        self.assertEqual({"host", "device"}, {r["Lane"] for r in kernel})
        self.assertEqual({"pinned", "pageable", "host"}, {r["Input"] for r in kernel})
        self.assertNotIn("Metal", first["wavelet-kernel.csv"])
        self.assertNotIn("wavelet", first["metal-4k.csv"].lower())
        for name, body in first.items():
            self.assertEqual(body, (HERE / name).read_text(encoding="utf-8"))

    def test_research_recalculation(self):
        rates, quality = research.tables()
        self.assertEqual((20, 40), (len(rates), len(quality)))
        self.assertAlmostEqual(rates[2][4], 14.240425083616312)
        self.assertAlmostEqual(rates[8][4], 428.3418384895937)
        self.assertEqual(4, sum(row[0] == "VT decode" for row in rates))
        self.assertEqual(8, sum(row[0] == "CLI roundtrip" for row in rates))
        self.assertTrue(any("zero SSE" in row for row in quality))
        data, _ = validator.artifact_snapshot(REPO_ROOT, research.PATH)
        data["speed_batches"].append(data["speed_batches"][0])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            research.speed(data)


class NeonSessions(RecordTest):
    def setUp(self):
        super().setUp()
        self.source = (REPO_ROOT / neon_sessions.PATH).read_bytes().replace(b"\r\n", b"\n")

    def test_exact_projection_and_comparison_classes(self):
        files = generate_tables.outputs()
        self.assertIn("neon-sessions.csv", files)
        data = list(csv.reader(io.StringIO(files["neon-sessions.csv"])))
        self.assertEqual([row[1:] for row in data],
                         list(csv.reader(io.StringIO(self.source.decode("ascii")))))
        self.assertEqual(49, len(data))
        classes = {}
        for label, _, _, width, height, quality, isa, policy, *rest in data[1:]:
            self.assertRegex(label, r"^session-[0-9a-f]{64}$")
            classes.setdefault((width, height, quality, policy), []).append((isa, label))
        self.assertEqual(24, len(classes))
        self.assertEqual(24, len({r[0] for r in data[1:]}))
        for pair in classes.values():
            self.assertEqual(["scalar", "neon"], [isa for isa, _ in pair])
            self.assertEqual(pair[0][1], pair[1][1])
            self.assertEqual(1, files["neon-sessions.md"].count(pair[0][1][:15]))

    def test_lf_pin_and_malformed_source(self):
        path = self.root / neon_sessions.PATH
        path.parent.mkdir(parents=True)
        for eol in (b"\n", b"\r\n"):
            path.write_bytes(self.source.replace(b"\n", eol))
            self.assertEqual(neon_sessions.table(), neon_sessions.table(self.root))
        for changed in (self.source + b"\n", self.source.replace(b"64.908707", b"64.908708"),
                        self.source[:250], b"0" * 32769):
            path.write_bytes(changed)
            with self.assertRaises(ValueError):
                neon_sessions.table(self.root)
        path.unlink()
        path.mkdir()
        with self.assertRaises(ValueError):
            neon_sessions.table(self.root)

    def test_published_pins_and_session_pairs(self):
        notes = (HERE / "RESEARCH.md").read_text(encoding="utf-8")
        for value in (neon_sessions.CODEC, neon_sessions.HARNESS, neon_sessions.DIGEST):
            self.assertIn(value, notes)
        page = generate_tables.sessions()[0]
        pairs = [line.split(" | ") for line in page.splitlines() if line.startswith("| session-")]
        source = list(csv.DictReader(io.StringIO(self.source.decode("ascii"))))
        self.assertEqual(len(pairs), 24)
        for cells, scalar, neon in zip(pairs, source[::2], source[1::2]):
            self.assertEqual(cells[1:4], [scalar["width"] + "×" + scalar["height"], scalar["quality"],
                                         "full" if scalar["coefficient_hash"] == "full" else "off"])
            expected = [format(float(row[key]), precision)
                        for key, precision in (("fps", ".2f"), ("median_ms", ".3f"), ("p95_ms", ".3f"))
                        for row in (scalar, neon)]
            self.assertEqual([cell.rstrip(" |") for cell in cells[4:]], expected)

    def test_schema_window_and_order(self):
        lines = self.source.splitlines(keepends=True)
        for bad in (lines[1:], lines[:-1], lines + lines[-1:], lines[:1] + lines[2:3] + lines[1:2] + lines[3:],
                    lines[:2] + lines[1:2] + lines[3:], [lines[0].replace(b"runs", b"frames")] + lines[1:]):
            with self.assertRaises(ValueError):
                neon_sessions.rows(b"".join(bad))
        for key, value in ((0, "4"), (1, "95"), (2, "3840"), (3, "1088"), (4, "high"),
                           (5, "neon"), (6, "diagnostic_off"), (14, "0"), (14, "661585921"),
                           (15, "A" * 64), (15, "a" * 64)):
            self.change(key, value)

    def change(self, index, value):
        lines = self.source.splitlines()
        first = lines[1].decode("ascii").split(",")
        first[index] = value
        lines[1] = ",".join(first).encode("ascii")
        with self.subTest(column=index, value=value), self.assertRaises(ValueError):
            neon_sessions.rows(b"\n".join(lines) + b"\n")

    def test_rates_and_latency_order(self):
        for i in range(7, 14):
            for bad in ("NaN", "inf", "0.0", "-1.0", "1.0012345", "=1+2", "1,2"):
                self.change(i, bad)
        for i, bad in ((7, "64.908710"), (8, "134.594699"), (9, "15.0"), (10, "20.0"),
                       (11, "15.406260"), (12, "13.0"), (13, "17.0")):
            self.change(i, bad)

    def test_trace_group_identity_and_class_independence(self):
        a, b = [self.source.splitlines()[i].split(b",")[-1] for i in (1, 5)]
        with self.assertRaises(ValueError):
            neon_sessions.rows(self.source.replace(a, b))
        changed = self.source.replace(a, b"a" * 64).replace(b"38.516625", b"38.616625")
        self.assertEqual([r[0] for r in neon_sessions.rows(self.source)],
                         [r[0] for r in neon_sessions.rows(changed)])


class Studies(RecordTest):
    def evidence(self, path):
        data, _ = validator.artifact_snapshot(REPO_ROOT, path)
        return data

    def test_evidence_pins_and_merged_copy(self):
        metal, metal_digest = validator.artifact_snapshot(REPO_ROOT, studies.METAL_PATH)
        kernel, kernel_digest = validator.artifact_snapshot(REPO_ROOT, studies.KERNEL_PATH)
        self.assertEqual(studies.METAL_DIGEST, metal_digest)
        self.assertEqual(studies.KERNEL_DIGEST, kernel_digest)
        self.assertEqual(studies.METAL_SOURCE_COMMIT, metal["commit"])
        self.assertEqual(studies.METAL_SOURCE_TREE, metal["tree"])
        self.assertEqual(studies.METAL_CPP_SHA256, metal["benchmark_cpp_sha256"])
        self.assertTrue(studies.evidence_matches_merged_source())
        rows, controls, kernel_rows = studies.tables()
        self.assertEqual((8, 8, 12), (len(rows), len(controls), len(kernel_rows)))

    def test_kernel_pin_is_documented(self):
        notes = (HERE / "RESEARCH.md").read_text(encoding="utf-8")
        self.assertIn(studies.KERNEL_CODE_COMMIT, notes)
        self.assertIn(studies.KERNEL_CODE_TREE, notes)

    def test_merged_copy_identity_is_line_ending_independent(self):
        body = b'{"a": 1}\n'
        for source_eol, copy_eol in ((b"\n", b"\n"), (b"\n", b"\r\n"),
                                     (b"\r\n", b"\n"), (b"\r\n", b"\r\n")):
            with self.subTest(source=source_eol, copy=copy_eol):
                root = self.root / ("eol-%d-%d" % (len(source_eol), len(copy_eol)))
                source = root / studies.KERNEL_SOURCE_PATH
                copy = root / studies.KERNEL_PATH
                source.parent.mkdir(parents=True)
                copy.parent.mkdir(parents=True)
                source.write_bytes(body.replace(b"\n", source_eol))
                copy.write_bytes(body.replace(b"\n", copy_eol))
                self.assertTrue(studies.evidence_matches_merged_source(root))
                copy.write_bytes(body.replace(b"\n", copy_eol).replace(b"1", b"2"))
                self.assertFalse(studies.evidence_matches_merged_source(root))

    def test_metal_projection_and_tamper_controls(self):
        data = self.evidence(studies.METAL_PATH)
        rows = studies.metal_rows(data)
        self.assertEqual(8, len(rows))
        flat = [r for r in rows if r[2] == "flat mid-gray"]
        self.assertEqual({"CPU NEON", "Metal"}, {r[1] for r in flat})
        self.assertEqual(flat[0][0], flat[1][0])
        metal_row = next(r for r in flat if r[1] == "Metal")
        self.assertAlmostEqual(25.82336, metal_row[7])
        self.assertAlmostEqual(38.72462, metal_row[12])
        controls = studies.metal_control_rows(data)
        self.assertEqual(8, len(controls))
        self.assertEqual(8, len({r[0] for r in controls}))

        bad = copy.deepcopy(data)
        bad["scenarios"][5]["metal"]["fps"] = 1.0
        with self.assertRaisesRegex(ValueError, "rate disagrees"):
            studies.metal_rows(bad)
        bad = copy.deepcopy(data)
        bad["packet_equality"] = "FAIL"
        with self.assertRaisesRegex(ValueError, "unreviewed Metal"):
            studies.metal_rows(bad)
        bad = copy.deepcopy(data)
        bad["scenarios"][1]["scenario"] = 0
        with self.assertRaisesRegex(ValueError, "duplicate"):
            studies.metal_rows(bad)
        bad = copy.deepcopy(data)
        bad["scenarios"][0]["width"] = 1280
        with self.assertRaisesRegex(ValueError, "scenario 0 shape"):
            studies.metal_rows(bad)
        bad = copy.deepcopy(data)
        bad["scenarios"][3]["frames_per_trial"] = 32
        with self.assertRaisesRegex(ValueError, "scenario 3 window"):
            studies.metal_rows(bad)
        bad = copy.deepcopy(data)
        bad["scenarios"][2]["warm_n"] = 85
        with self.assertRaisesRegex(ValueError, "scenario 2 window"):
            studies.metal_rows(bad)
        bad = copy.deepcopy(data)
        bad["scenarios"][2]["warm_n"] = 84.0
        with self.assertRaisesRegex(ValueError, "scenario 2 window"):
            studies.metal_rows(bad)
        bad = copy.deepcopy(data)
        bad["scenarios"][1]["metal"]["fps"] = 1.0
        with self.assertRaisesRegex(ValueError, "scenario 1 metal rate disagrees"):
            studies.metal_rows(bad)
        bad = copy.deepcopy(data)
        bad["scenarios"][4]["cpu"]["min_ms"] = 999.0
        with self.assertRaisesRegex(ValueError, "latency order"):
            studies.metal_rows(bad)
        bad = copy.deepcopy(data)
        bad["scenarios"][2]["ordered_input_sha256"] = "abc"
        with self.assertRaisesRegex(ValueError, "scenario 2 input digest"):
            studies.metal_rows(bad)
        bad = copy.deepcopy(data)
        bad["scenarios"][0]["metal"]["first_frame_mean_ms"] = 0
        with self.assertRaisesRegex(ValueError, "first_frame_mean_ms"):
            studies.metal_rows(bad)
        bad = copy.deepcopy(data)
        bad["scenarios"][5]["overlap_slots"]["warm_n"] = 0
        with self.assertRaisesRegex(ValueError, "overlap-slot window"):
            studies.metal_control_rows(bad)
        bad = copy.deepcopy(data)
        bad["scenarios"][5]["metal_hash_off"]["fps"] = 1.0
        with self.assertRaisesRegex(ValueError, "hash-off"):
            studies.metal_control_rows(bad)

    def test_kernel_projection_and_tamper_controls(self):
        data = self.evidence(studies.KERNEL_PATH)
        rows = studies.kernel_rows(data)
        self.assertEqual(12, len(rows))
        self.assertEqual(12, len({r[0] for r in rows}))
        cpu = next(r for r in rows if r[3] == 128 and r[2] == "CPU scalar")
        self.assertAlmostEqual(0.11655, cpu[7])
        self.assertEqual("host", cpu[1])
        self.assertEqual("", cpu[14])
        self.assertEqual(4, len({r[3:5] for r in rows}))
        self.assertEqual({"cpu_scalar", "cuda"}, {r[16] for r in rows})
        self.assertEqual({"device", "host"}, {r[1] for r in rows})
        self.assertNotEqual(
            next(r for r in rows if r[3:5] == (128, 24) and r[2] == "CUDA pinned")[0],
            next(r for r in rows if r[3:5] == (128, 24) and r[2] == "CUDA pageable")[0])

        bad = copy.deepcopy(data)
        bad["measurements"][1] = copy.deepcopy(bad["measurements"][0])
        with self.assertRaisesRegex(ValueError, "duplicate kernel"):
            studies.kernel_rows(bad)
        bad = copy.deepcopy(data)
        bad["measurements"][0]["h2d_staging_bytes"] = 1
        with self.assertRaisesRegex(ValueError, "pinned input has staging"):
            studies.kernel_rows(bad)
        bad = copy.deepcopy(data)
        bad["measurements"][0]["band_count"] = 29
        with self.assertRaisesRegex(ValueError, "band count"):
            studies.kernel_rows(bad)
        bad = copy.deepcopy(data)
        bad["selection"][0]["milliseconds"] = 9.0
        with self.assertRaisesRegex(ValueError, "selection value"):
            studies.kernel_rows(bad)


class WindowsSessions(unittest.TestCase):
    def setUp(self):
        self.source = (REPO_ROOT / windows_sessions.PATH).read_bytes().replace(b"\r\n", b"\n")

    def change(self, row_index, col_index, value):
        lines = self.source.splitlines()
        cols = lines[row_index].decode("ascii").split(",")
        cols[col_index] = value
        lines[row_index] = ",".join(cols).encode("ascii")
        with self.subTest(row=row_index, col=col_index, value=value), self.assertRaises(ValueError):
            windows_sessions.rows(b"\n".join(lines) + b"\n")

    def test_pin_count_and_rendered_tables(self):
        self.assertEqual(hashlib.sha256(self.source).hexdigest(), windows_sessions.DIGEST)
        data = windows_sessions.table()
        self.assertEqual(len(data), windows_sessions.ROW_COUNT)
        self.assertEqual(len({r[0] for r in data}), windows_sessions.ROW_COUNT)
        page, csv_text = generate_tables.win_sessions()
        self.assertEqual((HERE / "windows-sessions.md").read_text(encoding="utf-8"), page)
        self.assertEqual((HERE / "windows-sessions.csv").read_text(encoding="utf-8"), csv_text)
        # Keep scratch and SDK-backed scopes distinct from SDK-free standalone.
        scopes = {r[2] for r in data}
        self.assertEqual(scopes, {"sdk_free_standalone", "scratch_experiment", "sdk_backed_separate"})

    def test_class_excludes_pr_commit_and_measured_values(self):
        lines = self.source.splitlines()
        cols = lines[1].decode("ascii").split(",")
        cols[2] = "999"
        cols[3] = "a" * 40
        cols[10] = "100.000000"
        cols[15] = "10.0000"
        lines[1] = ",".join(cols).encode("ascii")
        self.assertEqual([r[0] for r in windows_sessions.rows(self.source)],
                         [r[0] for r in windows_sessions.rows(b"\n".join(lines) + b"\n")])

    def test_tamper_controls(self):
        lines = self.source.splitlines(keepends=True)
        for bad in (lines[1:], lines[:-1], lines + lines[-1:], lines[:2] + lines[1:2] + lines[3:],
                    [lines[0].replace(b"study", b"lane")] + lines[1:]):
            with self.assertRaises(ValueError):
                windows_sessions.rows(b"".join(bad))
        for col, bad in (
            (0, "unknown_study"), (1, "production"), (2, "bad!"), (3, "A" * 40),
            (5, "0"), (8, "partial"), (9, "0"), (10, "0.000000"),
            (10, "NaN"), (11, "inf"), (12, "bad"), (13, "1.23"),
            (14, "6"), (15, "999.0000"), (16, "1.0000"), (17, "bad path"),
        ):
            self.change(1, col, bad)
        # Non-separate SDK-backed or scratch rows must be rejected.
        self.change(29, 1, "sdk_free_standalone")
        self.change(12, 1, "sdk_free_standalone")


if __name__ == "__main__":
    unittest.main(verbosity=2)
