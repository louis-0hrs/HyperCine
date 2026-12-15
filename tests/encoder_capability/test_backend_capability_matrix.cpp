// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #34, slices S1 and S2.1. The backend capability matrix is executable
// documentation: this program reads the rows declared in
// docs/architecture/BACKEND_CAPABILITY_MATRIX.md and runs every one of them
// through the format-aware session query. A row the matrix declares as admitted
// has to be admitted, and a row it declares as refused has to come back with
// exactly the declared primary reason and no allocation permit. When the document
// and the code disagree the test fails -- it does not repair either side.
//
// It is not a second admission implementation: the geometry, budget, profile
// and evidence axes stay in src/core/encoder_capability.cpp, which this test
// links. It therefore cannot certify a rule the library does not enforce.
//
// S2.1 binds each row to the one format-aware query
// CheckSessionSourceCapability, checks that its answer equals the matching
// domain entry's answer, and requires the two domain entries to refuse the
// other domain's configuration. The fixture parser and row builders live in
// backend_capability_matrix_rows.h.
//
// The refusals the issue names as safety-critical are additionally required
// rows in this file: 4096x2024 stays unqualified, 8K stays outside the
// envelope, and native YUV422p10 input is CPU-only. Deleting one of those rows
// from the document fails this test instead of quietly shrinking the claim.
// RGBA4444/alpha cannot become a matrix row at all: the parser only accepts a
// source format the session contract actually has, and the source-domain block
// below is required to name it as absent.
#include "backend_capability_matrix_rows.h"

#include <iostream>
#include <string>

#ifndef HYPERCINE_CAPABILITY_MATRIX_DOC
#error "HYPERCINE_CAPABILITY_MATRIX_DOC must name the capability matrix document"
#endif

using namespace hypercine::standalone;
using namespace hypercine::standalone::capability_matrix_test;

int main() {
    try {
        const auto document = Parse(Read(HYPERCINE_CAPABILITY_MATRIX_DOC));

        // The source-domain block may not invent a format this revision cannot
        // express. RGBA4444/alpha is the concrete case the issue names: there
        // is no such source domain, so it may only appear as an absent row.
        Require(static_cast<int>(SourcePixelFormat::Bgra8) == 1 &&
                    static_cast<int>(SourcePixelFormat::Yuy2) == 2 &&
                    static_cast<int>(SourcePixelFormat::Rgb48) == 3 &&
                    static_cast<int>(SourcePixelFormat::Yuv422p10Native) == 4,
                "the source pixel format values are pinned by this test");
        const char* const kKnownDomains[] = {"bgra8", "yuy2", "rgb48", "yuv422p10"};
        bool rgba4444 = false;
        for (const auto& row : document.sources) {
            const auto at = "matrix document line " + std::to_string(row.line) + ": ";
            Require(row.presence == "present" || row.presence == "absent",
                    at + "source domain '" + row.format + "' has an unknown presence");
            if (row.format == "rgba4444") {
                Require(row.presence == "absent", at + "RGBA4444/alpha is not a source domain");
                rgba4444 = true;
                continue;
            }
            bool known = false;
            for (const auto* name : kKnownDomains) known = known || row.format == name;
            Require(known, at + "source domain '" + row.format + "' is not a session source format");
            const auto format = SourceDomainFormat(row.format, row.line);
            const auto result = CheckDomain(row.format, format, EncoderDevice{});
            const auto primary = CapabilityReasonName(result.primary);
            if (row.presence == "present") {
                Require(result.primary == CapabilityReason::ExperimentallySupported &&
                            result.allocation_permitted && result.evidence_record,
                        at + "declared present source domain " + row.format +
                            " is refused as " + primary);
                std::cout << "SOURCE-DOMAIN " << row.format << " present admitted\n";
            } else {
                Require(result.primary == CapabilityReason::ValidButNotImplemented &&
                            !result.allocation_permitted,
                        at + "declared absent source domain " + row.format +
                            " is admitted; primary=" + primary);
                std::cout << "SOURCE-DOMAIN " << row.format << " absent refused primary="
                          << primary << '\n';
            }
        }
        Require(rgba4444, "the document must state that RGBA4444/alpha is absent");

        std::size_t admitted = 0, refused = 0;
        for (const auto& row : document.matrix) {
            const auto at = "matrix document line " + std::to_string(row.line) + ": ";
            Require(row.verdict == "ADMITTED" || row.verdict == "REFUSED",
                    at + "verdict '" + row.verdict + "' is not ADMITTED or REFUSED");
            const auto config = Session(row);
            const auto device = Device(row.device, row.line);
            const auto result = detail::CheckSessionSourceCapability(config, device);
            const bool native = config.pixel_format == SourcePixelFormat::Yuv422p10Native;
            const auto domain = native ? CheckNativePlaneCapability(config, device)
                                       : CheckEncoderCapability(config, device);
            const auto primary = CapabilityReasonName(result.primary);
            Require(primary == row.primary, at + row.Identity() + " declares primary " +
                                                row.primary + " but the session answers " + primary);
            Require(!result.reference_qualified && result.reasons.reference_missing,
                    at + row.Identity() + " must not claim an original-SDK reference");
            const bool is_admitted = row.verdict == "ADMITTED";
            Require(result.allocation_permitted == is_admitted,
                    at + row.Identity() + " declares " + row.verdict +
                        " but allocation_permitted is " + (result.allocation_permitted ? "true" : "false"));
            if (is_admitted) {
                ++admitted;
                Require(result.primary == CapabilityReason::ExperimentallySupported &&
                            result.evidence_record,
                        at + row.Identity() + " is declared admitted without an evidence record");
                Require(result.effective_backend == Backend(row.backend, row.line),
                        at + row.Identity() + " was admitted on another backend");
            } else {
                ++refused;
            }
            RequireSameAnswer(result, domain, at + row.Identity());
            // A configuration in the other storage domain must be refused by
            // the entry it does not belong to; neither entry substitutes
            // reinterpretation for a typed refusal.
            if (native) {
                const auto cross = CheckEncoderCapability(config, device);
                Require(cross.primary == CapabilityReason::ValidButNotImplemented &&
                            !cross.allocation_permitted,
                        at + row.Identity() +
                            " native planes were answered by the interleaved entry");
            } else {
                const auto cross = CheckNativePlaneCapability(config, device);
                Require(cross.primary == CapabilityReason::FormatMathematicallyInvalid &&
                            !cross.allocation_permitted,
                        at + row.Identity() +
                            " interleaved storage was answered by the native entry");
            }
            std::cout << "MATRIX " << row.Identity() << " " << row.verdict
                      << " primary=" << primary << '\n';
        }

        for (const auto* required : kRequiredRefusals) {
            bool declared = false;
            for (const auto& row : document.matrix) declared = declared || Covers(row, required);
            Require(declared, std::string("the document no longer declares the required refusal '") +
                                  required + "'");
        }

        std::cout << "CAPABILITY-MATRIX rows=" << document.matrix.size()
                  << " admitted=" << admitted << " refused=" << refused
                  << " source_domains=" << document.sources.size() << '\n';
        std::cout << "CAPABILITY-MATRIX PASS\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "CAPABILITY-MATRIX FAIL: " << error.what() << '\n';
        return 1;
    }
}
