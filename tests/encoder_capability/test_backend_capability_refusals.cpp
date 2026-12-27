// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #34, slice S2.3. Negative axes and no silent replacement: the refusal
// rows of the capability matrix run through SelectBackend with counted test
// factories, and every axis keeps its own typed reason:
//   - 4096x2024 stays a legal, budgeted shape refused only for the missing CPU
//     attempt record, with no downscale or substitute frontend;
//   - 7680x4320 stays outside the qualified dimension envelope;
//   - 4096x4096 stays inside the envelope and fails on the pixel budget;
//   - a present Vulkan device has no qualified session and borrows no factory;
//   - native YUV422p10 input on a present Metal/CUDA device is
//     ValidButNotImplemented even when allow_cpu_scalar_fallback is true, and
//     never reaches the geometry validator.
//
// This is not a second admission or selection implementation: rows come from
// the S2.1 fixture, rules stay in src/core/encoder_capability.cpp and
// src/core/encoder_backend_selection.cpp. No GPU is probed or executed.
#include "backend_capability_matrix_rows.h"

#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>

#ifndef HYPERCINE_CAPABILITY_MATRIX_DOC
#error "HYPERCINE_CAPABILITY_MATRIX_DOC must name the capability matrix document"
#endif

using namespace hypercine::standalone;
using namespace hypercine::standalone::capability_matrix_test;
using namespace hypercine::standalone::detail;

namespace {
struct Calls {
    unsigned scalar = 0;
    unsigned metal = 0;
    unsigned cuda = 0;
};
Calls calls;
unsigned refusals = 0;

void ResetCalls() { calls = Calls{}; }

std::shared_ptr<Frontend> CountScalar(FilmScan3Geometry geometry, WaveletIsa isa) {
    ++calls.scalar;
    return CpuFrontend(geometry, isa);
}

struct FakeMetal final : Frontend {
    FilmScan3Geometry geometry;
    explicit FakeMetal(FilmScan3Geometry g) : geometry(g) {}
    FilmScan3Geometry Geometry() const noexcept override { return geometry; }
    FrontendBackend Backend() const noexcept override { return FrontendBackend::Metal; }
    Planes Convert(const uint8_t*, std::size_t, int, int, std::size_t) override {
        throw std::logic_error("fake Metal must never execute");
    }
    WaveletLevel Forward(const Plane&, int) override {
        throw std::logic_error("fake Metal must never execute");
    }
    std::string DeviceName() const override { return "fake Metal contract only"; }
};

struct FakeCuda final : Frontend {
    FilmScan3Geometry geometry;
    explicit FakeCuda(FilmScan3Geometry g) : geometry(g) {}
    FilmScan3Geometry Geometry() const noexcept override { return geometry; }
    FrontendBackend Backend() const noexcept override { return FrontendBackend::Cuda; }
    Planes Convert(const uint8_t*, std::size_t, int, int, std::size_t) override {
        throw std::logic_error("fake CUDA must never execute");
    }
    WaveletLevel Forward(const Plane&, int) override {
        throw std::logic_error("fake CUDA must never execute");
    }
    std::string DeviceName() const override { return "fake CUDA contract only"; }
};

std::shared_ptr<Frontend> CountMetal(FilmScan3Geometry geometry) {
    ++calls.metal;
    return std::make_shared<FakeMetal>(geometry);
}

std::shared_ptr<Frontend> CountCuda(FilmScan3Geometry geometry) {
    ++calls.cuda;
    return std::make_shared<FakeCuda>(geometry);
}

const char* BackendName(SessionBackend backend) {
    switch (backend) {
    case SessionBackend::CpuScalar: return "cpu";
    case SessionBackend::CpuSimd: return "cpu-simd";
    case SessionBackend::Metal: return "metal";
    case SessionBackend::Cuda: return "cuda";
    case SessionBackend::Vulkan: return "vulkan";
    }
    return "unknown";
}

MatrixRow Row(const Document& document, const std::string& identity) {
    for (const auto& row : document.matrix)
        if (row.Identity() == identity) return row;
    throw std::runtime_error("matrix document is missing the required row: " + identity);
}

// A refusal is typed twice: the selection result carries the declared primary
// and reaches no factory, and constructing an EncoderSession throws the same
// status, reason and effective backend. A fallback to CPU or a downscale would
// turn the effective backend, the fallback field or a factory counter non-empty.
void RequireRefusal(const EncoderSessionConfig& config, const EncoderDevice& device,
                    CapabilityReason reason, SessionBackend backend, const std::string& at) {
    ResetCalls();
    const auto result = SelectBackend(config, device, BackendFactories{CountScalar, CountMetal, CountCuda});
    Require(!result && !result.frontend && result.status == BackendSelectionStatus::CapabilityRefused,
            at + " did not return a typed CapabilityRefused without a frontend");
    Require(result.requested.primary == reason && result.effective.primary == reason,
            at + " changed the declared primary reason to " +
                CapabilityReasonName(result.effective.primary));
    Require(!result.requested.allocation_permitted && !result.effective.allocation_permitted,
            at + " permitted allocation on a refusal");
    Require(result.fallback == ScalarFallbackReason::None,
            at + " used a scalar fallback on a refusal");
    Require(result.effective.effective_backend == backend,
            at + " silently replaced the requested backend with " +
                BackendName(result.effective.effective_backend));
    Require(calls.scalar == 0 && calls.metal == 0 && calls.cuda == 0,
            at + " refusal reached a frontend factory");
    bool threw = false;
    try {
        EncoderSession session(config, device);
    } catch (const BackendSelectionError& error) {
        threw = error.status() == BackendSelectionStatus::CapabilityRefused &&
                error.reason() == reason &&
                error.capability().primary == reason &&
                error.capability().effective_backend == backend;
    }
    Require(threw, at + " session did not preserve the typed refusal");
    ++refusals;
    std::cout << "REFUSAL " << at << " primary=" << CapabilityReasonName(reason)
              << " backend=" << BackendName(backend) << " calls=0\n";
}

void CheckGeometryAxis(const Document& document) {
    const auto row = Row(document, "cpu cpu 4096x2024 bgra8 filmscan3");
    const auto reason = CapabilityReason::BackendNotQualifiedForGeometry;
    Require(row.verdict == "REFUSED" && row.primary == CapabilityReasonName(reason),
            "4096x2024 must stay a declared BackendNotQualifiedForGeometry refusal");
    const auto config = Session(row);
    const auto device = Device(row.device, row.line);
    const auto query = CheckSessionSourceCapability(config, device);
    Require(query.primary == reason && !query.allocation_permitted,
            "4096x2024 lost its geometry qualification refusal");
    Require(query.geometry_validator_invoked && query.geometry_validator_passed &&
                query.pixel_budget_ok && !query.evidence_record,
            "4096x2024 must stay a legal, budgeted shape without a CPU attempt record");
    Require(!query.outside_qualified_dimension_envelope &&
                query.reasons.backend_not_qualified_for_geometry &&
                !query.reasons.memory_budget_exceeded &&
                !query.reasons.format_mathematically_invalid &&
                !query.reasons.valid_but_not_implemented &&
                !query.reasons.backend_not_present,
            "4096x2024 refusal must come from the missing CPU attempt record alone");
    Require(query.requested_backend_present && !query.fell_back_to_cpu_scalar &&
                query.effective_backend == SessionBackend::CpuScalar,
            "4096x2024 must stay on the present CPU backend without substitution");
    RequireRefusal(config, device, reason, SessionBackend::CpuScalar, row.Identity());
}

void CheckEnvelopeAxis(const Document& document) {
    const auto row = Row(document, "cpu cpu 7680x4320 bgra8 filmscan3");
    const auto reason = CapabilityReason::BackendNotQualifiedForGeometry;
    Require(row.verdict == "REFUSED" && row.primary == CapabilityReasonName(reason),
            "7680x4320 must stay a declared BackendNotQualifiedForGeometry refusal");
    const auto config = Session(row);
    const auto device = Device(row.device, row.line);
    const auto query = CheckSessionSourceCapability(config, device);
    Require(query.primary == reason && !query.allocation_permitted,
            "7680x4320 lost its envelope refusal");
    Require(query.outside_qualified_dimension_envelope && query.reasons.backend_not_qualified_for_geometry &&
                !query.reasons.format_mathematically_invalid && !query.evidence_record,
            "7680x4320 must keep the envelope axis independent of its wavelet shape");
    Require(!query.pixel_budget_ok && query.reasons.memory_budget_exceeded &&
                query.geometry_validator_invoked && !query.geometry_validator_passed,
            "7680x4320 must still fail closed on the geometry validator budget");
    RequireRefusal(config, device, reason, SessionBackend::CpuScalar, row.Identity());
}

void CheckBudgetAxis(const Document& document) {
    const auto row = Row(document, "cpu cpu 4096x4096 bgra8 filmscan3");
    const auto reason = CapabilityReason::MemoryBudgetExceeded;
    Require(row.verdict == "REFUSED" && row.primary == CapabilityReasonName(reason),
            "4096x4096 must stay a declared MemoryBudgetExceeded refusal");
    const auto config = Session(row);
    const auto device = Device(row.device, row.line);
    const auto query = CheckSessionSourceCapability(config, device);
    Require(query.primary == reason && !query.allocation_permitted,
            "4096x4096 lost its pixel budget refusal");
    Require(!query.pixel_budget_ok && query.reasons.memory_budget_exceeded &&
                !query.outside_qualified_dimension_envelope &&
                !query.reasons.backend_not_qualified_for_geometry && !query.evidence_record,
            "4096x4096 must be refused by the pixel budget, not by the geometry envelope");
    Require(query.geometry_validator_invoked && !query.geometry_validator_passed &&
                !query.reasons.format_mathematically_invalid,
            "4096x4096 must stay a legal shape whose validator hit the budget");
    RequireRefusal(config, device, reason, SessionBackend::CpuScalar, row.Identity());
}

void CheckVulkanAxis(const Document& document) {
    const auto row = Row(document, "all vulkan 1920x1080 bgra8 filmscan3");
    const auto reason = CapabilityReason::BackendNotQualifiedForGeometry;
    Require(row.verdict == "REFUSED" && row.primary == CapabilityReasonName(reason),
            "Vulkan must stay a declared BackendNotQualifiedForGeometry refusal");
    const auto config = Session(row);
    const auto device = Device(row.device, row.line);
    const auto query = CheckSessionSourceCapability(config, device);
    Require(query.primary == reason && !query.allocation_permitted,
            "present Vulkan lost its qualification refusal");
    Require(query.requested_backend_present && !query.reasons.backend_not_present &&
                query.effective_backend == SessionBackend::Vulkan &&
                query.reasons.backend_not_qualified_for_geometry &&
                !query.reasons.valid_but_not_implemented &&
                !query.reasons.format_mathematically_invalid &&
                !query.reasons.memory_budget_exceeded,
            "Vulkan must be refused as present-but-unqualified, not as absent or unimplemented");
    Require(query.geometry_validator_invoked && query.geometry_validator_passed,
            "Vulkan refusal must not be a geometry-shape rejection");
    // BackendFactories exposes only scalar, Metal and CUDA factories: a Vulkan
    // request must not borrow any of them.
    RequireRefusal(config, device, reason, SessionBackend::Vulkan, row.Identity());
}

void CheckNativeGpuAxis(const Document& document, const std::string& identity,
                        SessionBackend backend) {
    const auto row = Row(document, identity);
    const auto reason = CapabilityReason::ValidButNotImplemented;
    Require(row.verdict == "REFUSED" && row.primary == CapabilityReasonName(reason),
            identity + " must stay a declared ValidButNotImplemented refusal");
    const auto config = Session(row);
    const auto device = Device(row.device, row.line);

    const auto query = CheckSessionSourceCapability(config, device);
    Require(query.primary == reason && !query.allocation_permitted,
            identity + " lost its native planes refusal");
    Require(!query.geometry_validator_invoked && !query.geometry_validator_passed &&
                query.requested_backend_present && !query.fell_back_to_cpu_scalar &&
                query.effective_backend == backend && query.reasons.valid_but_not_implemented &&
                !query.reasons.backend_not_qualified_for_geometry &&
                !query.reasons.memory_budget_exceeded &&
                !query.reasons.format_mathematically_invalid &&
                !query.reasons.backend_not_present,
            identity + " must refuse before the geometry validator and keep the present GPU backend");
    RequireRefusal(config, device, reason, backend, identity);

    // The explicit fallback flag is a presence policy. With the requested GPU
    // present it must not turn the missing planes domain into a CPU session.
    auto permitted = config;
    permitted.allow_cpu_scalar_fallback = true;
    const auto fallback_query = CheckSessionSourceCapability(permitted, device);
    Require(fallback_query.primary == reason && !fallback_query.allocation_permitted &&
                fallback_query.requested_backend_present &&
                !fallback_query.fell_back_to_cpu_scalar &&
                fallback_query.effective_backend == backend &&
                !fallback_query.geometry_validator_invoked &&
                fallback_query.reasons.valid_but_not_implemented,
            identity + " with allow_cpu_scalar_fallback=true left its present GPU backend");
    ResetCalls();
    const auto selected = SelectBackend(permitted, device,
                                        BackendFactories{CountScalar, CountMetal, CountCuda});
    Require(!selected && !selected.frontend &&
                selected.status == BackendSelectionStatus::CapabilityRefused &&
                selected.requested.primary == reason && selected.effective.primary == reason &&
                selected.effective.effective_backend == backend &&
                !selected.effective.allocation_permitted &&
                selected.fallback == ScalarFallbackReason::None &&
                calls.scalar == 0 && calls.metal == 0 && calls.cuda == 0,
            identity + " with allow_cpu_scalar_fallback=true became a CPU fallback or selection");
    bool threw = false;
    try {
        EncoderSession session(permitted, device);
    } catch (const BackendSelectionError& error) {
        threw = error.status() == BackendSelectionStatus::CapabilityRefused &&
                error.reason() == reason &&
                error.capability().effective_backend == backend &&
                !error.capability().geometry_validator_invoked;
    }
    Require(threw, identity + " with allow_cpu_scalar_fallback=true did not throw the typed refusal");
    ++refusals;
    std::cout << "REFUSAL " << identity << " allow_cpu_scalar_fallback=true primary="
              << CapabilityReasonName(reason) << " backend=" << BackendName(backend)
              << " fallback=none calls=0\n";
}

// Positive control: the same native configuration on the CPU scalar backend is
// admitted and reaches exactly one scalar factory, so a zero call count on the
// GPU refusals above is not a blanket refusal of the test harness.
void CheckNativeCpuControl(const Document& document) {
    const auto row = Row(document, "cpu cpu 1920x1080 yuv422p10 filmscan3");
    Require(row.verdict == "ADMITTED" &&
                row.primary == CapabilityReasonName(CapabilityReason::ExperimentallySupported),
            "cpu cpu 1920x1080 yuv422p10 filmscan3 must stay an admitted control row");
    const auto config = Session(row);
    const auto device = Device(row.device, row.line);
    const auto query = CheckSessionSourceCapability(config, device);
    Require(query.primary == CapabilityReason::ExperimentallySupported &&
                query.allocation_permitted && query.geometry_validator_invoked &&
                query.geometry_validator_passed && query.evidence_record,
            "CPU native control row was not admitted by the query");
    ResetCalls();
    const auto result = SelectBackend(config, device,
                                      BackendFactories{CountScalar, CountMetal, CountCuda});
    Require(result.status == BackendSelectionStatus::Selected && result && result.frontend &&
                result.effective.primary == CapabilityReason::ExperimentallySupported &&
                result.effective.effective_backend == SessionBackend::CpuScalar &&
                result.fallback == ScalarFallbackReason::None &&
                calls.scalar == 1 && calls.metal == 0 && calls.cuda == 0 &&
                result.frontend->Backend() == FrontendBackend::Cpu &&
                result.frontend->Isa() == WaveletIsa::Scalar,
            "CPU native control row did not reach exactly one scalar factory");
    std::cout << "CONTROL " << row.Identity() << " SELECTED backend=cpu factory=scalar calls=1\n";
}
}

int main() {
    try {
        const auto document = Parse(Read(HYPERCINE_CAPABILITY_MATRIX_DOC));
        Require(document.matrix.size() == 15,
                "the capability matrix must declare all 15 rows");

        CheckGeometryAxis(document);
        CheckEnvelopeAxis(document);
        CheckBudgetAxis(document);
        CheckVulkanAxis(document);
        CheckNativeGpuAxis(document, "metal metal 1920x1080 yuv422p10 filmscan3",
                           SessionBackend::Metal);
        CheckNativeGpuAxis(document, "all cuda 1920x1080 yuv422p10 filmscan3",
                           SessionBackend::Cuda);
        CheckNativeCpuControl(document);

        Require(refusals == 8,
                "six matrix refusals plus two fallback-flag cases must stay refused");
        std::cout << "CAPABILITY-REFUSALS rows=6 fallback_cases=2 control=1 factories=0\n";
        std::cout << "CAPABILITY-REFUSALS PASS\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "CAPABILITY-REFUSALS FAIL: " << error.what() << '\n';
        return 1;
    }
}
