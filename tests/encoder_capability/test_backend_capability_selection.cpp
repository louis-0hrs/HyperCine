// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #34, slice S2.2. Runs every row of the backend capability matrix
// through the internal SelectBackend entry point with counted test factories:
// the CPU factory is real and the Metal/CUDA factories return identity-bearing
// fakes that never execute a kernel. An ADMITTED row must be Selected, must
// reach exactly its own matching factory once and no other factory, and must
// keep the declared backend. A REFUSED row must return CapabilityRefused with
// the declared primary reason, must reach no factory at all, and must make the
// EncoderSession constructor throw the same typed BackendSelectionError.
//
// This is not a second admission or selection implementation: the matrix is
// parsed by the S2.1 fixture, and the rules remain in
// src/core/encoder_backend_selection.cpp. No GPU is probed or executed; the
// EncoderDevice values come from the row's declared device profile. Default
// factories are never entered for an ADMITTED GPU row.
#include "backend_capability_matrix_rows.h"

#include <iostream>
#include <memory>
#include <string>

#ifndef HYPERCINE_CAPABILITY_MATRIX_DOC
#error "HYPERCINE_CAPABILITY_MATRIX_DOC must name the capability matrix document"
#endif

using namespace hypercine::standalone;
using namespace hypercine::standalone::capability_matrix_test;
using namespace hypercine::standalone::detail;

namespace {
unsigned scalar_calls = 0;
unsigned metal_calls = 0;
unsigned cuda_calls = 0;

void ResetCalls() {
    scalar_calls = metal_calls = cuda_calls = 0;
}

std::shared_ptr<Frontend> CountScalar(FilmScan3Geometry geometry, WaveletIsa isa) {
    ++scalar_calls;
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
    ++metal_calls;
    return std::make_shared<FakeMetal>(geometry);
}

std::shared_ptr<Frontend> CountCuda(FilmScan3Geometry geometry) {
    ++cuda_calls;
    return std::make_shared<FakeCuda>(geometry);
}

CapabilityReason Reason(const std::string& name, std::size_t line) {
    for (int value = 1; value <= 8; ++value) {
        const auto reason = static_cast<CapabilityReason>(value);
        if (name == CapabilityReasonName(reason)) return reason;
    }
    throw std::runtime_error("matrix document line " + std::to_string(line) +
                             ": unknown capability reason '" + name + "'");
}

FrontendBackend ExpectedFrontend(SessionBackend backend, std::size_t line) {
    if (backend == SessionBackend::CpuScalar) return FrontendBackend::Cpu;
    if (backend == SessionBackend::Metal) return FrontendBackend::Metal;
    if (backend == SessionBackend::Cuda) return FrontendBackend::Cuda;
    throw std::runtime_error("matrix document line " + std::to_string(line) +
                             ": admitted row has no expected frontend");
}

const char* FactoryName(SessionBackend backend) {
    return backend == SessionBackend::CpuScalar ? "scalar"
        : (backend == SessionBackend::Metal ? "metal" : "cuda");
}
}

int main() {
    try {
        const auto document = Parse(Read(HYPERCINE_CAPABILITY_MATRIX_DOC));
        Require(document.matrix.size() == 15,
                "the capability matrix must declare all 15 rows");

        std::size_t admitted = 0, refused = 0;
        for (const auto& row : document.matrix) {
            const auto at = "matrix document line " + std::to_string(row.line) + ": ";
            Require(row.verdict == "ADMITTED" || row.verdict == "REFUSED",
                    at + "verdict '" + row.verdict + "' is not ADMITTED or REFUSED");
            const auto config = Session(row);
            const auto device = Device(row.device, row.line);
            const auto declared = Reason(row.primary, row.line);
            const auto declared_backend = Backend(row.backend, row.line);
            const bool is_admitted = row.verdict == "ADMITTED";

            // The reported reason is the declared primary, not an arbitrary
            // capability refusal translated by a second table.
            const auto name = CapabilityReasonName(declared);
            Require(name == row.primary,
                    at + row.Identity() + " declared reason '" + row.primary +
                        "' does not round-trip as '" + name + "'");

            BackendFactories factories{CountScalar, CountMetal, CountCuda};
            ResetCalls();
            const auto result = SelectBackend(config, device, factories);

            if (is_admitted) {
                ++admitted;
                Require(result.status == BackendSelectionStatus::Selected &&
                            static_cast<bool>(result) && result.frontend,
                        at + row.Identity() + " is declared ADMITTED but was not Selected");
                Require(result.requested.primary == declared &&
                            result.effective.primary == declared,
                        at + row.Identity() + " selected a different primary reason");
                Require(result.effective.effective_backend == declared_backend,
                        at + row.Identity() + " was admitted on another backend");
                Require(result.fallback == ScalarFallbackReason::None,
                        at + row.Identity() + " admitted row unexpectedly used fallback");
                Require(scalar_calls + metal_calls + cuda_calls == 1,
                        at + row.Identity() + " did not call exactly one factory");
                Require(scalar_calls == (declared_backend == SessionBackend::CpuScalar ? 1u : 0u) &&
                            metal_calls == (declared_backend == SessionBackend::Metal ? 1u : 0u) &&
                            cuda_calls == (declared_backend == SessionBackend::Cuda ? 1u : 0u),
                        at + row.Identity() + " called a factory other than the declared backend");
                Require(result.frontend->Backend() == ExpectedFrontend(declared_backend, row.line),
                        at + row.Identity() + " factory returned the wrong frontend identity");
                Require(result.frontend->Isa() ==
                            (declared_backend == SessionBackend::CpuScalar ? WaveletIsa::Scalar
                                                                           : WaveletIsa::Auto),
                        at + row.Identity() + " factory returned the wrong wavelet ISA");
                std::cout << "SELECTION " << row.Identity() << " ADMITTED backend="
                          << row.backend << " factory=" << FactoryName(declared_backend)
                          << " calls=1\n";
            } else {
                ++refused;
                Require(!result && !result.frontend &&
                            result.status == BackendSelectionStatus::CapabilityRefused,
                        at + row.Identity() + " refused row did not return typed CapabilityRefused");
                Require(result.requested.primary == declared &&
                            result.effective.primary == declared,
                        at + row.Identity() + " refusal changed the declared primary reason");
                Require(!result.effective.allocation_permitted,
                        at + row.Identity() + " refusal still permitted allocation");
                Require(result.fallback == ScalarFallbackReason::None,
                        at + row.Identity() + " refusal fell back to another backend");
                Require(scalar_calls == 0 && metal_calls == 0 && cuda_calls == 0,
                        at + row.Identity() + " refusal reached a factory");
                bool threw = false;
                try {
                    EncoderSession session(config, device);
                } catch (const BackendSelectionError& error) {
                    threw = error.status() == BackendSelectionStatus::CapabilityRefused &&
                            error.reason() == declared &&
                            error.capability().primary == declared;
                }
                Require(threw, at + row.Identity() +
                                   " session did not preserve the typed refusal");
                std::cout << "SELECTION " << row.Identity() << " REFUSED primary="
                          << name << " calls=0\n";
            }
        }

        Require(admitted == 7 && refused == 8,
                "the capability matrix must keep 7 admitted and 8 refused rows");
        std::cout << "CAPABILITY-SELECTION rows=" << document.matrix.size()
                  << " admitted=" << admitted << " refused=" << refused << '\n';
        std::cout << "CAPABILITY-SELECTION PASS\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "CAPABILITY-SELECTION FAIL: " << error.what() << '\n';
        return 1;
    }
}
