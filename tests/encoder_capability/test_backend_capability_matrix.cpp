// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #34, slice S1. The backend capability matrix is executable
// documentation: this program reads the rows declared in
// docs/architecture/BACKEND_CAPABILITY_MATRIX.md and runs every one of them
// through the real session query. A row the matrix declares as admitted has to
// be admitted, and a row it declares as refused has to come back with exactly
// the declared primary reason and no allocation permit. When the document and
// the code disagree the test fails -- it does not repair either side.
//
// It is not a second admission implementation: the geometry, budget, profile
// and evidence axes stay in src/core/encoder_capability.cpp, which this test
// links. It therefore cannot certify a rule the library does not enforce.
//
// The refusals the issue names as safety-critical are additionally required
// rows in this file: 4096x2024 stays unqualified, 8K stays outside the
// envelope, and native YUV422p10 input is CPU-only. Deleting one of those rows
// from the document fails this test instead of quietly shrinking the claim.
// RGBA4444/alpha cannot become a matrix row at all: the parser only accepts a
// source format the session contract actually has, and the source-domain block
// below is required to name it as absent.
#include "../../src/core/encoder_session_config.h"

#include <cstdint>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

#ifndef HYPERCINE_CAPABILITY_MATRIX_DOC
#error "HYPERCINE_CAPABILITY_MATRIX_DOC must name the capability matrix document"
#endif

using namespace hypercine::standalone;

namespace {

void Require(bool ok, const std::string& message) {
    if (!ok) throw std::runtime_error(message);
}

std::string Trim(const std::string& text) {
    const auto first = text.find_first_not_of(" \t\r");
    if (first == std::string::npos) return {};
    const auto last = text.find_last_not_of(" \t\r");
    return text.substr(first, last - first + 1);
}

std::vector<std::string> Split(const std::string& text) {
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

Document Parse(const std::string& text) {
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
    return doc;
}

std::string Read(const char* path) {
    std::ifstream stream(path, std::ios::binary);
    Require(stream.good(), std::string("cannot open the capability matrix: ") + path);
    std::ostringstream text;
    text << stream.rdbuf();
    return text.str();
}

SessionBackend Backend(const std::string& name, std::size_t line) {
    const auto at = "matrix document line " + std::to_string(line) + ": ";
    if (name == "cpu") return SessionBackend::CpuScalar;
    if (name == "metal") return SessionBackend::Metal;
    if (name == "cuda") return SessionBackend::Cuda;
    if (name == "vulkan") return SessionBackend::Vulkan;
    throw std::runtime_error(at + "unknown session backend '" + name + "'");
}

SourcePixelFormat Format(const std::string& name, std::size_t line) {
    const auto at = "matrix document line " + std::to_string(line) + ": ";
    if (name == "bgra8") return SourcePixelFormat::Bgra8;
    if (name == "yuv422p10") return SourcePixelFormat::Yuv422p10Native;
    throw std::runtime_error(at + "unknown source format '" + name + "'");
}

// Every source domain the session contract knows, including the two it has no
// storage entry for: those are a format-level refusal, not an absent row.
SourcePixelFormat SourceDomainFormat(const std::string& name, std::size_t line) {
    const auto at = "matrix document line " + std::to_string(line) + ": ";
    if (name == "bgra8") return SourcePixelFormat::Bgra8;
    if (name == "yuy2") return SourcePixelFormat::Yuy2;
    if (name == "rgb48") return SourcePixelFormat::Rgb48;
    if (name == "yuv422p10") return SourcePixelFormat::Yuv422p10Native;
    throw std::runtime_error(at + "unknown source domain '" + name + "'");
}

hypercine::EncodingQuality Quality(const std::string& name, std::size_t line) {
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
EncoderDevice Device(const std::string& name, std::size_t line) {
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

struct Geometry {
    std::int64_t width = 0, height = 0;
};

Geometry Extent(const std::string& text, std::size_t line) {
    const auto at = "matrix document line " + std::to_string(line) + ": ";
    const auto separator = text.find('x');
    Require(separator != std::string::npos, at + "geometry '" + text + "' has no 'x'");
    try {
        return {std::stoll(text.substr(0, separator)), std::stoll(text.substr(separator + 1))};
    } catch (const std::exception&) {
        throw std::runtime_error(at + "geometry '" + text + "' is not WxH");
    }
}

// Both source domains are bound exactly the way the session expects them, so a
// refusal below is a capability refusal and never a short buffer or a half-bound
// layout: BGRA carries byte stride and byte extent, native planes carry sample
// strides. The binding keeps the row a statement about admission.
EncoderSessionConfig Session(const MatrixRow& row) {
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

EncoderCapabilityResult Check(const MatrixRow& row) {
    const auto config = Session(row);
    const auto device = Device(row.device, row.line);
    return config.pixel_format == SourcePixelFormat::Yuv422p10Native
               ? CheckNativePlaneCapability(config, device)
               : CheckEncoderCapability(config, device);
}

EncoderCapabilityResult CheckDomain(const std::string& name, SourcePixelFormat format,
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

// The three refusals the issue treats as safety-critical. They are required
// here so that removing a row from the document is a failure, not a smaller
// claim.
const char* const kRequiredRefusals[] = {
    "cpu cpu 4096x2024 bgra8 filmscan3",
    "cpu cpu 7680x4320 bgra8 filmscan3",
    "metal metal 1920x1080 yuv422p10 filmscan3",
};

bool Covers(const MatrixRow& row, const std::string& required) {
    return row.Identity() == required && row.verdict == "REFUSED";
}

} // namespace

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
            const auto result = Check(row);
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
