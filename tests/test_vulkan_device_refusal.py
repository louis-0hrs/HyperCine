#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Issue #420: a GPU-required Vulkan run must fail closed, never become a skip.

`tests/test_vulkan_filmscan3.cpp` documents exactly three exit codes:

    0 = parity PASS, 1 = mismatch/failure, 77 = no usable device, not required

CMake registers that binary with `SKIP_RETURN_CODE 77`, which is the honest
result for a host without a Vulkan device. It also hides a regression: a
required run that refuses and a required run that was never asked both end up
as a CTest skip, and a skip is not a failure. Dropping the refusal, or asking
for the device only in the non-required run, would stay invisible.

This control therefore runs the same binary twice - once as CTest does and once
with `--gpu-required` - and binds the two results. The relationship holds on a
host with a device and on a device-less one:

  * not required: 0 (real parity) or 77 (no device)
  * required:     0 (real parity) or 1 (documented refusal), never 77
  * a refusal must be the documented refusal of a device-less host, and the
    non-required run must have reported the same absence
  * on a software Vulkan device (llvmpipe) the non-required run may pass, but
    the required run must fail with the documented non-GPU-hardware refusal,
    never exit 0: software execution is not a GPU-hardware pass
  * every device-bearing run (pass, parity failure, or software refusal) must
    print exactly one explicit, unambiguous device-type line: the claimed type
    and its software marker must agree. A missing, duplicated, unknown or
    contradictory line is a violation, never an implicit hardware assumption
  * a parity mismatch stays a failure here as well, never a PASS

Only the real binary and the real Vulkan loader are used. This never
substitutes a CPU path and never reports a device dispatch it did not observe.
"""
import re
import subprocess
import sys
import unittest
from pathlib import Path

REFUSAL_DEVICE = 'Vulkan device unavailable: '
REFUSAL_REQUIRED = 'GPU REQUIRED run: FAIL (no Vulkan device)'
SOFTWARE_REFUSAL_REQUIRED = 'GPU REQUIRED run: FAIL (selected device is not GPU hardware)'
SKIP_LINE = 'SKIP (no Vulkan device; not required)'
PASS_LINE = 'RESULT: PASS (all samples bit-exact)'
FAIL_LINE = 'RESULT: FAIL'
DEVICE_LINE = 'Vulkan device: '
DEVICE_TYPE_LINE = 'Vulkan device type: '
DEVICE_TYPE_PATTERN = re.compile(
    r'^Vulkan device type: (?P<type>[a-z0-9-]+) \(software=(?P<software>[01])\)$')
HARDWARE_DEVICE_TYPES = ('discrete-gpu', 'integrated-gpu')
SOFTWARE_DEVICE_TYPES = ('cpu', 'virtual-gpu', 'other')
HARDWARE_DEVICE_HEAD = (DEVICE_LINE + 'test\n'
                        + DEVICE_TYPE_LINE + 'discrete-gpu (software=0)\n')
# Generous: on a device host the required run performs the whole parity matrix.
BUDGET_SECONDS = 1500.0

BINARY = None


class ControlViolation(AssertionError):
    """The two runs disagree with the documented exit-code contract."""


def software_device(output):
    """Return True/False from the single explicit device-type line.

    Every device-bearing run must print exactly one well-formed line. The
    claimed type and the software marker must agree: discrete/integrated are
    physical GPU hardware, cpu/virtual-gpu/other are not. An absent, unknown,
    mismatching, duplicated or contradictory line raises ControlViolation
    instead of defaulting to hardware.
    """
    lines = [line for line in output.splitlines()
             if line.startswith(DEVICE_TYPE_LINE)]
    if not lines:
        raise ControlViolation(
            'a device-bearing run must print exactly one Vulkan device type line')
    if len(lines) > 1:
        raise ControlViolation(
            'a run printed more than one Vulkan device type line')
    match = DEVICE_TYPE_PATTERN.fullmatch(lines[0])
    if match is None:
        raise ControlViolation(
            'a Vulkan device type line must state one known type and '
            'exactly one software=0 or software=1 marker')
    device_type = match.group('type')
    marker = match.group('software')
    if device_type in HARDWARE_DEVICE_TYPES:
        if marker != '0':
            raise ControlViolation(
                'a hardware device type must not carry software=1')
        return False
    if device_type in SOFTWARE_DEVICE_TYPES:
        if marker != '1':
            raise ControlViolation(
                'a non-GPU device type must carry software=1')
        return True
    raise ControlViolation(
        'unknown Vulkan device type: {}'.format(device_type))


def evaluate(default, required):
    """Bind the non-required and the required run to one documented outcome.

    Each argument is a `(exit code, captured output)` pair. Returns
    `device-pass`, `device-fail`, `no-device-refusal` or `software-refusal`;
    anything the contract does not describe raises `ControlViolation`.
    """
    (default_code, default_out), (required_code, required_out) = default, required
    if default_code not in (0, 77):
        raise ControlViolation(
            'non-required run returned {}'.format(default_code))
    if required_code == 77:
        raise ControlViolation('a GPU-required run must never report a skip')
    if required_code not in (0, 1):
        raise ControlViolation(
            'GPU-required run returned {}'.format(required_code))
    if default_code == 77:
        if 'MISMATCH' in default_out or PASS_LINE in default_out:
            raise ControlViolation(
                'a device-less non-required run must not report a parity result')
        if not default_out.startswith(REFUSAL_DEVICE):
            raise ControlViolation(
                'a device-less run must name the missing Vulkan device')
        if SKIP_LINE not in default_out:
            raise ControlViolation(
                'a device-less non-required run must report its skip')
        if required_code == 0:
            raise ControlViolation(
                'device discovery disagreed between the two runs')
        if not required_out.startswith(REFUSAL_DEVICE):
            raise ControlViolation(
                'a refused required run must name the missing Vulkan device')
        if REFUSAL_REQUIRED not in required_out:
            raise ControlViolation(
                'a refused required run must report its documented failure')
        if (PASS_LINE in required_out or FAIL_LINE in required_out
                or 'MISMATCH' in required_out):
            raise ControlViolation(
                'a refused required run must not report a parity verdict')
        return 'no-device-refusal'
    # The non-required run reached a device and passed the parity harness.
    if not default_out.startswith(DEVICE_LINE):
        raise ControlViolation(
            'a passing non-required run must name the Vulkan device')
    if PASS_LINE not in default_out:
        raise ControlViolation(
            'a non-required PASS must carry the parity harness verdict')
    default_software = software_device(default_out)
    required_software = software_device(required_out)
    if required_software != default_software:
        raise ControlViolation(
            'the device class changed between the two runs')
    if default_software:
        if required_code == 0:
            raise ControlViolation(
                'a GPU-required run must not accept a software device as success')
        if not required_out.startswith(DEVICE_LINE):
            raise ControlViolation(
                'a software-refused required run must name the Vulkan device')
        if SOFTWARE_REFUSAL_REQUIRED not in required_out:
            raise ControlViolation(
                'a software-refused required run must report its documented failure')
        if (PASS_LINE in required_out or FAIL_LINE in required_out
                or 'MISMATCH' in required_out):
            raise ControlViolation(
                'a software-refused required run must not report a parity verdict')
        return 'software-refusal'
    if required_code == 1:
        if REFUSAL_REQUIRED in required_out:
            raise ControlViolation(
                'the required run lost the device the first run found')
        if SOFTWARE_REFUSAL_REQUIRED in required_out:
            raise ControlViolation(
                'a hardware run must not claim the software-device refusal')
        if FAIL_LINE not in required_out:
            raise ControlViolation(
                'a required failure must be the parity verdict')
        return 'device-fail'
    if not required_out.startswith(DEVICE_LINE) or PASS_LINE not in required_out:
        raise ControlViolation(
            'a required PASS must carry the parity harness verdict')
    if SOFTWARE_REFUSAL_REQUIRED in required_out:
        raise ControlViolation(
            'a hardware PASS must not carry a refusal line')
    return 'device-pass'


class DocumentedOutcomes(unittest.TestCase):
    """Deterministic controls; these distinguish a refusal from a skip."""

    def violation(self, default, required):
        with self.assertRaises(ControlViolation):
            evaluate(default, required)

    def test_device_less_refusal_is_the_only_skip(self):
        refusal = (REFUSAL_DEVICE + 'no Vulkan physical devices\n'
                   + REFUSAL_REQUIRED + '\n')
        self.assertEqual(evaluate((77, REFUSAL_DEVICE + 'none\n' + SKIP_LINE + '\n'),
                                  (1, refusal)), 'no-device-refusal')

    def test_a_required_skip_is_always_a_violation(self):
        for required_out in (SKIP_LINE + '\n', PASS_LINE + '\n', ''):
            self.violation((77, REFUSAL_DEVICE + 'none\n' + SKIP_LINE + '\n'),
                           (77, required_out))

    def test_a_refusal_without_its_documented_lines_is_a_violation(self):
        skip = (77, REFUSAL_DEVICE + 'none\n' + SKIP_LINE + '\n')
        self.violation(skip, (1, 'GPU REQUIRED run: FAIL (no Vulkan device)\n'))
        self.violation(skip, (1, REFUSAL_DEVICE + 'none\n'))
        self.violation((77, SKIP_LINE + '\n'),
                       (1, REFUSAL_DEVICE + 'none\n' + REFUSAL_REQUIRED + '\n'))
        self.violation((77, REFUSAL_DEVICE + 'none\n'),
                       (1, REFUSAL_DEVICE + 'none\n' + REFUSAL_REQUIRED + '\n'))

    def test_a_refusal_and_a_parity_verdict_cannot_be_mixed(self):
        for required_out in (PASS_LINE, FAIL_LINE, 'MISMATCH frame=0'):
            self.violation((77, REFUSAL_DEVICE + 'none\n' + SKIP_LINE + '\n'),
                           (1, REFUSAL_DEVICE + 'none\n' + REFUSAL_REQUIRED
                            + '\n' + required_out + '\n'))

    def test_a_device_less_run_cannot_smuggle_a_parity_result(self):
        for default_out in (REFUSAL_DEVICE + 'none\n' + SKIP_LINE + '\n' + PASS_LINE,
                            'MISMATCH frame=0\n' + REFUSAL_DEVICE + '\n' + SKIP_LINE):
            self.violation((77, default_out),
                           (1, REFUSAL_DEVICE + 'none\n' + REFUSAL_REQUIRED + '\n'))

    def test_losing_the_device_between_runs_is_a_violation(self):
        device = (0, HARDWARE_DEVICE_HEAD + PASS_LINE + '\n')
        self.violation(device, (1, REFUSAL_DEVICE + 'none\n'
                                + REFUSAL_REQUIRED + '\n'))
        self.violation(device, (0, REFUSAL_DEVICE + 'none\n' + SKIP_LINE + '\n'))

    def test_a_device_pass_requires_the_real_parity_verdict(self):
        self.violation((0, HARDWARE_DEVICE_HEAD),
                       (0, HARDWARE_DEVICE_HEAD + PASS_LINE + '\n'))
        self.violation((0, PASS_LINE + '\n'),
                       (0, HARDWARE_DEVICE_HEAD + PASS_LINE + '\n'))
        self.violation((0, HARDWARE_DEVICE_HEAD + PASS_LINE + '\n'),
                       (0, HARDWARE_DEVICE_HEAD))

    def test_a_required_parity_failure_is_never_a_pass(self):
        device = (0, HARDWARE_DEVICE_HEAD + PASS_LINE + '\n')
        failed = (1, HARDWARE_DEVICE_HEAD + FAIL_LINE + ' (3 mismatches)\n')
        self.assertEqual(evaluate(device, failed), 'device-fail')
        self.assertEqual(evaluate(device, device), 'device-pass')
        # A required failure that claims no parity verdict at all is not a
        # mismatch either; the only documented required failure is a refusal.
        self.violation(device, (1, HARDWARE_DEVICE_HEAD))

    def test_a_software_device_is_never_a_gpu_required_success(self):
        software_head = (DEVICE_LINE + 'llvmpipe (LLVM 19.1.7, 256 bits)\n'
                         + DEVICE_TYPE_LINE + 'cpu (software=1)\n')
        software_pass = (0, software_head + PASS_LINE + '\n')
        software_refused = (1, software_head + SOFTWARE_REFUSAL_REQUIRED + '\n')
        self.assertEqual(evaluate(software_pass, software_refused),
                         'software-refusal')
        # The old control accepted this as device-pass.
        self.violation(software_pass, software_pass)
        # A required refusal must carry its documented hardware-failure line...
        self.violation(software_pass, (1, software_head))
        # ...and must not also claim a parity verdict.
        self.violation(software_pass, (1, software_head + PASS_LINE + '\n'))
        self.violation(software_pass, (1, software_head + FAIL_LINE + '\n'))
        self.violation(software_pass, (1, software_head + 'MISMATCH frame=0\n'))
        # A required skip is still a skip, even on software.
        self.violation(software_pass, (77, software_head + SOFTWARE_REFUSAL_REQUIRED + '\n'))

    def test_hardware_and_software_runs_cannot_be_mixed(self):
        hardware_head = (DEVICE_LINE + 'NVIDIA A2\n'
                         + DEVICE_TYPE_LINE + 'discrete-gpu (software=0)\n')
        software_head = (DEVICE_LINE + 'llvmpipe (LLVM 19.1.7, 256 bits)\n'
                         + DEVICE_TYPE_LINE + 'cpu (software=1)\n')
        hardware_pass = (0, hardware_head + PASS_LINE + '\n')
        software_refused = (1, software_head + SOFTWARE_REFUSAL_REQUIRED + '\n')
        self.violation(hardware_pass, software_refused)
        self.violation((0, software_head + PASS_LINE + '\n'),
                       (0, hardware_head + PASS_LINE + '\n'))
        self.violation(hardware_pass, (1, hardware_head
                                       + SOFTWARE_REFUSAL_REQUIRED + '\n'))

    def test_malformed_device_type_lines_are_violations(self):
        for line in (DEVICE_TYPE_LINE + 'cpu\n',
                     DEVICE_TYPE_LINE + 'cpu (software=yes)\n',
                     DEVICE_TYPE_LINE + 'cpu (software=1) (software=1)\n',
                     DEVICE_TYPE_LINE + 'cpu (software=1) (software=0)\n',
                     DEVICE_TYPE_LINE + 'discrete-gpu (software=1)\n',
                     DEVICE_TYPE_LINE + 'cpu (software=0)\n',
                     DEVICE_TYPE_LINE + 'virtual-gpu (software=0)\n',
                     DEVICE_TYPE_LINE + 'unknown-gpu (software=0)\n',
                     DEVICE_TYPE_LINE + '(software=0)\n'):
            with self.subTest(line=line):
                default = (0, DEVICE_LINE + 'llvmpipe\n' + line
                           + PASS_LINE + '\n')
                required = (1, DEVICE_LINE + 'llvmpipe\n' + line
                            + SOFTWARE_REFUSAL_REQUIRED + '\n')
                self.violation(default, required)

    def test_missing_device_type_lines_are_violations(self):
        hardware_pass = HARDWARE_DEVICE_HEAD + PASS_LINE + '\n'
        hardware_failed = (HARDWARE_DEVICE_HEAD
                           + FAIL_LINE + ' (3 mismatches)\n')
        software_head = (DEVICE_LINE + 'llvmpipe\n'
                         + DEVICE_TYPE_LINE + 'cpu (software=1)\n')
        self.violation((0, DEVICE_LINE + 'test\n' + PASS_LINE + '\n'),
                       (0, hardware_pass))
        self.violation((0, hardware_pass),
                       (0, DEVICE_LINE + 'test\n' + PASS_LINE + '\n'))
        self.violation((0, DEVICE_LINE + 'test\n' + PASS_LINE + '\n'),
                       (0, DEVICE_LINE + 'test\n' + PASS_LINE + '\n'))
        self.violation((0, hardware_pass),
                       (1, DEVICE_LINE + 'test\n'
                        + FAIL_LINE + ' (3 mismatches)\n'))
        self.violation((0, hardware_pass),
                       (1, software_head + SOFTWARE_REFUSAL_REQUIRED + '\n'))
        self.violation((0, software_head + PASS_LINE + '\n'),
                       (1, DEVICE_LINE + 'llvmpipe\n'
                        + SOFTWARE_REFUSAL_REQUIRED + '\n'))
        # A hardware required failure must still carry the explicit type line.
        self.assertEqual(evaluate((0, hardware_pass), (1, hardware_failed)),
                         'device-fail')

    def test_non_gpu_device_types_require_refusal(self):
        for device_type in ('cpu', 'virtual-gpu', 'other'):
            with self.subTest(device_type=device_type):
                head = (DEVICE_LINE + 'test\n' + DEVICE_TYPE_LINE
                        + device_type + ' (software=1)\n')
                self.assertEqual(
                    evaluate((0, head + PASS_LINE + '\n'),
                             (1, head + SOFTWARE_REFUSAL_REQUIRED + '\n')),
                    'software-refusal')
                self.violation((0, head + PASS_LINE + '\n'),
                               (0, head + PASS_LINE + '\n'))

    def test_integrated_gpu_is_explicit_hardware(self):
        head = (DEVICE_LINE + 'iGPU\n' + DEVICE_TYPE_LINE
                + 'integrated-gpu (software=0)\n')
        self.assertEqual(evaluate((0, head + PASS_LINE + '\n'),
                                  (0, head + PASS_LINE + '\n')),
                         'device-pass')
        self.violation((0, head + PASS_LINE + '\n'),
                       (1, head + SOFTWARE_REFUSAL_REQUIRED + '\n'))

    def test_duplicate_device_type_lines_are_violations(self):
        default = (0, DEVICE_LINE + 'NVIDIA A2\n'
                   + DEVICE_TYPE_LINE + 'discrete-gpu (software=0)\n'
                   + DEVICE_TYPE_LINE + 'discrete-gpu (software=0)\n'
                   + PASS_LINE + '\n')
        required = (0, default[1])
        self.violation(default, required)

    def test_unknown_exit_codes_are_violations(self):
        for code in (-1073741819, 2, 255, -1):
            self.violation((code, ''), (0, DEVICE_LINE + 'test\n' + PASS_LINE))
            self.violation((77, REFUSAL_DEVICE + 'none\n' + SKIP_LINE + '\n'),
                           (code, REFUSAL_DEVICE + REFUSAL_REQUIRED))


class RealBinaryControl(unittest.TestCase):
    """The same relationship against the binary CMake registered."""

    @classmethod
    def setUpClass(cls):
        cls.binary = BINARY

    def run_binary(self, *flags):
        try:
            completed = subprocess.run(
                [str(self.binary)] + list(flags), capture_output=True,
                text=True, encoding='utf-8', errors='replace',
                timeout=BUDGET_SECONDS)
        except subprocess.TimeoutExpired:
            raise ControlViolation(
                'the parity binary exceeded its bounded run budget') from None
        return completed.returncode, completed.stdout + completed.stderr

    def test_required_run_cannot_degrade_to_a_skip(self):
        outcome = evaluate(self.run_binary(), self.run_binary('--gpu-required'))
        # A device-less host proves the refusal, not the parity. Say which
        # evidence this run produced so a local log cannot be read as a
        # dispatch-qualification pass.
        if outcome == 'no-device-refusal':
            print('RESULT: PASS (required run refused fail-closed; '
                  'Vulkan dispatch NOT_RUN on this host)')
        elif outcome == 'software-refusal':
            print('RESULT: PASS (required run refused a software Vulkan '
                  'device fail-closed; software execution is not a '
                  'GPU-hardware pass)')
        elif outcome == 'device-fail':
            print('RESULT: FAIL (required run reached the harness and mismatched)')
            self.fail('the required run reported parity mismatches')
        else:
            print('RESULT: PASS (required run reached the Vulkan parity '
                  'harness on GPU hardware)')


if __name__ == '__main__':
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_file():
        raise SystemExit('FAIL: the Vulkan parity binary path is required')
    BINARY = Path(sys.argv[1]).resolve()
    # unittest must not interpret the binary path as a test selector.
    unittest.main(argv=[sys.argv[0]], verbosity=2)
