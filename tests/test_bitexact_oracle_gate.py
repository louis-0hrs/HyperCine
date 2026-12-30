#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Issue #34 slice S3: CPU-only bit-exactness oracle gate.

The gate reads the committed reference-corpus evidence (no private corpus
root, no GPU and no original SDK) and compares it with what the SDK-free CPU
writer emits using the default CPU dispatch:

* the 30-band FNV-64 words, decided by FilmScan3FullCoefficientHashesEqual:
  both sides must declare Full, and Absent, DiagnosticOff or two equal zero
  arrays are not a pass;
* the fully normalized CFHD SHA-256 and the exact metadata mask ranges;
* Tier A 16f and Tier C 120f 1920x1080 FilmScan3 frames, with the recorded
  128x128 mismatch run kept out of the pass set;
* the six-profile 1080p-16f corpus evidence pins, and six distinct profiles.

The probe reports what the writer emitted; every expected value comes from the
committed evidence validated here. Any missing, truncated, zeroed or
inconsistent value fails closed with a ValueError.
"""
import copy
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CORPUS = REPO / "tests" / "reference_corpus"
TIER_A_PATH = CORPUS / "manifest.json"
TIER_C_PATH = CORPUS / "phase3a_1080p_120_manifest.json"
MATRIX_PATH = REPO / "docs" / "validation" / "cuda_quality_matrix_2026-10-15.json"
SHARED_PATH = (REPO / "docs" / "validation" / "windows-qualification-20261026"
               / "shared-quality-integrity.json")

PROBE = None
PROBE_TIMEOUT = 300

SHA256_HEX = re.compile(r"[0-9a-f]{64}\Z")
FNV64_HEX = re.compile(r"[0-9a-f]{16}\Z")
ZERO_FNV64 = "0" * 16
ZERO_SHA256 = "0" * 64

QUALITY_ENUM = {"low": 1, "medium": 2, "high": 3,
                "filmscan1": 4, "filmscan2": 5, "filmscan3": 6}
PROFILE_ORDER = ("low", "medium", "high", "filmscan1", "filmscan2", "filmscan3")
MASK_TAGS = ("TAG_CLIP_GUID", "TAG_ENCODE_DATE", "TAG_ENCODE_TIME", "TAG_TIMECODE")
BAND_ORDER = tuple(
    (channel, wavelet, band, subband)
    for channel in range(3)
    for subband, (wavelet, band) in enumerate((
        (2, 0), (2, 1), (2, 2), (2, 3),
        (1, 1), (1, 2), (1, 3),
        (0, 1), (0, 2), (0, 3),
    ))
)
FRAME_KEYS = frozenset((
    "i", "pattern", "status", "full", "sample_bytes", "input_sha256",
    "raw_sha256", "normalized_sha256", "masks", "fnv",
))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def is_int(value):
    return type(value) is int


def valid_sha256(value):
    return isinstance(value, str) and SHA256_HEX.fullmatch(value) is not None


def valid_fnv64(value):
    return isinstance(value, str) and FNV64_HEX.fullmatch(value) is not None


def validate_frame(frame, where):
    """Validate one matched corpus frame and return its expected probe values."""
    require(isinstance(frame, dict), where + ": expected object")
    require(frame.get("normalized_equal") is True, where + ": normalized_equal must be true")
    require(frame.get("first_unmasked_difference") is None,
            where + ": matched frame must have no unmasked difference")
    input_sha = frame.get("input_sha256")
    require(valid_sha256(input_sha) and input_sha != ZERO_SHA256, where + ": invalid input_sha256")
    sdk_norm = frame.get("sdk_normalized_sha256")
    cuda_norm = frame.get("cuda_normalized_sha256")
    require(valid_sha256(sdk_norm) and valid_sha256(cuda_norm),
            where + ": invalid normalized SHA-256")
    require(sdk_norm == cuda_norm, where + ": normalized CFHD SHA-256 differs")
    require(sdk_norm != ZERO_SHA256, where + ": normalized SHA-256 is all zero")
    sdk_bytes = frame.get("sdk_byte_length")
    cuda_bytes = frame.get("cuda_byte_length")
    require(is_int(sdk_bytes) and sdk_bytes > 0, where + ": invalid sdk_byte_length")
    require(is_int(cuda_bytes) and cuda_bytes == sdk_bytes, where + ": normalized pair byte lengths differ")
    pattern = frame.get("pattern")
    require(isinstance(pattern, str) and pattern, where + ": missing pattern name")

    bands = frame.get("bands")
    require(isinstance(bands, list) and len(bands) == 30, where + ": expected 30 bands")
    order = tuple((band.get("channel"), band.get("wavelet"), band.get("band"),
                   band.get("subband")) if isinstance(band, dict) else (None,) * 4
                  for band in bands)
    require(order == BAND_ORDER and all(is_int(v) for row in order for v in row),
            where + ": bands are not in the 3x10 canonical order")
    words = []
    for index, band in enumerate(bands):
        band_where = "%s.bands[%d]" % (where, index)
        for key in ("width", "height", "quant", "scale"):
            require(is_int(band.get(key)) and band[key] > 0, band_where + ": invalid " + key)
        sdk_word = band.get("sdk_coeff_fnv64")
        cuda_word = band.get("cuda_coeff_fnv64")
        require(valid_fnv64(sdk_word) and valid_fnv64(cuda_word),
                band_where + ": invalid coefficient FNV-64")
        require(sdk_word == cuda_word, band_where + ": coefficient FNV-64 differs")
        require(sdk_word != ZERO_FNV64, band_where + ": coefficient FNV-64 is all zero")
        sdk_payload = band.get("sdk_payload_sha256")
        cuda_payload = band.get("cuda_payload_sha256")
        require(valid_sha256(sdk_payload) and valid_sha256(cuda_payload),
                band_where + ": invalid payload SHA-256")
        require(sdk_payload == cuda_payload, band_where + ": payload SHA-256 differs")
        require(sdk_payload != ZERO_SHA256, band_where + ": payload SHA-256 is all zero")
        words.append(sdk_word)

    masks = frame.get("metadata_mask_ranges")
    require(isinstance(masks, list) and len(masks) == len(MASK_TAGS),
            where + ": expected %d metadata mask ranges" % len(MASK_TAGS))
    labels = []
    previous_end = 0
    for index, (mask, tag) in enumerate(zip(masks, MASK_TAGS)):
        mask_where = "%s.metadata_mask_ranges[%d]" % (where, index)
        require(isinstance(mask, dict), mask_where + ": expected object")
        require(mask.get("tag") == tag, mask_where + ": unexpected tag")
        offset = mask.get("offset")
        length = mask.get("length")
        require(is_int(offset) and offset >= previous_end and offset >= 8,
                mask_where + ": invalid offset")
        require(is_int(length) and length > 0, mask_where + ": invalid length")
        previous_end = offset + length
        require(previous_end <= sdk_bytes, mask_where + ": mask exceeds sample")
        labels.append("%s:%d:%d" % (tag, offset, length))

    return {
        "pattern": pattern,
        "input_sha256": input_sha,
        "sample_bytes": sdk_bytes,
        "normalized_sha256": sdk_norm,
        "fnv": tuple(words),
        "masks": tuple(labels),
    }


def check_fields(record, where, **values):
    for key, value in values.items():
        require(type(record.get(key)) is type(value) and record[key] == value,
                where + ": invalid " + key)


def sequence_expectations(document, width, height, frames, label):
    """Return (expected rows, excluded mismatch rows) for one complete run."""
    require(isinstance(document, dict), label + ": expected manifest object")
    check_fields(document, label, schema_version=1)
    runs = document.get("runs")
    require(isinstance(runs, list), label + ": runs must be an array")
    matching = [run for run in runs if isinstance(run, dict)
                and run.get("width") == width and run.get("height") == height]
    require(len(matching) == 1, label + ": expected exactly one matching run")
    run = matching[0]
    check_fields(run, label, width=width, height=height, requested_frames=frames,
                 matched_frames=frames, exported_frames=frames, status="complete", error="")
    all_frames = document.get("frames")
    require(isinstance(all_frames, list), label + ": frames must be an array")
    selected = [frame for frame in all_frames
                if isinstance(frame, dict)
                and frame.get("width") == width and frame.get("height") == height]
    require(len(selected) == frames, label + ": expected %d frames, got %d"
            % (frames, len(selected)))
    for index, frame in enumerate(selected):
        check_fields(frame, label, width=width, height=height, frame_index=index,
                     frame_order=index, pitch=width * 4, input_byte_length=width * height * 4)
    expected = [validate_frame(frame, "%s.frames[%d]" % (label, index))
                for index, frame in enumerate(selected)]
    excluded = []
    for frame in all_frames:
        if frame in selected:
            continue
        where = "%s.frame_index[%r]" % (label, frame.get("frame_index")
                                        if isinstance(frame, dict) else None)
        require(isinstance(frame, dict), label + ": malformed non-matching frame")
        require(frame.get("normalized_equal") is False,
                where + ": frame outside the complete run must not be counted as a pass")
        excluded.append(frame)
    return expected, excluded


def tier_a_expectations(document):
    """Tier A: 16 matched 1080p frames and one recorded 128x128 mismatch run."""
    profile = document.get("profile")
    require(isinstance(profile, dict) and profile.get("quality") == "filmscan3"
            and profile.get("quality_sdk_enum") == 6,
            "tier A: expected the filmscan3 profile")
    expected, excluded = sequence_expectations(document, 1920, 1080, 16, "tier A")
    runs = document.get("runs")
    mismatched = [run for run in runs if isinstance(run, dict)
                  and run.get("width") == 128 and run.get("height") == 128]
    require(len(runs) == 2 and len(mismatched) == 1, "tier A: expected one 128x128 run")
    run = mismatched[0]
    check_fields(run, "tier A mismatch", status="mismatch", width=128, height=128,
                 requested_frames=40, matched_frames=0, exported_frames=40)
    require(len(excluded) == 40, "tier A: expected 40 excluded 128x128 frames")
    for index, frame in enumerate(excluded):
        check_fields(frame, "tier A mismatch", width=128, height=128, frame_index=index,
                     frame_order=index)
        difference = frame.get("first_unmasked_difference")
        require(is_int(difference) and difference >= 0,
                "tier A: excluded frame %d has no recorded unmasked difference" % index)
    return expected, excluded


def tier_c_expectations(document):
    profile = document.get("profile")
    require(isinstance(profile, dict) and profile.get("quality") == "filmscan3"
            and profile.get("quality_sdk_enum") == 6,
            "tier C: expected the filmscan3 profile")
    expected, excluded = sequence_expectations(document, 1920, 1080, 120, "tier C")
    require(len(document["runs"]) == 1 and not excluded,
            "tier C: unexpected data outside the 120-frame run")
    return expected


def validate_corpus_pin(sample, entry, quality, suffix, width, height, frames):
    """Match one matrix sample to its complete run in the shared receipt."""
    where = "six-profile %s/%s" % (quality, suffix)

    def check_int(obj, field, expected):
        value = obj.get(field)
        require(is_int(value) and value == expected, where + ": invalid " + field)

    require(isinstance(sample, dict) and sample.get("status") == "complete",
            where + ": missing or incomplete matrix sample")
    check_int(sample, "matched_frames", frames)
    # The matrix records geometry and requested count only for the short runs.
    if suffix != "sequence-120f":
        check_int(sample, "width", width)
        check_int(sample, "height", height)
        check_int(sample, "requested_frames", frames)
    digest = sample.get("manifest_sha256")
    require(valid_sha256(digest) and digest != ZERO_SHA256, where + ": invalid matrix pin")
    require(isinstance(entry, dict) and entry.get("manifest_sha256") == digest,
            where + ": missing or inconsistent shared pin")

    # Five artifacts per frame. The shared count includes the manifest itself.
    check_int(sample, "artifact_files", 5 * frames)
    check_int(entry, "files", 5 * frames + 1)
    check_int(entry, "frame_count", frames)
    profile = entry.get("profile")
    require(isinstance(profile, dict) and profile.get("quality") == quality,
            where + ": inconsistent shared profile")
    check_int(profile, "quality_sdk_enum", QUALITY_ENUM[quality])
    runs = entry.get("runs")
    require(isinstance(runs, list) and len(runs) == 1 and isinstance(runs[0], dict),
            where + ": expected one shared run")
    run = runs[0]
    require(run.get("status") == "complete" and run.get("error") == "",
            where + ": incomplete shared run")
    check_int(run, "width", width)
    check_int(run, "height", height)
    for field in ("requested_frames", "matched_frames", "exported_frames"):
        check_int(run, field, frames)
    return digest


def six_profile_pins(matrix, shared):
    """Cross-check the six-profile corpus pins; return {quality: pins}."""
    profiles = matrix.get("profiles")
    require(isinstance(profiles, list) and len(profiles) == len(PROFILE_ORDER),
            "six-profile matrix: expected six profiles")
    require([p.get("quality") for p in profiles if isinstance(p, dict)] == list(PROFILE_ORDER),
            "six-profile matrix: profile order drifted")
    require(shared.get("status") == "PASS", "six-profile shared evidence: status is not PASS")
    require(is_int(shared.get("files_verified")) and shared["files_verified"] == 1760,
            "six-profile shared evidence: files_verified drifted")
    corpora_list = shared.get("corpora")
    require(isinstance(corpora_list, list), "six-profile shared evidence: missing corpora")
    corpora = {}
    for entry in corpora_list:
        require(isinstance(entry, dict) and isinstance(entry.get("corpus"), str),
                "six-profile shared evidence: malformed corpora entry")
        require(entry["corpus"] not in corpora, "six-profile shared evidence: duplicate corpus")
        corpora[entry["corpus"]] = entry
    require(len(corpora) == 6 * 3 + 2, "six-profile shared evidence: expected 20 corpora")

    pins = {}
    geometry = (("1080p", "1080p-16f", 1920, 1080, 16),
                ("4k", "3840x2160-1f", 3840, 2160, 1),
                ("8k", "7680x4320-1f", 7680, 4320, 1))
    for profile in profiles:
        quality = profile["quality"]
        require(is_int(profile.get("sdk_enum")) and profile["sdk_enum"] == QUALITY_ENUM[quality],
                "six-profile matrix: sdk_enum mismatch for " + quality)
        samples = profile.get("samples")
        require(isinstance(samples, dict), "six-profile matrix: missing samples for " + quality)
        profile_pins = {}
        for key, suffix, width, height, frames in geometry:
            profile_pins[suffix] = validate_corpus_pin(
                samples.get(key), corpora.get(quality + "/" + suffix),
                quality, suffix, width, height, frames)
        if quality in ("filmscan2", "filmscan3"):
            profile_pins["sequence-120f"] = validate_corpus_pin(
                profile.get("sequence_120"), corpora.get(quality + "/sequence-120f"),
                quality, "sequence-120f", 1920, 1080, 120)
        pins[quality] = profile_pins
    require(len({pin for group in pins.values() for pin in group.values()}) == len(corpora),
            "six-profile evidence: duplicate manifest across distinct corpora")
    return pins


def parse_frame_line(line):
    tokens = line.split(" ")
    require(tokens and tokens[0] == "frame", "probe: malformed frame line")
    values = {}
    for token in tokens[1:]:
        require("=" in token, "probe: malformed frame token")
        key, value = token.split("=", 1)
        require(key not in values, "probe: duplicate frame key " + key)
        values[key] = value
    require(set(values) == FRAME_KEYS, "probe: unexpected frame keys")
    require(re.fullmatch(r"[0-9]+", values["i"]) is not None, "probe: invalid frame index")
    require(values["status"] in ("full", "diagnostic_off", "absent"),
            "probe: invalid hash status")
    require(values["full"] in ("0", "1"), "probe: invalid full flag")
    require(valid_sha256(values["input_sha256"]), "probe: invalid input sha")
    require(valid_sha256(values["raw_sha256"]) and values["raw_sha256"] != ZERO_SHA256,
            "probe: invalid raw sha")
    require(valid_sha256(values["normalized_sha256"]), "probe: invalid normalized sha")
    require(re.fullmatch(r"[0-9]+", values["sample_bytes"]) is not None,
            "probe: invalid sample size")
    sample_bytes = int(values["sample_bytes"])
    require(sample_bytes > 0, "probe: empty packet")
    words = tuple(values["fnv"].split(","))
    require(len(words) == 30 and all(valid_fnv64(word) for word in words),
            "probe: expected 30 FNV-64 words")
    masks = tuple(values["masks"].split(",")) if values["masks"] else ()
    require(len(masks) == len(MASK_TAGS), "probe: expected %d mask ranges" % len(MASK_TAGS))
    parsed_masks = []
    previous_end = 8
    for mask, tag in zip(masks, MASK_TAGS):
        match = re.fullmatch(r"([A-Z_]+):([0-9]+):([0-9]+)", mask)
        require(match is not None and match.group(1) == tag, "probe: malformed mask range")
        offset, length = int(match.group(2)), int(match.group(3))
        require(offset >= previous_end and length > 0 and offset + length <= sample_bytes,
                "probe: invalid mask bounds")
        previous_end = offset + length
        parsed_masks.append("%s:%d:%d" % (tag, offset, length))
    return {
        "i": int(values["i"]),
        "pattern": values["pattern"],
        "status": values["status"],
        "full": values["full"] == "1",
        "sample_bytes": sample_bytes,
        "input_sha256": values["input_sha256"],
        "raw_sha256": values["raw_sha256"],
        "normalized_sha256": values["normalized_sha256"],
        "masks": tuple(parsed_masks),
        "fnv": words,
    }


def parse_sequence_line(line):
    tokens = line.split(" ")
    require(tokens and tokens[0] == "sequence", "probe: malformed sequence line")
    values = {}
    for token in tokens[1:]:
        require("=" in token, "probe: malformed sequence token")
        key, value = token.split("=", 1)
        require(key not in values, "probe: duplicate sequence key " + key)
        values[key] = value
    require(set(values) == {"status", "quality", "width", "height", "frames"},
            "probe: unexpected sequence keys")
    require(values["status"] == "ok", "probe: sequence status is not ok")
    return {"quality": values["quality"], "width": int(values["width"]),
            "height": int(values["height"]), "frames": int(values["frames"])}


def probe_command(arguments):
    require(PROBE is not None and Path(PROBE).is_file(), "probe executable is not configured")
    completed = subprocess.run([str(PROBE)] + [str(argument) for argument in arguments],
                               capture_output=True, text=True, timeout=PROBE_TIMEOUT)
    if completed.returncode != 0:
        first = (completed.stderr.strip().splitlines() or ["no diagnostic"])[0]
        raise ValueError("probe failed with exit %d: %s" % (completed.returncode, first))
    return completed.stdout


def probe_selftest():
    output = probe_command(["--self-test"])
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    require(len(lines) == 1, "selftest: expected one result line")
    match = re.fullmatch(r"selftest checks=([0-9]+) status=PASS", lines[0])
    require(match is not None, "selftest: result line is not PASS")
    checks = int(match.group(1))
    require(checks == 49, "selftest: unexpected check count")
    return checks


def probe_sequence(width, height, frames, quality):
    output = probe_command(["--sequence", width, height, frames, quality])
    rows = []
    sequence = None
    for raw in output.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("frame "):
            require(sequence is None, "probe: frame after the sequence trailer")
            rows.append(parse_frame_line(line))
        elif line.startswith("sequence "):
            require(sequence is None, "probe: duplicate sequence trailer")
            sequence = parse_sequence_line(line)
        else:
            raise ValueError("probe: unexpected line")
    require(sequence == {"quality": quality, "width": width, "height": height, "frames": frames},
            "probe: sequence trailer does not match the request")
    require(len(rows) == frames, "probe: expected %d rows, got %d" % (frames, len(rows)))
    require([row["i"] for row in rows] == list(range(frames)),
            "probe: frame indices are not contiguous")
    return rows


def probe_profiles(width, height, frames):
    output = probe_command(["--profiles", width, height, frames])
    current = None
    rows = {}
    trailers = {}
    for raw in output.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("profile "):
            require(line.startswith("profile quality="), "probe: malformed profile header")
            quality = line.split("=", 1)[1]
            require(quality in QUALITY_ENUM, "probe: unknown profile")
            require(quality not in rows, "probe: duplicate profile")
            require(len(rows) == PROFILE_ORDER.index(quality),
                    "probe: profiles are out of order")
            current = quality
            rows[quality] = []
        elif line.startswith("frame "):
            require(current is not None, "probe: frame before a profile header")
            require(current not in trailers, "probe: frame after the profile trailer")
            rows[current].append(parse_frame_line(line))
        elif line.startswith("sequence "):
            require(current is not None and current not in trailers,
                    "probe: unexpected sequence trailer")
            trailers[current] = parse_sequence_line(line)
        else:
            raise ValueError("probe: unexpected line")
    require(tuple(rows) == PROFILE_ORDER, "probe: expected all six profiles")
    for quality in PROFILE_ORDER:
        require(trailers.get(quality) == {"quality": quality, "width": width,
                                          "height": height, "frames": frames},
                "probe: profile trailer does not match the request for " + quality)
        require(len(rows[quality]) == frames,
                "probe: expected %d rows for %s" % (frames, quality))
        require([row["i"] for row in rows[quality]] == list(range(frames)),
                "probe: frame indices are not contiguous for " + quality)
    return rows


def check_profile_input(row, expected, label):
    # Each quality must encode the same picture before comparing packet digests.
    for key in ("pattern", "input_sha256", "masks"):
        require(row[key] == expected[key], label + ": unexpected " + key)


def compare_rows(rows, expected, label):
    require(len(rows) == len(expected),
            "%s: expected %d rows, got %d" % (label, len(expected), len(rows)))
    for index, (row, want) in enumerate(zip(rows, expected)):
        where = "%s frame %d" % (label, index)
        require(row["i"] == index, where + ": frame index mismatch")
        require(row["pattern"] == want["pattern"], where + ": pattern mismatch")
        require(row["status"] == "full" and row["full"] is True,
                where + ": writer did not declare Full hashing")
        require(row["sample_bytes"] == want["sample_bytes"], where + ": sample size mismatch")
        require(row["input_sha256"] == want["input_sha256"], where + ": input SHA-256 mismatch")
        require(row["normalized_sha256"] == want["normalized_sha256"],
                where + ": normalized CFHD SHA-256 mismatch")
        require(len(row["fnv"]) == 30, where + ": expected 30 FNV-64 words")
        require(all(word != ZERO_FNV64 for word in row["fnv"]),
                where + ": zero FNV-64 word in a Full hash")
        require(row["fnv"] == want["fnv"], where + ": 30-band FNV-64 mismatch")
        require(row["masks"] == want["masks"], where + ": metadata mask ranges differ")


def load_documents():
    return (json.loads(TIER_A_PATH.read_text(encoding="utf-8")),
            json.loads(TIER_C_PATH.read_text(encoding="utf-8")),
            json.loads(MATRIX_PATH.read_text(encoding="utf-8")),
            json.loads(SHARED_PATH.read_text(encoding="utf-8")))


class BitexactOracleGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tier_a, cls.tier_c, cls.matrix, cls.shared = load_documents()
        cls.tier_a_expected, cls.tier_a_excluded = tier_a_expectations(cls.tier_a)
        cls.tier_c_expected = tier_c_expectations(cls.tier_c)
        cls.pins = six_profile_pins(cls.matrix, cls.shared)
        cls.selftest_checks = probe_selftest()
        cls.tier_a_rows = probe_sequence(1920, 1080, 16, "filmscan3")
        cls.tier_c_rows = probe_sequence(1920, 1080, 120, "filmscan3")
        cls.profile_rows = probe_profiles(1920, 1080, 16)

    def test_committed_evidence_is_complete(self):
        self.assertEqual(len(self.tier_a_expected), 16)
        self.assertEqual(len(self.tier_a_excluded), 40)
        for frame in self.tier_a_excluded:
            self.assertIs(frame["normalized_equal"], False)
            self.assertIsNotNone(frame["first_unmasked_difference"])
        self.assertEqual(len(self.tier_c_expected), 120)
        self.assertEqual(len(self.pins), 6)
        self.assertEqual(sorted(self.pins), sorted(PROFILE_ORDER))
        for expected in self.tier_a_expected + self.tier_c_expected:
            self.assertEqual(len(expected["fnv"]), 30)
            self.assertNotIn(ZERO_FNV64, expected["fnv"])
            self.assertEqual(len(expected["masks"]), 4)

    def test_probe_selftest_full_hash_rule(self):
        self.assertEqual(self.selftest_checks, 49)

    def test_bad_arguments_are_refused_before_any_output(self):
        for mode, extra in (("--profiles", []), ("--sequence", ["low"])):
            for args in (["128x", "24", "1"], ["127", "24", "1"], ["128", "25", "1"],
                         ["128", "24", "0"], ["128", "24", "121"]):
                with self.subTest(mode=mode, args=args):
                    result = subprocess.run([str(PROBE), mode] + args + extra,
                                            capture_output=True, timeout=30)
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, b"")

    def test_packet_fields_must_be_valid_for_every_quality(self):
        line = probe_command(["--sequence", 128, 24, 1, "low"]).splitlines()[0]
        row = parse_frame_line(line)
        first, second = row["masks"][:2]
        for token, replacement in (
                ("raw_sha256=" + row["raw_sha256"], "raw_sha256=" + ZERO_SHA256),
                ("sample_bytes=%d" % row["sample_bytes"], "sample_bytes=0"),
                (first, "TAG_CLIP_GUID:8:0"),
                (first, "TAG_CLIP_GUID:0:16"),
                (second, "TAG_ENCODE_DATE:" + first.split(":")[1] + ":12"),
                (row["masks"][-1], "TAG_TIMECODE:%d:12" % row["sample_bytes"])):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                parse_frame_line(line.replace(token, replacement, 1))

    def test_each_quality_requires_the_same_input(self):
        expected = self.tier_a_expected[0]
        for quality in PROFILE_ORDER:
            row = self.profile_rows[quality][0]
            for key, value in (("pattern", "wrong"), ("input_sha256", ZERO_SHA256),
                               ("masks", row["masks"][:-1])):
                with self.subTest(quality=quality, key=key), self.assertRaises(ValueError):
                    check_profile_input(dict(row, **{key: value}), expected, quality)

    def test_tier_a_16f_matches_committed_manifest(self):
        compare_rows(self.tier_a_rows, self.tier_a_expected, "tier A")

    def test_tier_c_120f_matches_committed_manifest(self):
        compare_rows(self.tier_c_rows, self.tier_c_expected, "tier C")

    def test_six_profiles_are_full_and_distinct(self):
        self.assertEqual(tuple(self.profile_rows), PROFILE_ORDER)
        compare_rows(self.profile_rows["filmscan3"], self.tier_a_expected,
                     "six-profile filmscan3")
        collision_frames = 0
        for index in range(16):
            digests = set()
            for quality in PROFILE_ORDER:
                row = self.profile_rows[quality][index]
                check_profile_input(row, self.tier_a_expected[index], quality)
                self.assertTrue(row["status"] == "full" and row["full"],
                                "%s frame %d is not Full" % (quality, index))
                self.assertNotIn(ZERO_FNV64, row["fnv"])
                self.assertNotEqual(row["normalized_sha256"], ZERO_SHA256)
                digests.add(row["normalized_sha256"])
            # The fully normalized CFHD SHA-256 must distinguish all six profiles.
            self.assertEqual(len(digests), 6, "frame %d profile packets collapsed" % index)
            fs2 = self.profile_rows["filmscan2"][index]["fnv"]
            fs3 = self.profile_rows["filmscan3"][index]["fnv"]
            if (fs2 == fs3
                    and self.profile_rows["filmscan2"][index]["normalized_sha256"]
                    != self.profile_rows["filmscan3"][index]["normalized_sha256"]):
                collision_frames += 1
        # The 30-band FNV-64 alone can coincide for two profiles; the normalized
        # packet SHA is what separates them, so both halves of the gate matter.
        self.assertGreater(collision_frames, 0)

    def test_comparator_rejects_mutated_probe_rows(self):
        rows = copy.deepcopy(self.tier_a_rows[:1])
        expected = copy.deepcopy(self.tier_a_expected[:1])
        compare_rows(rows, expected, "mutant")
        mutations = (
            ("status", "absent"),
            ("status", "diagnostic_off"),
            ("full", False),
            ("normalized_sha256", "0" * 64),
            ("input_sha256", "1" * 64),
            ("sample_bytes", rows[0]["sample_bytes"] + 1),
            ("pattern", rows[0]["pattern"] + "X"),
            ("masks", tuple(["TAG_CLIP_GUID:113:16"] + list(rows[0]["masks"][1:]))),
        )
        for key, value in mutations:
            mutated = copy.deepcopy(rows)
            mutated[0][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                compare_rows(mutated, expected, "mutant")
        mutated = copy.deepcopy(rows)
        words = list(mutated[0]["fnv"])
        words[29] = "%016x" % (int(words[29], 16) ^ 1)
        mutated[0]["fnv"] = tuple(words)
        with self.assertRaises(ValueError):
            compare_rows(mutated, expected, "mutant")
        mutated = copy.deepcopy(rows)
        words = list(mutated[0]["fnv"])
        words[0] = ZERO_FNV64
        mutated[0]["fnv"] = tuple(words)
        with self.assertRaises(ValueError):
            compare_rows(mutated, expected, "mutant")
        with self.assertRaises(ValueError):
            compare_rows([], expected, "truncated")
        duplicated = copy.deepcopy(rows) + copy.deepcopy(rows)
        with self.subTest(duplicate=True), self.assertRaises(ValueError):
            compare_rows(duplicated, expected + expected, "duplicate")

    def test_manifest_validator_rejects_mutated_tier_a(self):
        cases = []
        for mutate in (
                lambda d: d["frames"][-1]["bands"][0].__setitem__(
                    "sdk_coeff_fnv64", ZERO_FNV64),
                lambda d: d["frames"][-1]["bands"][0].__setitem__(
                    "cuda_coeff_fnv64", "0" * 15 + "1"),
                lambda d: d["frames"][-1]["bands"].pop(),
                lambda d: d["frames"][-1].__setitem__("normalized_equal", False),
                lambda d: d["frames"][-1].__setitem__(
                    "sdk_normalized_sha256", "0" * 64),
                lambda d: d["frames"][-1].__setitem__(
                    "cuda_normalized_sha256", "f" * 64),
                lambda d: d["frames"][-1]["metadata_mask_ranges"].pop(),
                lambda d: d["frames"][-1]["bands"][0].__setitem__(
                    "sdk_payload_sha256", "0" * 64),
                lambda d: d["runs"][1].__setitem__("matched_frames", 15),
                lambda d: d["runs"][1].__setitem__("error", "failed"),
                lambda d: d["runs"][0].__setitem__("requested_frames", 0),
                lambda d: d["runs"].append(d["runs"][0]),
                lambda d: d["frames"].__setitem__(1, d["frames"][0]),
                lambda d: d["frames"][0].__setitem__("width", 333),
                lambda d: d["frames"][0].__setitem__("first_unmasked_difference", False),
                lambda d: d["frames"][0].__setitem__("normalized_equal", True),
        ):
            document = copy.deepcopy(self.tier_a)
            mutate(document)
            cases.append(document)
        for index, document in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(ValueError):
                tier_a_expectations(document)

    def test_manifest_validator_rejects_mutated_tier_c(self):
        for mutate in (
                lambda d: d["frames"].pop(),
                lambda d: d["frames"][-1].__setitem__("frame_index", 0),
                lambda d: d["frames"][0].__setitem__("frame_index", False),
                lambda d: d["frames"][0]["bands"][0].__setitem__("channel", False),
                lambda d: d["frames"][0].__setitem__("pitch", 1),
                lambda d: d["runs"][0].__setitem__("status", "mismatch"),
                lambda d: d["profile"].__setitem__("quality", "filmscan2"),
                lambda d: d["frames"][5]["bands"][7].__setitem__(
                    "cuda_coeff_fnv64", "0" * 16),
        ):
            document = copy.deepcopy(self.tier_c)
            mutate(document)
            with self.assertRaises(ValueError):
                tier_c_expectations(document)

    def test_six_profile_rows_require_consistent_evidence(self):
        for quality, key, suffix in (("low", "1080p", "1080p-16f"),
                                     ("high", "4k", "3840x2160-1f"),
                                     ("filmscan2", "sequence_120", "sequence-120f"),
                                     ("filmscan3", "sequence_120", "sequence-120f")):
            corpus = quality + "/" + suffix
            matrix, shared = copy.deepcopy((self.matrix, self.shared))
            profile = next(p for p in matrix["profiles"] if p["quality"] == quality)
            sample = (profile[key] if key == "sequence_120" else profile["samples"][key])
            entry = next(row for row in shared["corpora"] if row["corpus"] == corpus)
            run = entry["runs"][0]
            for obj, field, value in (
                    (sample, "artifact_files", 0),
                    (entry, "files", 0),
                    (entry, "frame_count", 0),
                    (entry["profile"], "quality", "wrong"),
                    (entry["profile"], "quality_sdk_enum", 0),
                    (entry, "runs", []),
                    (run, "status", "mismatch"),
                    (run, "width", 128),
                    (run, "matched_frames", 0),
                    (run, "exported_frames", 0),
                    (run, "error", "incomplete"),
                    (sample, "matched_frames", float(sample["matched_frames"]))):
                with self.subTest(corpus=corpus, field=field):
                    original = obj[field]
                    obj[field] = value
                    try:
                        with self.assertRaises(ValueError):
                            six_profile_pins(matrix, shared)
                    finally:
                        obj[field] = original
            with self.subTest(corpus=corpus, field="both pins"):
                sample["manifest_sha256"] = entry["manifest_sha256"] = ZERO_SHA256
                with self.assertRaises(ValueError):
                    six_profile_pins(matrix, shared)

    def test_six_profile_evidence_rejects_mutated_pins(self):
        matrix, shared = copy.deepcopy((self.matrix, self.shared))
        copied = matrix["profiles"][1]["samples"]["1080p"]["manifest_sha256"]
        matrix["profiles"][0]["samples"]["1080p"]["manifest_sha256"] = copied
        entry = next(c for c in shared["corpora"] if c["corpus"] == "low/1080p-16f")
        entry["manifest_sha256"] = copied
        with self.assertRaisesRegex(ValueError, "duplicate manifest"):
            six_profile_pins(matrix, shared)
        mutations = (
            lambda m, s: s["corpora"][0].__setitem__("manifest_sha256", "0" * 64),
            lambda m, s: m["profiles"][3]["samples"]["1080p"].__setitem__(
                "manifest_sha256", "1" * 64),
            lambda m, s: m["profiles"].pop(),
            lambda m, s: m["profiles"][1].__setitem__("sdk_enum", 9),
            lambda m, s: m["profiles"][4]["samples"]["1080p"].__setitem__(
                "matched_frames", 15),
            lambda m, s: s["corpora"].pop(),
            lambda m, s: s.__setitem__("status", "FAIL"),
            lambda m, s: m["profiles"][5]["sequence_120"].__setitem__(
                "manifest_sha256", "2" * 64),
        )
        for index, mutate in enumerate(mutations):
            matrix = copy.deepcopy(self.matrix)
            shared = copy.deepcopy(self.shared)
            mutate(matrix, shared)
            with self.subTest(case=index), self.assertRaises(ValueError):
                six_profile_pins(matrix, shared)


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != '--probe':
        raise SystemExit('expected --probe executable')
    PROBE = Path(sys.argv[2]).resolve()
    unittest.main(argv=[sys.argv[0]])
