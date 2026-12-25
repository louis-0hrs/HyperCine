# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Issue #10 slice 2: schema and invariant gate over the committed corpus manifests.

Only the committed JSON manifests and schema are read; no raw corpus bytes are
required. When HYPERCINE_REFERENCE_CORPUS_ROOT points at an extracted corpus,
every declared artifact must exist inside that root with the declared byte
length and a streaming SHA-256 digest matching the manifest. That mode reports
the public-safe status CONTENT_VERIFIED only when every check passes; a content
or sizing mismatch, or an unresolvable/unreadable artifact, fails closed as
CONTENT_MISMATCH with a relative-path-only diagnostic. Without that root the
artifact content check is reported NOT_CHECKED and is never counted as a pass.
A configured root that cannot be resolved fails closed as a sanitized
configuration error, never as NOT_CHECKED.
"""
import contextlib
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
CORPUS = REPO / "tests" / "reference_corpus"
SCHEMA_PATH = CORPUS / "manifest.schema.json"
MANIFEST_PATHS = (
    CORPUS / "manifest.json",
    CORPUS / "phase3a_1080p_120_manifest.json",
)
ROOT_ENV = "HYPERCINE_REFERENCE_CORPUS_ROOT"
NOT_CHECKED = "NOT_CHECKED"
CONTENT_VERIFIED = "CONTENT_VERIFIED"
CONTENT_MISMATCH = "CONTENT_MISMATCH"


class CorpusRootConfigurationError(RuntimeError):
    """Configured corpus root could not be resolved; the message is sanitized."""


def configured_root():
    """Return the resolved optional corpus root from the environment.

    An unset or empty variable returns None. A configured root that cannot be
    resolved raises CorpusRootConfigurationError with a sanitized message; the
    configured path and the underlying error text never appear in it.
    """
    value = os.environ.get(ROOT_ENV)
    if not value:
        return None
    try:
        return Path(value).resolve()
    except (OSError, RuntimeError, ValueError) as error:
        if isinstance(error, PermissionError):
            reason = "permission denied"
        elif isinstance(error, RuntimeError):
            reason = "symbolic link loop or unresolvable path"
        elif isinstance(error, ValueError):
            reason = "invalid path"
        else:
            reason = "filesystem error"
        raise CorpusRootConfigurationError(
            "%s: configured corpus root could not be resolved (%s)" % (ROOT_ENV, reason)
        ) from None


def _sha256_file(path):
    """Stream a file's bytes through SHA-256 without loading it at once."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

QUALITY_ENUM = {
    "low": 1,
    "medium": 2,
    "high": 3,
    "filmscan1": 4,
    "filmscan2": 5,
    "filmscan3": 6,
}
BAND_ORDER = tuple(
    (channel, wavelet, band, subband)
    for channel in range(3)
    for subband, (wavelet, band) in enumerate((
        (2, 0), (2, 1), (2, 2), (2, 3),
        (1, 1), (1, 2), (1, 3),
        (0, 1), (0, 2), (0, 3),
    ))
)
SCALE_TABLE_LENGTH = 36
MASK_TAGS = ("TAG_CLIP_GUID", "TAG_ENCODE_DATE", "TAG_ENCODE_TIME", "TAG_TIMECODE")

_SCHEMA_KEYWORDS = {
    "$schema", "title", "type", "required", "properties", "items",
    "enum", "const", "pattern", "minimum",
}


def _type_matches(value, expected):
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    raise ValueError("unsupported schema type: %r" % (expected,))


def _json_type_tag(value):
    """Return a JSON type tag, keeping booleans distinct from numbers."""
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if value is None:
        return "null"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "unsupported"


def _strict_equal(left, right):
    """Compare JSON values without Python's bool/int equivalence."""
    if _json_type_tag(left) != _json_type_tag(right):
        return False
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _strict_equal(a, b) for a, b in zip(left, right))
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            _strict_equal(left[key], right[key]) for key in left)
    return left == right


def _schema_tree_errors(schema, path="$"):
    """Walk the complete schema tree and fail closed on unsupported keywords.

    This walk is independent of the document, so unknown keywords are rejected
    even in optional or unreachable nodes (and in empty optional nodes).
    """
    stack = [(schema, path)]
    while stack:
        node, node_path = stack.pop()
        if not isinstance(node, dict):
            raise ValueError("schema node is not an object at " + node_path)
        unknown = sorted(set(node) - _SCHEMA_KEYWORDS)
        if unknown:
            raise ValueError("unsupported schema keyword(s) at %s: %s"
                             % (node_path, ", ".join(unknown)))
        properties = node.get("properties")
        if properties is not None:
            if not isinstance(properties, dict):
                raise ValueError("schema properties is not an object at " + node_path)
            for key, child in properties.items():
                stack.append((child, "%s.properties.%s" % (node_path, key)))
        if "items" in node:
            stack.append((node["items"], node_path + ".items"))


def schema_errors(document, schema, path="$"):
    """Validate the subset of JSON Schema keywords the committed schema uses.

    Unknown keywords fail closed so a future schema change cannot silently stop
    being checked.
    """
    _schema_tree_errors(schema, path)
    unknown = sorted(set(schema) - _SCHEMA_KEYWORDS)
    if unknown:
        raise ValueError("unsupported schema keyword(s) at %s: %s" % (path, ", ".join(unknown)))
    errors = []
    if "type" in schema and not _type_matches(document, schema["type"]):
        errors.append("%s: expected type %s" % (path, schema["type"]))
        return errors
    if "const" in schema and not _strict_equal(document, schema["const"]):
        errors.append("%s: expected const %r, got %r" % (path, schema["const"], document))
    if "enum" in schema and not any(
            _strict_equal(document, candidate) for candidate in schema["enum"]):
        errors.append("%s: %r is not in enum %r" % (path, document, schema["enum"]))
    if isinstance(document, str) and "pattern" in schema:
        if re.search(schema["pattern"], document) is None:
            errors.append("%s: %r does not match %s" % (path, document, schema["pattern"]))
    if isinstance(document, int) and not isinstance(document, bool):
        if "minimum" in schema and document < schema["minimum"]:
            errors.append("%s: %r is below minimum %r" % (path, document, schema["minimum"]))
    if isinstance(document, dict):
        for key in schema.get("required", ()):
            if key not in document:
                errors.append("%s: missing required property %r" % (path, key))
        for key, child in schema.get("properties", {}).items():
            if key in document:
                errors.extend(schema_errors(document[key], child, "%s.%s" % (path, key)))
    if isinstance(document, list) and "items" in schema:
        for index, item in enumerate(document):
            errors.extend(schema_errors(item, schema["items"], "%s[%d]" % (path, index)))
    return errors


def _artifact_errors(artifact, where, seen_paths, root):
    errors = []
    rel = artifact.get("path")
    if not isinstance(rel, str) or not rel:
        return errors
    if rel.startswith("/") or "\\" in rel or ":" in rel:
        errors.append("%s: artifact path must be a relative POSIX path: %r" % (where, rel))
        return errors
    parts = rel.split("/")
    if any(part in ("", ".", "..") for part in parts):
        errors.append("%s: artifact path has an empty, dot or parent segment: %r" % (where, rel))
        return errors
    if rel in seen_paths:
        errors.append("%s: duplicate artifact path %r" % (where, rel))
    seen_paths.add(rel)
    if root is not None:
        try:
            target = (root / rel).resolve()
        except (OSError, RuntimeError, ValueError):
            errors.append("%s: artifact path could not be resolved inside the corpus root: %r"
                          % (where, rel))
            return errors
        if root != target and root not in target.parents:
            errors.append("%s: artifact escapes the corpus root: %r" % (where, rel))
            return errors
        try:
            present = target.is_file()
        except (OSError, RuntimeError, ValueError):
            errors.append("%s: artifact file could not be inspected: %r" % (where, rel))
            return errors
        if not present:
            errors.append("%s: missing artifact file: %r" % (where, rel))
        else:
            length = artifact.get("byte_length")
            if isinstance(length, int) and not isinstance(length, bool):
                try:
                    actual = target.stat().st_size
                except (OSError, RuntimeError, ValueError):
                    errors.append("%s: artifact file could not be inspected: %r"
                                  % (where, rel))
                else:
                    if actual != length:
                        errors.append("%s: byte_length %d differs from file length %d: %r"
                                      % (where, length, actual, rel))
            expected = artifact.get("sha256")
            if not isinstance(expected, str) or re.fullmatch(r"[0-9a-f]{64}", expected) is None:
                errors.append("%s: artifact has no valid sha256 for content verification: %r"
                              % (where, rel))
            else:
                try:
                    actual_sha = _sha256_file(target)
                except (OSError, RuntimeError, ValueError):
                    errors.append("%s: artifact content could not be read: %r" % (where, rel))
                else:
                    if actual_sha != expected:
                        errors.append("%s: sha256 differs from declared digest %s: %r"
                                      % (where, expected, rel))
    return errors


def _frame_errors(frame, where):
    errors = []
    bands = frame.get("bands")
    if not isinstance(bands, list):
        errors.append(where + ".bands: expected array")
    else:
        got = tuple(
            (band.get("channel"), band.get("wavelet"), band.get("band"), band.get("subband"))
            if isinstance(band, dict) else (None, None, None, None)
            for band in bands
        )
        if got != BAND_ORDER:
            errors.append(where + ".bands: expected the 30-band 3x10 order %r, got %d entries"
                          % (BAND_ORDER, len(bands)))
    for key in ("quant", "scale"):
        table = frame.get(key)
        if not isinstance(table, list) or len(table) != SCALE_TABLE_LENGTH:
            errors.append("%s.%s: expected %d entries" % (where, key, SCALE_TABLE_LENGTH))
        elif any(not isinstance(v, int) or isinstance(v, bool) or v < 0 for v in table):
            errors.append("%s.%s: entries must be non-negative integers" % (where, key))
    masks = frame.get("metadata_mask_ranges")
    if not isinstance(masks, list) or not masks:
        errors.append(where + ".metadata_mask_ranges: expected non-empty array")
        return errors
    previous_end = -1
    seen_tags = set()
    for index, mask in enumerate(masks):
        mask_where = "%s.metadata_mask_ranges[%d]" % (where, index)
        if not isinstance(mask, dict):
            errors.append(mask_where + ": expected object")
            continue
        tag = mask.get("tag")
        offset = mask.get("offset")
        length = mask.get("length")
        if not isinstance(tag, str) or not tag:
            errors.append(mask_where + ".tag: expected non-empty string")
        elif tag in seen_tags:
            errors.append(mask_where + ".tag: duplicate tag %r" % tag)
        else:
            seen_tags.add(tag)
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
            errors.append(mask_where + ".offset: expected non-negative integer")
        if not isinstance(length, int) or isinstance(length, bool) or length <= 0:
            errors.append(mask_where + ".length: expected positive integer")
        if (isinstance(offset, int) and not isinstance(offset, bool)
                and isinstance(length, int) and not isinstance(length, bool)):
            if offset < previous_end:
                errors.append(mask_where + ": overlaps or is out of order")
            previous_end = offset + length
    return errors


def manifest_errors(document, root=None, name="manifest"):
    """Check the manifest-level invariants that do not come from the schema."""
    errors = []
    artifacts = document.get("artifacts")
    if isinstance(artifacts, list):
        seen_paths = set()
        for index, artifact in enumerate(artifacts):
            if isinstance(artifact, dict):
                errors.extend(_artifact_errors(
                    artifact, "%s.artifacts[%d]" % (name, index), seen_paths, root))
    frames = document.get("frames")
    if isinstance(frames, list):
        for index, frame in enumerate(frames):
            if isinstance(frame, dict):
                errors.extend(_frame_errors(frame, "%s.frames[%d]" % (name, index)))
    profile = document.get("profile")
    if isinstance(profile, dict):
        quality = profile.get("quality")
        sdk = profile.get("quality_sdk_enum")
        if isinstance(quality, str) and quality in QUALITY_ENUM:
            if sdk is None:
                errors.append("%s.profile.quality_sdk_enum: missing for quality %r" % (name, quality))
            elif sdk != QUALITY_ENUM[quality]:
                errors.append("%s.profile.quality_sdk_enum: %r does not match quality %r"
                              % (name, sdk, quality))
    return errors


def check_manifest(document, schema, root=None, name="manifest"):
    """Return (errors, status) for one manifest document.

    Without a corpus root the artifact content check is NOT_CHECKED. With a root
    the artifact byte lengths and streaming SHA-256 digests are verified:
    CONTENT_VERIFIED is the success state and CONTENT_MISMATCH marks any error.
    """
    errors = schema_errors(document, schema, name)
    errors.extend(manifest_errors(document, root, name))
    if root is None:
        status = NOT_CHECKED
    elif errors:
        status = CONTENT_MISMATCH
    else:
        status = CONTENT_VERIFIED
    return errors, status


def _minimal(document):
    sample = copy.deepcopy(document)
    sample["frames"] = [copy.deepcopy(document["frames"][0])]
    sample["artifacts"] = [copy.deepcopy(document["artifacts"][0])]
    return sample


_GATE_ENTRY_DRIVER = (
    "import sys, unittest\n"
    "from pathlib import Path\n"
    "from unittest import mock\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "import test_reference_corpus_manifest as module\n"
    "selection, mode, root = sys.argv[2], sys.argv[3], sys.argv[4]\n"
    "if mode == 'permission':\n"
    "    error = PermissionError('private filesystem detail at ' + root)\n"
    "elif mode == 'symlink-loop':\n"
    "    error = RuntimeError('Symlink loop from ' + repr(root))\n"
    "else:\n"
    "    error = None\n"
    "patcher = mock.patch.object(Path, 'resolve', side_effect=error) if error else None\n"
    "if patcher is not None:\n"
    "    patcher.start()\n"
    "program = unittest.main(module=module, exit=False,\n"
    "    argv=['test_reference_corpus_manifest.py', selection])\n"
    "if patcher is not None:\n"
    "    patcher.stop()\n"
    "sys.exit(0 if program.result.wasSuccessful() else 1)\n"
)


class CommittedManifestGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        cls.manifests = [
            (path, json.loads(path.read_text(encoding="utf-8")))
            for path in MANIFEST_PATHS
        ]
        cls.root = configured_root()

    def test_both_committed_manifests_are_present(self):
        self.assertEqual([path.name for path, _ in self.manifests],
                         ["manifest.json", "phase3a_1080p_120_manifest.json"])
        profile = self.schema["properties"]["profile"]["properties"]
        self.assertEqual(profile["quality"]["enum"], list(QUALITY_ENUM))
        self.assertEqual(profile["quality_sdk_enum"]["enum"], list(QUALITY_ENUM.values()))
        self.assertEqual(len(BAND_ORDER), 30)
        self.assertEqual(tuple(m["tag"] for m in self.manifests[0][1]["frames"][0]["metadata_mask_ranges"]),
                         MASK_TAGS)

    def test_manifests_validate_against_schema(self):
        for path, document in self.manifests:
            with self.subTest(manifest=path.name):
                self.assertEqual(schema_errors(document, self.schema, path.name), [])

    def test_manifest_invariants(self):
        for path, document in self.manifests:
            with self.subTest(manifest=path.name):
                self.assertEqual(manifest_errors(document, self.root, path.name), [])

    def test_artifact_bytes_are_explicitly_checked_or_not_checked(self):
        for path, document in self.manifests:
            with self.subTest(manifest=path.name):
                errors, status = check_manifest(document, self.schema, self.root, path.name)
                self.assertEqual(errors, [])
                self.assertEqual(
                    status, CONTENT_VERIFIED if self.root is not None else NOT_CHECKED)

    def test_synthetic_root_enables_artifact_byte_checks(self):
        """HYPERCINE_REFERENCE_CORPUS_ROOT turns NOT_CHECKED into CONTENT_VERIFIED.

        The root is generated here from the committed declarations and contains
        no real corpus bytes. Only the one-frame/one-artifact view is materialized
        so the test stays bounded while both manifests exercise the content path;
        each synthetic artifact digest is recomputed from the generated bytes.
        """
        previous = os.environ.get(ROOT_ENV)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            prepared = []
            for path, document in self.manifests:
                sample = _minimal(document)
                for artifact in sample["artifacts"]:
                    payload = b"\x00" * artifact["byte_length"]
                    target = root / artifact["path"]
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(payload)
                    artifact["sha256"] = hashlib.sha256(payload).hexdigest()
                prepared.append((path, sample))
            os.environ[ROOT_ENV] = str(root)
            try:
                self.assertEqual(configured_root(), root)
                for path, sample in prepared:
                    with self.subTest(manifest=path.name):
                        errors, status = check_manifest(
                            sample, self.schema, configured_root(), path.name)
                        self.assertEqual(errors, [])
                        self.assertEqual(status, CONTENT_VERIFIED)
            finally:
                if previous is None:
                    os.environ.pop(ROOT_ENV, None)
                else:
                    os.environ[ROOT_ENV] = previous

    def test_synthetic_root_rejects_missing_file_and_wrong_length(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            _, document = self.manifests[0]
            good = _minimal(document)
            artifact = good["artifacts"][0]
            target = root / artifact["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            payload = b"\x00" * artifact["byte_length"]
            target.write_bytes(payload)
            artifact["sha256"] = hashlib.sha256(payload).hexdigest()
            self.assertEqual(manifest_errors(good, root), [])

            target.unlink()
            missing = manifest_errors(good, root)
            self.assertTrue(any("missing artifact file" in error for error in missing))

            target.write_bytes(payload + b"\x00")
            wrong_length = manifest_errors(good, root)
            self.assertTrue(any("differs from file length" in error
                                for error in wrong_length))

    def test_synthetic_root_hash_verification_positive_and_negative_control(self):
        """Same-length wrong bytes are red; matching bytes are CONTENT_VERIFIED."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            _, document = self.manifests[0]
            sample = _minimal(document)
            artifact = sample["artifacts"][0]
            payload = bytes([0x5A]) * artifact["byte_length"]
            artifact["sha256"] = hashlib.sha256(payload).hexdigest()
            target = root / artifact["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)

            errors, status = check_manifest(sample, self.schema, root, "control")
            self.assertEqual(errors, [])
            self.assertEqual(status, CONTENT_VERIFIED)

            corrupt = bytearray(payload)
            corrupt[len(corrupt) // 2] ^= 0xFF
            target.write_bytes(bytes(corrupt))
            errors, status = check_manifest(sample, self.schema, root, "control")
            self.assertEqual(status, CONTENT_MISMATCH)
            self.assertTrue(any("sha256 differs from declared digest" in error
                                for error in errors), errors)
            self.assertFalse(any("byte_length" in error for error in errors), errors)

    def test_without_root_reports_not_checked(self):
        previous = os.environ.pop(ROOT_ENV, None)
        try:
            self.assertIsNone(configured_root())
            for path, document in self.manifests:
                with self.subTest(manifest=path.name):
                    errors, status = check_manifest(
                        _minimal(document), self.schema, configured_root(), path.name)
                    self.assertEqual(errors, [])
                    self.assertEqual(status, NOT_CHECKED)
        finally:
            if previous is not None:
                os.environ[ROOT_ENV] = previous

    def test_filesystem_failures_fail_closed_with_sanitized_diagnostics(self):
        """Resolve/stat/open/read failures return CONTENT_MISMATCH, never a traceback."""
        sentinel = "PRIVATE-CORPUS-SENTINEL-9f2c41"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve() / sentinel
            root.mkdir()
            _, document = self.manifests[0]
            sample = _minimal(document)
            artifact = sample["artifacts"][0]
            payload = bytes([0xA5]) * artifact["byte_length"]
            artifact["sha256"] = hashlib.sha256(payload).hexdigest()
            target = root / artifact["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)
            secret = "private filesystem detail at %s" % target

            class _FailingReadHandle:
                def __enter__(self):
                    return self

                def __exit__(self, *exc_info):
                    return False

                def read(self, size=-1):
                    raise OSError(secret)

            cases = (
                ("resolve-oserror",
                 (mock.patch.object(Path, "resolve", side_effect=PermissionError(secret)),),
                 "could not be resolved"),
                ("resolve-symlink-loop",
                 (mock.patch.object(Path, "resolve", side_effect=RuntimeError(
                     "Symlink loop from '%s'" % target)),),
                 "could not be resolved"),
                ("inspect-isfile-oserror",
                 (mock.patch.object(Path, "is_file", side_effect=OSError(secret)),),
                 "could not be inspected"),
                ("inspect-stat-permission",
                 (mock.patch.object(Path, "is_file", return_value=True),
                  mock.patch.object(Path, "stat", side_effect=PermissionError(secret))),
                 "could not be inspected"),
                ("inspect-stat-missing",
                 (mock.patch.object(Path, "is_file", return_value=True),
                  mock.patch.object(Path, "stat", side_effect=FileNotFoundError(secret))),
                 "could not be inspected"),
                ("open-permission",
                 (mock.patch.object(Path, "open", side_effect=PermissionError(secret)),),
                 "could not be read"),
                ("open-missing",
                 (mock.patch.object(Path, "open", side_effect=FileNotFoundError(secret)),),
                 "could not be read"),
                ("read-oserror",
                 (mock.patch.object(Path, "open", return_value=_FailingReadHandle()),),
                 "could not be read"),
            )
            for label, patchers, expected in cases:
                with self.subTest(case=label):
                    stdout = io.StringIO()
                    stderr = io.StringIO()
                    with contextlib.ExitStack() as stack:
                        for patcher in patchers:
                            stack.enter_context(patcher)
                        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                            errors, status = check_manifest(
                                sample, self.schema, root, "control")
                    self.assertEqual(status, CONTENT_MISMATCH)
                    self.assertTrue(errors)
                    self.assertTrue(any(expected in error for error in errors), errors)
                    output = "\n".join(errors) + stdout.getvalue() + stderr.getvalue()
                    self.assertNotIn(sentinel, output)
                    self.assertNotIn(str(root), output)

            errors, status = check_manifest(sample, self.schema, root, "control")
            self.assertEqual(errors, [])
            self.assertEqual(status, CONTENT_VERIFIED)

    def test_unresolvable_configured_root_is_sanitized_configuration_failure(self):
        """Unset/valid roots are unchanged; unresolvable roots fail nonzero, sanitized."""
        sentinel = "PRIVATE-CORPUS-SENTINEL-3b7f12"
        tests_dir = str(Path(__file__).resolve().parent)
        optimization = [] if __debug__ else ["-O"]
        with tempfile.TemporaryDirectory() as directory:
            resolved_directory = Path(directory).resolve()
            root = str(resolved_directory / sentinel)
            previous = os.environ.get(ROOT_ENV)
            try:
                os.environ.pop(ROOT_ENV, None)
                self.assertIsNone(configured_root())
                os.environ[ROOT_ENV] = root
                self.assertEqual(configured_root(), resolved_directory / sentinel)
                for label, error in (
                    ("permission", PermissionError("private filesystem detail at %s" % root)),
                    ("symlink-loop", RuntimeError("Symlink loop from '%s'" % root)),
                ):
                    with self.subTest(case="direct-" + label):
                        with mock.patch.object(Path, "resolve", side_effect=error):
                            with self.assertRaises(CorpusRootConfigurationError) as caught:
                                configured_root()
                        message = str(caught.exception)
                        self.assertIn(ROOT_ENV, message)
                        self.assertIn("could not be resolved", message)
                        self.assertNotIn(sentinel, message)
                        self.assertNotIn(root, message)
            finally:
                if previous is None:
                    os.environ.pop(ROOT_ENV, None)
                else:
                    os.environ[ROOT_ENV] = previous

            configured = dict(os.environ)
            configured[ROOT_ENV] = root
            unset = {key: value for key, value in os.environ.items() if key != ROOT_ENV}
            cases = (
                ("permission", "permission", "CommittedManifestGate", configured, 1),
                ("symlink-loop", "symlink-loop", "CommittedManifestGate", configured, 1),
                ("unset-root", "unset",
                 "CommittedManifestGate.test_without_root_reports_not_checked", unset, 0),
            )
            for label, mode, selection, env, expected in cases:
                with self.subTest(case="gate-" + label):
                    completed = subprocess.run(
                        [sys.executable, "-B"] + optimization + [
                            "-c", _GATE_ENTRY_DRIVER, tests_dir, selection, mode, root],
                        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        universal_newlines=True, timeout=120)
                    output = completed.stdout + completed.stderr
                    self.assertEqual(completed.returncode, expected, output)
                    if expected:
                        self.assertIn("CorpusRootConfigurationError", output)
                        self.assertIn("ERROR: setUpClass", output)
                        self.assertIn("FAILED (errors=1)", output)
                        self.assertNotIn("NOT_CHECKED", output)
                    else:
                        self.assertIn("OK", output)
                    self.assertNotIn(sentinel, output)
                    self.assertNotIn(root, output)

    def test_schema_version_two_is_rejected(self):
        path, document = self.manifests[0]
        bad = _minimal(document)
        bad["schema_version"] = 2
        self.assertTrue(schema_errors(bad, self.schema))

    def test_missing_required_artifact_field_is_rejected(self):
        path, document = self.manifests[0]
        bad = _minimal(document)
        del bad["artifacts"][0]["byte_length"]
        self.assertTrue(schema_errors(bad, self.schema))

    def test_missing_artifact_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            path, document = self.manifests[0]
            bad = _minimal(document)
            rel = bad["artifacts"][0]["path"]
            self.assertTrue(manifest_errors(bad, root))

    def test_wrong_byte_length_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            path, document = self.manifests[0]
            bad = _minimal(document)
            rel = bad["artifacts"][0]["path"]
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"abc")
            bad["artifacts"][0]["byte_length"] = 3
            bad["artifacts"][0]["sha256"] = hashlib.sha256(b"abc").hexdigest()
            self.assertEqual(manifest_errors(bad, root), [])
            bad["artifacts"][0]["byte_length"] = 4
            self.assertTrue(manifest_errors(bad, root))

    def test_duplicate_artifact_path_is_rejected(self):
        path, document = self.manifests[0]
        bad = _minimal(document)
        bad["artifacts"].append(copy.deepcopy(bad["artifacts"][0]))
        self.assertTrue(manifest_errors(bad))

    def test_band_order_mutation_is_rejected(self):
        path, document = self.manifests[0]
        bad = _minimal(document)
        bands = bad["frames"][0]["bands"]
        bands[0], bands[1] = bands[1], bands[0]
        self.assertTrue(manifest_errors(bad))

    def test_removed_band_is_rejected(self):
        path, document = self.manifests[0]
        bad = _minimal(document)
        bad["frames"][0]["bands"].pop()
        self.assertTrue(manifest_errors(bad))

    def test_quant_and_scale_length_mutations_are_rejected(self):
        path, document = self.manifests[0]
        for key in ("quant", "scale"):
            with self.subTest(key=key):
                bad = _minimal(document)
                bad["frames"][0][key].pop()
                self.assertTrue(manifest_errors(bad))

    def test_mask_range_overlap_is_rejected(self):
        path, document = self.manifests[0]
        bad = _minimal(document)
        masks = bad["frames"][0]["metadata_mask_ranges"]
        masks[1]["offset"] = masks[0]["offset"]
        self.assertTrue(manifest_errors(bad))

    def test_quality_and_sdk_enum_mutations_are_rejected(self):
        path, document = self.manifests[0]
        bad = _minimal(document)
        bad["profile"]["quality"] = "FilmScan3"
        self.assertTrue(schema_errors(bad, self.schema))
        bad = _minimal(document)
        bad["profile"]["quality_sdk_enum"] = 5
        self.assertTrue(manifest_errors(bad))
        bad = _minimal(document)
        del bad["profile"]["quality_sdk_enum"]
        self.assertTrue(manifest_errors(bad))

    def test_unchanged_synthetic_manifest_passes(self):
        path, document = self.manifests[0]
        good = _minimal(document)
        errors, status = check_manifest(good, self.schema)
        self.assertEqual(errors, [])
        self.assertEqual(status, NOT_CHECKED)

    def test_unknown_schema_keyword_fails_closed(self):
        with self.assertRaises(ValueError):
            schema_errors({}, {"oneOf": []})

    def test_const_and_enum_comparisons_are_type_strict(self):
        self.assertTrue(schema_errors(True, {"const": 1}))
        self.assertTrue(schema_errors(False, {"const": 0}))
        self.assertTrue(schema_errors(True, {"enum": [0, 1]}))
        self.assertTrue(schema_errors(False, {"enum": [0, 1]}))
        self.assertTrue(schema_errors(1, {"const": True}))
        self.assertTrue(schema_errors(0, {"const": False}))
        self.assertTrue(schema_errors(1, {"enum": [True, False]}))
        self.assertTrue(schema_errors(0, {"enum": [True, False]}))
        self.assertEqual(schema_errors(1, {"const": 1}), [])
        self.assertEqual(schema_errors(0, {"enum": [0, 1]}), [])
        self.assertEqual(schema_errors("low", {"const": "low"}), [])
        self.assertEqual(schema_errors("low", {"enum": ["low", "high"]}), [])
        self.assertEqual(schema_errors(True, {"const": True}), [])
        self.assertEqual(schema_errors(False, {"enum": [True, False]}), [])
        self.assertEqual(schema_errors(True, {"type": "boolean", "const": True}), [])

    def test_committed_schema_rejects_boolean_for_integer_const_and_enum(self):
        path, document = self.manifests[0]
        bad = _minimal(document)
        bad["schema_version"] = True
        self.assertTrue(schema_errors(bad, self.schema))
        bad = _minimal(document)
        bad["profile"]["quality_sdk_enum"] = True
        self.assertTrue(schema_errors(bad, self.schema))

    def test_unknown_keyword_in_absent_optional_schema_fails_closed(self):
        path, document = self.manifests[1]
        self.assertNotIn("artifact_bundle", document)
        schema = copy.deepcopy(self.schema)
        schema["properties"]["artifact_bundle"]["oneOf"] = []
        with self.assertRaises(ValueError):
            schema_errors(document, schema, path.name)
        nested = copy.deepcopy(self.schema)
        nested["properties"]["artifact_bundle"]["properties"]["archive_path"]["oneOf"] = []
        with self.assertRaises(ValueError):
            schema_errors(document, nested, path.name)
        items_schema = copy.deepcopy(self.schema)
        items_schema["properties"]["artifact_bundle"]["items"] = {"oneOf": []}
        with self.assertRaises(ValueError):
            schema_errors(document, items_schema, path.name)


if __name__ == "__main__":
    unittest.main()
