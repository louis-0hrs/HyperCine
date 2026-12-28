#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
#
# S28 portable controls. No Vulkan loader, device or S25 binary is required.
# They prove that the A2 qualification lane is explicitly opt-in, that a
# missing/invalid ICD manifest and a wrong device fail closed with one fixed
# lane/stage/code diagnostic (no path, exception or child output escapes),
# that each phase requires one well-formed, finite, strictly positive wall
# measurement before ceilings apply, that the calibrated 260/150/170 ms pins
# and 200/115/125 ms A2 ceilings still gate the output, that the child is
# started with the --require-a2 hardware-identity proof as well as
# --measure-wall, and that the real CMake registration leaves the default
# CTest inventory without the A2 test while registering it only when
# requested.

import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = Path(HERE).resolve().parent
WRAPPER_PATH = os.path.join(
    HERE, "test_vulkan_host_cached_memory_4k_a2_ceilings.py"
)

NEGATIVE_LINES = (
    "S25 NEGATIVE: held color poison+input change",
    "S25 NEGATIVE: held wavelet_h poison+input change",
    "S25 NEGATIVE: held wavelet_v poison+input change",
    "S25 NEGATIVE: rejected color partial planes (only Y written)",
    "S25 NEGATIVE: rejected color one sample changed",
    "S25 NEGATIVE: rejected color post-warmup no-op",
    "S25 NEGATIVE: rejected wavelet_h partial planes (only low written)",
    "S25 NEGATIVE: rejected wavelet_h one sample changed",
    "S25 NEGATIVE: rejected wavelet_h post-warmup no-op",
    "S25 NEGATIVE: rejected wavelet_v partial planes (only low written)",
    "S25 NEGATIVE: rejected wavelet_v one sample changed",
    "S25 NEGATIVE: rejected wavelet_v post-warmup no-op",
)
SELFTEST_LINE = (
    "S25 A2_SELFTEST: 13 synthetic identity/ceiling decisions passed"
)
SESSION_LINE = (
    'S25 SESSION: device_name="NVIDIA A2" vendor_id=0x10de '
    "device_id=0x25b6 device_type=discrete-gpu software=false "
    "api_version=0x403000 driver_version=0x00000000"
)
IDENTITY_LINE = (
    "S25 A2_QUALIFICATION: IDENTITY PASS "
    "(exact NVIDIA A2, vendor=0x10de, device=0x25b6)"
)
A2_PASS_LINE = (
    "S25 A2_QUALIFICATION: PASS (3/3 timed calls within ceilings "
    "260.0/150.0/170.0)"
)
VALID_ICD = {
    "file_format_version": "1.0.0",
    "ICD": {
        "library_path": "/usr/lib/x86_64-linux-gnu/libvulkan_nvidia.so.1",
        "api_version": "1.3.277",
    },
}


def _load_wrapper():
    spec = importlib.util.spec_from_file_location(
        "hypercine_s28_a2_wrapper_test", WRAPPER_PATH
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load the S28 wrapper")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return module


wrapper = _load_wrapper()


def make_output(
    device="NVIDIA A2",
    walls=("164.6", "74.1", "80.4"),
    ceilings="260.0/150.0/170.0",
    session=SESSION_LINE,
    identity=IDENTITY_LINE,
    a2_pass=A2_PASS_LINE,
    wall_line=None,
):
    if wall_line is None:
        wall_line = (
            "S25 wall_ms color=%s wavelet_h=%s wavelet_v=%s ceilings=%s"
            % (walls[0], walls[1], walls[2], ceilings)
        )
    return "\n".join(
        [
            SELFTEST_LINE,
            *NEGATIVE_LINES,
            session,
            identity,
            "S25 cases=3 samples=33177600 wall_checks=3 checks=18",
            wall_line,
            "S25 measured_checks color=8/8 wavelet_h=8/8 wavelet_v=8/8",
            "S25 measured_samples color=132710400 wavelet_h=66355200 "
            "wavelet_v=66355200 poison=0x5A5A",
            a2_pass,
            "S25 RESULT: PASS (3 parity cases, 33177600 samples, "
            "3 host-cached 4K wall ceilings, 12 negative controls; "
            "host-specific %s)" % device,
        ]
    ) + "\n"


EXPECTED_FAIL_RE = re.compile(
    r"\AS28 RESULT: FAIL \(lane=s28-a2-ceilings stage=[a-z]+ code=[A-Z0-9_]+"
    r"(?: phase=(?:color|wavelet_h|wavelet_v))?"
    r"(?: env=HYPERCINE_A2_ICD)?\)\Z"
)


class A2WrapperControlsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.icd = os.path.join(self.tmp.name, "nvidia_icd.json")
        with open(self.icd, "w", encoding="utf-8") as handle:
            json.dump(VALID_ICD, handle)

    def run_wrapper(self, output=None, returncode=0, env=None, error=None):
        captured = {}

        def fake_run(binary, child_env):
            captured["binary"] = binary
            captured["env"] = dict(child_env)
            if error is not None:
                return None, None, error
            return output, returncode, None

        runtime_env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            wrapper.ICD_ENV: self.icd,
        }
        if env:
            runtime_env.update(env)
        stdout = io.StringIO()
        with patch.dict(os.environ, runtime_env, clear=True), \
                patch.object(sys, "argv", [WRAPPER_PATH, sys.executable]), \
                patch.object(wrapper, "run_s25", side_effect=fake_run), \
                contextlib.redirect_stdout(stdout):
            rc = wrapper.main()
        return rc, stdout.getvalue(), captured

    def assert_fail(self, rc, output, fragment):
        self.assertEqual(rc, 1, output)
        lines = output.splitlines()
        self.assertEqual(len(lines), 1, output)
        self.assertRegex(lines[0], EXPECTED_FAIL_RE)
        if fragment is not None:
            self.assertIn(fragment, lines[0])
        self.assertNotIn("S28 RESULT: PASS", output)
        self.assertNotIn("Traceback", output)

    def test_missing_explicit_icd_is_fail_closed(self):
        with self.assertRaises(wrapper.LaneError) as caught:
            wrapper.resolve_icd({})
        self.assertEqual(caught.exception.code, "ICD_ENV_UNSET")
        self.assertEqual(caught.exception.env_name, wrapper.ICD_ENV)
        self.assertEqual(str(caught.exception), "ICD_ENV_UNSET")

        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
        proc = subprocess.run(
            [sys.executable, "-B", WRAPPER_PATH, sys.executable],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stderr, "")
        self.assertEqual(
            proc.stdout,
            "S28 RESULT: FAIL (lane=s28-a2-ceilings stage=preflight "
            "code=ICD_ENV_UNSET env=HYPERCINE_A2_ICD)\n",
        )
        self.assertNotIn("S28 RESULT: PASS", proc.stdout)

    def test_missing_or_invalid_icd_path_is_fail_closed(self):
        with self.assertRaises(wrapper.LaneError) as caught:
            wrapper.resolve_icd({wrapper.ICD_ENV: ""})
        self.assertEqual(caught.exception.code, "ICD_ENV_EMPTY")

        missing = os.path.join(self.tmp.name, "missing_icd.json")
        for path in (missing, self.tmp.name):
            with self.subTest(path=path), self.assertRaises(wrapper.LaneError) as caught:
                wrapper.resolve_icd({wrapper.ICD_ENV: path})
            self.assertEqual(caught.exception.code, "ICD_MISSING")
            self.assertNotIn(self.tmp.name, str(caught.exception))

        bad_json = os.path.join(self.tmp.name, "bad.json")
        with open(bad_json, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        with self.assertRaises(wrapper.LaneError) as caught:
            wrapper.resolve_icd({wrapper.ICD_ENV: bad_json})
        self.assertEqual(caught.exception.code, "ICD_INVALID_JSON")
        self.assertNotIn(self.tmp.name, str(caught.exception))

        not_icd = os.path.join(self.tmp.name, "not_icd.json")
        with open(not_icd, "w", encoding="utf-8") as handle:
            json.dump({"file_format_version": "1.0.0"}, handle)
        with self.assertRaises(wrapper.LaneError) as caught:
            wrapper.resolve_icd({wrapper.ICD_ENV: not_icd})
        self.assertEqual(caught.exception.code, "ICD_NOT_MANIFEST")

        no_library = os.path.join(self.tmp.name, "no_library.json")
        with open(no_library, "w", encoding="utf-8") as handle:
            json.dump({"file_format_version": "1.0.0", "ICD": {}}, handle)
        with self.assertRaises(wrapper.LaneError) as caught:
            wrapper.resolve_icd({wrapper.ICD_ENV: no_library})
        self.assertEqual(caught.exception.code, "ICD_NO_LIBRARY")

        # Permission-bit semantics are POSIX-only; Windows has no geteuid.
        if hasattr(os, "geteuid") and os.geteuid() != 0:
            unreadable = os.path.join(self.tmp.name, "unreadable.json")
            with open(unreadable, "w", encoding="utf-8") as handle:
                json.dump(VALID_ICD, handle)
            os.chmod(unreadable, 0)
            self.addCleanup(os.chmod, unreadable, 0o600)
            with self.assertRaises(wrapper.LaneError) as caught:
                wrapper.resolve_icd({wrapper.ICD_ENV: unreadable})
            self.assertEqual(caught.exception.code, "ICD_UNREADABLE")

        rc, output, captured = self.run_wrapper(
            output=make_output(), env={wrapper.ICD_ENV: missing}
        )
        self.assert_fail(
            rc, output,
            "stage=preflight code=ICD_MISSING env=HYPERCINE_A2_ICD",
        )
        self.assertNotIn(missing, output)
        self.assertNotIn("binary", captured)

    def test_explicit_icd_is_pinned_and_inherited_selectors_are_cleared(self):
        env = wrapper.build_child_env(
            {
                "PATH": "/usr/bin",
                wrapper.ICD_ENV: self.icd,
                "VK_DRIVER_FILES": "/inherited/nvidia_icd.json",
                "VK_ICD_FILENAMES": "/inherited/nvidia_icd.json",
                "VK_ADD_DRIVER_FILES": "/inherited/extra.json",
                "VK_ADD_ICD_FILENAMES": "/inherited/extra.json",
                "VK_LOADER_DRIVERS_SELECT": "nvidia*",
                "VK_LOADER_DRIVERS_DISABLE": "lvp*",
                "MESA_VK_DEVICE_SELECT": "0",
                "DRI_PRIME": "1",
            },
            self.icd,
        )
        for name in wrapper.VK_PINNED:
            self.assertEqual(env[name], self.icd)
        for name in wrapper.REMOVED_ENV:
            self.assertNotIn(name, env)

        leftover = dict(env)
        leftover["VK_LOADER_DRIVERS_SELECT"] = "nvidia*"
        with self.assertRaises(wrapper.LaneError) as caught:
            wrapper.verify_child_env(leftover, self.icd)
        self.assertEqual(caught.exception.code, "ENV_UNCLEAN")

        wrong_pin = dict(env)
        wrong_pin["VK_DRIVER_FILES"] = "/other/icd.json"
        with self.assertRaises(wrapper.LaneError) as caught:
            wrapper.verify_child_env(wrong_pin, self.icd)
        self.assertEqual(caught.exception.code, "ENV_PIN_MISMATCH")

    def test_requested_positive_passes_with_explicit_icd(self):
        rc, output, captured = self.run_wrapper(
            output=make_output(),
            env={
                "VK_DRIVER_FILES": "/inherited/other_icd.json",
                "VK_LOADER_DRIVERS_SELECT": "nvidia*",
            },
        )
        self.assertEqual(rc, 0, output)
        self.assertIn("S28 RESULT: PASS", output)
        self.assertEqual(captured["env"]["VK_DRIVER_FILES"], self.icd)
        self.assertEqual(captured["env"]["VK_ICD_FILENAMES"], self.icd)
        self.assertNotIn("VK_LOADER_DRIVERS_SELECT", captured["env"])

    def test_child_is_started_with_require_a2_and_measure_wall(self):
        binary = os.path.join(self.tmp.name, "fake_s25_child")
        expected_env = {
            wrapper.ICD_ENV: self.icd,
            "PATH": "/sentinel/bin",
        }
        captured = {}

        class FakeProc:
            pid = 4242
            returncode = 0

            def communicate(self, timeout=None):
                captured["timeout"] = timeout
                return "S25 mock child output\n", None

        def fake_popen(argv, **kwargs):
            captured["argv"] = list(argv)
            captured["kwargs"] = dict(kwargs)
            captured["env"] = dict(kwargs.get("env") or {})
            return FakeProc()

        with patch.object(
            wrapper.subprocess, "Popen", side_effect=fake_popen
        ):
            output, returncode, error = wrapper.run_s25(binary, expected_env)
        self.assertIsNone(error)
        self.assertEqual(returncode, 0, output)
        self.assertEqual(output, "S25 mock child output\n")
        self.assertEqual(
            captured["argv"],
            [binary, "--require-a2", "--measure-wall"],
        )
        self.assertEqual(captured["env"], expected_env)
        self.assertEqual(captured["kwargs"]["stdout"], subprocess.PIPE)
        self.assertEqual(captured["kwargs"]["stderr"], subprocess.STDOUT)
        self.assertIs(captured["kwargs"]["start_new_session"], True)
        self.assertEqual(captured["timeout"], wrapper.TIMEOUT_S)

        if os.name != "posix":
            # Windows CreateProcess cannot execute a shebang script directly;
            # the mocked Popen assertions above cover the spawn contract.
            return

        record = os.path.join(self.tmp.name, "argv.txt")
        script = os.path.join(self.tmp.name, "fake_s25.py")
        with open(script, "w", encoding="utf-8") as handle:
            handle.write(
                "#!%s\n"
                "import json, sys\n"
                "open(%r, 'w', encoding='utf-8').write(json.dumps(sys.argv[1:]))\n"
                % (sys.executable, record)
            )
        os.chmod(script, 0o755)
        output, returncode, error = wrapper.run_s25(script, {})
        self.assertIsNone(error)
        self.assertEqual(returncode, 0, output)
        with open(record, "r", encoding="utf-8") as handle:
            self.assertEqual(
                json.load(handle), ["--require-a2", "--measure-wall"]
            )

    def test_wrong_device_or_identity_fails_closed(self):
        cases = (
            ("NVIDIA RTX A6000", "code=DEVICE_MISMATCH"),
            ("NVIDIA A2 Fake", "code=DEVICE_MISMATCH"),
            ("llvmpipe (LLVM 19.1.7, 256 bits)", "code=DEVICE_MISMATCH"),
        )
        for device, fragment in cases:
            with self.subTest(device=device):
                rc, output, _ = self.run_wrapper(
                    output=make_output(device=device)
                )
                self.assert_fail(rc, output, fragment)

        identity_cases = (
            ("vendor", make_output(session=SESSION_LINE.replace(
                "vendor_id=0x10de", "vendor_id=0x1002")), "SESSION_MISMATCH"),
            ("device_id", make_output(session=SESSION_LINE.replace(
                "device_id=0x25b6", "device_id=0x25b7")), "SESSION_MISMATCH"),
            ("software", make_output(session=SESSION_LINE.replace(
                "software=false", "software=true")), "SESSION_MISMATCH"),
            ("type", make_output(session=SESSION_LINE.replace(
                "device_type=discrete-gpu", "device_type=cpu")),
             "SESSION_MISMATCH"),
            ("identity", make_output(identity=IDENTITY_LINE.replace(
                "vendor=0x10de", "vendor=0x1002")), "IDENTITY_MISMATCH"),
            ("a2_qual", make_output(a2_pass=A2_PASS_LINE.replace(
                "PASS", "FAIL")), "A2_QUALIFICATION_MISMATCH"),
        )
        for label, output_text, code in identity_cases:
            with self.subTest(label=label):
                rc, output, _ = self.run_wrapper(output=output_text)
                self.assert_fail(rc, output, "code=%s" % code)

    def test_child_failure_and_skip_code_are_red(self):
        for returncode in (1, 77):
            with self.subTest(returncode=returncode):
                rc, output, _ = self.run_wrapper(
                    output=make_output(), returncode=returncode
                )
                self.assert_fail(rc, output, "stage=validate code=CHILD_EXIT")

        rc, output, _ = self.run_wrapper(
            output=make_output(), returncode=-9
        )
        self.assert_fail(rc, output, "code=CHILD_SIGNALED")

        rc, output, _ = self.run_wrapper(
            output=make_output().replace(
                "S25 RESULT: PASS", "S25 RESULT: FAIL (wall_ok=0)"
            ),
            returncode=1,
        )
        self.assert_fail(rc, output, "code=CHILD_REPORTED_FAIL")

        for stage, code, error in (
            ("spawn", "SPAWN_FAILED", ("spawn", "SPAWN_FAILED")),
            ("timeout", "CHILD_TIMEOUT", ("timeout", "CHILD_TIMEOUT")),
            ("read", "CHILD_READ_FAILED", ("read", "CHILD_READ_FAILED")),
        ):
            with self.subTest(stage=stage):
                rc, output, _ = self.run_wrapper(error=error)
                self.assert_fail(rc, output, "stage=%s code=%s" % (stage, code))

    def test_a2_ceilings_and_s25_pins_still_gate(self):
        rc, output, _ = self.run_wrapper(output=make_output())
        self.assertEqual(rc, 0, output)
        borderline = {
            "color": ("200.0", "74.1", "80.4"),
            "wavelet_h": ("164.6", "115.0", "80.4"),
            "wavelet_v": ("164.6", "74.1", "125.0"),
        }
        for name, walls in borderline.items():
            with self.subTest(name=name, limit="exact"):
                rc, output, _ = self.run_wrapper(output=make_output(walls=walls))
                self.assertEqual(rc, 0, output)
        over = {
            "color": ("200.1", "74.1", "80.4"),
            "wavelet_h": ("164.6", "115.1", "80.4"),
            "wavelet_v": ("164.6", "74.1", "125.1"),
        }
        for name, walls in over.items():
            with self.subTest(name=name, limit="over"):
                rc, output, _ = self.run_wrapper(output=make_output(walls=walls))
                self.assert_fail(
                    rc, output,
                    "code=CEILING_EXCEEDED phase=%s" % name,
                )

        rc, output, _ = self.run_wrapper(
            output=make_output(ceilings="300.0/150.0/170.0")
        )
        self.assert_fail(rc, output, "code=CEILINGS_MISMATCH")

    def test_each_phase_requires_one_finite_positive_wall(self):
        phase_cases = (
            ("0.0", "WALL_NOT_POSITIVE"),
            ("-0.1", "WALL_NOT_POSITIVE"),
            ("1.2.3", "WALL_MALFORMED"),
            ("nan", "WALL_NOT_FINITE"),
            ("inf", "WALL_NOT_FINITE"),
            ("1e309", "WALL_NOT_FINITE"),
        )
        for index, phase in enumerate(("color", "wavelet_h", "wavelet_v")):
            for token, code in phase_cases:
                with self.subTest(phase=phase, token=token):
                    walls = ["164.6", "74.1", "80.4"]
                    walls[index] = token
                    rc, output, _ = self.run_wrapper(
                        output=make_output(walls=tuple(walls))
                    )
                    self.assert_fail(
                        rc, output,
                        "code=%s phase=%s" % (code, phase),
                    )

        structure_cases = (
            (
                "S25 wall_ms color=164.6 wavelet_h=74.1 ceilings=260.0/150.0/170.0",
                "code=WALL_MISSING phase=wavelet_v",
            ),
            (
                "S25 wall_ms color=164.6 color=165.0 wavelet_h=74.1 "
                "wavelet_v=80.4 ceilings=260.0/150.0/170.0",
                "code=WALL_DUPLICATE phase=color",
            ),
            (
                "S25 wall_ms color=164.6 wavelet_h=74.1 wavelet_v=80.4 "
                "extra=1 ceilings=260.0/150.0/170.0",
                "code=WALL_FIELD_UNKNOWN",
            ),
            (
                "S25 wall_ms color=164.6 wavelet_h=74.1 wavelet_v=80.4",
                "code=CEILINGS_MISSING",
            ),
            (
                "S25 wall_ms color=1.2.3 wavelet_h=0.0 wavelet_v=0.0 "
                "ceilings=260.0/150.0/170.0",
                "code=WALL_MALFORMED phase=color",
            ),
        )
        for wall_line, fragment in structure_cases:
            with self.subTest(wall_line=wall_line):
                rc, output, _ = self.run_wrapper(
                    output=make_output(wall_line=wall_line)
                )
                self.assert_fail(rc, output, fragment)


@unittest.skipUnless(
    os.name == "posix", "sentinel child controls require POSIX process groups"
)
class A2WrapperSentinelControlsTest(unittest.TestCase):
    """Drive the real wrapper and prove no raw path/child text escapes.

    Every negative case embeds a sentinel in an input that used to be echoed
    (missing/unreadable manifest path, invalid-JSON path, executable path or
    child stdout/stderr) and asserts exit status 1, exactly one fixed
    lane/stage/code line, and the sentinel absent from stdout *and* stderr.
    """

    SENTINEL = "HC_S28_SENTINEL_6a1d3f"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.icd = os.path.join(self.tmp.name, "nvidia_icd.json")
        with open(self.icd, "w", encoding="utf-8") as handle:
            json.dump(VALID_ICD, handle)

    def _env(self, extra=None):
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            wrapper.ICD_ENV: self.icd,
        }
        if extra:
            env.update(extra)
        return env

    def _make_script(self, filename, body):
        path = os.path.join(self.tmp.name, filename)
        script = "#!%s\n" % sys.executable
        script += "import sys, time\n"
        script += "SENTINEL = %r\n" % self.SENTINEL
        script += "VALID_OUTPUT = %r\n" % make_output()
        script += textwrap.dedent(body)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(script)
        os.chmod(path, 0o755)
        return path

    def _run_wrapper(self, binary, env=None, timeout=30):
        proc = subprocess.run(
            [sys.executable, "-B", WRAPPER_PATH, binary],
            env=self._env(env),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )
        return proc.returncode, proc.stdout, proc.stderr

    def _run_injected(self, prelude, binary, timeout=30):
        script = (
            "import importlib.util, sys\n"
            "spec = importlib.util.spec_from_file_location('hc_s28_wrapper', %r)\n"
            "m = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(m)\n"
            "%s\n"
            "sys.argv = [%r, %r]\n"
            "sys.exit(m.main())\n"
        ) % (WRAPPER_PATH, textwrap.dedent(prelude), WRAPPER_PATH, binary)
        proc = subprocess.run(
            [sys.executable, "-B", "-c", script],
            env=self._env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )
        return proc.returncode, proc.stdout, proc.stderr

    def assert_fail_diagnostic(
        self, returncode, stdout, stderr, stage, code, phase=None, env_name=None
    ):
        self.assertEqual(returncode, 1, stdout + stderr)
        self.assertEqual(stderr, "")
        lines = stdout.splitlines()
        self.assertEqual(len(lines), 1, stdout)
        fields = [
            "lane=s28-a2-ceilings", "stage=%s" % stage, "code=%s" % code
        ]
        if phase is not None:
            fields.append("phase=%s" % phase)
        if env_name is not None:
            fields.append("env=%s" % env_name)
        self.assertEqual(
            lines[0], "S28 RESULT: FAIL (%s)" % " ".join(fields), stdout
        )
        self.assertNotIn("S28 RESULT: PASS", stdout)
        self.assertNotIn(self.SENTINEL, stdout)
        self.assertNotIn(self.SENTINEL, stderr)
        self.assertNotIn("Traceback", stdout + stderr)

    def test_success_prints_only_validated_allowlisted_output(self):
        child = self._make_script("valid.py", """
            sys.stdout.write(VALID_OUTPUT)
            if sys.argv[1:] != ["--require-a2", "--measure-wall"]:
                sys.exit(9)
        """)
        rc, out, err = self._run_wrapper(child)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(err, "")
        self.assertNotIn(self.SENTINEL, out)
        expected = make_output().splitlines() + [
            "S28 cases=3 samples=33177600 wall_checks=6 checks=9",
            "S28 wall_ms color=164.6 wavelet_h=74.1 wavelet_v=80.4 "
            "s25_ceilings=ceilings=260.0/150.0/170.0 "
            "tight_ceilings=200.0/115.0/125.0",
            "S28 RESULT: PASS (S25 4K copy-out on NVIDIA A2; "
            "33177600 samples; 260/150/170 pins + 200/115/125 A2 ceilings; "
            "not an llvmpipe qualification)",
        ]
        self.assertEqual(out.splitlines(), expected)

    def test_missing_icd_path_sentinel_is_not_published(self):
        path = os.path.join(self.tmp.name, self.SENTINEL + "_missing.json")
        rc, out, err = self._run_wrapper(
            sys.executable, env={wrapper.ICD_ENV: path}
        )
        self.assert_fail_diagnostic(
            rc, out, err, "preflight", "ICD_MISSING",
            env_name=wrapper.ICD_ENV,
        )

    def test_unreadable_icd_path_sentinel_is_not_published(self):
        if os.geteuid() == 0:
            self.skipTest("root bypasses file permission bits")
        path = os.path.join(self.tmp.name, self.SENTINEL + "_unreadable.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(VALID_ICD, handle)
        os.chmod(path, 0)
        self.addCleanup(os.chmod, path, 0o600)
        rc, out, err = self._run_wrapper(
            sys.executable, env={wrapper.ICD_ENV: path}
        )
        self.assert_fail_diagnostic(
            rc, out, err, "preflight", "ICD_UNREADABLE",
            env_name=wrapper.ICD_ENV,
        )

    def test_invalid_icd_json_path_sentinel_is_not_published(self):
        path = os.path.join(self.tmp.name, self.SENTINEL + "_bad.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("{not json " + self.SENTINEL + "}")
        rc, out, err = self._run_wrapper(
            sys.executable, env={wrapper.ICD_ENV: path}
        )
        self.assert_fail_diagnostic(
            rc, out, err, "preflight", "ICD_INVALID_JSON",
            env_name=wrapper.ICD_ENV,
        )

    def test_missing_binary_path_sentinel_is_not_published(self):
        path = os.path.join(self.tmp.name, self.SENTINEL + "_binary")
        rc, out, err = self._run_wrapper(path)
        self.assert_fail_diagnostic(rc, out, err, "preflight", "BINARY_MISSING")

    def test_spawn_failure_sentinel_is_not_published(self):
        path = os.path.join(self.tmp.name, self.SENTINEL + "_bad_exec")
        with open(path, "wb") as handle:
            handle.write(b"not an executable format " + self.SENTINEL.encode())
        os.chmod(path, 0o755)
        rc, out, err = self._run_wrapper(path)
        self.assert_fail_diagnostic(rc, out, err, "spawn", "SPAWN_FAILED")

    def test_failed_child_sentinel_is_not_published(self):
        scripts = (
            ("reported_fail", "CHILD_REPORTED_FAIL", """
                sys.stdout.write(VALID_OUTPUT)
                sys.stdout.write("S25 RESULT: FAIL (" + SENTINEL + ")\\n")
                sys.stderr.write(SENTINEL + " stderr\\n")
                sys.exit(1)
            """),
            ("exit_77", "CHILD_EXIT", """
                sys.stdout.write("noise " + SENTINEL + "\\n")
                sys.stdout.write(VALID_OUTPUT)
                sys.stderr.write(SENTINEL + " stderr\\n")
                sys.exit(77)
            """),
        )
        for label, code, body in scripts:
            with self.subTest(label=label):
                child = self._make_script(label + ".py", body)
                rc, out, err = self._run_wrapper(child)
                self.assert_fail_diagnostic(rc, out, err, "validate", code)

    def test_malformed_child_sentinel_is_not_published(self):
        scripts = (
            ("noise_line", "LINE_COUNT_MISMATCH", """
                sys.stdout.write("noise " + SENTINEL + "\\n")
                sys.stdout.write(VALID_OUTPUT)
                sys.stderr.write(SENTINEL + " stderr\\n")
            """),
            ("garbage_invalid_utf8", "LINE_COUNT_MISMATCH", """
                sys.stdout.buffer.write(
                    b"noise " + SENTINEL.encode() + bytes((10, 255, 254, 10))
                )
                sys.stdout.buffer.flush()
                sys.stderr.write(SENTINEL + " stderr\\n")
            """),
            ("zero_wall", "WALL_NOT_POSITIVE", """
                sys.stdout.write(VALID_OUTPUT.replace(
                    "color=164.6", "color=0.0"))
            """),
            ("malformed_wall", "WALL_MALFORMED", """
                sys.stdout.write(VALID_OUTPUT.replace(
                    "color=164.6", "color=1.2.3"))
            """),
        )
        expected_phase = {
            "zero_wall": "color",
            "malformed_wall": "color",
        }
        for label, code, body in scripts:
            with self.subTest(label=label):
                child = self._make_script(label + ".py", body)
                rc, out, err = self._run_wrapper(child)
                self.assert_fail_diagnostic(
                    rc, out, err, "validate", code,
                    phase=expected_phase.get(label),
                )

    def test_timeout_sentinel_is_not_published(self):
        child = self._make_script("timeout.py", """
            sys.stdout.write("noise " + SENTINEL + "\\n")
            sys.stdout.flush()
            sys.stderr.write(SENTINEL + " stderr\\n")
            sys.stderr.flush()
            time.sleep(30)
        """)
        rc, out, err = self._run_injected("m.TIMEOUT_S = 1\n", child, timeout=20)
        self.assert_fail_diagnostic(rc, out, err, "timeout", "CHILD_TIMEOUT")

    def test_read_error_sentinel_is_not_published(self):
        prelude = """
            class FakeProc:
                pid = 1073741824
                returncode = 0
                def communicate(self, timeout=None):
                    raise OSError("HC_S28_SENTINEL_6a1d3f read failure")
            m.subprocess.Popen = lambda *args, **kwargs: FakeProc()
        """
        rc, out, err = self._run_injected(prelude, sys.executable)
        self.assert_fail_diagnostic(rc, out, err, "read", "CHILD_READ_FAILED")


class CTestInventoryControlsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (ROOT / "CMakeLists.txt").read_text(encoding="utf-8")
        cls.config_block = re.search(
            r'(?s)set\(HYPERCINE_A2_ICD "" CACHE FILEPATH.*?\n    endif\(\)\nendif\(\)',
            cls.source,
        )
        cls.registration = re.search(
            r'(?s)if\(CMAKE_SYSTEM_NAME STREQUAL "Linux" AND HYPERCINE_A2_ICD\).*?'
            r'add_test\(NAME vulkan_host_cached_memory_4k_a2_ceilings\b.*?'
            r'set_tests_properties\(vulkan_host_cached_memory_4k_a2_ceilings\b.*?'
            r'ENVIRONMENT "HYPERCINE_A2_ICD=\$\{HYPERCINE_A2_ICD\}"\)\s*endif\(\)',
            cls.source,
        )

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.project = self.root / "cmake"
        self.project.mkdir()
        self.assertIsNotNone(self.config_block, "A2 ICD cache block missing")
        self.assertIsNotNone(self.registration, "A2 CTest registration missing")
        (self.project / "fake-s25").write_bytes(b"")
        (self.project / "CMakeLists.txt").write_text(
            "cmake_minimum_required(VERSION 3.25)\n"
            "project(S28Contract NONE)\n"
            "enable_testing()\n"
            'set(Python3_EXECUTABLE "' + Path(sys.executable).as_posix() + '")\n'
            "add_executable(test_vulkan_host_cached_memory_4k IMPORTED)\n"
            "set_target_properties(test_vulkan_host_cached_memory_4k PROPERTIES\n"
            '    IMPORTED_LOCATION "${CMAKE_CURRENT_SOURCE_DIR}/fake-s25")\n'
            + self.config_block.group(0)
            + "\n"
            + self.registration.group(0)
            + "\n",
            encoding="utf-8",
        )

    def configure_and_inventory(self, extra_args=(), env_extra=None):
        build = self.root / ("build-%d" % len(list(self.root.iterdir())))
        self.last_build = build
        env = dict(os.environ)
        env.pop("HYPERCINE_A2_ICD", None)
        if env_extra:
            env.update(env_extra)
        subprocess.run(
            [
                "cmake", "-S", str(self.project), "-B", str(build),
                "-G", "Ninja", "-DCMAKE_SYSTEM_NAME=Linux",
                *extra_args,
            ],
            check=True,
            capture_output=True,
            env=env,
        )
        proc = subprocess.run(
            ["ctest", "--test-dir", str(build), "--show-only=json-v1"],
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )
        return json.loads(proc.stdout).get("tests", [])

    def test_default_inventory_does_not_register_a2_ceiling(self):
        tests = self.configure_and_inventory()
        self.assertEqual(tests, [])
        plain = subprocess.run(
            ["ctest", "--test-dir", str(self.last_build), "-N"],
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertIn("Total Tests: 0", plain.stdout)

    def test_requested_inventory_registers_positive_lane(self):
        tests = self.configure_and_inventory(
            extra_args=["-DHYPERCINE_A2_ICD=/opt/a2/nvidia_icd.json"]
        )
        self.assertEqual(len(tests), 1)
        test = tests[0]
        self.assertEqual(test["name"], "vulkan_host_cached_memory_4k_a2_ceilings")
        self.assertIn("test_vulkan_host_cached_memory_4k_a2_ceilings.py",
                      " ".join(test["command"]))
        properties = {p["name"]: p["value"] for p in test["properties"]}
        self.assertIn("nvidia-a2-opt-in", properties["LABELS"])
        self.assertTrue(properties["RUN_SERIAL"])
        self.assertNotIn("SKIP_RETURN_CODE", properties)
        flat_env = " ".join(properties["ENVIRONMENT"])
        self.assertIn("HYPERCINE_A2_ICD=/opt/a2/nvidia_icd.json", flat_env)

    def test_environment_opt_in_registers_same_lane(self):
        tests = self.configure_and_inventory(
            env_extra={"HYPERCINE_A2_ICD": "/opt/a2/env_icd.json"}
        )
        self.assertEqual(len(tests), 1)
        properties = {p["name"]: p["value"] for p in tests[0]["properties"]}
        self.assertIn("HYPERCINE_A2_ICD=/opt/a2/env_icd.json",
                      " ".join(properties["ENVIRONMENT"]))


if __name__ == "__main__":
    unittest.main()
