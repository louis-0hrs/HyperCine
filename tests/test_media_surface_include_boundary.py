#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Issue #34, slice S4: the surface/ownership seam stays SDK-free.

The internal surface types live in src/core/media_surface.{h,cpp} and must not
appear in public headers or pull a CUDA/Metal/Vulkan/Direct3D/FFmpeg header
into any public header or into the seam itself. The existing public_header_c /
public_header_cpp CTests only compile hypercine.h; this contract scans every
header under include/hypercine/ and the seam sources by include directive, with
planted-match controls so the scanner cannot silently pass.

No SDK, no GPU and no corpus are involved.
"""
import re
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_HEADERS = ROOT / "include" / "hypercine"
SEAM_HEADER = ROOT / "src" / "core" / "media_surface.h"
SEAM_SOURCE = ROOT / "src" / "core" / "media_surface.cpp"
SEAM_DOC = ROOT / "docs" / "architecture" / "MEDIA_SURFACE_OWNERSHIP.md"

FORBIDDEN_INCLUDES = (
    "cuda", "cuda_runtime", "cudart", "vulkan", "Metal", "metal",
    "d3d11", "d3d12", "dxgi", "windows.h", "libav", "libsw", "va/va.h",
    "amf", "VideoToolbox", "OpenCL", "CL/cl", "oneapi", "sycl",
)

# Issue #16 S1: the CUDA-facing decoder headers and their legacy research
# compatibility includes are carried forward from Phase 3A-F. They are the only
# public headers allowed to name a CUDA include; every other SDK token stays
# forbidden in them, and every other header under include/hypercine must stay
# fully SDK-free.
DECODER_CUDA_HEADERS = {
    "decode_color_cuda.h", "decode_entropy_cuda.h", "decoder_cuda.h",
    "research/decode_gpu_index.h", "research/decode_phase2a.h",
    "research/decode_phase2b.h", "research/decode_phase2c.h",
    "research/decode_phase2d.h", "research/decode_phase2e.h",
}
ALLOWED_CUDA_INCLUDES = {
    "cuda_runtime.h", "cuda_runtime_api.h",
    "hypercine/decode_color_cuda.h", "hypercine/decode_entropy_cuda.h",
    "hypercine/decode_inverse_cuda.h",
}

PUBLIC_SEAM_IDENTIFIERS = (
    "SurfaceHandle", "FrameSurfaceDescriptor", "DeviceIdentity",
    "SurfaceAccessDomain", "SurfaceHandoffPlan", "PlanSurfaceHandoff",
)


def strip_comments(text):
    """Remove C/C++ comments while preserving newlines and line structure."""
    result = []
    i = 0
    n = len(text)
    while i < n:
        if text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            if j < 0:
                break
            chunk = text[i:j + 2]
            result.append("\n" * chunk.count("\n"))
            i = j + 2
        else:
            result.append(text[i])
            i += 1
    return "".join(result)


INCLUDE_RE = re.compile(r'^\s*#\s*include\s*[<"]([^>"]+)[>"]', re.M)


def forbidden_includes(text):
    hits = []
    stripped = strip_comments(text)
    for match in INCLUDE_RE.finditer(stripped):
        target = match.group(1)
        lowered = target.lower()
        for token in FORBIDDEN_INCLUDES:
            if token.lower() in lowered:
                hits.append(target)
                break
    return hits


class MediaSurfaceIncludeBoundaryTests(unittest.TestCase):
    def test_public_headers_include_no_sdk_header(self):
        headers = sorted(PUBLIC_HEADERS.rglob("*.h"))
        self.assertTrue(headers, "no public headers found")
        self.assertIn(PUBLIC_HEADERS / "vulkan_frontend.h", headers)
        for relative in sorted(DECODER_CUDA_HEADERS):
            self.assertTrue((PUBLIC_HEADERS / relative).is_file(), relative)
        for header in headers:
            relative = header.relative_to(PUBLIC_HEADERS).as_posix()
            with self.subTest(header=relative):
                text = header.read_text(encoding="utf-8")
                hits = forbidden_includes(text)
                if relative in DECODER_CUDA_HEADERS:
                    hits = [hit for hit in hits if hit not in ALLOWED_CUDA_INCLUDES]
                self.assertEqual(hits, [],
                                 f"{header.relative_to(ROOT)} includes an SDK header")

    def test_seam_sources_are_internal_and_sdk_free(self):
        self.assertTrue(SEAM_HEADER.is_file(), "src/core/media_surface.h missing")
        self.assertTrue(SEAM_SOURCE.is_file(), "src/core/media_surface.cpp missing")
        self.assertFalse((PUBLIC_HEADERS / "media_surface.h").exists(),
                         "surface seam must stay internal, not in include/hypercine")
        for source in (SEAM_HEADER, SEAM_SOURCE):
            with self.subTest(source=source.name):
                text = source.read_text(encoding="utf-8")
                self.assertEqual(forbidden_includes(text), [],
                                 f"{source.relative_to(ROOT)} includes an SDK header")
        self.assertIn('#include "encoder_session_config.h"',
                      SEAM_HEADER.read_text(encoding="utf-8"))
        self.assertIn('#include "media_surface.h"',
                      SEAM_SOURCE.read_text(encoding="utf-8"))

    def test_public_headers_do_not_expose_surface_seam_types(self):
        for header in sorted(PUBLIC_HEADERS.rglob("*.h")):
            text = strip_comments(header.read_text(encoding="utf-8"))
            for identifier in PUBLIC_SEAM_IDENTIFIERS:
                with self.subTest(header=header.name, identifier=identifier):
                    self.assertNotIn(identifier, text)

    def test_model_header_keeps_sdk_include_only_in_prose(self):
        text = (PUBLIC_HEADERS / "vulkan_frontend.h").read_text(encoding="utf-8")
        # The model header mentions <vulkan/vulkan.h> in a comment only; the
        # scanner must ignore that comment and accept the real include list.
        self.assertIn("vulkan/vulkan.h", text)
        self.assertEqual(forbidden_includes(text), [])

    def test_scanner_detects_planted_include_and_ignores_comments(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad = root / "bad.h"
            bad.write_text('#include <cuda_runtime.h>\n#include "vulkan/vulkan.h"\n',
                           encoding="utf-8")
            self.assertEqual(len(forbidden_includes(bad.read_text(encoding="utf-8"))), 2)
            for line in ('#include <d3d12.h>\n', '#include "Metal/Metal.h"\n',
                         '#include <libavcodec/avcodec.h>\n'):
                with self.subTest(line=line.strip()):
                    bad.write_text(line, encoding="utf-8")
                    self.assertEqual(len(forbidden_includes(bad.read_text(encoding="utf-8"))), 1)
            comment_only = root / "comment.h"
            comment_only.write_text(
                "// #include <cuda.h>\n/* #include <vulkan/vulkan.h> */\n#include <cstdint>\n",
                encoding="utf-8")
            self.assertEqual(forbidden_includes(comment_only.read_text(encoding="utf-8")), [])

    def test_planted_sdk_header_in_a_scratch_public_tree_is_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            scratch = Path(tmp) / "include" / "hypercine"
            scratch.mkdir(parents=True)
            for header in PUBLIC_HEADERS.glob("*.h"):
                if header.name in DECODER_CUDA_HEADERS:
                    continue
                shutil.copy2(header, scratch / header.name)
            # The copied tree must scan clean first, so a later hit is real.
            for header in scratch.glob("*.h"):
                self.assertEqual(forbidden_includes(header.read_text(encoding="utf-8")), [])
            planted = scratch / "planted.h"
            planted.write_text("#pragma once\n#include <cuda.h>\n", encoding="utf-8")
            hits = forbidden_includes(planted.read_text(encoding="utf-8"))
            self.assertEqual(hits, ["cuda.h"])

    def test_surface_document_states_handoff_names(self):
        self.assertTrue(SEAM_DOC.is_file(), "MEDIA_SURFACE_OWNERSHIP.md missing")
        text = SEAM_DOC.read_text(encoding="utf-8")
        for expected in ("ZeroCopySameDevice", "DirectHostAccess", "ExplicitStagingCopy",
                         "Refused", "host-to-device-staging", "device-to-host-staging",
                         "device-to-device-staging", "unconfirmed-device-staging",
                         "access-domain-staging", "SurfaceAccessDomain",
                         "ValidSurfaceAccessDomain", "CompatibleSurfaceAccessDomains",
                         "SurfaceHandle"):
            with self.subTest(expected=expected):
                self.assertIn(expected, text)


if __name__ == "__main__":
    unittest.main()
