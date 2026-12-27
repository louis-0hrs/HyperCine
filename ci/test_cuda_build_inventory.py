#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Negative controls for the CUDA-ON build-inventory gate.

The gate exists to catch coverage that disappears while the build stays green.
These tests build a synthetic build tree in which every artefact is present and
then remove exactly one thing at a time, so each measurement is shown to fail
on the condition it claims to cover -- and to stay green otherwise.
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
CHECKER = HERE / "check_cuda_build_inventory.py"

BENCHMARKS = (
    "benchmark_wavelet", "benchmark_phase1b", "benchmark_phase1c",
    "benchmark_phase2a", "benchmark_phase2b", "benchmark_phase2c",
    "benchmark_phase2d", "benchmark_phase3a", "benchmark_phase3a1",
    "profile_encoder", "benchmark_codec",
)
CUDA_TESTS = (
    "test_entropy_capacity", "test_entropy_parallel", "test_hybrid_roundtrip",
    "test_phase2a", "test_phase2b", "test_phase2c", "test_phase2d",
)
# Not CUDA-gated; required here because this is the Linux upstream-enabled
# build where issue #11 needs the decoder dump executable and its test.
UPSTREAM_TESTS = ("decoder_sdk_dump",)
UPSTREAM_TEST_NAMES = ("decoder_differential_yu64_unpack",)
# Registered-but-not-in-CUDA_TESTS; the gate counts the total, so these matter.
OTHER_TESTS = (
    'benchmark_artifact_contract',
    'benchmark_phase1b_artifact_contract',
    'benchmark_wavelet_artifact_contract',
    'cpu_isa_selection',
    'decode_task_graph_workers_1',
    'decode_task_graph_workers_16',
    'decode_task_graph_workers_2',
    'decode_task_graph_workers_4',
    'gop2_original_stage_contract',
    'gop2_reference_inventory_integrity',
    'scheduler_contract_195_workers_1',
    'scheduler_contract_195_workers_16',
    'scheduler_contract_195_workers_2',
    'scheduler_contract_195_workers_4',
    'test_avi_sample',
    'test_codec_roundtrip',
    'test_cuda_pyramid',
    'test_cuda_wavelet',
    'test_diagnostic_geometry_guard',
    'test_phase3a',
    'test_reference_oracle',
    'test_reference_release_inventory',
    'test_transform_wavelet',
    'test_yuy2_stability',
)
# The synthetic tree models the measured Linux CUDA-ON inventory: 108 registered
# tests in hosted run 49175285760. Names beyond the real ones only pad the
# count; the gate checks only the names it must see.
OTHER_TESTS = OTHER_TESTS + tuple(
    'synthetic_registered_{:03d}'.format(index) for index in range(76))


def other_tests():
    """The 101 registered tests outside CUDA_TESTS (108 total)."""
    return OTHER_TESTS + UPSTREAM_TEST_NAMES


def test_line(index, name):
    """Reproduce ctest's right-aligned numbering.

    Single-digit ids are printed with two spaces (`Test  #1:`), multi-digit
    with one (`Test #10:`). A pattern that assumes one space silently loses
    every single-digit test -- the defect this parser was rewritten for.
    """
    pad = " " if index < 10 else ""
    return "  Test {}#{}: {}".format(pad, index, name)


def write_cuobjdump_shim(root, elf, ptx, exit_code=0):
    """Write a cuobjdump stand-in that prints fixed --list-elf/--list-ptx output."""
    (root / "cuobjdump-elf.txt").write_text(
        "".join(line + "\n" for line in elf), encoding="utf-8")
    (root / "cuobjdump-ptx.txt").write_text(
        "".join(line + "\n" for line in ptx), encoding="utf-8")
    script = root / "cuobjdump-shim.py"
    script.write_text(
        'import sys\n'
        'from pathlib import Path\n'
        'here = Path(__file__).resolve().parent\n'
        'name = ("cuobjdump-ptx.txt" if "--list-ptx" in sys.argv\n'
        '        else "cuobjdump-elf.txt")\n'
        'print((here / name).read_text(encoding="utf-8"), end="")\n'
        'raise SystemExit({})\n'.format(exit_code),
        encoding="utf-8")
    if os.name == 'nt':
        shim = root / "cuobjdump-shim.cmd"
        shim.write_text('@"{}" "{}" %*\n'.format(sys.executable, script),
                        encoding="utf-8")
    else:
        shim = root / "cuobjdump-shim"
        shim.write_text('#!/bin/sh\nexec "{}" "{}" "$@"\n'.format(
            sys.executable, script), encoding="utf-8")
        shim.chmod(0o755)
    return str(shim)


class SyntheticInventoryTree(unittest.TestCase):
    """Synthetic build tree shared by the inventory and sm_52 gate controls."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        (self.root / "benchmarks").mkdir()
        (self.root / "tests").mkdir()

        for name in BENCHMARKS:
            self._executable(self.root / "benchmarks" / name)
        for name in CUDA_TESTS + UPSTREAM_TESTS:
            self._executable(self.root / "tests" / name)

        # 129 compile objects across 126 unique sources (three dual entries, as
        # the real configuration has for a header-only TU used twice).
        sources = ["src/unit_{:03d}.cpp".format(i) for i in range(126)]
        entries = [{"file": s} for s in sources]
        entries.extend({"file": sources[0]}, )
        (self.root / "compile_commands.json").write_text(
            json.dumps(entries), encoding="utf-8")

        self._log(129, errors=0)

        self.names = sorted(other_tests()) + list(CUDA_TESTS)
        self._ctestfile(self.names)

    def _executable(self, path):
        path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        path.chmod(0o755)

    def _log(self, objects, errors=0):
        lines = []
        for i in range(objects):
            lines.append("[{}/{}] Building CXX object src/unit.o".format(i + 1, objects))
        lines.append("[{}/{}] Linking CXX executable benchmarks/benchmark_codec".format(
            objects + 1, objects + 1))
        lines.extend("error: synthetic failure" for _ in range(errors))
        (self.root / "build.log").write_text("\n".join(lines) + "\n",
                                             encoding="utf-8")

    def _ctestfile(self, names, total=None):
        body = "\n".join('add_test({} "/bin/true")'.format(n) for n in names)
        (self.root / "CTestTestfile.cmake").write_text(body + "\n",
                                                       encoding="utf-8")
        # ctest is not configured here, so the listing is supplied through a
        # shim that emits exactly what ctest -N emits for this test file.
        listing = ["Test project " + str(self.root)]
        for i, name in enumerate(names, start=1):
            listing.append(test_line(i, name))
        listing.append("")
        listing.append("Total Tests: {}".format(len(names) if total is None else total))
        if os.name == 'nt':
            # Windows cannot execute a POSIX shebang (WinError193). Keep the
            # real checker subprocess and all its negative controls; only the
            # synthetic ctest provider uses a native launcher.
            shim = self.root / 'ctest-shim.cmd'
            script = self.root / 'ctest-shim.py'
            script.write_text('from pathlib import Path\n'
                              'print(Path(__file__).with_suffix(".txt").read_text(encoding="utf-8"), end="")\n',
                              encoding='utf-8')
            script.with_suffix('.txt').write_text('\n'.join(listing) + '\n', encoding='utf-8')
            shim.write_text('@"{}" "{}"\n'.format(sys.executable, script), encoding='utf-8')
        else:
            shim = self.root / "ctest-shim"
            shim.write_text("#!/bin/sh\ncat <<'CTEST_EOF'\n" + "\n".join(listing)
                            + "\nCTEST_EOF\n", encoding="utf-8")
            shim.chmod(0o755)
        self.ctest = str(shim)

    def run_gate(self, *extra):
        result = subprocess.run(
            [sys.executable, str(CHECKER), "--build-dir", str(self.root),
             "--log", str(self.root / "build.log"), "--ctest", self.ctest,
             *extra],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return result.returncode, result.stdout


class InventoryGateTests(SyntheticInventoryTree):
    # -- positive baseline ---------------------------------------------------
    def test_complete_tree_passes(self):
        code, out = self.run_gate()
        self.assertEqual(code, 0, out)
        self.assertIn("108 CTest tests registered", out)

    # -- one removed artefact at a time --------------------------------------
    def test_deregistered_test_fails_even_when_executable_exists(self):
        """The review's required negative control."""
        names = [n for n in self.names if n != "test_phase2d"]
        self._ctestfile(names)
        self.assertTrue((self.root / "tests" / "test_phase2d").is_file(),
                        "executable must still exist for this control to mean anything")
        code, out = self.run_gate()
        self.assertEqual(code, 1, out)
        self.assertIn("has no CTest registration", out)
        self.assertIn("expected at least 108", out)

    def test_missing_test_executable_fails(self):
        (self.root / "tests" / "test_phase2d").unlink()
        code, out = self.run_gate()
        self.assertEqual(code, 1, out)
        self.assertIn("never built", out)

    def test_missing_upstream_dump_fails(self):
        """Issue #11: a re-narrowed registration must not stay green."""
        (self.root / "tests" / "decoder_sdk_dump").unlink()
        code, out = self.run_gate()
        self.assertEqual(code, 1, out)
        self.assertIn("tests/decoder_sdk_dump", out)
        self.assertIn("never built", out)

    def test_deregistered_upstream_dump_fails(self):
        # Keep the total at the registered floor: only the missing upstream
        # registration may explain this failure, not the count check.
        names = [n for n in self.names
                 if n != "decoder_differential_yu64_unpack"]
        names.append("decoder_differential_other")
        self._ctestfile(names)
        self.assertTrue((self.root / "tests" / "decoder_sdk_dump").is_file(),
                        "executable must still exist for this control to mean anything")
        code, out = self.run_gate()
        self.assertEqual(code, 1, out)
        self.assertIn("upstream test decoder_differential_yu64_unpack "
                      "has no CTest registration", out)
        self.assertNotIn("expected at least", out)

    def test_fewer_compiled_objects_fails(self):
        self._log(100)
        code, out = self.run_gate()
        self.assertEqual(code, 1, out)
        self.assertIn("objects were compiled", out)

    def test_fewer_translation_units_fails(self):
        entries = [{"file": "src/unit_{:03d}.cpp".format(i)} for i in range(100)]
        (self.root / "compile_commands.json").write_text(json.dumps(entries),
                                                        encoding="utf-8")
        code, out = self.run_gate()
        self.assertEqual(code, 1, out)
        self.assertIn("translation units are registered", out)

    def test_build_errors_fail(self):
        self._log(129, errors=1)
        code, out = self.run_gate()
        self.assertEqual(code, 1, out)
        self.assertIn("error line", out)

    # -- parser regression guards -------------------------------------------
    def test_single_digit_tests_are_counted(self):
        """`Test  #1:` must count; the old `Test #[0-9]` pattern lost them."""
        self.assertEqual(test_line(1, "x"), "  Test  #1: x")
        self.assertEqual(test_line(10, "x"), "  Test #10: x")
        sys.path.insert(0, str(HERE))
        import check_cuda_build_inventory as checker
        names, total = checker.parse_ctest_listing(
            "\n".join([test_line(1, "a"), test_line(2, "b"), test_line(10, "c"),
                       "Total Tests: 3"]) + "\n")
        self.assertEqual(len(names), 3)
        self.assertEqual(total, 3)

    def test_parse_disagreement_fails_loudly(self):
        """If ctest's total and the parsed lines disagree, the gate must fail."""
        self._ctestfile(self.names, total=40)
        code, out = self.run_gate()
        self.assertEqual(code, 1, out)
        self.assertIn("output format changed", out)


class Sm52ElfGateTests(SyntheticInventoryTree):
    """Issue #116 G0: sm_52 must be proven by real ELF cubins, not PTX or exit 0."""

    SM52_BINARIES = ("tests/test_phase2c", "hypercine_m4_resolution_probe")

    def setUp(self):
        super().setUp()
        self._executable(self.root / "hypercine_m4_resolution_probe")

    def _cuobjdump(self, elf, ptx, exit_code=0):
        return write_cuobjdump_shim(self.root, elf, ptx, exit_code)

    def run_sm52(self, cuobjdump):
        return self.run_gate("--cuobjdump", cuobjdump, "--require-sm52-elf",
                             *self.SM52_BINARIES)

    def test_sm52_elf_in_both_binaries_passes(self):
        shim = self._cuobjdump(
            ["ELF file    1: target.1.sm_52.cubin"],
            ["PTX file    1: target.1.compute_52.ptx"])
        code, out = self.run_sm52(shim)
        self.assertEqual(code, 0, out)
        self.assertIn("sm_52 ELF verified in 2 artifact(s)", out)
        self.assertIn("tests/test_phase2c (1 ELF, 1 PTX)", out)
        self.assertIn("hypercine_m4_resolution_probe (1 ELF, 1 PTX)", out)

    def test_ptx_only_sm52_is_refused(self):
        """compute_52 PTX alone does not prove an sm_52 cubin was compiled."""
        shim = self._cuobjdump(
            ["ELF file    1: target.1.sm_86.cubin"],
            ["PTX file    1: target.1.compute_52.ptx"])
        code, out = self.run_sm52(shim)
        self.assertEqual(code, 1, out)
        self.assertIn("has no sm_52 ELF cubin", out)

    def test_empty_elf_listing_is_refused(self):
        shim = self._cuobjdump([], ["PTX file    1: target.1.compute_52.ptx"])
        code, out = self.run_sm52(shim)
        self.assertEqual(code, 1, out)
        self.assertIn("no ELF entries", out)

    def test_similar_architecture_is_not_sm52(self):
        shim = self._cuobjdump(
            ["ELF file    1: target.1.sm_520.cubin"],
            ["PTX file    1: target.1.compute_52.ptx"])
        code, out = self.run_sm52(shim)
        self.assertEqual(code, 1, out)
        self.assertIn("has no sm_52 ELF cubin", out)

    def test_missing_sm52_binary_is_refused(self):
        (self.root / "hypercine_m4_resolution_probe").unlink()
        shim = self._cuobjdump(
            ["ELF file    1: target.1.sm_52.cubin"],
            ["PTX file    1: target.1.compute_52.ptx"])
        code, out = self.run_sm52(shim)
        self.assertEqual(code, 1, out)
        self.assertIn("sm_52 artifact hypercine_m4_resolution_probe was not built",
                      out)

    def test_cuobjdump_failure_is_refused(self):
        shim = self._cuobjdump(
            ["ELF file    1: target.1.sm_52.cubin"],
            ["PTX file    1: target.1.compute_52.ptx"], exit_code=1)
        code, out = self.run_sm52(shim)
        self.assertEqual(code, 1, out)
        self.assertIn("cuobjdump --list-elf exited 1", out)

    def test_missing_cuobjdump_is_refused(self):
        code, out = self.run_sm52(str(self.root / "no-such-cuobjdump"))
        self.assertEqual(code, 1, out)
        self.assertIn("cannot run cuobjdump --list-elf on tests/test_phase2c", out)

    def test_sm52_regex_requires_the_cubin_suffix(self):
        sys.path.insert(0, str(HERE))
        import check_cuda_build_inventory as checker
        self.assertTrue(checker.SM52_ELF_LINE.match(
            "ELF file    1: test_phase2c.1.sm_52.cubin"))
        self.assertFalse(checker.SM52_ELF_LINE.match(
            "PTX file    1: test_phase2c.1.compute_52.ptx"))
        self.assertFalse(checker.SM52_ELF_LINE.match(
            "ELF file    1: test_phase2c.1.sm_520.cubin"))


class StandaloneCudaGateTests(SyntheticInventoryTree):
    """Issue #33/#759: the standalone+CUDA compile-only target gate.

    The audit executable is configured only when HYPERCINE_BUILD_STANDALONE
    and HYPERCINE_ENABLE_CUDA are both ON, while both hosted upstream-enabled
    CUDA compile gates configure STANDALONE=OFF. Each control below deletes or
    omits exactly one required artefact and requires the gate to refuse it.
    """

    def setUp(self):
        super().setUp()
        sys.path.insert(0, str(HERE))
        import check_cuda_build_inventory as checker
        self.checker = checker
        self.audit = self.root / checker.STANDALONE_CUDA_EXECUTABLE
        self._executable(self.audit)
        self._standalone_commands()
        self._standalone_log()
        self.cuobjdump = write_cuobjdump_shim(
            self.root, ["ELF file    1: audit.1.sm_86.cubin"], [])

    def _standalone_commands(self, omitted=(), audit_command=None):
        entries = []
        for source in self.checker.STANDALONE_CUDA_SOURCES:
            if source in omitted:
                continue
            command = "c++ -c " + source
            if source == self.checker.STANDALONE_CUDA_AUDIT_SOURCE:
                command = (audit_command if audit_command is not None else
                           "c++ -c {} {}".format(
                               self.checker.STANDALONE_CUDA_AUDIT_DEFINE,
                               source))
            entries.append({"file": "/work/" + source, "command": command})
        (self.root / "compile_commands.json").write_text(
            json.dumps(entries), encoding="utf-8")

    def _standalone_log(self, omitted=(), errors=0, link=True, sep="/"):
        lines = []
        for index, source in enumerate(self.checker.STANDALONE_CUDA_SOURCES):
            if source in omitted:
                continue
            object_path = sep.join(
                ("CMakeFiles", "hypercine_standalone.dir", source + ".o"))
            lines.append("[{}/{}] Building CXX object {}".format(
                index + 1, len(lines) + 2, object_path))
        if link:
            lines.append("[{}/{}] Linking CXX executable {}".format(
                len(lines) + 1, len(lines) + 1, self.checker.STANDALONE_CUDA_EXECUTABLE))
        lines.extend("error: synthetic failure" for _ in range(errors))
        (self.root / "build.log").write_text(
            "\n".join(lines) + "\n", encoding="utf-8")

    def run_standalone(self, cuobjdump=None):
        result = subprocess.run(
            [sys.executable, str(CHECKER), "--standalone-cuda",
             "--build-dir", str(self.root), "--log",
             str(self.root / "build.log"),
             "--cuobjdump", cuobjdump or self.cuobjdump],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return result.returncode, result.stdout

    # -- positive baseline ---------------------------------------------------
    def test_complete_standalone_tree_passes(self):
        code, out = self.run_standalone()
        self.assertEqual(code, 0, out)
        self.assertIn("PASS: standalone CUDA-ON build inventory complete", out)
        self.assertIn("{} translation units compiled".format(
            len(self.checker.STANDALONE_CUDA_SOURCES)), out)
        self.assertIn("CUDA ELF verified in "
                      "hypercine_encode_filmscan3_cuda_audit: 1 ELF entries", out)

    def test_windows_backslash_object_paths_pass(self):
        self._standalone_log(sep="\\")
        code, out = self.run_standalone()
        self.assertEqual(code, 0, out)

    # -- deletion / omission controls ---------------------------------------
    def test_deleted_audit_executable_fails(self):
        self.audit.unlink()
        code, out = self.run_standalone()
        self.assertEqual(code, 1, out)
        self.assertIn("standalone CUDA executable "
                      "hypercine_encode_filmscan3_cuda_audit was never built", out)

    def test_omitted_cuda_source_fails(self):
        source = "src/cuda/wavelet_cuda_reference.cu"
        self._standalone_log(omitted=(source,))
        code, out = self.run_standalone()
        self.assertEqual(code, 1, out)
        self.assertIn("1 of {} expected translation units were not compiled"
                      .format(len(self.checker.STANDALONE_CUDA_SOURCES)), out)
        self.assertIn(source, out)

    def test_unregistered_source_fails(self):
        source = "src/cuda/wavelet_cuda_api.cu"
        self._standalone_commands(omitted=(source,))
        code, out = self.run_standalone()
        self.assertEqual(code, 1, out)
        self.assertIn("compile_commands.json does not register 1 of", out)
        self.assertIn(source, out)

    def test_missing_audit_define_fails(self):
        self._standalone_commands(
            audit_command="c++ -c " + self.checker.STANDALONE_CUDA_AUDIT_SOURCE)
        code, out = self.run_standalone()
        self.assertEqual(code, 1, out)
        self.assertIn("is not compiled with -DHYPERCINE_CUDA_AUDIT=1", out)

    def test_missing_link_line_fails(self):
        self._standalone_log(link=False)
        code, out = self.run_standalone()
        self.assertEqual(code, 1, out)
        self.assertIn("build log has no link line for "
                      "hypercine_encode_filmscan3_cuda_audit", out)

    def test_build_error_line_fails(self):
        self._standalone_log(errors=1)
        code, out = self.run_standalone()
        self.assertEqual(code, 1, out)
        self.assertIn("build log contains 1 error line(s)", out)

    def test_missing_cuda_elf_cubin_fails(self):
        shim = write_cuobjdump_shim(
            self.root, [], ["PTX file    1: audit.1.compute_86.ptx"])
        code, out = self.run_standalone(shim)
        self.assertEqual(code, 1, out)
        self.assertIn("contains no CUDA ELF cubin in cuobjdump --list-elf", out)

    def test_cuobjdump_failure_fails(self):
        shim = write_cuobjdump_shim(
            self.root, ["ELF file    1: audit.1.sm_86.cubin"], [], exit_code=1)
        code, out = self.run_standalone(shim)
        self.assertEqual(code, 1, out)
        self.assertIn("cuobjdump --list-elf exited 1", out)


if __name__ == "__main__":
    unittest.main()
