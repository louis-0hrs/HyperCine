#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
#
# Implicit-layer enable_environment gate matrix for issue #420 S23.
#
# A synthetic implicit layer manifest is created in temporary directories only.
# The manifest has both enable_environment and disable_environment, matching the
# host's nvidia_layers.json shape. Every S0-S21 case runs vulkaninfo --summary
# and the main test_vulkan_filmscan3 binary in fresh processes with a fixed
# base environment (VK_LOADER_DEBUG=layer) plus exactly the case's overrides.
#
# Qualification lane: this is not "some Linux". The Vulkan device path is
# qualified only when the caller explicitly names this environment with
# HYPERCINE_S23_QUALIFIED_ENV=device=22 (22 S23 rows on the NVIDIA A2 host
# lane). Without that exact value the run fails closed with exit 1 before any
# case runs; there is no generic Linux acceptance and no silent skip.
#
# Inherited environment: every S23_* variable is removed from the parent
# environment before the per-case overrides are applied, so a parent
# S23_ENABLE/S23_OFF/S23_OTHER_OFF (or any other S23_* name) cannot flip a
# row. The built-in controls below check both the removal and a deliberately
# leaked S23_* value; no own setting behaves exactly like an empty parent.
#
# There is no skip: a missing host manifest, a missing binary, a timeout, a
# wrong exit code, a wrong insert order/list, a wrong device order/count or a
# missing RESULT line makes the case red. Exit 0 only when all 22 cases pass.

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile

EN = "VK_LAYER_S23_EN"
D = "VK_LAYER_MESA_device_select"
OTHER = "VK_LAYER_S23_OTHER"

EXPECTED_DEVICES = ["NVIDIA A2", "llvmpipe (LLVM 19.1.7, 256 bits)"]
EXPECTED_DEVICE_LINE = (
    "Vulkan device: NVIDIA A2 (vendor 0x10de, device 0x25b6, api 1.3.277, compute family 0)"
)
EXPECTED_BINARY_RESULT = "RESULT: PASS (all samples bit-exact)"
EXPECTED_SESSION_NAME = "NVIDIA A2"
EXPECTED_SESSION_VENDOR = "10de"
EXPECTED_SESSION_DEVICE = "25b6"
EXPECTED_SESSION_TYPE = "discrete-gpu"
EXPECTED_SESSION_SOFTWARE = "0"

DEVICE_LINE_RE = re.compile(
    r"^Vulkan device: (?P<name>.+) \(vendor 0x(?P<vendor>[0-9a-f]{4}), "
    r"device 0x(?P<device>[0-9a-f]{4}), api (?P<api>\d+\.\d+\.\d+), "
    r"compute family (?P<family>\d+)\)$"
)
SESSION_LINE_RE = re.compile(
    r"^Vulkan session: (?P<name>.+) \(vendor 0x(?P<vendor>[0-9a-f]{4}), "
    r"device 0x(?P<device>[0-9a-f]{4}), type (?P<type>[a-z-]+), "
    r"software=(?P<software>[01]), api (?P<api>\d+\.\d+\.\d+), "
    r"compute family (?P<family>\d+)\)$"
)

HOST_LIBRARY = "/usr/lib/x86_64-linux-gnu/libVkLayer_MESA_overlay.so"
HOST_IMPLICIT_DIR = "/usr/share/vulkan/implicit_layer.d"
HOST_DEVICE_SELECT = "VkLayer_MESA_device_select.json"

# Explicit, documented qualification lane. The value names the host lane and
# its expected S23 row count; it is required verbatim and is never inferred
# from the OS.
QUALIFICATION_ENV = "HYPERCINE_S23_QUALIFIED_ENV"
QUALIFICATION_VALUE = "device=22"
S23_ENV_PREFIX = "S23_"

USER_EXPLICIT_DIR = os.path.join(
    os.path.expanduser("~"), ".local", "share", "vulkan", "explicit_layer.d"
)
SYSTEM_EXPLICIT_DIR = "/usr/share/vulkan/explicit_layer.d"

VULKANINFO_TIMEOUT = 120
FILMSCAN3_TIMEOUT = 300

INSERT_RE = re.compile(r'Insert instance layer "([^"]+)"')
DEVICE_NAME_RE = re.compile(r"^\s*deviceName\s*=\s*(.+?)\s*$", re.MULTILINE)

# Placeholders resolved to temporary directories for path-valued variables.
G = object()
H = object()

# (name, extra env, expected ordered insert layer names)
CASES = (
    ("S0", (), (D,)),
    ("S1", (("VK_IMPLICIT_LAYER_PATH", G),), ()),
    ("S2", (("VK_IMPLICIT_LAYER_PATH", G), ("S23_ENABLE", "1")), (EN,)),
    ("S3", (("VK_IMPLICIT_LAYER_PATH", G), ("S23_ENABLE", "1"), ("S23_OFF", "1")), ()),
    ("S4", (("VK_IMPLICIT_LAYER_PATH", G), ("S23_ENABLE", "0")), ()),
    ("S5", (("VK_IMPLICIT_LAYER_PATH", G), ("S23_ENABLE", "")), ()),
    ("S6", (("VK_IMPLICIT_LAYER_PATH", G), ("S23_ENABLE", "1 ")), ()),
    ("S7", (("VK_IMPLICIT_LAYER_PATH", G), ("S23_ENABLE", "1"), ("S23_OFF", "0")), ()),
    ("S8", (("VK_IMPLICIT_LAYER_PATH", G), ("S23_ENABLE", "1"), ("S23_OFF", "")), ()),
    ("S9", (("VK_IMPLICIT_LAYER_PATH", G), ("VK_LOADER_LAYERS_ENABLE", EN)), (EN,)),
    ("S10", (("VK_IMPLICIT_LAYER_PATH", G), ("VK_LOADER_LAYERS_ENABLE", "VK_LAYER_S23_*")), (EN,)),
    ("S11", (("VK_IMPLICIT_LAYER_PATH", G), ("VK_LOADER_LAYERS_ALLOW", EN)), ()),
    ("S12", (("VK_IMPLICIT_LAYER_PATH", G), ("S23_ENABLE", "1"),
             ("VK_LOADER_LAYERS_DISABLE", EN)), ()),
    ("S13", (("VK_IMPLICIT_LAYER_PATH", G), ("S23_ENABLE", "1"),
             ("VK_LOADER_LAYERS_DISABLE", EN), ("VK_LOADER_LAYERS_ALLOW", EN)), (EN,)),
    ("S14", (("VK_IMPLICIT_LAYER_PATH", G), ("VK_INSTANCE_LAYERS", EN)), (EN,)),
    ("S15", (("VK_IMPLICIT_LAYER_PATH", G), ("S23_ENABLE", "1"), ("S23_OFF", "1"),
             ("VK_INSTANCE_LAYERS", EN)), (EN,)),
    ("S16", (("VK_ADD_IMPLICIT_LAYER_PATH", G), ("S23_ENABLE", "1")), (D, EN)),
    ("S17", (("VK_ADD_IMPLICIT_LAYER_PATH", G), ("S23_ENABLE", "1"), ("S23_OFF", "1")), (D,)),
    ("S18", (("VK_IMPLICIT_LAYER_PATH", ""), ("VK_ADD_IMPLICIT_LAYER_PATH", G),
             ("S23_ENABLE", "1")), ()),
    ("S19", (("VK_IMPLICIT_LAYER_PATH", G), ("VK_ADD_IMPLICIT_LAYER_PATH", H),
             ("S23_ENABLE", "1")), (EN,)),
    ("S20", (("VK_IMPLICIT_LAYER_PATH", G), ("S23_ENABLE", "1"), ("S23_OFF", "1"),
             ("VK_LOADER_LAYERS_ENABLE", EN)), ()),
    ("S21", (("VK_IMPLICIT_LAYER_PATH", G), ("S23_ENABLE", "1"), ("S23_OFF", "1"),
             ("VK_LOADER_LAYERS_ALLOW", EN)), ()),
)

EXPECTED_COUNTS = {
    "envs": 22,
    "inserted": 8,
    "device": 22,
    "nvidia": 22,
    "llvmpipe": 0,
    "path": 19,
    "add": 4,
    "enable": 16,
    "disable": 7,
    "loader_enable": 3,
    "loader_disable": 2,
    "allow": 3,
    "legacy": 2,
    "ignored_add": 2,
    "default": 3,
    "empty_path": 1,
}


class RowFailure(Exception):
    pass


def manifest(name, library, with_enable):
    layer = {
        "name": name,
        "type": "GLOBAL",
        "library_path": library,
        "api_version": "1.4.303",
        "implementation_version": "1",
        "description": "S23 synthetic implicit layer",
        "functions": {
            "vkNegotiateLoaderLayerInterfaceVersion":
                "vkNegotiateLoaderLayerInterfaceVersion"
        },
        "disable_environment": {"S23_OFF" if with_enable else "S23_OTHER_OFF": "1"},
    }
    if with_enable:
        layer["enable_environment"] = {"S23_ENABLE": "1"}
    return {"file_format_version": "1.0.0", "layer": layer}


def write_manifest(directory, filename, payload):
    path = os.path.join(directory, filename)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\n")
    return path


def not_under(path, directory):
    """True only when path is not equal to or below directory."""
    try:
        common = os.path.commonpath(
            [os.path.realpath(path), os.path.realpath(directory)]
        )
    except ValueError:
        return True
    return common != os.path.realpath(directory)


def require_qualified_environment(environ=None):
    source = os.environ if environ is None else environ
    if source.get(QUALIFICATION_ENV) != QUALIFICATION_VALUE:
        raise RowFailure("qualification: required environment value missing or incorrect")


def base_env(environ=None):
    source = os.environ if environ is None else environ
    env = {
        key: value
        for key, value in source.items()
        if not key.startswith(("VK_", S23_ENV_PREFIX, "MESA_VK_DEVICE_SELECT", "DRI_PRIME"))
        and key not in ("NODEVICE_SELECT", QUALIFICATION_ENV)
    }
    return env


def check_base_environment(env):
    for key in env:
        if key.startswith(("VK_", S23_ENV_PREFIX, "MESA_VK_DEVICE_SELECT", "DRI_PRIME")):
            raise RowFailure("base environment: unexpected inherited variable")
        if key == "NODEVICE_SELECT":
            raise RowFailure("base environment leaked NODEVICE_SELECT")
        if key == QUALIFICATION_ENV:
            raise RowFailure(f"base environment leaked {QUALIFICATION_ENV}")


def resolve_env(overrides, g_dir, h_dir):
    extra = {}
    for key, value in overrides:
        if value is G:
            value = g_dir
        elif value is H:
            value = h_dir
        extra[key] = value
    return extra


def check_child_environment(env, resolved, label):
    expected = {"VK_LOADER_DEBUG": "layer"}
    for key, value in resolved.items():
        expected[key] = value
    actual = {
        key: value
        for key, value in env.items()
        if key.startswith(("VK_", S23_ENV_PREFIX))
    }
    if actual != expected:
        raise RowFailure(f"{label}: child environment mismatch")
    for key in env:
        if key == "NODEVICE_SELECT":
            raise RowFailure(f"{label}: NODEVICE_SELECT leaked")
        if key == QUALIFICATION_ENV:
            raise RowFailure(f"{label}: {QUALIFICATION_ENV} leaked")
        if key.startswith(("MESA_VK_DEVICE_SELECT", "DRI_PRIME")):
            raise RowFailure(f"{label}: device selection environment leaked")
        if key in ("VK_LOADER_DRIVERS_SELECT", "VK_LOADER_DRIVERS_DISABLE"):
            raise RowFailure(f"{label}: {key} leaked")
    if "VK_LOADER_DEBUG" not in env or env["VK_LOADER_DEBUG"] != "layer":
        raise RowFailure(f"{label}: VK_LOADER_DEBUG is not exactly layer")


def check_qualification_environment_controls():
    """The named lane is required verbatim; the OS never substitutes for it."""
    require_qualified_environment({QUALIFICATION_ENV: QUALIFICATION_VALUE})
    for environ in (
        {},
        {QUALIFICATION_ENV: ""},
        {QUALIFICATION_ENV: "linux"},
        {QUALIFICATION_ENV: "device=21"},
    ):
        try:
            require_qualified_environment(environ)
        except RowFailure:
            pass
        else:
            raise RowFailure("qualification environment control: accepted invalid value")


def check_inherited_environment_controls():
    """Exercise the parent-environment cleaning without starting Vulkan."""
    plain_parent = {"PATH": "/usr/bin", "HOME": "/tmp"}
    polluted_parent = dict(plain_parent)
    polluted_parent.update({
        "S23_ENABLE": "1",
        "S23_OFF": "other-sentinel",
        "S23_OTHER_OFF": "1",
        "S23_LOADER_ENABLE": "1",
        "VK_LOADER_DEBUG": "info",
        "VK_LOADER_LAYERS_ENABLE": EN,
        "MESA_VK_DEVICE_SELECT": "1",
        "DRI_PRIME": "1",
        "NODEVICE_SELECT": "1",
        QUALIFICATION_ENV: QUALIFICATION_VALUE,
    })
    cleaned_plain = base_env(plain_parent)
    cleaned_polluted = base_env(polluted_parent)
    if cleaned_plain != cleaned_polluted:
        raise RowFailure(
            "inherited environment controls: parent S23_* changes the base"
        )
    check_base_environment(cleaned_plain)
    check_base_environment(cleaned_polluted)

    # Positive: a case's own S23_ENABLE survives while the parent value does not.
    resolved = resolve_env(
        (("VK_IMPLICIT_LAYER_PATH", G), ("S23_ENABLE", "1")), "/g", "/h"
    )
    env = dict(cleaned_polluted)
    env["VK_LOADER_DEBUG"] = "layer"
    env.update(resolved)
    check_child_environment(env, resolved, "inherited env control")

    # Negative: a leaked unsolicited S23_* variable must be rejected.
    leaked = dict(env)
    leaked["S23_OFF"] = "other-sentinel"
    try:
        check_child_environment(leaked, resolved, "leaked env control")
    except RowFailure:
        pass
    else:
        raise RowFailure(
            "inherited environment controls: leaked S23_OFF was accepted"
        )


def os_failure(operation, exc):
    errno = exc.errno if isinstance(exc, OSError) else None
    suffix = f" errno={errno}" if type(errno) is int else ""
    return RowFailure(f"{operation} failed{suffix}")


def run_child(cmd, cwd, env, timeout, label):
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
    except (OSError, ValueError) as exc:
        raise os_failure(f"{label}: spawn", exc) from None
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate()
        raise RowFailure(f"{label}: timeout after {timeout}s")
    except (OSError, UnicodeError) as exc:
        raise os_failure(f"{label}: read child output", exc) from None
    return proc.returncode, out, err


def parse_inserts(stderr):
    found = []
    for line in stderr.splitlines():
        match = INSERT_RE.search(line)
        if match:
            found.append(match.group(1))
    return found


def check_vulkaninfo(vulkaninfo, env, cwd, label, expected_inserts):
    code, out, err = run_child(
        [vulkaninfo, "--summary"], cwd, env, VULKANINFO_TIMEOUT,
        f"{label} vulkaninfo",
    )
    if code != 0:
        raise RowFailure(f"{label}: vulkaninfo exit {code} != 0")
    inserts = parse_inserts(err)
    if inserts != list(expected_inserts):
        raise RowFailure(f"{label}: layer insertion list mismatch")
    devices = DEVICE_NAME_RE.findall(out)
    if devices != EXPECTED_DEVICES:
        raise RowFailure(f"{label}: device inventory mismatch")
    return inserts, devices


def check_binary(filmscan3, env, cwd, label):
    code, out, err = run_child(
        [filmscan3, "--gpu-required", "--require-a2"], cwd, env,
        FILMSCAN3_TIMEOUT, f"{label} filmscan3",
    )
    if code != 0:
        raise RowFailure(f"{label}: filmscan3 exit {code} != 0")
    lines = out.splitlines()
    device_lines = [line for line in lines if line.startswith("Vulkan device:")]
    if len(device_lines) != 1:
        raise RowFailure(
            f"{label}: expected one Vulkan device line, got {len(device_lines)}"
        )
    if device_lines[0] != EXPECTED_DEVICE_LINE:
        raise RowFailure(f"{label}: selected device identity mismatch")
    session_lines = [line for line in lines if line.startswith("Vulkan session:")]
    if len(session_lines) != 1:
        raise RowFailure(
            f"{label}: expected one Vulkan session line, got {len(session_lines)}"
        )
    check_session_identity(device_lines[0], session_lines[0], label)
    check_result_verdict(out, err, label)
    return device_lines[0]


def check_session_identity(device_line, session_line, label):
    discovery = DEVICE_LINE_RE.match(device_line)
    session = SESSION_LINE_RE.match(session_line)
    if discovery is None or session is None:
        raise RowFailure(f"{label}: malformed session identity record")
    if (
        session.group("name"),
        session.group("vendor"),
        session.group("device"),
        session.group("type"),
        session.group("software"),
    ) != (
        EXPECTED_SESSION_NAME,
        EXPECTED_SESSION_VENDOR,
        EXPECTED_SESSION_DEVICE,
        EXPECTED_SESSION_TYPE,
        EXPECTED_SESSION_SOFTWARE,
    ):
        raise RowFailure(f"{label}: reopened session identity mismatch")
    if (
        session.group("name"),
        session.group("vendor"),
        session.group("device"),
        session.group("api"),
        session.group("family"),
    ) != (
        discovery.group("name"),
        discovery.group("vendor"),
        discovery.group("device"),
        discovery.group("api"),
        discovery.group("family"),
    ):
        raise RowFailure(f"{label}: reopened session differs from discovery")


def check_result_verdict(out, err, label):
    stdout_verdicts = [
        line.strip() for line in out.splitlines()
        if line.strip().startswith("RESULT:")
    ]
    stderr_verdicts = [
        line.strip() for line in err.splitlines()
        if line.strip().startswith("RESULT:")
    ]
    total = len(stdout_verdicts) + len(stderr_verdicts)
    if total != 1:
        raise RowFailure(
            f"{label}: expected one unambiguous stdout RESULT verdict, got {total}"
        )
    if stderr_verdicts:
        raise RowFailure(f"{label}: RESULT verdict must be on stdout")
    if stdout_verdicts[0] != EXPECTED_BINARY_RESULT:
        raise RowFailure(f"{label}: unexpected RESULT verdict")


class DiagnosticArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's default diagnostic can echo arbitrary argument text.
        self.exit(2, "S23 RESULT: FAIL (invalid command arguments)\n")


def main(argv=None):
    parser = DiagnosticArgumentParser(
        prog="test_vulkan_implicit_layer_enable_environment.py",
        description="HyperCine Vulkan S23 implicit enable_environment matrix"
    )
    parser.add_argument("filmscan3", help="test_vulkan_filmscan3 binary")
    parser.add_argument("vulkaninfo", nargs="?",
                        help="vulkaninfo executable (default: from PATH)")
    args = parser.parse_args(argv)

    try:
        return run_matrix(args)
    except RowFailure as exc:
        print(f"S23 RESULT: FAIL ({exc})")
    except (OSError, ValueError) as exc:
        print(f"S23 RESULT: FAIL ({os_failure('setup', exc)})")
    return 1


def run_matrix(args):
    require_qualified_environment()
    filmscan3 = os.path.abspath(args.filmscan3)
    vulkaninfo = args.vulkaninfo
    if vulkaninfo is None:
        vulkaninfo = shutil.which("vulkaninfo")
    if vulkaninfo is None:
        print("S23 RESULT: FAIL (vulkaninfo missing)")
        return 1
    vulkaninfo = os.path.abspath(vulkaninfo)
    if not os.path.isfile(vulkaninfo) or not os.access(vulkaninfo, os.X_OK):
        print("S23 RESULT: FAIL (vulkaninfo missing)")
        return 1
    if not os.path.isfile(filmscan3) or not os.access(filmscan3, os.X_OK):
        print("S23 RESULT: FAIL (filmscan3 missing)")
        return 1
    if not os.path.isfile(HOST_LIBRARY) or not os.path.isfile(
        os.path.join(HOST_IMPLICIT_DIR, HOST_DEVICE_SELECT)
    ):
        print("S23 RESULT: FAIL (host manifest missing)")
        return 1

    base = base_env()
    check_base_environment(base)
    check_qualification_environment_controls()
    check_inherited_environment_controls()

    counts = {key: 0 for key in EXPECTED_COUNTS}
    operation = "temporary directory creation"
    try:
        with tempfile.TemporaryDirectory(prefix="hc-s23-") as root:
            operation = "matrix directory creation"
            g_dir = os.path.join(root, "G")
            h_dir = os.path.join(root, "H")
            cwd = os.path.join(root, "cwd")
            for directory in (g_dir, h_dir, cwd):
                os.mkdir(directory)
            operation = "manifest creation"
            write_manifest(
                g_dir, "VkLayer_S23_en.json",
                manifest(EN, HOST_LIBRARY, with_enable=True),
            )
            write_manifest(
                h_dir, "VkLayer_S23_other.json",
                manifest(OTHER, HOST_LIBRARY, with_enable=False),
            )
            operation = "manifest inventory"
            if os.listdir(g_dir) != ["VkLayer_S23_en.json"]:
                raise RowFailure("G does not contain exactly one manifest")
            if os.listdir(h_dir) != ["VkLayer_S23_other.json"]:
                raise RowFailure("H does not contain exactly one manifest")
            operation = "initial path isolation"
            for directory in (g_dir, h_dir):
                for protected in (USER_EXPLICIT_DIR, SYSTEM_EXPLICIT_DIR,
                                  HOST_IMPLICIT_DIR):
                    if not not_under(directory, protected):
                        raise RowFailure("initial path isolation: protected directory")

            for name, overrides, expected_inserts in CASES:
                operation = f"{name}: row execution"
                for directory in (g_dir, h_dir):
                    for protected in (USER_EXPLICIT_DIR, SYSTEM_EXPLICIT_DIR,
                                      HOST_IMPLICIT_DIR):
                        if not not_under(directory, protected):
                            raise RowFailure(f"{name}: path isolation: protected directory")
                env = dict(base)
                env["VK_LOADER_DEBUG"] = "layer"
                resolved = resolve_env(overrides, g_dir, h_dir)
                env.update(resolved)
                check_child_environment(env, resolved, name)

                inserts, _ = check_vulkaninfo(
                    vulkaninfo, env, cwd, name, expected_inserts
                )
                device_line = check_binary(filmscan3, env, cwd, name)

                counts["envs"] += 1
                if EN in inserts:
                    counts["inserted"] += 1
                if D in inserts:
                    counts["default"] += 1
                counts["device"] += 1
                if device_line == EXPECTED_DEVICE_LINE:
                    counts["nvidia"] += 1
                if "llvmpipe" in device_line:
                    counts["llvmpipe"] += 1
                if "VK_IMPLICIT_LAYER_PATH" in env:
                    counts["path"] += 1
                if "VK_ADD_IMPLICIT_LAYER_PATH" in env:
                    counts["add"] += 1
                if "S23_ENABLE" in env:
                    counts["enable"] += 1
                if "S23_OFF" in env:
                    counts["disable"] += 1
                if "VK_LOADER_LAYERS_ENABLE" in env:
                    counts["loader_enable"] += 1
                if "VK_LOADER_LAYERS_DISABLE" in env:
                    counts["loader_disable"] += 1
                if "VK_LOADER_LAYERS_ALLOW" in env:
                    counts["allow"] += 1
                if "VK_INSTANCE_LAYERS" in env:
                    counts["legacy"] += 1
                if ("VK_ADD_IMPLICIT_LAYER_PATH" in env
                        and "VK_IMPLICIT_LAYER_PATH" in env):
                    counts["ignored_add"] += 1
                if env.get("VK_IMPLICIT_LAYER_PATH") == "":
                    counts["empty_path"] += 1
            operation = "temporary directory cleanup"
    except (OSError, ValueError) as exc:
        raise os_failure(operation, exc) from None

    if counts != EXPECTED_COUNTS:
        print(f"S23 RESULT: FAIL (counters {counts!r})")
        return 1

    print(
        f"S23 envs={counts['envs']} inserted={counts['inserted']} "
        f"device={counts['device']} nvidia={counts['nvidia']} "
        f"llvmpipe={counts['llvmpipe']}"
    )
    print(
        f"S23 path={counts['path']} add={counts['add']} "
        f"enable={counts['enable']} disable={counts['disable']} "
        f"loader_enable={counts['loader_enable']} "
        f"loader_disable={counts['loader_disable']} "
        f"allow={counts['allow']} legacy={counts['legacy']} "
        f"ignored_add={counts['ignored_add']} "
        f"default={counts['default']} empty_path={counts['empty_path']}"
    )
    print(
        "S23 RESULT: PASS (enable_environment gates a new implicit manifest "
        "only on an exact value match; the manifest still requires "
        "disable_environment, whose mere presence (any value, including 0 or "
        "empty) disables it; VK_LOADER_LAYERS_ENABLE (literal or glob) forces "
        "it when disable_environment is not set; VK_LOADER_LAYERS_ALLOW only "
        "overrides VK_LOADER_LAYERS_DISABLE; legacy VK_INSTANCE_LAYERS forces "
        "it even while disable_environment is set; "
        "VK_ADD_IMPLICIT_LAYER_PATH only augments the defaults and is ignored "
        "entirely whenever VK_IMPLICIT_LAYER_PATH is set, even to empty; "
        "test-only)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
