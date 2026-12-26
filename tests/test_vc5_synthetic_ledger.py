# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
"""Independent ledger checks against CLI-emitted packets and real inspector output."""
import atexit
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
GENERATOR = ROOT / "tools" / "vc5_synthetic_packet.py"
INSPECTOR = ROOT / "tools" / "vc5_inspect.py"
spec = importlib.util.spec_from_file_location("synthetic_packet", GENERATOR)
generator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(generator)
EXPECTED = {"framing": "VC-5", "ChannelCount": 3, "Width": 48, "Height": 48}
# Pinned independently of the generator module: removing an entry from
# generator.SOURCE_FILES must fail closed instead of silently shrinking the ledger.
PINNED_SOURCE_FILES = (
    "CMakeLists.txt",
    "cmake/vc5_contract_inventory.cmake",
    "ci/run_standalone.py",
    "tests/test_vc5_synthetic_ledger.py",
    "tools/vc5_inspect.py",
    "tools/vc5_synthetic_packet.py",
)
_CLI_ARTIFACTS = None
_CLI_ARTIFACT_EMISSIONS = 0
_CLONE_TEMPLATE = None
_TEMPLATE_CLONES = 0


def emit_cli_artifacts():
    ledger = run_json([sys.executable, "-B", str(GENERATOR)])
    packet = subprocess.run([sys.executable, "-B", str(GENERATOR), "--packet"],
                            check=True, capture_output=True, timeout=8).stdout
    return ledger, packet


def cli_artifacts():
    """Emit the read-only CLI ledger and packet once per test process.

    The four read-only tests inspect the same immutable tree and otherwise
    re-run both CLI emissions. The first result is reused within this process
    only: isolated clones are read from their own working sources, and a fresh
    process must derive from its own tree instead of reusing another cache.
    """
    global _CLI_ARTIFACTS, _CLI_ARTIFACT_EMISSIONS
    if _CLI_ARTIFACTS is None:
        _CLI_ARTIFACTS = emit_cli_artifacts()
        _CLI_ARTIFACT_EMISSIONS += 1
    return _CLI_ARTIFACTS


def clone_template():
    """Build the pristine shared clone once per test process.

    Every isolated root receives its own metadata and working files from a copy
    of this template; the template itself is never handed out or mutated.
    """
    global _CLONE_TEMPLATE, _TEMPLATE_CLONES
    if _CLONE_TEMPLATE is None:
        holder = tempfile.TemporaryDirectory(prefix="vc5-ledger-template-")
        template = Path(holder.name) / "repo"
        subprocess.run(["git", "clone", "--shared", "--no-checkout", "--quiet",
                        str(ROOT), str(template)],
                       check=True, capture_output=True, timeout=30)
        atexit.register(holder.cleanup)
        _CLONE_TEMPLATE = template
        _TEMPLATE_CLONES += 1
    return _CLONE_TEMPLATE


def template_copy(temp):
    root = Path(temp) / "repo"
    shutil.copytree(clone_template(), root)
    return root


def isolated_root(temp):
    """Private copy carrying the current working source, no extra commits."""
    root = template_copy(temp)
    for name in PINNED_SOURCE_FILES:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    return root


def clean_root(temp):
    """Complete private checkout for repository provenance controls.

    The no-checkout clone template is still reused by the other isolated
    fixtures. This test must materialise all tracked paths, including ignore
    rules and unrelated tracked files whose changes affect Git dirty status.
    """
    root = template_copy(temp)
    subprocess.run(["git", "-C", str(root), "read-tree", "HEAD"],
                   check=True, capture_output=True, timeout=8)
    subprocess.run(["git", "-C", str(root), "checkout-index", "--all", "--force", "--index"],
                   check=True, capture_output=True, timeout=60)
    return root


def run_selected(root, name, optimized):
    command = [sys.executable, "-B"] + (["-O"] if optimized else []) + [
        "tests/test_vc5_synthetic_ledger.py", name]
    return subprocess.run(command, cwd=str(root), capture_output=True,
                          text=True, timeout=60)


def parse_packet(data):
    if data[:4] != b"VC-5":
        raise ValueError("framing")
    fields = {}
    offset = 4
    chunk = None
    while offset < len(data):
        tag = int.from_bytes(data[offset:offset + 2], "big")
        value = int.from_bytes(data[offset + 2:offset + 4], "big")
        offset += 4
        if tag == 0x6000:
            chunk = {"tag": "0x6000", "payload_bytes": value * 4}
            break
        fields[tag] = value
    return {"framing": "VC-5", "ChannelCount": fields[12],
            "Width": fields[20], "Height": fields[21],
            "PrescaleShift": fields[109], "chunk": chunk}

def run_json(command, timeout=8):
    result = subprocess.run(command, check=True, capture_output=True, timeout=timeout)
    return json.loads(result.stdout)

def source_text(path):
    """Decoded source bytes with the checkout's newline policy removed.

    Mutations must not depend on how the tree was checked out: Windows runners
    materialise these files with CRLF, so a needle carrying ``\n`` cannot be
    matched against ``read_bytes().decode()`` there.
    """
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n")

def context_for(ledger, interpreter=sys.executable):
    source = ledger["source"]
    executable_hash = hashlib.sha256(Path(interpreter).read_bytes()).hexdigest()
    return {"claim": "vc5", "acceptance_claim": "encoder", "parts": [1, 3],
            "build_parts": [1, 3], "runtime_parts": [1, 3],
            "source": {"commit": source["commit"],
                       "tree": source["committed_tree"], "dirty": source["dirty"],
                       "build_sha256": ledger["build"]["manifest_sha256"],
                       "executable_sha256": executable_hash},
            "decoder": {"state": "not_run", "qualified": False,
                         "executable_sha256": None, "version_id": None,
                         "configuration_sha256": None, "warnings": 0, "errors": 0,
                         "exit_code": None, "pixel_format": "unknown",
                         "output_sha256": None, "materials_available": False,
                         "inventory_complete": False, "pixels_equal": False}}

class SyntheticLedgerTests(unittest.TestCase):
    def test_cli_ledger_packet_and_field_expectations(self):
        ledger, data = cli_artifacts()
        self.assertEqual(ledger["schema"], "hypercine.vc5-synthetic-ledger/1")
        self.assertEqual(ledger["standard"], {"edition": "ST 2073-1:2017", "part": 1,
                         "feature_set": "elementary header/chunk framing subset"})
        self.assertEqual(ledger["conformance"], "BLOCKED_REFERENCE")
        self.assertEqual(ledger["packet"]["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(ledger["packet"]["bytes"], len(data))
        parsed = parse_packet(data)
        for row in ledger["expectations"]:
            name = row["field"]
            if name in EXPECTED:
                self.assertEqual(row["expected"], EXPECTED[name], name)
                self.assertEqual(parsed[name], row["expected"], name)
            elif name == "framing":
                self.assertEqual(row["expected"], EXPECTED[name])
                self.assertEqual(parsed[name], row["expected"])
            elif name == "chunk":
                self.assertEqual(parsed[name], {"tag": row["tag"],
                                 "payload_bytes": row["payload_bytes"]})
            elif name == "PrescaleShift":
                self.assertEqual(parsed[name], row["raw"])
                self.assertEqual(row["status"], "UNQUALIFIED")
                self.assertEqual(row["reason"], "UNRESOLVED_PACKING_INTERPRETATION")
                self.assertEqual(row["table_b1"], [0, 0, 8])
                self.assertEqual(row["reference_layout"], [0, 2, 2])
        self.assertEqual({r["field"] for r in ledger["expectations"]},
                         {"framing", "ChannelCount", "Width", "Height", "chunk", "PrescaleShift"})
        self.assertEqual(ledger["source"]["manifest_sha256"],
                         ledger["build"]["manifest_sha256"])
        self.assertEqual(ledger["source"]["files"], generator.working_manifest()[0])
        self.assertEqual(ledger["source"]["dirty"], bool(subprocess.check_output(
            ["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=normal"],
            text=True, timeout=3).strip()))
        self.assertEqual(ledger["build"]["python_executable_sha256"],
                         hashlib.sha256(Path(sys.executable).read_bytes()).hexdigest())

    def test_untracked_files_mark_checkout_dirty_despite_status_config(self):
        with tempfile.TemporaryDirectory() as temp:
            root = clean_root(temp)

            def git(*args):
                return subprocess.check_output(["git", "-C", str(root), *args],
                                               text=True, timeout=8).strip()

            git("config", "--local", "status.showUntrackedFiles", "no")
            self.assertTrue((root / ".gitignore").is_file(),
                            "clean checkout lacks tracked ignore rules")
            self.assertEqual(git("ls-files", "--", ".gitignore"), ".gitignore")
            self.assertFalse(any(line[:2].upper() == "S "
                                 for line in git("ls-files", "-v").splitlines()),
                             "clean checkout masks tracked paths with skip-worktree")
            self.assertEqual(git("ls-files", "--deleted"), "")
            self.assertEqual(git("status", "--porcelain", "--untracked-files=normal"), "")
            clean = generator.ledger(root)
            self.assertFalse(clean["source"]["dirty"])
            self.assertEqual(clean["source"]["commit"], git("rev-parse", "HEAD"))
            self.assertEqual(clean["source"]["committed_tree"], git("rev-parse", "HEAD^{tree}"))

            # Exercise the repository's own ignore rules, independently of
            # the explicit clone-local exclude rule below.
            ignored_name = "vc5-test-repository-ignored.log"
            (root / ignored_name).write_bytes(b"repository-ignored fixture\n")
            self.assertTrue(git("check-ignore", "--", ignored_name))
            self.assertFalse(generator.ledger(root)["source"]["dirty"])

            # A tracked file outside the six pinned inputs must still affect
            # provenance. Neither editing nor deleting it changes the packet
            # or the pinned-source manifest.
            tracked = root / "README.md"
            self.assertEqual(git("ls-files", "--", tracked.name), tracked.name)
            original = tracked.read_bytes()
            for remove in (False, True):
                with self.subTest(deleted=remove):
                    if remove:
                        tracked.unlink()
                    else:
                        tracked.write_bytes(original + b"\nsynthetic provenance mutation\n")
                    try:
                        dirty = generator.ledger(root)
                        self.assertEqual(dirty["source"], dict(clean["source"], dirty=True))
                        self.assertEqual(dirty["packet"], clean["packet"])
                    finally:
                        tracked.write_bytes(original)
                    self.assertFalse(generator.ledger(root)["source"]["dirty"])

            with (root / ".git" / "info" / "exclude").open("a", encoding="utf-8") as ignore:
                ignore.write("\n/vc5-test-ignored.tmp\n")
            (root / "vc5-test-ignored.tmp").write_bytes(b"ignored fixture\n")
            self.assertFalse(generator.ledger(root)["source"]["dirty"])

            (root / "vc5-test-untracked.tmp").write_bytes(b"untracked fixture\n")
            self.assertEqual(git("status", "--porcelain"), "")
            dirty = generator.ledger(root)
            self.assertTrue(dirty["source"]["dirty"], "non-ignored untracked file was hidden")
            self.assertEqual(dirty["packet"], clean["packet"])
            self.assertEqual(dirty["source"], dict(clean["source"], dirty=True))

    def test_manifest_changes_with_working_source_bytes(self):
        self.assertEqual(len(generator.SOURCE_FILES), len(PINNED_SOURCE_FILES))
        self.assertEqual(set(generator.SOURCE_FILES), set(PINNED_SOURCE_FILES))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in PINNED_SOURCE_FILES:
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, target)
            original = generator.working_manifest(root)[1]
            for name in PINNED_SOURCE_FILES:
                target = root / name
                before = target.read_bytes()
                target.write_bytes(before + b"\n# manifest mutation\n")
                self.assertNotEqual(generator.working_manifest(root)[1], original, name)
                target.write_bytes(before)

    def test_source_inventory_is_pinned_independently(self):
        ledger, _ = cli_artifacts()
        files = ledger["source"]["files"]
        pinned = set(PINNED_SOURCE_FILES)
        advertised = set(generator.SOURCE_FILES)
        self.assertEqual(advertised, pinned, "generator inventory missing=%s extra=%s"
                         % (sorted(pinned - advertised), sorted(advertised - pinned)))
        self.assertEqual(len(generator.SOURCE_FILES), len(PINNED_SOURCE_FILES))
        self.assertEqual(set(files), pinned, "ledger inventory missing=%s extra=%s"
                         % (sorted(pinned - set(files)), sorted(set(files) - pinned)))
        for name in PINNED_SOURCE_FILES:
            self.assertEqual(files[name],
                             hashlib.sha256((ROOT / name).read_bytes()).hexdigest(), name)

    def test_real_inspector_source_and_packet_identity(self):
        ledger, data = cli_artifacts()
        context = context_for(ledger)
        with tempfile.TemporaryDirectory() as temp:
            packet_path = Path(temp) / "packet"
            context_path = Path(temp) / "context.json"
            packet_path.write_bytes(data)
            context_path.write_text(json.dumps(context), encoding="utf-8")
            result = subprocess.run([sys.executable, "-B", str(INSPECTOR),
                                     "--input", str(packet_path), "--context", str(context_path)],
                                    capture_output=True, timeout=8)
        self.assertEqual(result.returncode, 2, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["source"]["commit"], ledger["source"]["commit"])
        self.assertEqual(report["source"]["tree"], ledger["source"]["committed_tree"])
        self.assertEqual(report["source"]["dirty"], ledger["source"]["dirty"])
        self.assertEqual(report["source"]["build_sha256"], ledger["build"]["manifest_sha256"])
        self.assertEqual(report["source"]["executable_sha256"],
                         ledger["build"]["python_executable_sha256"])
        self.assertEqual(report["inspector_sha256"], hashlib.sha256(INSPECTOR.read_bytes()).hexdigest())
        self.assertEqual(report["input"], {"sha256": ledger["packet"]["sha256"],
                                           "bytes": ledger["packet"]["bytes"]})
        self.assertEqual(report["syntax"]["status"], "PASS")
        self.assertEqual(report["syntax"]["prescale"]["table_b1"], [0, 0, 8])
        self.assertEqual(report["syntax"]["prescale"]["reference_layout"], [0, 2, 2])
        self.assertEqual(report["verdict"], "BLOCKED")

    def test_registration_and_cmake_source_removal_guards(self):
        runner_path = ROOT / "ci" / "run_standalone.py"
        sys.path.insert(0, str(ROOT / "ci"))
        try:
            runner_spec = importlib.util.spec_from_file_location("standalone_runner", runner_path)
            runner = importlib.util.module_from_spec(runner_spec)
            runner_spec.loader.exec_module(runner)
        finally:
            sys.path.pop(0)
        required = set(runner.REQUIRED)
        guarded = {"test_vc5_synthetic_ledger", "test_vc5_synthetic_ledger_optimized"}
        self.assertTrue(guarded <= required)
        document = {"tests": [{"name": name} for name in required]}
        runner.registered_tests(document, required)
        for removed in guarded:
            reduced = {"tests": [test for test in document["tests"] if test["name"] != removed]}
            with self.subTest(removed=removed), self.assertRaisesRegex(ValueError, "missing/duplicate CTest registrations"):
                runner.registered_tests(reduced, required)

        guard = ROOT / "cmake" / "vc5_contract_inventory.cmake"
        with tempfile.TemporaryDirectory() as temp:
            source_root = Path(temp) / "source"
            required_files = runner.vc5_inventory_entries(ROOT, "cmake")
            for entry in required_files:
                name = entry.relative_to(ROOT)
                target = source_root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("fixture\n", encoding="utf-8")
            driver = Path(temp) / "guard.cmake"
            driver.write_text('include("' + guard.as_posix() + '")\n' +
                              'hypercine_require_vc5_contract_files("' + source_root.as_posix() + '")\n',
                              encoding="utf-8")
            good = subprocess.run(["cmake", "-P", str(driver)], capture_output=True, text=True, timeout=10)
            self.assertEqual(good.returncode, 0, good.stderr)
            for entry in required_files:
                name = entry.relative_to(ROOT)
                target = source_root / name
                target.unlink()
                with self.subTest(missing=name.as_posix()):
                    refusal = subprocess.run(["cmake", "-P", str(driver)], capture_output=True, text=True, timeout=10)
                    self.assertNotEqual(refusal.returncode, 0)
                    self.assertIn("Required VC-5 contract source missing: " + name.as_posix(),
                                  " ".join(refusal.stderr.split()))
                target.write_text("fixture\n", encoding="utf-8")

    def test_named_source_mutants_are_caught(self):
        mutations = {
            "wrong_generator_header": ("tools/vc5_synthetic_packet.py",
                'segment(12, 3)', 'segment(12, 2)', "ChannelCount"),
            "wrong_ledger_width": ("tools/vc5_synthetic_packet.py",
                '"field": "Width", "tag": 20, "expected": 48',
                '"field": "Width", "tag": 20, "expected": 49', "Width"),
            "wrong_edition": ("tools/vc5_synthetic_packet.py",
                '"edition": "ST 2073-1:2017"',
                '"edition": "ST 2073-1:2022"', "edition"),
            "collapsed_prescale": ("tools/vc5_inspect.py",
                '(14, 12, 10)', '(0, 4, 8)', "PrescaleShift"),
            "wrong_input_identity": ("tools/vc5_inspect.py",
                "'input': {'sha256': hashlib.sha256(data).hexdigest()",
                "'input': {'sha256': '0'*64", "input identity"),
        }
        for mutant, (relative, before, after, assertion_name) in mutations.items():
            with self.subTest(mutant=mutant), tempfile.TemporaryDirectory() as temp:
                # Reuse immutable committed objects through a private copy of
                # the shared template, but give every arm its own metadata and
                # working files. No temporary add/commit or hooks are needed
                # to measure the mutated working-source manifest. Capture pipes
                # so the bounded command waits for its output handles before
                # TemporaryDirectory can remove the fixture.
                root = template_copy(temp)
                for name in generator.SOURCE_FILES:
                    target = root / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(ROOT / name, target)

                def assert_artifact():
                    gen = root / "tools/vc5_synthetic_packet.py"
                    inspector_path = root / "tools/vc5_inspect.py"
                    ledger = run_json([sys.executable, "-B", str(gen)])
                    data = subprocess.run([sys.executable, "-B", str(gen), "--packet"],
                                          check=True, capture_output=True, timeout=8).stdout
                    parsed = parse_packet(data)
                    for field, value in EXPECTED.items():
                        self.assertEqual(parsed[field], value, field)
                    rows = {row["field"]: row for row in ledger["expectations"]}
                    self.assertEqual(ledger["standard"]["edition"], "ST 2073-1:2017", "edition")
                    self.assertEqual(rows["Width"]["expected"], 48, "Width")
                    self.assertEqual(ledger["packet"]["sha256"], hashlib.sha256(data).hexdigest())
                    ctx = context_for(ledger)
                    with tempfile.TemporaryDirectory() as nested:
                        packet_path = Path(nested) / "packet"
                        context_path = Path(nested) / "context.json"
                        packet_path.write_bytes(data)
                        context_path.write_text(json.dumps(ctx), encoding="utf-8")
                        result = subprocess.run([sys.executable, "-B", str(inspector_path),
                            "--input", str(packet_path), "--context", str(context_path)],
                            capture_output=True, timeout=8)
                    report = json.loads(result.stdout)
                    self.assertEqual(report["input"]["sha256"], ledger["packet"]["sha256"], "input identity")
                    p = report["syntax"]["prescale"]
                    self.assertEqual(p["table_b1"], [0, 0, 8], "PrescaleShift")
                    self.assertEqual(p["reference_layout"], [0, 2, 2], "PrescaleShift")

                assert_artifact()  # each isolated unmutated copy must be green
                source = root / relative
                text = source.read_text(encoding="utf-8")
                self.assertIn(before, text, mutant)
                source.write_text(text.replace(before, after, 1), encoding="utf-8")
                with self.assertRaisesRegex(AssertionError, assertion_name):
                    assert_artifact()

    def test_negative_framing_tag_truncation_and_ambiguity(self):
        # All three cases mutate one CLI emission and inspect the same tree, so a
        # per-case re-emission only re-hashes identical bytes; the real inspector
        # still runs as its own subprocess for every case.
        ledger, packet = cli_artifacts()
        context = context_for(ledger)
        cases = [("wrong framing", b"NOPE" + packet[4:], "UNKNOWN_FRAMING", "FAIL", 1),
                 ("invalid header tag", packet[:8] + b"\x03\xe7\x00\x01" + packet[12:],
                  "HEADER_TAG", "UNQUALIFIED", 3),
                 ("truncated chunk", packet[:-1], "TRUNCATED_SEGMENT", "FAIL", 1)]
        for label, data, reason, verdict, expected_exit in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as temp:
                packet_path = Path(temp) / "packet"
                context_path = Path(temp) / "context.json"
                packet_path.write_bytes(data)
                context_path.write_text(json.dumps(context), encoding="utf-8")
                result = subprocess.run([sys.executable, "-B", str(INSPECTOR),
                                         "--input", str(packet_path), "--context", str(context_path)],
                                        capture_output=True, timeout=8)
                report = json.loads(result.stdout)
                self.assertEqual(result.returncode, expected_exit, result.stderr)
                self.assertEqual(report["syntax"]["reason"], reason)
                self.assertEqual(report["verdict"], verdict)
        inspector_module = importlib.util.spec_from_file_location("inspector", INSPECTOR)
        inspector = importlib.util.module_from_spec(inspector_module)
        inspector_module.loader.exec_module(inspector)
        prescale = inspector.inspect_bytes(packet, [1, 3])["prescale"]
        self.assertNotEqual(prescale["table_b1"], prescale["reference_layout"])
        self.assertEqual(prescale["status"], "UNQUALIFIED")

    def emitted_ledger(self):
        return run_json([sys.executable, "-B", str(GENERATOR)])

    def test_ledger_receipt_rederives_and_refuses_overclaims(self):
        """A receipt is a claim: only one re-derived from the tree is accepted."""
        ledger = generator.ledger()
        report = generator.verify(ledger)
        self.assertEqual(report["schema"], "hypercine.vc5-ledger-verification/1")
        self.assertEqual((report["status"], report["reason"]),
                         ("VERIFIED", "CLAIMS_REDERIVED"))
        self.assertEqual({row["claim"] for row in report["claims"]},
                         {"document", "fields", "schema", "scope", "standard",
                          "conformance", "limits", "packet", "expectations",
                          "source_fields", "source_files", "source_manifest",
                          "source_identity", "build_fields", "build_command",
                          "build_manifest", "build_identity"})

        def edit(document, path, value):
            target = document
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = value

        cases = [
            ("overclaimed conformance", ("conformance",), "PASS", "conformance"),
            ("forged packet digest", ("packet", "sha256"), "0" * 64, "packet"),
            ("shortened packet", ("packet", "bytes"), 0, "packet"),
            ("altered inventory hash",
             ("source", "files", "tools/vc5_inspect.py"), "0" * 64, "source_files"),
            ("altered manifest", ("source", "manifest_sha256"), "1" * 64,
             "source_manifest"),
            ("mutated expectation", ("expectations", 2, "expected"), 49,
             "expectations"),
            ("shortened limits", ("limits",), ["No normative bitstream claim"],
             "limits"),
            ("mutated edition", ("standard", "edition"), "ST 2073-1:2022", "standard"),
            ("mutated schema", ("schema",), "hypercine.vc5-synthetic-ledger/2",
             "schema"),
            ("claimed full scope", ("scope",), "full_conformance", "scope"),
            ("unqualified source identity", ("source", "commit"), "not-a-commit",
             "source_identity"),
            ("unqualified build identity",
             ("build", "python_executable_sha256"), "0" * 63, "build_identity"),
        ]
        for label, path, value, reason in cases:
            with self.subTest(case=label):
                document = json.loads(json.dumps(ledger))
                edit(document, path, value)
                tampered = generator.verify(document)
                self.assertEqual(tampered["status"], "REFUSED")
                self.assertEqual(tampered["reason"], reason)
        additions = {
            "added decoder claim": lambda d: d.update({"decoder": {"qualified": True}}),
            "missing limits": lambda d: d.pop("limits"),
        }
        for label, mutate in additions.items():
            with self.subTest(case=label):
                document = json.loads(json.dumps(ledger))
                mutate(document)
                self.assertEqual(generator.verify(document)["reason"], "fields")
        self.assertEqual(generator.verify([])["reason"], "document")
        self.assertEqual(generator.verify(ledger)["status"], "VERIFIED",
                         "the unmutated receipt must still verify")
        with tempfile.TemporaryDirectory() as temp:
            unreadable = generator.verify(ledger, root=Path(temp) / "absent")
        self.assertEqual((unreadable["status"], unreadable["reason"]),
                         ("REFUSED", "tree"))

    def test_ledger_receipt_cli_verifies_and_refuses_tampered_inputs(self):
        ledger = self.emitted_ledger()
        text = json.dumps(ledger)
        receipts = [("forged", json.dumps(dict(ledger, conformance="PASS")),
                     "conformance"),
                    ("duplicate", text[:-1] + ', "conformance": "PASS"}',
                     "LEDGER_JSON"),
                    ("oversized", text + " " * generator.MAX_LEDGER_BYTES,
                     "LEDGER_BUDGET")]
        with tempfile.TemporaryDirectory() as temp:
            valid = Path(temp) / "valid.json"
            valid.write_text(text, encoding="utf-8")
            accepted = subprocess.run(
                [sys.executable, "-B", str(GENERATOR), "--verify", str(valid)],
                capture_output=True, text=True, timeout=15)
            self.assertEqual(accepted.returncode, 0, accepted.stderr)
            self.assertEqual(json.loads(accepted.stdout)["status"], "VERIFIED")
            for name, content, reason in receipts:
                with self.subTest(case=name):
                    path = Path(temp) / (name + ".json")
                    path.write_text(content, encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "-B", str(GENERATOR), "--verify", str(path)],
                        capture_output=True, text=True, timeout=15)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertEqual(json.loads(result.stdout)["reason"], reason)
                    self.assertNotIn(str(path), result.stdout + result.stderr,
                                     "a refusal must not echo the receipt path")

    def test_ledger_receipt_cli_refuses_arguments_without_echo(self):
        missing = "hypercine-ledger-does-not-exist.json"
        cases = [([], "VERIFY_ARGUMENTS"),
                 ([missing, missing], "VERIFY_ARGUMENTS"),
                 ([missing], "LEDGER_UNREADABLE"),
                 (["."], "LEDGER_UNREADABLE")]
        for index, (argv, reason) in enumerate(cases):
            with self.subTest(case=index, reason=reason):
                result = subprocess.run(
                    [sys.executable, "-B", str(GENERATOR), "--verify", *argv],
                    capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(json.loads(result.stdout)["reason"], reason)
                self.assertNotIn(missing, result.stdout + result.stderr,
                                 "a refusal must not echo its argument")

    def test_cli_refusal_exit_is_causally_guarded(self):
        """A FAIL path returning 0 with an unchanged report must be caught."""
        before = "return 1 if report['verdict'] == 'FAIL' else 2"
        after = "return 0 if report['verdict'] == 'FAIL' else 2"
        name = ("SyntheticLedgerTests."
                "test_negative_framing_tag_truncation_and_ambiguity")
        with tempfile.TemporaryDirectory() as temp:
            root = isolated_root(temp)
            target = root / "tools" / "vc5_inspect.py"
            original = target.read_bytes()
            for optimized in (False, True):
                mode = "-O" if optimized else "normal"
                baseline = run_selected(root, name, optimized)
                self.assertEqual(baseline.returncode, 0,
                                 mode + baseline.stdout + baseline.stderr)
                text = original.decode("utf-8")
                self.assertIn(before, text)
                target.write_text(text.replace(before, after, 1), encoding="utf-8")
                mutant = run_selected(root, name, optimized)
                self.assertNotEqual(mutant.returncode, 0, mode + mutant.stdout)
                self.assertIn("0 != 1", mutant.stderr, mode + mutant.stderr)
                target.write_bytes(original)
                restored = run_selected(root, name, optimized)
                self.assertEqual(restored.returncode, 0,
                                 mode + restored.stdout + restored.stderr)

    def test_source_inventory_omission_is_causally_guarded(self):
        """Dropping a required path from the generator inventory must fail closed."""
        before = '    "ci/run_standalone.py",'
        name = "SyntheticLedgerTests.test_source_inventory_is_pinned_independently"
        with tempfile.TemporaryDirectory() as temp:
            root = isolated_root(temp)
            target = root / "tools" / "vc5_synthetic_packet.py"
            original = target.read_bytes()
            newline = "\r\n" if b"\r\n" in original else "\n"
            for optimized in (False, True):
                mode = "-O" if optimized else "normal"
                baseline = run_selected(root, name, optimized)
                self.assertEqual(baseline.returncode, 0,
                                 mode + baseline.stdout + baseline.stderr)
                lines = source_text(target).split("\n")
                # Exactly one line may carry the inventory entry: a needle that
                # also matched a comment or a second tuple would make the guard
                # pass for the wrong reason.
                self.assertEqual(lines.count(before), 1, mode)
                target.write_bytes(newline.join(line for line in lines
                                                if line != before).encode("utf-8"))
                mutant = run_selected(root, name, optimized)
                self.assertNotEqual(mutant.returncode, 0, mode + mutant.stdout)
                self.assertIn("missing=['ci/run_standalone.py']", mutant.stderr,
                              mode + mutant.stderr)
                target.write_bytes(original)
                restored = run_selected(root, name, optimized)
                self.assertEqual(restored.returncode, 0,
                                 mode + restored.stdout + restored.stderr)

class ArtifactReuseControls(unittest.TestCase):
    """Per-process reuse must not mask a fresh mutated tree or a shared object."""

    def test_repeated_reads_emit_cli_artifacts_once(self):
        calls = []

        def counting_emit():
            calls.append(1)
            return {"packet": {"sha256": "0" * 64}, "source": {"files": {}}}, b"VC-5"

        module = sys.modules[__name__]
        with patch.object(module, "_CLI_ARTIFACTS", None), \
                patch.object(module, "_CLI_ARTIFACT_EMISSIONS", 0), \
                patch.object(module, "emit_cli_artifacts", counting_emit):
            first = cli_artifacts()
            second = cli_artifacts()
            third = cli_artifacts()
        self.assertEqual(len(calls), 1)
        self.assertIs(first, second)
        self.assertIs(first, third)

    def test_fresh_process_rejects_a_mutated_source_tree(self):
        """A fresh process must derive from its own tree, not a cached ledger."""
        before, after = ('"field": "Width", "tag": 20, "expected": 48',
                         '"field": "Width", "tag": 20, "expected": 49')
        cli_artifacts()
        name = "SyntheticLedgerTests.test_cli_ledger_packet_and_field_expectations"
        with tempfile.TemporaryDirectory() as temp:
            root = isolated_root(temp)
            target = root / "tools" / "vc5_synthetic_packet.py"
            text = target.read_text(encoding="utf-8")
            self.assertIn(before, text)
            target.write_text(text.replace(before, after, 1), encoding="utf-8")
            result = run_selected(root, name, False)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("Width", result.stderr, result.stderr)

    def test_isolated_copies_do_not_reach_the_shared_template(self):
        template = clone_template()
        marker = "vc5-test-template-isolation.tmp"
        source = "tools/vc5_synthetic_packet.py"
        self.assertFalse((template / marker).exists())
        with tempfile.TemporaryDirectory() as temp:
            root = isolated_root(temp)
            (root / marker).write_bytes(b"per-arm mutation\n")
            (root / source).write_bytes(b"mutated\n")
            with tempfile.TemporaryDirectory() as nested:
                other = isolated_root(nested)
                self.assertNotEqual(root.resolve(), template.resolve())
                self.assertFalse((template / marker).exists(),
                                 "per-arm mutation reached the shared template")
                self.assertNotEqual((root / source).read_bytes(),
                                    (other / source).read_bytes())
                self.assertEqual((other / source).read_bytes(), (ROOT / source).read_bytes())

    def test_isolated_roots_copy_one_pristine_template(self):
        clones = []
        real_run = subprocess.run

        def counting_run(command, *args, **kwargs):
            if command[:4] == ["git", "clone", "--shared", "--no-checkout"]:
                clones.append(1)
            return real_run(command, *args, **kwargs)

        module = sys.modules[__name__]
        with patch.object(module, "_CLONE_TEMPLATE", None), \
                patch.object(module, "_TEMPLATE_CLONES", 0), \
                patch.object(subprocess, "run", counting_run):
            with tempfile.TemporaryDirectory() as temp:
                first = isolated_root(temp)
                with tempfile.TemporaryDirectory() as nested:
                    second = isolated_root(nested)
                    self.assertNotEqual(first.resolve(), second.resolve())
                    for root in (first, second):
                        self.assertEqual((root / "tools/vc5_synthetic_packet.py").read_bytes(),
                                         (ROOT / "tools/vc5_synthetic_packet.py").read_bytes())
        self.assertEqual(len(clones), 1)


if __name__ == "__main__":
    unittest.main()
