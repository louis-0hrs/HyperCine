# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.

"""The recorded RCA-159 witness must survive recomputation and stay sanitized."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import sys

sys.dont_write_bytecode = True

spec = importlib.util.spec_from_file_location(
    "rca159_witness_contract", Path(__file__).resolve().parents[1] / "tools/rca159_witness_contract.py")
contract = importlib.util.module_from_spec(spec)
spec.loader.exec_module(contract)


def evidence():
    return contract.load(contract.EVIDENCE)


def protocol():
    return contract.load(contract.PROTOCOL)


class RepositoryRecordTests(unittest.TestCase):
    def test_committed_records_validate(self):
        result = contract.validate()
        self.assertEqual(result["controls"], 4)
        self.assertAlmostEqual(result["witness_p_two_sided"], 2.1e-06)

    def test_published_p_value_is_recomputed_not_trusted(self):
        document = evidence()
        document["witness"]["contingency"]["counts"] = [[3, 1], [0, 56]]
        with self.assertRaises(contract.ContractError):
            contract.validate_evidence(document)

    def test_arm_totals_must_close(self):
        document = evidence()
        document["rate_arms"]["arms"][0]["modal"] += 1
        with self.assertRaises(contract.ContractError):
            contract.validate_evidence(document)

    def test_only_the_uninstrumented_arm_may_be_quoted_as_a_rate(self):
        document = evidence()
        document["rate_arms"]["arms"][2]["quotable_as_rate"] = True
        with self.assertRaises(contract.ContractError):
            contract.validate_evidence(document)

    def test_withdrawn_claim_must_still_be_contradicted(self):
        document = evidence()
        for frame in document["withdrawn_hypotheses"][0]["contradicting_observations"]["frames"]:
            frame["early_accept_events"] = 1
            frame["planes_moved"] = ["B", "G", "R"]
            frame["channel_changed_percent"] = {"B": 100.0, "G": 100.0, "R": 100.0}
        with self.assertRaises(contract.ContractError):
            contract.validate_evidence(document)

    def test_hash_domains_must_close(self):
        document = evidence()
        document["hash_domains"]["entries"][1]["bytes"] -= 1
        with self.assertRaises(contract.ContractError):
            contract.validate_evidence(document)

    def test_private_output_may_not_claim_a_rehash(self):
        document = evidence()
        document["hash_domains"]["recomputed_here"] = True
        with self.assertRaises(contract.ContractError):
            contract.validate_evidence(document)

    def test_rate_contrast_must_match_the_arms_it_summarises(self):
        document = evidence()
        document["rate_arms"]["arms"][2]["divergent"] = 9
        document["rate_arms"]["arms"][2]["modal"] = 51
        with self.assertRaises(contract.ContractError):
            contract.validate_evidence(document)

    def test_rate_contrast_rows_must_name_their_arms_in_order(self):
        document = evidence()
        document["rate_arms"]["traced_vs_uninstrumented"]["rows"] = [
            "uninstrumented", "buffered_recorder"]
        with self.assertRaises(contract.ContractError):
            contract.validate_evidence(document)

    def test_witness_population_must_equal_the_contingency_total(self):
        for population in (1, 99):
            document = evidence()
            document["witness"]["population"]["fresh_processes"] = population
            with self.assertRaises(contract.ContractError):
                contract.validate_evidence(document)

    def test_sentinel_byte_value_must_fit_in_one_byte(self):
        document = evidence()
        document["hash_domains"]["entries"][1]["sentinel_byte_value"] = 999
        with self.assertRaises(contract.ContractError):
            contract.validate_evidence(document)

    def test_unsanitized_host_path_is_refused(self):
        document = evidence()
        # Built from parts so the fixture itself carries no literal share path.
        document["provenance"]["instrumentation"] = "C:" + chr(92) + "work" + chr(92) + "golden"
        with self.assertRaises(contract.ContractError):
            contract.validate_evidence(document)

    def test_unsanitized_host_path_is_refused_as_a_json_key(self):
        document = evidence()
        document["provenance"]["C:" + chr(92) + "work" + chr(92) + "golden"] = "recorded"
        with self.assertRaises(contract.ContractError):
            contract.validate_evidence(document)

    def test_non_claims_must_be_explicitly_false(self):
        document = evidence()
        document["non_claims"]["pixel_oracle_qualified"] = "no"
        with self.assertRaises(contract.ContractError):
            contract.validate_evidence(document)


class PreregistrationTests(unittest.TestCase):
    def test_preregistration_must_predate_execution(self):
        document = protocol()
        document["executed"] = True
        with self.assertRaises(contract.ContractError):
            contract.validate_protocol(document, evidence())

    def test_all_four_controls_are_required(self):
        document = protocol()
        document["controls"] = document["controls"][:3]
        with self.assertRaises(contract.ContractError):
            contract.validate_protocol(document, evidence())

    def test_tracked_upstream_change_may_not_be_permitted(self):
        document = protocol()
        document["patch_requirement"]["tracked_upstream_change_permitted"] = True
        with self.assertRaises(contract.ContractError):
            contract.validate_protocol(document, evidence())

    def test_both_admission_predicates_are_required(self):
        document = protocol()
        document["patch_requirement"]["checked_at"] = ["worker_dequeue"]
        with self.assertRaises(contract.ContractError):
            contract.validate_protocol(document, evidence())

    def test_guarded_arm_must_actually_carry_the_guard(self):
        document = protocol()
        document["arms"][1]["guard_enabled"] = False
        with self.assertRaises(contract.ContractError):
            contract.validate_protocol(document, evidence())

    def test_runner_fields_must_express_each_arm(self):
        for field in ("run.arms.A.divergent", "run.arms.B.output_sha256",
                      "run.arms.B.early_reader_observed"):
            document = protocol()
            document["runner_required_fields"].remove(field)
            with self.assertRaises(contract.ContractError):
                contract.validate_protocol(document, evidence())

    def test_runner_fields_must_express_each_control(self):
        for field in ("run.controls.C1.outcome", "run.controls.C2.executed",
                      "run.controls.C4.deadline_violated"):
            document = protocol()
            document["runner_required_fields"].remove(field)
            with self.assertRaises(contract.ContractError):
                contract.validate_protocol(document, evidence())

    def test_a_single_aggregate_control_execution_flag_is_refused(self):
        document = protocol()
        document["runner_required_fields"].append("run.controls.executed")
        with self.assertRaises(contract.ContractError):
            contract.validate_protocol(document, evidence())

    def test_control_outcomes_must_keep_skipped_visible(self):
        document = protocol()
        document["control_outcomes"].remove("SKIPPED")
        with self.assertRaises(contract.ContractError):
            contract.validate_protocol(document, evidence())

    def test_cli_fails_closed_on_a_tampered_copy(self):
        document = evidence()
        document["witness"]["contingency"]["counts"] = [[4, 0], [1, 55]]
        with tempfile.TemporaryDirectory() as directory:
            tampered = Path(directory) / "evidence.json"
            tampered.write_text(json.dumps(document), encoding="utf-8")
            self.assertEqual(contract.main(["--evidence", str(tampered)]), 1)
        self.assertEqual(contract.main([]), 0)


def run_record():
    """A synthetic record shaped exactly like the preregistered runner contract."""
    return {
        "schema": contract.RUN_RECORD_SCHEMA,
        "issue": 234,
        "run": {
            "host": {
                "cpu_model": "AMD EPYC 7601 48-Core Processor",
                "logical_cpus": 96,
                "smt_enabled": True,
                "affinity": "taskset -c 0",
                "worker_count": 4,
                "worker_to_cpu_ratio": "4:1",
            },
            "packet": {
                "packet_sha256": "2b9a28de" + "0" * 56,
                "source_sha256": "45c166c3" + "1" * 56,
            },
            "patch": {
                "revision": "hc234-band0-guard-r3",
                "source_sha256": "93ed2e58" + "2" * 56,
            },
            "measurement": {
                "uninstrumented_by_arm": {
                    "A": {"divergent": 15, "modal": 0, "processes": 15},
                    "B": {"divergent": 0, "modal": 15, "processes": 15},
                },
                "traced_by_arm": {
                    "A": {"divergent": 15, "modal": 0, "processes": 15},
                    "B": {"divergent": 0, "modal": 15, "processes": 15},
                },
            },
            "arms": {
                "A": {"divergent": 15, "modal": 0, "processes": 15, "exit_code": 0,
                      "output_sha256": "3" * 64, "early_reader_observed": True},
                "B": {"divergent": 0, "modal": 15, "processes": 15, "exit_code": 0,
                      "output_sha256": "4" * 64, "early_reader_observed": False},
            },
            "controls": {
                control_id: {"executed": True, "outcome": "PASS", "deadline_violated": False}
                for control_id in contract.CONTROL_IDS
            },
            "deadline_violations": 0,
            "verdict": "CURE_CONFIRMED",
        },
    }


class RunRecordTests(unittest.TestCase):
    def test_the_fixture_covers_every_preregistered_runner_field(self):
        record = run_record()
        for dotted in protocol()["runner_required_fields"]:
            contract.resolve_field(record, dotted)

    def test_committed_protocol_accepts_a_consistent_record(self):
        self.assertEqual(contract.validate_run_record(run_record(), protocol())["record_verdict"],
                         "CURE_CONFIRMED")

    def test_a_missing_runner_field_is_refused(self):
        for dotted in ("run.arms.B.output_sha256", "run.controls.C4.outcome",
                       "run.packet.source_sha256"):
            record = run_record()
            node = record
            parts = dotted.split(".")
            for part in parts[:-1]:
                node = node[part]
            del node[parts[-1]]
            with self.assertRaises(contract.ContractError):
                contract.validate_run_record(record, protocol())

    def test_cure_may_not_be_claimed_without_the_observed_early_read(self):
        record = run_record()
        record["run"]["arms"]["A"]["early_reader_observed"] = False
        with self.assertRaisesRegex(contract.ContractError, "not attributed"):
            contract.validate_run_record(record, protocol())

    def test_cure_may_not_survive_a_divergent_guarded_arm(self):
        record = run_record()
        record["run"]["arms"]["B"]["divergent"] = 1
        record["run"]["arms"]["B"]["modal"] = 14
        with self.assertRaises(contract.ContractError):
            contract.validate_run_record(record, protocol())

    def test_arm_totals_must_close_in_the_run_record(self):
        record = run_record()
        record["run"]["arms"]["A"]["modal"] += 1
        with self.assertRaisesRegex(contract.ContractError, "divergent \\+ modal"):
            contract.validate_run_record(record, protocol())

    def test_a_skipped_control_cannot_back_a_cure(self):
        record = run_record()
        record["run"]["controls"]["C3"] = {
            "executed": False, "outcome": "SKIPPED", "deadline_violated": False}
        with self.assertRaisesRegex(contract.ContractError, "C3"):
            contract.validate_run_record(record, protocol())

    def test_control_outcome_must_match_its_execution_flag(self):
        record = run_record()
        record["run"]["controls"]["C1"]["executed"] = False
        with self.assertRaisesRegex(contract.ContractError, "SKIPPED"):
            contract.validate_run_record(record, protocol())

    def test_a_control_overrun_cannot_pass(self):
        record = run_record()
        record["run"]["controls"]["C2"]["deadline_violated"] = True
        with self.assertRaisesRegex(contract.ContractError, "deadline"):
            contract.validate_run_record(record, protocol())

    def test_the_global_overrun_count_may_not_understate_a_control(self):
        record = run_record()
        record["run"]["controls"]["C4"].update(outcome="FAIL", deadline_violated=True)
        record["run"]["verdict"] = "INCONCLUSIVE_TIMING"
        with self.assertRaisesRegex(contract.ContractError, "understates"):
            contract.validate_run_record(record, protocol())

    def test_a_deadline_violation_cannot_back_a_cure(self):
        record = run_record()
        record["run"]["deadline_violations"] = 1
        with self.assertRaisesRegex(contract.ContractError, "deadline violation"):
            contract.validate_run_record(record, protocol())

    def test_an_unregistered_verdict_is_refused(self):
        record = run_record()
        record["run"]["verdict"] = "PROBABLY_FIXED"
        with self.assertRaises(contract.ContractError):
            contract.validate_run_record(record, protocol())

    def test_a_run_digest_must_be_a_sha256(self):
        record = run_record()
        record["run"]["arms"]["A"]["output_sha256"] = "not-a-digest"
        with self.assertRaises(contract.ContractError):
            contract.validate_run_record(record, protocol())

    def test_a_boolean_is_not_an_integer_count(self):
        record = run_record()
        record["run"]["arms"]["A"]["processes"] = True
        record["run"]["arms"]["A"]["modal"] = 0
        record["run"]["arms"]["A"]["divergent"] = 1
        with self.assertRaises(contract.ContractError):
            contract.validate_run_record(record, protocol())

    def test_an_unsanitized_path_in_a_run_record_is_refused(self):
        record = run_record()
        record["run"]["host"]["affinity"] = "C:" + chr(92) + "work" + chr(92) + "golden"
        with self.assertRaises(contract.ContractError):
            contract.validate_run_record(record, protocol())

    def test_cli_validates_a_run_record_and_fails_closed(self):
        record = run_record()
        with tempfile.TemporaryDirectory() as directory:
            valid = Path(directory) / "run.json"
            valid.write_text(json.dumps(record), encoding="utf-8")
            self.assertEqual(contract.main(["--run-record", str(valid)]), 0)

            record["run"]["arms"]["A"]["early_reader_observed"] = False
            tampered = Path(directory) / "tampered.json"
            tampered.write_text(json.dumps(record), encoding="utf-8")
            self.assertEqual(contract.main(["--run-record", str(tampered)]), 1)

            self.assertEqual(contract.main(["--run-record", str(Path(directory) / "absent.json")]), 1)


if __name__ == "__main__":
    unittest.main()
