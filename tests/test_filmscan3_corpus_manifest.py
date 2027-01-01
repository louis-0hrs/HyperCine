#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""L2 corpus-manifest data contract (Python standard library only).

The two committed Windows FilmScan3 manifests (profile quality "filmscan3") are checked as data on Linux.
This test does not run an encoder, open a golden archive, contact a network
share, or require a Windows binary.  A 128x128 frame is never promoted to an
oracle: its normalized_equal field must stay false and the summary labels
that geometry NOT_ORACLE.  Only 1920x1080 frames may be normalized_equal=true.
"""
from __future__ import annotations

import argparse
import copy
import errno
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "tests" / "reference_corpus"
PROVENANCE = CORPUS / "import_provenance.json"
MAX_DOCUMENT_BYTES = 4 * 1024 * 1024

HEX64 = re.compile(r"^[0-9a-f]{64}$")
HEX16 = re.compile(r"^[0-9a-f]{16}$")

FRAME_FIELDS = (
    "frame_index", "frame_order", "pattern", "width", "height", "pitch",
    "input_sha256", "input_byte_length", "sdk_sha256", "sdk_byte_length",
    "cuda_sha256", "cuda_byte_length", "sdk_normalized_sha256",
    "cuda_normalized_sha256", "normalized_equal",
    "first_unmasked_difference", "fs_rate_limiter", "previous_sample_bytes",
    "quant", "scale", "metadata_mask_ranges", "bands",
)
BAND_FIELDS = (
    "channel", "wavelet", "band", "subband", "width", "height", "quant",
    "scale", "sdk_coeff_fnv64", "cuda_coeff_fnv64", "sdk_payload_sha256",
    "cuda_payload_sha256",
)
BAND_LAYOUT = (
    (2, 0, 0), (2, 1, 1), (2, 2, 2), (2, 3, 3),
    (1, 1, 4), (1, 2, 5), (1, 3, 6),
    (0, 1, 7), (0, 2, 8), (0, 3, 9),
)


class ManifestContractError(ValueError):
    """Raised when a committed manifest violates the L2 data contract."""


@dataclass(frozen=True)
class Geometry:
    prefix: str
    frames: int


@dataclass(frozen=True)
class ManifestSpec:
    label: str
    filename: str
    artifacts: int
    geometries: Mapping[Tuple[int, int], Geometry]
    include_input_artifact: bool


TIER_A = ManifestSpec(
    label="tier-a",
    filename="manifest.json",
    artifacts=280,
    geometries={
        (128, 128): Geometry("frames/tier-a-128", 40),
        (1920, 1080): Geometry("frames/tier-a-1080", 16),
    },
    include_input_artifact=True,
)
SEQUENCE = ManifestSpec(
    label="sequence",
    filename="phase3a_1080p_120_manifest.json",
    artifacts=480,
    geometries={
        (1920, 1080): Geometry("frames/sequence-1920x1080", 120),
    },
    include_input_artifact=False,
)
SPECS = (TIER_A, SEQUENCE)
SPEC_BY_FILENAME = {spec.filename: spec for spec in SPECS}


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _display_path(path):
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.name


def _check_relative_path(value, what, fail):
    if not isinstance(value, str) or not value:
        fail(f"{what} must be a non-empty repo-relative path, got {value!r}")
    if "\\" in value or value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        fail(f"{what}={value!r} must be a repo-relative path")
    if any(part in ("", ".", "..") for part in value.split("/")):
        fail(f"{what}={value!r} must not contain empty, '.' or '..' segments")


def _check_hex64(value, what, fail):
    if not isinstance(value, str) or HEX64.fullmatch(value) is None:
        fail(f"{what} must be 64 lowercase hex characters, got {value!r}")


def _check_hex16(value, what, fail):
    if not isinstance(value, str) or HEX16.fullmatch(value) is None:
        fail(f"{what} must be 16 lowercase hex characters, got {value!r}")


def validate_manifest_data(data, spec):
    """Validate one manifest object and return its contract summary."""
    def fail(message):
        raise ManifestContractError(f"{spec.label}: {message}")

    if not isinstance(data, dict):
        fail("manifest root must be a JSON object")
    if not _is_int(data.get("schema_version")) or data.get("schema_version") != 1:
        fail(f"schema_version={data.get('schema_version')!r}, expected 1")
    for field in ("generator", "source_files", "sdk", "cuda", "host", "profile",
                  "runs", "frames", "artifacts"):
        if field not in data:
            fail(f"missing top-level field {field!r}")

    profile = data["profile"]
    if not isinstance(profile, dict):
        fail("profile must be an object")
    if profile.get("quality") != "filmscan3":
        fail(f"profile.quality={profile.get('quality')!r}, expected 'filmscan3'")
    if not _is_int(profile.get("gop")) or profile.get("gop") != 1:
        fail(f"profile.gop={profile.get('gop')!r}, expected 1")
    if not _is_int(profile.get("precision")) or profile.get("precision") != 10:
        fail(f"profile.precision={profile.get('precision')!r}, expected 10")
    if profile.get("input_format") != "BGRA8":
        fail(f"profile.input_format={profile.get('input_format')!r}, expected 'BGRA8'")
    if profile.get("encoded_format") != "YUV422":
        fail(f"profile.encoded_format={profile.get('encoded_format')!r}, expected 'YUV422'")

    source_files = data["source_files"]
    if not isinstance(source_files, list) or not source_files:
        fail("source_files must be a non-empty list")
    for index, entry in enumerate(source_files):
        if not isinstance(entry, dict):
            fail(f"source_files[{index}] must be an object")
        _check_relative_path(entry.get("path"), f"source_files[{index}].path", fail)
        _check_hex64(entry.get("sha256"), f"source_files[{index}].sha256", fail)

    bundle = data.get("artifact_bundle")
    if bundle is not None:
        if not isinstance(bundle, dict):
            fail("artifact_bundle must be an object")
        for field in ("archive_path", "archive_sha256", "byte_length"):
            if field not in bundle:
                fail(f"artifact_bundle missing field {field!r}")
        _check_relative_path(bundle["archive_path"],
                             "artifact_bundle.archive_path", fail)
        _check_hex64(bundle["archive_sha256"],
                     "artifact_bundle.archive_sha256", fail)
        if not _is_int(bundle["byte_length"]) or bundle["byte_length"] < 0:
            fail("artifact_bundle.byte_length="
                 f"{bundle['byte_length']!r}, expected a non-negative integer")

    frames = data["frames"]
    if not isinstance(frames, list):
        fail("frames must be a list")
    expected_frames = sum(geometry.frames for geometry in spec.geometries.values())
    if len(frames) != expected_frames:
        fail(f"frames={len(frames)}, expected {expected_frames}")

    expected_artifact_paths = {}
    seen_indexes = {geometry: set() for geometry in spec.geometries}
    seen_orders = {geometry: set() for geometry in spec.geometries}
    matched_frames = {geometry: 0 for geometry in spec.geometries}
    observed_limiters = set()
    total_bands = 0

    for position, frame in enumerate(frames):
        if not isinstance(frame, dict):
            fail(f"frames[{position}] must be an object")
        for field in FRAME_FIELDS:
            if field not in frame:
                fail(f"frames[{position}] missing field {field!r}")
        width = frame["width"]
        height = frame["height"]
        if (not _is_int(width) or not _is_int(height) or
                (width, height) not in spec.geometries):
            fail(f"frames[{position}] has unsupported geometry "
                 f"{width!r}x{height!r}")
        geometry = spec.geometries[(width, height)]
        tag = f"{width}x{height} frame {frame['frame_index']!r}"

        index = frame["frame_index"]
        order = frame["frame_order"]
        if not _is_int(index) or not 0 <= index < geometry.frames:
            fail(f"{tag}: frame_index={index!r}, expected an integer in "
                 f"0..{geometry.frames - 1}")
        if not _is_int(order) or not 0 <= order < geometry.frames:
            fail(f"{tag}: frame_order={order!r}, expected an integer in "
                 f"0..{geometry.frames - 1}")
        if index in seen_indexes[(width, height)]:
            fail(f"{tag}: duplicate frame_index")
        if order in seen_orders[(width, height)]:
            fail(f"{tag}: duplicate frame_order")
        seen_indexes[(width, height)].add(index)
        seen_orders[(width, height)].add(order)
        tag = f"{width}x{height} frame {index}"

        if not isinstance(frame["pattern"], str) or not frame["pattern"]:
            fail(f"{tag}: pattern must be a non-empty string")
        pitch = frame["pitch"]
        if not _is_int(pitch) or pitch != width * 4:
            fail(f"{tag}: pitch={pitch!r}, expected {width * 4}")
        for field in ("input_byte_length", "sdk_byte_length", "cuda_byte_length"):
            value = frame[field]
            if not _is_int(value) or value <= 0:
                fail(f"{tag}: {field}={value!r}, expected a positive integer")
        if frame["input_byte_length"] != pitch * height:
            fail(f"{tag}: input_byte_length={frame['input_byte_length']}, "
                 f"expected {pitch * height}")

        for field in ("input_sha256", "sdk_sha256", "cuda_sha256",
                      "sdk_normalized_sha256", "cuda_normalized_sha256"):
            _check_hex64(frame[field], f"{tag}: {field}", fail)

        limiter = frame["fs_rate_limiter"]
        if not _is_int(limiter) or not 0 <= limiter <= 20:
            fail(f"{tag}: fs_rate_limiter={limiter!r}, expected an integer in 0..20")
        observed_limiters.add(limiter)
        previous = frame["previous_sample_bytes"]
        if not _is_int(previous) or previous < 0:
            fail(f"{tag}: previous_sample_bytes={previous!r}, "
                 "expected a non-negative integer")

        for field in ("quant", "scale"):
            table = frame[field]
            if not isinstance(table, list):
                fail(f"{tag}: {field} must be a list")
            if len(table) != 36:
                fail(f"{tag}: {field} has {len(table)} entries, expected 36")
            for entry_index, value in enumerate(table):
                if not _is_int(value) or value <= 0:
                    fail(f"{tag}: {field}[{entry_index}]={value!r}, "
                         "expected a positive integer")

        normalized_equal = frame["normalized_equal"]
        if not isinstance(normalized_equal, bool):
            fail(f"{tag}: normalized_equal must be a boolean")
        if width == 128:
            if normalized_equal is not False:
                fail(f"{tag}: normalized_equal=true would claim a 128 PASS, "
                     "but 128x128 is NOT_ORACLE")
            difference = frame["first_unmasked_difference"]
            if not _is_int(difference) or difference < 0:
                fail(f"{tag}: 128x128 NOT_ORACLE requires an integer "
                     f"first_unmasked_difference, got {difference!r}")
        else:
            if normalized_equal is not True:
                fail(f"{tag}: normalized_equal=false, "
                     "expected true for the 1080p oracle")
            if frame["first_unmasked_difference"] is not None:
                fail(f"{tag}: normalized_equal=true requires "
                     "first_unmasked_difference=null, got "
                     f"{frame['first_unmasked_difference']!r}")
            if frame["sdk_normalized_sha256"] != frame["cuda_normalized_sha256"]:
                fail(f"{tag}: normalized_equal=true but normalized "
                     "SHA-256 values differ")
        hashes_equal = (frame["sdk_normalized_sha256"] ==
                        frame["cuda_normalized_sha256"])
        if normalized_equal != hashes_equal:
            fail(f"{tag}: normalized_equal={normalized_equal} disagrees "
                 "with normalized SHA-256 equality")
        if normalized_equal:
            matched_frames[(width, height)] += 1

        bands = frame["bands"]
        if not isinstance(bands, list):
            fail(f"{tag}: bands must be a list")
        if len(bands) != 30:
            fail(f"{tag}: bands={len(bands)}, expected 30")
        total_bands += len(bands)
        seen_bands = set()
        band_groups = {0: [], 1: [], 2: []}
        for band_index, band in enumerate(bands):
            if not isinstance(band, dict):
                fail(f"{tag}: bands[{band_index}] must be an object")
            for field in BAND_FIELDS:
                if field not in band:
                    fail(f"{tag}: bands[{band_index}] missing field {field!r}")
            channel = band["channel"]
            wavelet = band["wavelet"]
            band_number = band["band"]
            subband = band["subband"]
            if not _is_int(channel) or channel not in band_groups:
                fail(f"{tag}: bands[{band_index}].channel={channel!r}, "
                     "expected 0, 1 or 2")
            if not _is_int(wavelet) or wavelet not in (0, 1, 2):
                fail(f"{tag}: bands[{band_index}].wavelet={wavelet!r}, "
                     "expected 0, 1 or 2")
            if not _is_int(band_number) or not 0 <= band_number <= 3:
                fail(f"{tag}: bands[{band_index}].band={band_number!r}, "
                     "expected 0..3")
            if not _is_int(subband) or not 0 <= subband <= 9:
                fail(f"{tag}: bands[{band_index}].subband={subband!r}, "
                     "expected 0..9")
            key = (channel, subband)
            if key in seen_bands:
                fail(f"{tag}: duplicate band "
                     f"(channel={channel}, subband={subband})")
            seen_bands.add(key)
            band_groups[channel].append((wavelet, band_number, subband))

            band_width = band["width"]
            band_height = band["height"]
            shift = wavelet + 1
            expected_width = width >> shift
            if channel != 0:
                expected_width >>= 1
            expected_height = height >> shift
            if (not _is_int(band_width) or not _is_int(band_height) or
                    band_width != expected_width or
                    band_height != expected_height):
                fail(f"{tag}: band (channel={channel}, subband={subband}) "
                     f"size {band_width!r}x{band_height!r}, expected "
                     f"{expected_width}x{expected_height}")

            for field in ("quant", "scale"):
                value = band[field]
                if not _is_int(value) or value <= 0:
                    fail(f"{tag}: band (channel={channel}, "
                         f"subband={subband}) {field}={value!r}, "
                         "expected a positive integer")
                if value not in frame[field]:
                    fail(f"{tag}: band (channel={channel}, "
                         f"subband={subband}) {field}={value} absent "
                         f"from frame {field} table")
            _check_hex16(band["sdk_coeff_fnv64"],
                         f"{tag}: band (channel={channel}, "
                         f"subband={subband}) sdk_coeff_fnv64", fail)
            _check_hex16(band["cuda_coeff_fnv64"],
                         f"{tag}: band (channel={channel}, "
                         f"subband={subband}) cuda_coeff_fnv64", fail)
            _check_hex64(band["sdk_payload_sha256"],
                         f"{tag}: band (channel={channel}, "
                         f"subband={subband}) sdk_payload_sha256", fail)
            _check_hex64(band["cuda_payload_sha256"],
                         f"{tag}: band (channel={channel}, "
                         f"subband={subband}) cuda_payload_sha256", fail)
            if normalized_equal and (
                    band["sdk_coeff_fnv64"] != band["cuda_coeff_fnv64"] or
                    band["sdk_payload_sha256"] != band["cuda_payload_sha256"]):
                fail(f"{tag}: normalized_equal=true but band "
                     f"(channel={channel}, subband={subband}) "
                     "coefficient/payload hashes differ")

        if set(band_groups) != {0, 1, 2}:
            fail(f"{tag}: band channels {sorted(band_groups)}, "
                 "expected 0, 1 and 2")
        for channel in (0, 1, 2):
            if len(band_groups[channel]) != 10:
                fail(f"{tag}: channel {channel} has "
                     f"{len(band_groups[channel])} bands, expected 10")
            if tuple(sorted(band_groups[channel])) != tuple(sorted(BAND_LAYOUT)):
                fail(f"{tag}: channel {channel} band layout "
                     f"{tuple(sorted(band_groups[channel]))} differs "
                     "from the L2 contract")

        base = f"{geometry.prefix}/frame_{index:04d}/"
        frame_artifacts = {
            "sdk.cfhd": (frame["sdk_sha256"], frame["sdk_byte_length"]),
            "cuda.cfhd": (frame["cuda_sha256"], frame["cuda_byte_length"]),
            "sdk.normalized.cfhd": (frame["sdk_normalized_sha256"],
                                    frame["sdk_byte_length"]),
            "cuda.normalized.cfhd": (frame["cuda_normalized_sha256"],
                                     frame["cuda_byte_length"]),
        }
        if spec.include_input_artifact:
            frame_artifacts["input.bgra"] = (frame["input_sha256"],
                                             frame["input_byte_length"])
        for name, value in frame_artifacts.items():
            path = base + name
            if path in expected_artifact_paths:
                fail(f"{tag}: duplicate artifact path {path!r}")
            expected_artifact_paths[path] = value

    for geometry, seen in seen_indexes.items():
        expected = set(range(spec.geometries[geometry].frames))
        if seen != expected:
            width, height = geometry
            fail(f"{width}x{height}: frame_index set differs, "
                 f"missing={sorted(expected - seen)[:3]}, "
                 f"unexpected={sorted(seen - expected)[:3]}")
    for geometry, seen in seen_orders.items():
        expected = set(range(spec.geometries[geometry].frames))
        if seen != expected:
            width, height = geometry
            fail(f"{width}x{height}: frame_order set differs, "
                 f"missing={sorted(expected - seen)[:3]}, "
                 f"unexpected={sorted(seen - expected)[:3]}")

    for geometry in spec.geometries:
        if geometry[0] == 128 and matched_frames[geometry] != 0:
            fail(f"{geometry[0]}x{geometry[1]}: "
                 f"matched_frames={matched_frames[geometry]}, expected 0 "
                 "(NOT_ORACLE); no 128 PASS is allowed")

    runs = data["runs"]
    if not isinstance(runs, list):
        fail("runs must be a list")
    if len(runs) != len(spec.geometries):
        fail(f"runs={len(runs)}, expected {len(spec.geometries)}")
    seen_run_geometries = set()
    for run_index, run in enumerate(runs):
        if not isinstance(run, dict):
            fail(f"runs[{run_index}] must be an object")
        for field in ("width", "height", "requested_frames", "matched_frames",
                      "exported_frames", "status", "error"):
            if field not in run:
                fail(f"runs[{run_index}] missing field {field!r}")
        width = run["width"]
        height = run["height"]
        if (not _is_int(width) or not _is_int(height) or
                (width, height) not in spec.geometries):
            fail(f"runs[{run_index}] has unsupported geometry "
                 f"{width!r}x{height!r}")
        geometry = (width, height)
        if geometry in seen_run_geometries:
            fail(f"runs[{run_index}]: duplicate run for {width}x{height}")
        seen_run_geometries.add(geometry)
        expected_count = spec.geometries[geometry].frames
        for field in ("requested_frames", "exported_frames", "matched_frames"):
            if not _is_int(run[field]) or run[field] < 0:
                fail(f"{width}x{height} run: {field}={run[field]!r}, "
                     "expected a non-negative integer")
        if (run["requested_frames"] != expected_count or
                run["exported_frames"] != expected_count):
            fail(f"{width}x{height} run: requested/exported frames="
                 f"{run['requested_frames']}/{run['exported_frames']}, "
                 f"expected {expected_count}/{expected_count}")
        expected_matched = matched_frames[geometry]
        if run["matched_frames"] != expected_matched:
            fail(f"{width}x{height} run: matched_frames="
                 f"{run['matched_frames']}, expected {expected_matched} "
                 "from normalized_equal frames")
        expected_status = ("complete" if expected_matched == expected_count
                           else "mismatch")
        if run["status"] != expected_status:
            fail(f"{width}x{height} run: status={run['status']!r}, "
                 f"expected {expected_status!r}")
        if not isinstance(run["error"], str):
            fail(f"{width}x{height} run: error must be a string")
        if expected_status == "mismatch" and not run["error"]:
            fail(f"{width}x{height} run: mismatch status requires a "
                 "non-empty error")
        if expected_status == "complete" and run["error"]:
            fail(f"{width}x{height} run: complete status requires an "
                 "empty error")
    if seen_run_geometries != set(spec.geometries):
        fail(f"missing run records for geometries "
             f"{sorted(set(spec.geometries) - seen_run_geometries)}")

    artifacts = data["artifacts"]
    if not isinstance(artifacts, list):
        fail("artifacts must be a list")
    if len(artifacts) != spec.artifacts:
        fail(f"artifacts={len(artifacts)}, expected {spec.artifacts}")
    artifacts_by_path = {}
    for artifact_index, artifact in enumerate(artifacts):
        if not isinstance(artifact, dict):
            fail(f"artifacts[{artifact_index}] must be an object")
        for field in ("path", "sha256", "byte_length"):
            if field not in artifact:
                fail(f"artifacts[{artifact_index}] missing field {field!r}")
        path = artifact["path"]
        _check_relative_path(path, f"artifacts[{artifact_index}].path", fail)
        if path in artifacts_by_path:
            fail(f"duplicate artifact path {path!r}")
        _check_hex64(artifact["sha256"],
                     f"artifacts[{artifact_index}].sha256", fail)
        if not _is_int(artifact["byte_length"]) or artifact["byte_length"] < 0:
            fail(f"artifacts[{artifact_index}].byte_length="
                 f"{artifact['byte_length']!r}, expected a non-negative integer")
        artifacts_by_path[path] = artifact

    expected_paths = set(expected_artifact_paths)
    actual_paths = set(artifacts_by_path)
    if actual_paths != expected_paths:
        fail(f"artifact paths differ from frame records: "
             f"missing={sorted(expected_paths - actual_paths)[:3]}, "
             f"unexpected={sorted(actual_paths - expected_paths)[:3]}")
    for path, (expected_sha, expected_length) in expected_artifact_paths.items():
        artifact = artifacts_by_path[path]
        if artifact["sha256"] != expected_sha:
            fail(f"artifact {path}: sha256={artifact['sha256']} does not "
                 "match the frame record")
        if artifact["byte_length"] != expected_length:
            fail(f"artifact {path}: byte_length={artifact['byte_length']} "
                 f"does not match the frame record {expected_length}")

    true_count = sum(matched_frames.values())
    not_oracle_128 = sum(spec.geometries[geometry].frames
                         for geometry in spec.geometries
                         if geometry[0] == 128)
    return {
        "frames": len(frames),
        "bands_per_frame": 30,
        "bands_total": total_bands,
        "quant_length": 36,
        "scale_length": 36,
        "limiter_min": min(observed_limiters),
        "limiter_max": max(observed_limiters),
        "limiters": sorted(observed_limiters),
        "artifacts": len(artifacts),
        "normalized_equal_true": true_count,
        "normalized_equal_false": len(frames) - true_count,
        "not_oracle_128": not_oracle_128,
    }


def _read_document(path, maximum, prefix=None):
    """Read one regular file once, within an explicit byte budget.

    O_NONBLOCK keeps a FIFO from blocking the open; O_NOFOLLOW and the lstat
    check refuse symlinks (O_NOFOLLOW is absent on Windows, where lstat and the
    descriptor check remain the guards). A path is never trusted as a regular
    document without checking the opened descriptor's own extent.
    """
    label = _display_path(path)
    lead = f"{prefix}: " if prefix else ""

    def fail(reason):
        raise ManifestContractError(f"{lead}cannot read {label}: {reason}")

    try:
        entry = os.lstat(path)
    except OSError as exc:
        fail(exc.strerror or type(exc).__name__)
    if not stat.S_ISREG(entry.st_mode):
        fail("not a regular file")
    if entry.st_size > maximum:
        fail(f"exceeds {maximum}-byte size budget")
    flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) |
             getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        if getattr(exc, "errno", None) == getattr(errno, "ELOOP", -1):
            fail("not a regular file")
        fail(exc.strerror or type(exc).__name__)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            fail("not a regular file")
        if info.st_size > maximum:
            fail(f"exceeds {maximum}-byte size budget")
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            raw = stream.read(maximum + 1)
    except OSError as exc:
        fail(exc.strerror or type(exc).__name__)
    finally:
        os.close(descriptor)
    if len(raw) > maximum:
        fail(f"exceeds {maximum}-byte size budget")
    return raw


def load_manifest(path):
    raw = _read_document(path, MAX_DOCUMENT_BYTES)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ManifestContractError(
            f"{_display_path(path)}: invalid UTF-8 JSON: {exc}") from None
    return raw, data


def verify_provenance(manifest_hashes, path=None):
    source = PROVENANCE if path is None else path
    raw = _read_document(source, MAX_DOCUMENT_BYTES, prefix="import-provenance")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ManifestContractError(
            f"import-provenance: invalid UTF-8 JSON: {exc}") from None
    if not isinstance(data, dict) or not isinstance(data.get("files"), list):
        raise ManifestContractError("import-provenance: files must be a list")
    pinned = {}
    for index, entry in enumerate(data["files"]):
        if not isinstance(entry, dict):
            raise ManifestContractError(
                f"import-provenance: files[{index}] must be an object")
        path = entry.get("path")
        digest = entry.get("sha256")
        if (not isinstance(path, str) or not path or "\\" in path or
                path.startswith("/") or
                any(part in ("", ".", "..") for part in path.split("/"))):
            raise ManifestContractError(
                f"import-provenance: files[{index}].path must be repo-relative")
        if path in pinned:
            raise ManifestContractError(
                f"import-provenance: duplicate path {path!r}")
        if not isinstance(digest, str) or HEX64.fullmatch(digest) is None:
            raise ManifestContractError(
                f"import-provenance: files[{index}].sha256 must be "
                "64 lowercase hex characters")
        pinned[path] = digest
    for spec in SPECS:
        relative = f"tests/reference_corpus/{spec.filename}"
        expected = pinned.get(relative)
        if expected is None:
            raise ManifestContractError(
                f"import-provenance: missing pinned entry for {relative}")
        actual = manifest_hashes[spec.filename]
        if actual != expected:
            raise ManifestContractError(
                f"import-provenance: {relative} sha256={actual} does not "
                f"match pinned {expected}")


def render_summary(spec, summary, digest, source_label=None):
    label = source_label or f"tests/reference_corpus/{spec.filename}"
    text = (
        f"{spec.label}: manifest={label} sha256={digest} "
        f"frames={summary['frames']} "
        f"bands_per_frame={summary['bands_per_frame']} "
        f"bands_total={summary['bands_total']} "
        f"quant_len={summary['quant_length']} "
        f"scale_len={summary['scale_length']} "
        f"limiter_range={summary['limiter_min']}..{summary['limiter_max']} "
        f"artifacts={summary['artifacts']} "
        f"normalized_equal_true={summary['normalized_equal_true']} "
        f"normalized_equal_false={summary['normalized_equal_false']}"
    )
    if summary["not_oracle_128"]:
        text += (" 128x128=NOT_ORACLE("
                 f"frames={summary['not_oracle_128']},no PASS)")
    return text


def run_negative_controls():
    """Prove the validator rejects the three L2 tampering classes in memory."""
    _, base = load_manifest(CORPUS / TIER_A.filename)
    cases = (
        ("band-count",
         lambda data: data["frames"][0]["bands"].pop(),
         "bands=29, expected 30"),
        ("quant-length",
         lambda data: data["frames"][0]["quant"].pop(),
         "quant has 35 entries, expected 36"),
        ("normalized-equal-128",
         lambda data: data["frames"][0].__setitem__("normalized_equal", True),
         "NOT_ORACLE"),
    )
    for name, mutate, fragment in cases:
        data = copy.deepcopy(base)
        mutate(data)
        try:
            validate_manifest_data(data, TIER_A)
        except ManifestContractError as exc:
            if fragment not in str(exc):
                raise ManifestContractError(
                    f"negative control {name}: unexpected rejection "
                    f"message: {exc}") from None
        else:
            raise ManifestContractError(
                f"negative control {name}: mutation was accepted")
    return len(cases)


def _symlink(link, target):
    try:
        link.symlink_to(target)
    except OSError as exc:
        if os.name == "nt" and getattr(exc, "winerror", None) == 1314:
            return False
        raise
    return True


def _expect_refusal(call, fragment, label):
    try:
        call()
    except ManifestContractError as exc:
        if fragment in str(exc):
            return None
        return f"{label}: unexpected refusal: {exc}"
    return f"{label}: accepted instead of refused"


def _fifo_refused(kind, path, manifest_hashes):
    script = (
        "import importlib.util, json, sys\n"
        "spec = importlib.util.spec_from_file_location('corpus_manifest', sys.argv[1])\n"
        "module = importlib.util.module_from_spec(spec)\n"
        "sys.modules['corpus_manifest'] = module\n"
        "spec.loader.exec_module(module)\n"
        "kind, path = sys.argv[2], module.Path(sys.argv[3])\n"
        "try:\n"
        "    if kind == 'manifest':\n"
        "        module.load_manifest(path)\n"
        "    else:\n"
        "        module.verify_provenance(json.loads(sys.argv[4]), path=path)\n"
        "except module.ManifestContractError as exc:\n"
        "    sys.exit(0 if 'not a regular file' in str(exc) else 4)\n"
        "sys.exit(2)\n"
    )
    try:
        result = subprocess.run(
            [sys.executable, "-B", "-c", script, str(Path(__file__).resolve()),
             kind, str(path), json.dumps(manifest_hashes)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
            check=False)
    except subprocess.TimeoutExpired:
        return False
    return result.returncode == 0


class _ForbiddenProvenance:
    """Fail if a reader control touches the real provenance document.

    The synthetic receiver controls carry their own provenance bytes; reading
    PROVENANCE here would be the unbounded read those controls must exclude.
    """

    def _reject(self, attribute):
        raise ManifestContractError(
            "reader negative controls must not read the real provenance "
            f"(attempted {attribute})")

    def __getattr__(self, attribute):
        self._reject(f"PROVENANCE.{attribute}")

    def __fspath__(self):
        self._reject("filesystem access to PROVENANCE")


def run_reader_negative_controls(manifest_hashes):
    """Prove both document readers refuse symlinks, FIFOs and oversized files.

    While the synthetic receiver controls run, the real provenance document
    is replaced by a sentinel that fails on any read.
    """
    global PROVENANCE
    saved_provenance = PROVENANCE
    PROVENANCE = _ForbiddenProvenance()
    try:
        return _run_synthetic_reader_controls(manifest_hashes)
    finally:
        PROVENANCE = saved_provenance


def _run_synthetic_reader_controls(manifest_hashes):
    failures = []
    skipped = []
    checked = 0
    manifest_bytes = b'{"schema_version": 1}\n'
    provenance_bytes = (
        b'{"files": [{"path": "tests/reference_corpus/manifest.json", "sha256": "'
        + b"0" * 64 + b'"}]}\n')
    with tempfile.TemporaryDirectory(prefix="filmscan3-corpus-reader-") as temporary:
        root = Path(temporary)
        target = root / "target.json"
        target.write_bytes(manifest_bytes)
        provenance_target = root / "provenance-target.json"
        provenance_target.write_bytes(provenance_bytes)

        link = root / "manifest-link.json"
        if _symlink(link, target):
            checked += 1
            problem = _expect_refusal(
                lambda: load_manifest(link), "not a regular file", "manifest-symlink")
            if problem:
                failures.append(problem)
        else:
            skipped.append("manifest-symlink")

        oversized = root / "manifest-oversized.json"
        oversized.write_bytes(
            manifest_bytes + b" " * (MAX_DOCUMENT_BYTES + 1 - len(manifest_bytes)))
        checked += 1
        problem = _expect_refusal(
            lambda: load_manifest(oversized), "size budget", "manifest-oversized")
        if problem:
            failures.append(problem)

        # A path outside the repository must be reported by its public name,
        # never by its absolute directory.
        missing = ROOT.parent / "missing-manifest.json"
        checked += 1
        try:
            load_manifest(missing)
        except ManifestContractError as exc:
            if ("missing-manifest.json" not in str(exc) or
                    str(missing.parent) in str(exc)):
                failures.append(
                    "manifest-missing: diagnostic must use a public relative name")
        else:
            failures.append("manifest-missing: accepted instead of refused")

        provenance_link = root / "provenance-link.json"
        if _symlink(provenance_link, provenance_target):
            checked += 1
            problem = _expect_refusal(
                lambda: verify_provenance(manifest_hashes, path=provenance_link),
                "not a regular file", "provenance-symlink")
            if problem:
                failures.append(problem)
        else:
            skipped.append("provenance-symlink")

        provenance_oversized = root / "provenance-oversized.json"
        provenance_oversized.write_bytes(
            provenance_bytes + b" " * (MAX_DOCUMENT_BYTES + 1 - len(provenance_bytes)))
        checked += 1
        problem = _expect_refusal(
            lambda: verify_provenance(manifest_hashes, path=provenance_oversized),
            "size budget", "provenance-oversized")
        if problem:
            failures.append(problem)

        if hasattr(os, "mkfifo"):
            manifest_fifo = root / "manifest-fifo.json"
            os.mkfifo(manifest_fifo)
            checked += 1
            if not _fifo_refused("manifest", manifest_fifo, manifest_hashes):
                failures.append("manifest-fifo: accepted or blocked")
            provenance_fifo = root / "provenance-fifo.json"
            os.mkfifo(provenance_fifo)
            checked += 1
            if not _fifo_refused("provenance", provenance_fifo, manifest_hashes):
                failures.append("provenance-fifo: accepted or blocked")
        else:
            skipped.extend(("manifest-fifo", "provenance-fifo"))

    if failures:
        raise ManifestContractError(
            "reader negative controls failed: " + "; ".join(failures))
    return checked, skipped


def main(argv: Optional[Sequence[str]] = None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path,
                        help="validate one manifest copy instead of the "
                             "committed corpus")
    parser.add_argument("--kind", choices=("tier-a", "sequence"),
                        help="manifest kind for --manifest")
    args = parser.parse_args(argv)

    try:
        if args.manifest is not None:
            if args.kind == "tier-a":
                spec = TIER_A
            elif args.kind == "sequence":
                spec = SEQUENCE
            else:
                spec = SPEC_BY_FILENAME.get(args.manifest.name)
            if spec is None:
                parser.error("--kind is required when the manifest copy name "
                             "is not a committed manifest name")
            raw, data = load_manifest(args.manifest)
            summary = validate_manifest_data(data, spec)
            digest = hashlib.sha256(raw).hexdigest()
            print(render_summary(spec, summary, digest,
                                 _display_path(args.manifest)))
            return 0

        manifest_hashes = {}
        for spec in SPECS:
            raw, data = load_manifest(CORPUS / spec.filename)
            digest = hashlib.sha256(raw).hexdigest()
            manifest_hashes[spec.filename] = digest
            summary = validate_manifest_data(data, spec)
            print(render_summary(spec, summary, digest))
        verify_provenance(manifest_hashes)
        print("import_provenance: 2/2 manifest SHA-256 values match")
        rejected = run_negative_controls()
        print(f"negative_controls: {rejected}/{rejected} rejected "
              "(band-count, quant-length, normalized-equal-128)")
        checked, skipped = run_reader_negative_controls(manifest_hashes)
        suffix = f" (skipped: {', '.join(skipped)})" if skipped else ""
        print(f"reader_negative_controls: {checked}/{checked} rejected "
              f"(symlink, FIFO, size budget){suffix}")
        return 0
    except ManifestContractError as exc:
        print(f"FILMSCAN3_CORPUS_MANIFEST_FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
