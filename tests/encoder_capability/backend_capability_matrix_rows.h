// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #34, slices S1/S2.1. Test-only fixture shared by the capability
// matrix tests: it parses the two machine-readable blocks of
// docs/architecture/BACKEND_CAPABILITY_MATRIX.md and builds the session
// request each row declares. It is not a second admission implementation:
// the parsed row only names a config, and the library answers it.
#pragma once

#include "../../src/core/encoder_backend_selection.h"
#include "../../src/core/encoder_session_config.h"

#include <cstdint>
#include <cstring>
#include <fstream>
#include <limits>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace hypercine { namespace standalone { namespace capability_matrix_test {

inline void Require(bool ok, const std::string& message) {
    if (!ok) throw std::runtime_error(message);
}

inline std::string Trim(const std::string& text) {
    const auto first = text.find_first_not_of(" \t\r");
    if (first == std::string::npos) return {};
    const auto last = text.find_last_not_of(" \t\r");
    return text.substr(first, last - first + 1);
}

inline std::vector<std::string> Split(const std::string& text) {
    std::vector<std::string> tokens;
    std::istringstream stream(text);
    std::string token;
    while (stream >> token) tokens.push_back(token);
    return tokens;
}

struct MatrixRow {
    std::size_t line = 0;
    std::string device, backend, geometry, format, quality, verdict, primary;
    std::string Identity() const {
        return device + " " + backend + " " + geometry + " " + format + " " + quality;
    }
};

struct SourceDomainRow {
    std::size_t line = 0;
    std::string format, presence;
};

struct Document {
    std::vector<MatrixRow> matrix;
    std::vector<SourceDomainRow> sources;
};

struct Geometry {
    std::int64_t width = 0, height = 0;
};

inline Geometry Extent(const std::string& text, std::size_t line);

inline Document Parse(const std::string& text) {
    enum class Block { None, Matrix, Sources };
    Document doc;
    Block block = Block::None;
    std::size_t line_number = 0;
    std::istringstream stream(text);
    std::string raw;
    while (std::getline(stream, raw)) {
        ++line_number;
        const auto line = Trim(raw);
        if (line.rfind("```", 0) == 0) {
            const auto name = Trim(line.substr(3));
            if (block != Block::None) {
                Require(name.empty(), "matrix document line " + std::to_string(line_number) +
                                          ": unterminated block");
                block = Block::None;
            } else if (name == "capability-matrix") {
                block = Block::Matrix;
            } else if (name == "source-domains") {
                block = Block::Sources;
            }
            continue;
        }
        if (block == Block::None || line.empty() || line[0] == '#') continue;
        const auto tokens = Split(line);
        const auto at = "matrix document line " + std::to_string(line_number) + ": ";
        if (block == Block::Matrix) {
            Require(tokens.size() == 7, at + "a capability row has seven columns");
            // The parser rejects a partial extent here as well as in Session:
            // a document may not declare 1920x1080junk as a smaller valid row.
            (void)Extent(tokens[2], line_number);
            doc.matrix.push_back({line_number, tokens[0], tokens[1], tokens[2],
                                  tokens[3], tokens[4], tokens[5], tokens[6]});
        } else {
            Require(tokens.size() == 2, at + "a source-domain row has two columns");
            doc.sources.push_back({line_number, tokens[0], tokens[1]});
        }
    }
    Require(block == Block::None, "matrix document has an unterminated code block");
    Require(!doc.matrix.empty(), "matrix document declares no capability rows");
    Require(!doc.sources.empty(), "matrix document declares no source domains");

    // #653: a row is identified by its request columns. A duplicate would let
    // one declaration contradict the other and let a test pick either by
    // iteration order, so the document is rejected instead. Source domains are
    // likewise unique, and every known domain must still have its row: deleting
    // a DOMAIN row must shrink the document's claim only by failing.
    std::set<std::string> matrix_identities;
    for (const auto& row : doc.matrix) {
        Require(matrix_identities.insert(row.Identity()).second,
                "matrix document line " + std::to_string(row.line) +
                    ": duplicate capability row '" + row.Identity() + "'");
    }
    std::set<std::string> source_formats;
    for (const auto& row : doc.sources) {
        Require(source_formats.insert(row.format).second,
                "matrix document line " + std::to_string(row.line) +
                    ": duplicate source-domain row '" + row.format + "'");
    }
    const char* const kRequiredSourceDomains[] = {"bgra8", "yuy2", "rgb48",
                                                   "yuv422p10", "rgba4444"};
    for (const auto* required : kRequiredSourceDomains) {
        Require(source_formats.count(required) != 0,
                std::string("matrix document has no source-domain row for '") + required + "'");
    }
    return doc;
}

inline std::string Read(const char* path) {
    std::ifstream stream(path, std::ios::binary);
    Require(stream.good(), std::string("cannot open the capability matrix: ") + path);
    std::ostringstream text;
    text << stream.rdbuf();
    return text.str();
}

inline SessionBackend Backend(const std::string& name, std::size_t line) {
    const auto at = "matrix document line " + std::to_string(line) + ": ";
    if (name == "cpu") return SessionBackend::CpuScalar;
    if (name == "metal") return SessionBackend::Metal;
    if (name == "cuda") return SessionBackend::Cuda;
    if (name == "vulkan") return SessionBackend::Vulkan;
    throw std::runtime_error(at + "unknown session backend '" + name + "'");
}

inline SourcePixelFormat Format(const std::string& name, std::size_t line) {
    const auto at = "matrix document line " + std::to_string(line) + ": ";
    if (name == "bgra8") return SourcePixelFormat::Bgra8;
    if (name == "yuv422p10") return SourcePixelFormat::Yuv422p10Native;
    throw std::runtime_error(at + "unknown source format '" + name + "'");
}

// Every source domain the session contract knows, including the two it has no
// storage entry for: those are a format-level refusal, not an absent row.
inline SourcePixelFormat SourceDomainFormat(const std::string& name, std::size_t line) {
    const auto at = "matrix document line " + std::to_string(line) + ": ";
    if (name == "bgra8") return SourcePixelFormat::Bgra8;
    if (name == "yuy2") return SourcePixelFormat::Yuy2;
    if (name == "rgb48") return SourcePixelFormat::Rgb48;
    if (name == "yuv422p10") return SourcePixelFormat::Yuv422p10Native;
    throw std::runtime_error(at + "unknown source domain '" + name + "'");
}

inline hypercine::EncodingQuality Quality(const std::string& name, std::size_t line) {
    for (int value = 1; value <= 6; ++value) {
        const auto quality = static_cast<hypercine::EncodingQuality>(value);
        if (hypercine::IsValidEncodingQuality(quality) &&
            name == hypercine::EncodingQualityName(quality))
            return quality;
    }
    throw std::runtime_error("matrix document line " + std::to_string(line) +
                             ": unknown quality profile '" + name + "'");
}

// One device profile per declared row. "all" is a host on which every requested
// backend is present with nonzero device limits; "metal" is a CPU host with a
// Metal device and no CUDA/Vulkan card; "cpu" is a CPU-only host. The matrix is
// about the admission contract, not about which machine it ran on.
inline EncoderDevice Device(const std::string& name, std::size_t line) {
    EncoderDevice device;
    if (name == "cpu") return device;
    if (name == "metal") {
        device.metal_available = true;
        device.metal_max_buffer_length_bytes = 1ull << 30;
        device.metal_recommended_working_set_bytes = 4ull << 30;
        return device;
    }
    Require(name == "all", "matrix document line " + std::to_string(line) +
                               ": unknown device profile '" + name + "'");
    device.cpu_scalar_available = true;
    device.metal_available = true;
    device.cuda_available = true;
    device.vulkan_available = true;
    device.metal_max_buffer_length_bytes = 1ull << 30;
    device.metal_recommended_working_set_bytes = 4ull << 30;
    device.cuda_total_global_memory_bytes = 8ull << 30;
    return device;
}

inline std::int64_t ExtentCoordinate(const std::string& text, const std::string& original,
                                     std::size_t line) {
    const auto at = "matrix document line " + std::to_string(line) + ": ";
    Require(!text.empty(), at + "geometry '" + original + "' is not WxH");
    // #653: a decimal extent is canonical: no leading zeroes, the literal "0"
    // stays valid. "01920x1080" parsed to the same session request as
    // "1920x1080" while the raw token kept a distinct row identity, so a
    // document could repeat a numeric request without the duplicate-row check
    // seeing it.
    Require(text.size() == 1 || text[0] != '0',
            at + "geometry '" + original + "' is not canonical WxH");
    std::int64_t value = 0;
    for (const char c : text) {
        // stoll() would accept '1080junk' as 1080; every character of both
        // extents must be a decimal digit. The task names 1920x1080junk as the
        // concrete partial extent that must not become a smaller valid row.
        Require(c >= '0' && c <= '9', at + "geometry '" + original + "' is not WxH");
        const int digit = c - '0';
        Require(value <= (std::numeric_limits<std::int64_t>::max() - digit) / 10,
                at + "geometry '" + original + "' overflows");
        value = value * 10 + digit;
    }
    return value;
}

inline Geometry Extent(const std::string& text, std::size_t line) {
    const auto at = "matrix document line " + std::to_string(line) + ": ";
    const auto separator = text.find('x');
    Require(separator != std::string::npos, at + "geometry '" + text + "' has no 'x'");
    Require(text.find('x', separator + 1) == std::string::npos,
            at + "geometry '" + text + "' has more than one 'x'");
    return {ExtentCoordinate(text.substr(0, separator), text, line),
            ExtentCoordinate(text.substr(separator + 1), text, line)};
}

// Both source domains are bound exactly the way the session expects them, so a
// refusal below is a capability refusal and never a short buffer or a half-bound
// layout: BGRA carries byte stride and byte extent, native planes carry sample
// strides. The binding keeps the row a statement about admission.
inline EncoderSessionConfig Session(const MatrixRow& row) {
    const auto extent = Extent(row.geometry, row.line);
    const auto format = Format(row.format, row.line);
    EncoderSessionConfig config;
    config.codec = CodecFamily::FilmScan3;
    config.quality = Quality(row.quality, row.line);
    config.pixel_format = format;
    config.width = extent.width;
    config.height = extent.height;
    config.frame_rate = {30, 1};
    config.gop = GopMode::IntraGop1;
    config.progressive = true;
    config.backend = Backend(row.backend, row.line);
    config.diagnostic = DiagnosticMode::CoefficientFnv64;
    if (format == SourcePixelFormat::Yuv422p10Native) {
        config.native_planes.luma_stride_samples = extent.width;
        config.native_planes.chroma_stride_samples = extent.width / 2;
    } else {
        config.input_stride_bytes = static_cast<std::uint64_t>(extent.width) * 4u;
        config.input_bytes = config.input_stride_bytes * static_cast<std::uint64_t>(extent.height);
    }
    return config;
}

inline EncoderCapabilityResult CheckDomain(const std::string& name, SourcePixelFormat format,
                                            EncoderDevice device) {
    const bool native = format == SourcePixelFormat::Yuv422p10Native;
    EncoderSessionConfig config;
    config.codec = CodecFamily::FilmScan3;
    config.quality = hypercine::EncodingQuality::FilmScan3;
    config.pixel_format = format;
    config.width = 128;
    config.height = 24;
    config.frame_rate = {30, 1};
    config.backend = SessionBackend::CpuScalar;
    config.diagnostic = DiagnosticMode::CoefficientFnv64;
    if (native) {
        config.native_planes.luma_stride_samples = 128;
        config.native_planes.chroma_stride_samples = 64;
    } else {
        config.input_stride_bytes = 512;
        config.input_bytes = 512 * 24;
    }
    const auto result = native ? CheckNativePlaneCapability(config, device)
                               : CheckEncoderCapability(config, device);
    Require(!result.reference_qualified && result.reasons.reference_missing,
            "source domain " + name + " must not claim an original-SDK reference");
    return result;
}

inline std::string Text(const char* value) {
    return value ? value : "";
}

inline bool SameFlags(const CapabilityFlags& a, const CapabilityFlags& b) {
    return a.format_mathematically_invalid == b.format_mathematically_invalid &&
           a.valid_but_not_implemented == b.valid_but_not_implemented &&
           a.backend_not_present == b.backend_not_present &&
           a.backend_not_qualified_for_geometry == b.backend_not_qualified_for_geometry &&
           a.memory_budget_exceeded == b.memory_budget_exceeded &&
           a.reference_missing == b.reference_missing &&
           a.experimentally_supported == b.experimentally_supported &&
           a.profile_not_qualified_for_backend == b.profile_not_qualified_for_backend;
}

// The format-aware query must answer exactly what the matching domain entry
// answers. Comparing the whole observable result means a later axis cannot drift
// in the dispatcher while the declared primary still matches.
inline void RequireSameAnswer(const EncoderCapabilityResult& answer,
                              const EncoderCapabilityResult& domain,
                              const std::string& at) {
    Require(answer.primary == domain.primary && Text(answer.detail) == Text(domain.detail),
            at + " format-aware query primary/detail differ from the domain entry");
    Require(SameFlags(answer.reasons, domain.reasons),
            at + " format-aware query flags differ from the domain entry");
    Require(Text(answer.evidence_note) == Text(domain.evidence_note) &&
                Text(answer.profile_note) == Text(domain.profile_note),
            at + " format-aware query notes differ from the domain entry");
    Require(answer.allocation_permitted == domain.allocation_permitted &&
                answer.geometry_validator_passed == domain.geometry_validator_passed &&
                answer.geometry_validator_invoked == domain.geometry_validator_invoked &&
                answer.pixel_budget_ok == domain.pixel_budget_ok &&
                answer.outside_qualified_dimension_envelope ==
                    domain.outside_qualified_dimension_envelope &&
                answer.evidence_record == domain.evidence_record &&
                answer.reference_qualified == domain.reference_qualified &&
                answer.requested_backend_present == domain.requested_backend_present &&
                answer.fell_back_to_cpu_scalar == domain.fell_back_to_cpu_scalar &&
                answer.effective_backend == domain.effective_backend &&
                answer.profile_admitted == domain.profile_admitted,
            at + " format-aware query state differs from the domain entry");
}

// The three refusals the issue treats as safety-critical. They are required
// here so that removing a row from the document is a failure, not a smaller
// claim.
inline constexpr const char* const kRequiredRefusals[] = {
    "cpu cpu 4096x2024 bgra8 filmscan3",
    "cpu cpu 7680x4320 bgra8 filmscan3",
    "metal metal 1920x1080 yuv422p10 filmscan3",
};

inline bool Covers(const MatrixRow& row, const std::string& required) {
    return row.Identity() == required && row.verdict == "REFUSED";
}

}}}

