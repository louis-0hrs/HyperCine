# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
"""Independent ledger checks against CLI-emitted packets and real inspector output."""
import atexit
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import types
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
# Coherent outer deadlines for child processes. A ledger CLI emission runs the
# aggregate Git budget plus startup, hashing and output, so it gets more room
# than packet-only or inspector callers, which run no Git probe.
LEDGER_CLI_TIMEOUT_S = generator.IDENTITY_TIMEOUT_S + 18
SELECTED_TEST_TIMEOUT_S = LEDGER_CLI_TIMEOUT_S + 30
PACKET_CLI_TIMEOUT_S = 8
INSPECTOR_CLI_TIMEOUT_S = 8
VERIFY_CLI_TIMEOUT_S = 15


def emit_cli_artifacts():
    ledger = run_json([sys.executable, "-B", str(GENERATOR)], timeout=LEDGER_CLI_TIMEOUT_S)
    packet = subprocess.run([sys.executable, "-B", str(GENERATOR), "--packet"],
                            check=True, capture_output=True, timeout=PACKET_CLI_TIMEOUT_S).stdout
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


def remove_tree(path):
    """Remove a temporary tree, clearing Windows read-only bits and retrying."""
    def make_writable(function, name, error):
        os.chmod(name, stat.S_IWRITE | stat.S_IREAD)
        function(name)
    for attempt in range(100):
        if not Path(path).exists():
            return
        try:
            # Only the ignored third callback argument differs before 3.12.
            if sys.version_info >= (3, 12):
                shutil.rmtree(path, onexc=make_writable)
            else:
                shutil.rmtree(path, onerror=make_writable)
            return
        except OSError:
            if attempt == 99:
                raise
            time.sleep(0.05)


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
                          text=True, timeout=SELECTED_TEST_TIMEOUT_S)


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

def run_json(command, timeout=LEDGER_CLI_TIMEOUT_S):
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
            ["git", "-C", str(ROOT), "--no-optional-locks", "status", "--porcelain",
             "--untracked-files=normal"], text=True,
            timeout=generator.IDENTITY_TIMEOUT_S).strip()))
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

    def test_identity_probes_share_one_aggregate_deadline(self):
        calls = []
        clock = iter([100.0, 100.0, 103.5])

        def record(argv, **kwargs):
            calls.append((list(argv), kwargs))
            kwargs["stdout"].write(b"fixture-commit\nfixture-tree\n")
            return subprocess.CompletedProcess(argv, 0)

        with patch.object(subprocess, "run", record), \
                patch.object(generator.time, "monotonic", lambda: next(clock)):
            commit, tree, dirty = generator.repository_identity()
        self.assertEqual((commit, tree, dirty), ("fixture-commit", "fixture-tree", True))
        self.assertEqual(len(calls), 2)
        self.assertGreaterEqual(generator.IDENTITY_TIMEOUT_S, 10)
        self.assertEqual([kwargs.get("timeout") for _, kwargs in calls],
                         [generator.IDENTITY_TIMEOUT_S, generator.IDENTITY_TIMEOUT_S - 3.5])
        self.assertTrue(all(kwargs.get("stdout") is not None for _, kwargs in calls),
                        "probe output must not use a pipe that a child can hold open")
        rev_parse = [argv for argv, _ in calls if "rev-parse" in argv]
        self.assertEqual(len(rev_parse), 1, rev_parse)
        self.assertEqual(rev_parse[0][-2:], ["HEAD", "HEAD^{tree}"], rev_parse)
        status = [argv for argv, _ in calls if "status" in argv]
        self.assertEqual(len(status), 1, status)
        self.assertLess(status[0].index("--no-optional-locks"), status[0].index("status"),
                        "the global option must precede the subcommand")

    def test_identity_aggregate_budget_exhaustion_refuses_without_second_probe(self):
        calls = []
        clock = iter([100.0, 100.0, 100.0 + generator.IDENTITY_TIMEOUT_S + 0.5])

        def record(argv, **kwargs):
            calls.append(list(argv))
            kwargs["stdout"].write(b"fixture-commit\nfixture-tree\n")
            return subprocess.CompletedProcess(argv, 0)

        with patch.object(subprocess, "run", record), \
                patch.object(generator.time, "monotonic", lambda: next(clock)):
            with self.assertRaises(subprocess.TimeoutExpired):
                generator.repository_identity()
        self.assertEqual(len(calls), 1)

    def test_identity_probe_fails_closed_when_git_times_out(self):
        def hung(argv, **kwargs):
            raise subprocess.TimeoutExpired(argv, kwargs.get("timeout"))

        with patch.object(subprocess, "run", hung):
            with self.assertRaises(subprocess.TimeoutExpired):
                generator.repository_identity()

    def test_ledger_cli_refuses_identity_timeout_without_emitting_a_ledger(self):
        class Hung:
            def __call__(self, command, **kwargs):
                raise subprocess.TimeoutExpired(command, kwargs.get("timeout"))

        output = io.StringIO()
        with patch.object(subprocess, "run", Hung()), \
                contextlib.redirect_stdout(output):
            code = generator.main([])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(output.getvalue()),
                         {"error": "LEDGER_REFUSED", "reason": "GIT_IDENTITY_TIMEOUT"})

    @staticmethod
    def delayed_git_root(temp, delay, marker=False):
        root = isolated_root(temp)
        hook = Path(temp) / "vc5-fsmonitor-hook.sh"
        # Minimal Git for Windows includes sh but may omit the sleep utility.
        # Quote the running interpreter for the hook's POSIX shell, including
        # Windows paths with spaces. Never report completion if the delay fails.
        wait = shlex.join([Path(sys.executable).as_posix(), "-I", "-B", "-S", "-c",
                           f"import time; time.sleep({delay!r})"])
        script = (
            "#!/bin/sh\n"
            'if [ "$1" = "version" ]; then echo 1; exit 0; fi\n'
            f"{wait} || exit 1\n")
        if marker:
            # The probe is killed before this hook finishes, so nothing reads
            # its output; writing the marker and exiting avoids a broken pipe.
            script += 'printf done > "vc5-hook-finished"\n'
        else:
            script += 'printf "%s\\0" "$2"\n'
        hook.write_bytes(script.encode("utf-8"))
        os.chmod(hook, 0o755)
        subprocess.run(["git", "-C", str(root), "config", "--local",
                        "core.fsmonitor", hook.as_posix()],
                       check=True, capture_output=True, timeout=8)
        return root

    def test_delayed_git_status_within_aggregate_budget_beats_old_outer_cap(self):
        """A valid emission above the old 8 s outer cap is accepted."""
        with tempfile.TemporaryDirectory() as temp:
            root = self.delayed_git_root(temp, 8.5)
            command = [sys.executable, "-B", str(root / "tools" / "vc5_synthetic_packet.py")]
            started = time.monotonic()
            result = subprocess.run(command, check=True, capture_output=True,
                                    timeout=LEDGER_CLI_TIMEOUT_S, text=True)
            elapsed = time.monotonic() - started
        self.assertGreater(elapsed, 8.0, "the fixture must exceed the old 8 s outer cap")
        ledger = json.loads(result.stdout)
        self.assertEqual(ledger["schema"], generator.SCHEMA)
        self.assertEqual(len(ledger["source"]["commit"]), 40)
        self.assertEqual(len(ledger["source"]["committed_tree"]), 40)
        self.assertIsInstance(ledger["source"]["dirty"], bool)

    def test_hung_git_probe_is_killed_at_the_aggregate_deadline(self):
        holder = tempfile.mkdtemp(prefix="vc5-hung-git-")
        try:
            # The hook must start before the aggregate deadline expires so that
            # the orphan child is real, while its sleep still exceeds the bound.
            root = self.delayed_git_root(holder, 3.0, marker=True)
            marker = root / "vc5-hook-finished"
            started = time.monotonic()
            with self.assertRaises(subprocess.TimeoutExpired):
                generator.repository_identity(root, timeout=1.8)
            elapsed = time.monotonic() - started
            self.assertGreaterEqual(elapsed, 1.7)
            self.assertLess(elapsed, 2.6)
            deadline = time.monotonic() + 5.0
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(marker.exists(),
                            "the killed probe's hook child did not exit")
        finally:
            remove_tree(holder)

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
                                    capture_output=True, timeout=INSPECTOR_CLI_TIMEOUT_S)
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
                                          check=True, capture_output=True, timeout=PACKET_CLI_TIMEOUT_S).stdout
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
                            capture_output=True, timeout=INSPECTOR_CLI_TIMEOUT_S)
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
                                        capture_output=True, timeout=INSPECTOR_CLI_TIMEOUT_S)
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

    def test_ledger_receipt_rederives_and_refuses_overclaims(self):
        """A receipt is a claim: only one re-derived from the tree is accepted."""
        ledger = cli_artifacts()[0]
        report = generator.verify(ledger)
        self.assertEqual(report["schema"], "hypercine.vc5-ledger-verification/1")
        self.assertEqual((report["status"], report["reason"]),
                         ("VERIFIED", "CLAIMS_REDERIVED"))
        statuses = {row["claim"]: row["status"] for row in report["claims"]}
        self.assertEqual(statuses, {
            "document": "VERIFIED", "fields": "VERIFIED", "schema": "VERIFIED",
            "scope": "VERIFIED", "standard": "VERIFIED", "conformance": "VERIFIED",
            "limits": "VERIFIED", "packet": "VERIFIED", "expectations": "VERIFIED",
            "source_fields": "VERIFIED", "source_files": "VERIFIED",
            "source_manifest": "VERIFIED", "source_identity": "SHAPE_ONLY",
            "build_fields": "VERIFIED", "build_command": "VERIFIED",
            "build_manifest": "VERIFIED", "build_identity": "SHAPE_ONLY"})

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

    def test_ledger_verification_separates_recorded_metadata_from_derived_claims(self):
        ledger = cli_artifacts()[0]
        recorded = json.loads(json.dumps(ledger))
        recorded["source"]["commit"] = "f" * 40
        recorded["source"]["committed_tree"] = "e" * 40
        recorded["source"]["dirty"] = not ledger["source"]["dirty"]
        recorded["build"]["python_version"] = "3.99.0"
        recorded["build"]["python_executable_sha256"] = "a" * 64
        report = generator.verify(recorded)
        self.assertEqual((report["status"], report["reason"]),
                         ("VERIFIED", "CLAIMS_REDERIVED"))
        statuses = {row["claim"]: row["status"] for row in report["claims"]}
        self.assertEqual(statuses["source_identity"], "SHAPE_ONLY")
        self.assertEqual(statuses["build_identity"], "SHAPE_ONLY")
        for claim, status in statuses.items():
            if claim not in ("source_identity", "build_identity"):
                self.assertEqual(status, "VERIFIED", claim)
        derived = json.loads(json.dumps(ledger))
        derived["packet"]["sha256"] = "0" * 64
        refused = generator.verify(derived)
        self.assertEqual((refused["status"], refused["reason"]), ("REFUSED", "packet"))

    def test_ledger_verification_rejects_nested_json_type_substitutions(self):
        ledger = cli_artifacts()[0]

        def row(document, name):
            return next(item for item in document["expectations"]
                        if item["field"] == name)

        cases = [
            ("boolean for integer part", "standard",
             lambda d: d["standard"].__setitem__("part", True)),
            ("float for integer bytes", "packet",
             lambda d: d["packet"].__setitem__("bytes", float(d["packet"]["bytes"]))),
            ("float for expectation tag", "expectations",
             lambda d: row(d, "ChannelCount").__setitem__(
                 "tag", float(row(d, "ChannelCount")["tag"]))),
            ("float in nested prescale list", "expectations",
             lambda d: row(d, "PrescaleShift").__setitem__(
                 "table_b1", [False, 0.0, 8])),
        ]
        for label, reason, edit in cases:
            with self.subTest(case=label):
                document = json.loads(json.dumps(ledger))
                edit(document)
                report = generator.verify(document)
                self.assertEqual((report["status"], report["reason"]),
                                 ("REFUSED", reason))
                with patch.object(generator, "strict_json_equal",
                                  lambda left, right: left == right):
                    self.assertEqual(generator.verify(document)["status"], "VERIFIED",
                                     label + ": old Python equality accepts it")
        self.assertFalse(generator.strict_json_equal(float("nan"), float("nan")))
        self.assertFalse(generator.strict_json_equal(float("inf"), float("inf")))
        self.assertFalse(generator.strict_json_equal(True, 1))
        self.assertFalse(generator.strict_json_equal(1, 1.0))
        self.assertFalse(generator.strict_json_equal((1,), [1]))

    def test_strict_json_equality_mutant_restores_old_acceptance(self):
        """Restoring Python equality must make the strict controls fail."""
        before = '"VERIFIED" if strict_json_equal(value, reference) else "REFUSED"'
        source = source_text(GENERATOR)
        self.assertEqual(source.count(before), 1)
        mutant_source = source.replace(
            before, '"VERIFIED" if value == reference else "REFUSED"')
        mutant = types.ModuleType("mutant_packet")
        mutant.__file__ = str(GENERATOR)
        exec(compile(mutant_source, "<in-memory-mutant>", "exec"), mutant.__dict__)
        document = json.loads(json.dumps(cli_artifacts()[0]))
        document["standard"]["part"] = True
        self.assertEqual(generator.verify(document)["status"], "REFUSED")
        self.assertEqual(mutant.verify(document, root=ROOT)["status"], "VERIFIED",
                         "the equality-restoring mutant accepts the substitution")

    def test_ledger_receipt_cli_verifies_and_refuses_tampered_inputs(self):
        ledger = cli_artifacts()[0]
        text = json.dumps(ledger)
        with tempfile.TemporaryDirectory() as temp:
            valid = Path(temp) / "valid.json"
            valid.write_text(text, encoding="utf-8")
            accepted = subprocess.run(
                [sys.executable, "-B", str(GENERATOR), "--verify", str(valid)],
                capture_output=True, text=True, timeout=VERIFY_CLI_TIMEOUT_S)
            self.assertEqual(accepted.returncode, 0, accepted.stderr)
            result = json.loads(accepted.stdout)
            self.assertEqual((result["status"], result["reason"]),
                             ("VERIFIED", "CLAIMS_REDERIVED"))
            forged = Path(temp) / "forged.json"
            forged.write_text(json.dumps(dict(ledger, conformance="PASS")), encoding="utf-8")
            rejected = subprocess.run(
                [sys.executable, "-B", str(GENERATOR), "--verify", str(forged)],
                capture_output=True, text=True, timeout=VERIFY_CLI_TIMEOUT_S)
            self.assertEqual(rejected.returncode, 1, rejected.stderr)
            self.assertEqual(json.loads(rejected.stdout)["reason"], "conformance")
            self.assertNotIn(str(forged), rejected.stdout + rejected.stderr)
            receipts = [
                ("duplicate", text[:-1] + ', "conformance": "PASS"}', "LEDGER_JSON"),
                ("nonfinite", text[:-1] + ', "extra": NaN}', "LEDGER_JSON"),
            ]
            for name, content, reason in receipts:
                with self.subTest(case=name):
                    path = Path(temp) / (name + ".json")
                    path.write_text(content, encoding="utf-8")
                    output = io.StringIO()
                    with contextlib.redirect_stdout(output):
                        code = generator.main(["--verify", str(path)])
                    self.assertEqual(code, 1)
                    self.assertEqual(json.loads(output.getvalue())["reason"], reason)
                    self.assertNotIn(str(path), output.getvalue())
            with self.subTest(case="oversized"):
                path = Path(temp) / "oversized.json"
                path.write_text("{" + " " * 64 + "}", encoding="utf-8")
                output = io.StringIO()
                with patch.object(generator, "MAX_LEDGER_BYTES", 32), \
                        contextlib.redirect_stdout(output):
                    code = generator.main(["--verify", str(path)])
                self.assertEqual(code, 1)
                self.assertEqual(json.loads(output.getvalue())["reason"], "LEDGER_BUDGET")
                self.assertNotIn(str(path), output.getvalue())

    def test_ledger_receipt_cli_refuses_arguments_without_echo(self):
        missing = "hypercine-ledger-does-not-exist.json"
        cases = [([], "VERIFY_ARGUMENTS"),
                 ([missing, missing], "VERIFY_ARGUMENTS"),
                 ([missing], "LEDGER_UNREADABLE"),
                 (["."], "LEDGER_UNREADABLE")]
        for index, (argv, reason) in enumerate(cases):
            with self.subTest(case=index, reason=reason):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    code = generator.main(["--verify", *argv])
                self.assertEqual(code, 1)
                self.assertEqual(json.loads(output.getvalue())["reason"], reason)
                self.assertNotIn(missing, output.getvalue(),
                                 "a refusal must not echo its argument")

    def test_malformed_verification_never_echoes_arguments_or_emits_a_packet(self):
        marker = "PROBE_MISSING"
        cases = [["--verify=" + marker], ["--packet", "--verify", marker],
                 ["--help", "--verify", marker], [marker, "--verify"],
                 ["--verify", marker, "--packet"], ["--verify", "--packet"],
                 ["--verify", "--verify"], ["--verify", "--help"],
                 ["--verify", ""], ["--verify", marker, "--help"]]
        command = [sys.executable, "-B"] + (["-O"] if sys.flags.optimize else [])
        for args in cases:
            with self.subTest(args=args):
                result = subprocess.run(command + [str(GENERATOR)] + args,
                                        capture_output=True, timeout=VERIFY_CLI_TIMEOUT_S)
                self.assertEqual(result.stderr, b"")
                self.assertNotIn(marker.encode(), result.stdout)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(json.loads(result.stdout), {
                    "schema": generator.VERIFICATION_SCHEMA, "status": "REFUSED",
                    "reason": "VERIFY_ARGUMENTS"})

    def test_receipt_reader_bounds_the_read_and_checks_regular_file_first(self):
        reads = []
        real_fdopen = os.fdopen
        class Spy:
            def __init__(self, fd, mode):
                self.file = real_fdopen(fd, mode)
            def __enter__(self):
                return self
            def __exit__(self, *args):
                self.file.close()
            def fileno(self):
                return self.file.fileno()
            def read(self, size=-1):
                reads.append(size)
                return self.file.read(size)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "receipt.json"
            path.write_bytes(b"{}")
            with patch.object(generator.os, "fdopen", Spy):
                self.assertEqual(generator.read_ledger(path), {})
            self.assertEqual(reads, [generator.MAX_LEDGER_BYTES + 1])
            reads.clear()
            with patch.object(generator.os, "fdopen", Spy), \
                    patch.object(generator.os, "fstat") as fstat:
                fstat.return_value.st_mode = 0
                with self.assertRaisesRegex(generator.Refused, "^LEDGER_UNREADABLE$"):
                    generator.read_ledger(path)
                fstat.assert_called_once()
            self.assertEqual(reads, [], "a non-regular file must be refused before read")

    def test_receipt_reader_refuses_fifo_and_directory_without_blocking(self):
        with tempfile.TemporaryDirectory() as temp:
            if hasattr(os, "mkfifo"):
                fifo = Path(temp) / "receipt.fifo"
                os.mkfifo(fifo)
                started = time.monotonic()
                with self.assertRaisesRegex(generator.Refused, "^LEDGER_UNREADABLE$"):
                    generator.read_ledger(fifo)
                self.assertLess(time.monotonic() - started, 5.0)
            directory = Path(temp) / "receipt-dir"
            directory.mkdir()
            with self.assertRaisesRegex(generator.Refused, "^LEDGER_UNREADABLE$"):
                generator.read_ledger(directory)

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
