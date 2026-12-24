// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #34, slices S2.2 and S2.5. Runs every row of the backend capability
// matrix through the internal SelectBackend entry point with counted test
// factories: the CPU factory is real and the Metal/CUDA factories return
// identity-bearing fakes that never execute a kernel. An ADMITTED row must be
// Selected, must reach exactly its own matching factory once and no other
// factory, and must keep the declared backend. A REFUSED row must return
// CapabilityRefused with the declared primary reason, must reach no factory at
// all, and must make the EncoderSession constructor throw the same typed
// BackendSelectionError.
//
// S2.5 adds two checks after the row loop: independent SelectBackend calls
// with different configurations and device profiles must not alter an earlier
// result snapshot or global factory counts, and a moved-from EncoderSession
// must stay inactive while both Encode overloads keep throwing logic_error.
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

const MatrixRow* FindRow(const Document& document, const std::string& identity) {
    for (const auto& row : document.matrix) {
        if (row.Identity() == identity) return &row;
    }
    return nullptr;
}

struct SelectionSnapshot {
    BackendSelectionStatus status = BackendSelectionStatus::CapabilityRefused;
    ScalarFallbackReason fallback = ScalarFallbackReason::None;
    CapabilityReason primary = CapabilityReason::FormatMathematicallyInvalid;
    SessionBackend effective_backend = SessionBackend::CpuScalar;
    bool allocation_permitted = false;
    bool selected = false;
    const Frontend* frontend = nullptr;
    FrontendBackend frontend_backend = FrontendBackend::Unknown;
    int width = 0, height = 0;
    WaveletIsa isa = WaveletIsa::Auto;
};

SelectionSnapshot Snapshot(const BackendSelection& result) {
    SelectionSnapshot snapshot;
    snapshot.status = result.status;
    snapshot.fallback = result.fallback;
    snapshot.primary = result.effective.primary;
    snapshot.effective_backend = result.effective.effective_backend;
    snapshot.allocation_permitted = result.effective.allocation_permitted;
    snapshot.selected = static_cast<bool>(result);
    snapshot.frontend = result.frontend.get();
    if (result.frontend) {
        snapshot.frontend_backend = result.frontend->Backend();
        snapshot.width = result.frontend->Geometry().width;
        snapshot.height = result.frontend->Geometry().height;
        snapshot.isa = result.frontend->Isa();
    }
    return snapshot;
}

bool SameSnapshot(const SelectionSnapshot& a, const SelectionSnapshot& b) {
    return a.status == b.status && a.fallback == b.fallback && a.primary == b.primary &&
           a.effective_backend == b.effective_backend &&
           a.allocation_permitted == b.allocation_permitted && a.selected == b.selected &&
           a.frontend == b.frontend && a.frontend_backend == b.frontend_backend &&
           a.width == b.width && a.height == b.height && a.isa == b.isa;
}

// S2.5: two independent SelectBackend calls with different configurations and
// device profiles, interleaved with a typed refusal, must leave the earlier
// result objects and their observable snapshots unchanged. The factories are
// per-call and counted, so a hidden global dispatch or shared result state
// would change a snapshot, a count or the repeated CPU answer.
void Independence(const Document& document) {
    const auto* cpu = FindRow(document, "cpu cpu 1920x1080 yuv422p10 filmscan3");
    const auto* metal = FindRow(document, "all metal 1920x1080 bgra8 filmscan3");
    const auto* refused = FindRow(document, "metal metal 1920x1080 yuv422p10 filmscan3");
    Require(cpu && metal && refused,
            "S2.5 independence rows are missing from the matrix document");
    Require(cpu->verdict == "ADMITTED" && metal->verdict == "ADMITTED" &&
                refused->verdict == "REFUSED",
            "S2.5 independence rows changed their declared verdict");
    const BackendFactories factories{CountScalar, CountMetal, CountCuda};

    ResetCalls();
    const auto cpu_result =
        SelectBackend(Session(*cpu), Device(cpu->device, cpu->line), factories);
    Require(static_cast<bool>(cpu_result) && scalar_calls == 1 && metal_calls == 0 &&
                cuda_calls == 0,
            "independence CPU row did not select its scalar factory once");
    const auto first = Snapshot(cpu_result);

    ResetCalls();
    const auto metal_result =
        SelectBackend(Session(*metal), Device(metal->device, metal->line), factories);
    Require(static_cast<bool>(metal_result) && metal_calls == 1 && scalar_calls == 0 &&
                cuda_calls == 0,
            "independence Metal row did not select its Metal factory once");
    const auto second = Snapshot(metal_result);
    Require(first.frontend_backend == FrontendBackend::Cpu &&
                second.frontend_backend == FrontendBackend::Metal &&
                first.effective_backend == SessionBackend::CpuScalar &&
                second.effective_backend == SessionBackend::Metal,
            "independent selections did not keep their distinct backends");
    Require(SameSnapshot(Snapshot(cpu_result), first),
            "a second SelectBackend call changed the earlier CPU snapshot");

    ResetCalls();
    const auto refused_result =
        SelectBackend(Session(*refused), Device(refused->device, refused->line), factories);
    Require(!refused_result &&
                refused_result.status == BackendSelectionStatus::CapabilityRefused &&
                refused_result.effective.primary == CapabilityReason::ValidButNotImplemented &&
                scalar_calls + metal_calls + cuda_calls == 0,
            "independence refusal row did not stay typed and factory-free");
    Require(SameSnapshot(Snapshot(cpu_result), first) &&
                SameSnapshot(Snapshot(metal_result), second),
            "a refused SelectBackend call changed an earlier result snapshot");

    ResetCalls();
    const auto repeated =
        SelectBackend(Session(*cpu), Device(cpu->device, cpu->line), factories);
    auto repeated_snapshot = Snapshot(repeated);
    Require(static_cast<bool>(repeated) && scalar_calls == 1 && metal_calls == 0 &&
                cuda_calls == 0,
            "repeated CPU selection did not select its scalar factory once");
    repeated_snapshot.frontend = first.frontend;
    Require(SameSnapshot(repeated_snapshot, first),
            "a repeated SelectBackend call returned a different observable answer");
    Require(SameSnapshot(Snapshot(cpu_result), first) &&
                SameSnapshot(Snapshot(metal_result), second),
            "a repeated SelectBackend call changed an earlier result snapshot");
    std::cout << "INDEPENDENCE cpu=Selected metal=Selected refused=CapabilityRefused"
                 " snapshots=stable\n";
}

// S2.5: moving an admitted EncoderSession must leave the source inactive, with
// a cleared selection/config snapshot, and both Encode overloads must throw
// logic_error before validation or allocation; Reset must not reactivate it.
void MovedSessionStaysInactive(const Document& document) {
    const auto* row = FindRow(document, "cpu cpu 1920x1080 yuv422p10 filmscan3");
    Require(row && row->verdict == "ADMITTED", "S2.5 moved-session row is missing");
    const auto config = Session(*row);
    const auto device = Device(row->device, row->line);
    EncoderSession source(config, device);
    Require(source.active() && source.selection().frontend &&
                source.geometry().width == 1920 && source.geometry().height == 1080,
            "fresh admitted EncoderSession did not bind its geometry");

    EncoderSession moved(std::move(source));
    Require(!source.active(), "moved-from EncoderSession remained active");
    Require(!source.selection() && !source.selection().frontend &&
                source.selection().status == BackendSelectionStatus::CapabilityRefused &&
                !source.selection().effective.allocation_permitted,
            "moved-from EncoderSession still claims a selected backend");
    Require(source.geometry().width == 0 && source.geometry().height == 0 &&
                source.wavelet_isa() == WaveletIsa::Auto &&
                source.config().input_stride_bytes == 0 &&
                source.config().pixel_format == SourcePixelFormat::Bgra8 &&
                source.config().native_planes.luma_stride_samples == 0 &&
                source.config().width == EncoderSessionConfig{}.width &&
                source.config().height == EncoderSessionConfig{}.height,
            "moved-from EncoderSession queries are inconsistent");

    const auto refuses = [&](const char* message) {
        bool threw = false;
        try { (void)source.Encode(nullptr, 0, 0); }
        catch (const std::logic_error&) { threw = true; }
        Require(threw, message);
    };
    const auto refuses_planes = [&](const char* message) {
        bool threw = false;
        const Planes planes{Plane(64, 16), Plane(32, 16), Plane(32, 16)};
        try { (void)source.Encode(planes); }
        catch (const std::logic_error&) { threw = true; }
        Require(threw, message);
    };
    refuses("moved-from EncoderSession BGRA Encode did not throw logic_error");
    refuses_planes("moved-from EncoderSession native-plane Encode did not throw logic_error");
    source.Reset();
    Require(!source.active(), "Reset reactivated a moved-from EncoderSession");
    refuses("moved-from EncoderSession Encode after Reset did not throw logic_error");
    refuses_planes("moved-from EncoderSession native-plane Encode after Reset did not throw logic_error");
    Require(moved.active() && moved.selection().frontend != nullptr &&
                moved.geometry().width == 1920 && moved.geometry().height == 1080,
            "move destination lost the admitted session");

    EncoderSession replacement(config, device);
    replacement = std::move(moved);
    Require(!moved.active() && !moved.selection() && !moved.selection().frontend,
            "move-assigned-from EncoderSession remained active");
    bool threw = false;
    try { (void)moved.Encode(nullptr, 0, 0); }
    catch (const std::logic_error&) { threw = true; }
    Require(threw, "move-assigned-from EncoderSession Encode did not throw logic_error");
    Require(replacement.active() && replacement.geometry().width == 1920 &&
                replacement.geometry().height == 1080,
            "move-assigned-to EncoderSession lost the admitted session");
    std::cout << "MOVED-SESSION inactive=true encode=logic_error reset=inactive"
                 " assignments=2\n";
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
        Independence(document);
        MovedSessionStaysInactive(document);
        std::cout << "CAPABILITY-SELECTION rows=" << document.matrix.size()
                  << " admitted=" << admitted << " refused=" << refused << '\n';
        std::cout << "CAPABILITY-SELECTION PASS\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "CAPABILITY-SELECTION FAIL: " << error.what() << '\n';
        return 1;
    }
}
