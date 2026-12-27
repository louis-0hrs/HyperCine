// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// S2 host admission coverage: the S1 workspace model is consulted before any
// allocation and before any injected backend factory. No GPU is executed.
#include "../src/core/encoder_backend_selection.h"
#include "../src/core/filmscan3_memory.h"
#include "hypercine/standalone.h"

#include <algorithm>
#include <cstdio>
#include <cstring>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using namespace hypercine::standalone;
using namespace hypercine::standalone::detail;

int metal_calls = 0;
int scalar_calls = 0;
int cuda_calls = 0;
int checks = 0;
int failures = 0;

void Check(bool ok, const std::string& what) {
    ++checks;
    if (!ok) {
        ++failures;
        std::printf("FAIL %s\n", what.c_str());
    }
}

struct FakeMetal final : Frontend {
    FilmScan3Geometry geometry;
    explicit FakeMetal(FilmScan3Geometry g) : geometry(g) {}
    FrontendBackend Backend() const noexcept override { return FrontendBackend::Metal; }
    FilmScan3Geometry Geometry() const noexcept override { return geometry; }
    Planes Convert(const uint8_t*, std::size_t, int, int, std::size_t) override {
        throw std::logic_error("fake Metal is admission-only");
    }
    WaveletLevel Forward(const Plane&, int) override {
        throw std::logic_error("fake Metal is admission-only");
    }
    std::string DeviceName() const override { return "fake Metal admission-only"; }
};

struct FailAfterFirst final : Frontend {
    FilmScan3Geometry geometry;
    std::shared_ptr<Frontend> cpu;
    int calls = 0;
    explicit FailAfterFirst(FilmScan3Geometry g)
        : geometry(g), cpu(CpuFrontend(g, WaveletIsa::Scalar)) {}
    FrontendBackend Backend() const noexcept override { return FrontendBackend::Cpu; }
    FilmScan3Geometry Geometry() const noexcept override { return geometry; }
    WaveletIsa Isa() const noexcept override { return WaveletIsa::Scalar; }
    std::string DeviceName() const override { return "failing after first frame"; }
    Planes Convert(const uint8_t*, std::size_t, int, int, std::size_t) override {
        throw std::logic_error("unused Convert");
    }
    WaveletLevel Forward(const Plane&, int) override {
        throw std::logic_error("unused Forward");
    }
    FrontendFrame Transform(const uint8_t* p, std::size_t n, int w, int h,
                            std::size_t s, bool audit) override {
        if (++calls > 1)
            throw std::runtime_error("injected dispatch failure after first frame");
        return cpu->Transform(p, n, w, h, s, audit);
    }
};

std::shared_ptr<Frontend> CountMetal(FilmScan3Geometry g) {
    ++metal_calls;
    return std::make_shared<FakeMetal>(g);
}
std::shared_ptr<Frontend> CountScalar(FilmScan3Geometry g, WaveletIsa isa) {
    ++scalar_calls;
    return CpuFrontend(g, isa);
}
std::shared_ptr<Frontend> CountCuda(FilmScan3Geometry) {
    ++cuda_calls;
    throw std::runtime_error("CUDA factory must not be called in a cpu-only admission gate");
}
std::shared_ptr<Frontend> MissingMetal(FilmScan3Geometry) {
    ++metal_calls;
    throw std::runtime_error("injected Metal initialization failure");
}

AlignedVector<uint8_t> MakeInput(int width, int height) {
    const std::size_t stride = static_cast<std::size_t>(width) * 4u;
    AlignedVector<uint8_t> input(stride * static_cast<std::size_t>(height));
    std::fill(input.begin(), input.end(), static_cast<uint8_t>(128));
    return input;
}

EncoderSessionConfig BaseConfig(int width, int height, SessionBackend backend,
                                std::uint64_t budget = 1ull << 30) {
    EncoderSessionConfig config;
    config.codec = CodecFamily::FilmScan3;
    config.quality = hypercine::EncodingQuality::FilmScan3;
    config.pixel_format = SourcePixelFormat::Bgra8;
    config.width = width;
    config.height = height;
    config.input_stride_bytes = static_cast<std::uint64_t>(width) * 4u;
    config.input_bytes = config.input_stride_bytes * static_cast<std::uint64_t>(height);
    config.frame_rate = Rational{30, 1};
    config.gop = GopMode::IntraGop1;
    config.progressive = true;
    config.backend = backend;
    config.allow_cpu_scalar_fallback = false;
    config.cpu_memory_budget_bytes = budget;
    config.gpu_memory_budget_bytes = budget;
    config.max_sample_bytes = 0;
    config.diagnostic = DiagnosticMode::CoefficientFnv64;
    return config;
}

}  // namespace

int main() {
    // Capability-only: a 4 MiB pitch exceeds Metal's uint32 indexing, but
    // neither the host storage calculation nor CUDA has that address limit.
    if (sizeof(std::size_t) > 4) {
        constexpr std::uint64_t pitch = 4ull << 20;
        constexpr std::uint64_t budget = 16ull << 30;
        EncoderDevice device;
        device.metal_available = true;
        device.metal_max_buffer_length_bytes = budget;
        device.metal_recommended_working_set_bytes = budget;
        device.cuda_available = true;
        device.cuda_total_global_memory_bytes = budget;
        for (const auto& geometry : {FilmScan3Geometry{1920, 1080},
                                     FilmScan3Geometry{3840, 2160}}) {
            auto config = BaseConfig(geometry.width, geometry.height,
                                     SessionBackend::CpuScalar, budget);
            config.input_stride_bytes = pitch;
            config.input_bytes = pitch * (geometry.height - 1) + 4u * geometry.width;
            const auto admitted = [&](SessionBackend expected) {
                const auto result = CheckEncoderCapability(config, device);
                return result.allocation_permitted && result.effective_backend == expected &&
                    result.fell_back_to_cpu_scalar == (config.backend != expected);
            };
            Check(admitted(SessionBackend::CpuScalar), "large pitch: CPU refused");
            config.cpu_memory_budget_bytes = config.input_bytes - 1;
            const auto low = CheckEncoderCapability(config, device);
            Check(!low.allocation_permitted && low.primary == CapabilityReason::MemoryBudgetExceeded,
                  "large pitch: true CPU budget refusal was lost");
            config.cpu_memory_budget_bytes = budget;
            config.backend = SessionBackend::Cuda;
            Check(admitted(SessionBackend::Cuda), "large pitch: CUDA refused");
            config.backend = SessionBackend::Metal;
            config.allow_cpu_scalar_fallback = true;
            const auto metal = CheckEncoderCapability(config, device);
            Check(!metal.allocation_permitted && !metal.fell_back_to_cpu_scalar &&
                      metal.primary == CapabilityReason::MemoryBudgetExceeded &&
                      std::strstr(metal.detail, "GPU buffer/index limits") != nullptr,
                  "large pitch: Metal index refusal lost or misreported");
            device.metal_available = false;
            Check(admitted(SessionBackend::CpuScalar), "large pitch: absent Metal fallback refused");
            device.metal_available = true;
            config.backend = SessionBackend::Cuda;
            device.cuda_available = false;
            Check(admitted(SessionBackend::CpuScalar), "large pitch: absent CUDA fallback refused");
            device.cuda_available = true;
        }
    }

    BackendFactories factories;
    factories.scalar = CountScalar;
    factories.metal = CountMetal;
    factories.cuda = CountCuda;

    EncoderDevice host;
    EncoderDevice metal_device;
    metal_device.metal_available = true;
    metal_device.metal_max_buffer_length_bytes = 1ull << 40;
    metal_device.metal_recommended_working_set_bytes = 4ull << 30;

    struct Rejected {
        const char* name;
        int width;
        int height;
        const char* expected_detail;
    };
    // 17K is form; 8K is sample-cap; 12K is workspace-budget under the 1 GiB
    // declared ceiling. Each must be refused before the injected Metal factory.
    const Rejected rejected[] = {
        {"8K", 7680, 4320, "sample-cap"},
        {"12K", 12288, 8040, "workspace-budget"},
        {"17K", 17520, 8040, "width%128"},
    };
    for (const auto& row : rejected) {
        for (auto backend : {SessionBackend::Metal, SessionBackend::CpuScalar}) {
            const auto config = BaseConfig(row.width, row.height, backend);
            metal_calls = scalar_calls = cuda_calls = 0;
            const auto result = SelectBackend(
                config, backend == SessionBackend::Metal ? metal_device : host, factories);
            const std::string label = std::string(row.name) + "/" +
                (backend == SessionBackend::Metal ? "metal" : "cpu");
            Check(!result && !result.frontend, label + " was admitted");
            Check(result.status == BackendSelectionStatus::CapabilityRefused,
                  label + " lost capability refusal");
            Check(!result.effective.allocation_permitted, label + " allocation permitted");
            Check(metal_calls == 0 && scalar_calls == 0 && cuda_calls == 0,
                  label + " reached a backend factory");
            Check(std::strstr(result.effective.detail, row.expected_detail) != nullptr,
                  label + " detail did not name " + std::string(row.expected_detail) +
                      " (got \"" + result.effective.detail + "\")");
            std::printf("REFUSED %-8s backend=%-5s reason=%s\n", row.name,
                        backend == SessionBackend::Metal ? "metal" : "cpu",
                        result.effective.detail);
        }
    }

    // The pixel-budget axis remains distinct from the sample cap: 4096x2032 is
    // over kMaxPlaneElements but its geometric sample capacity still fits the
    // writer chunk limit.
    {
        const auto config = BaseConfig(4096, 2032, SessionBackend::CpuScalar);
        metal_calls = scalar_calls = cuda_calls = 0;
        const auto result = SelectBackend(config, host, factories);
        Check(!result && !result.frontend && metal_calls == 0 && scalar_calls == 0 &&
                  cuda_calls == 0,
              "4096x2032 pixel-budget refusal reached a factory");
        Check(result.effective.primary == CapabilityReason::MemoryBudgetExceeded &&
                  std::strstr(result.effective.detail, "pixel-budget") != nullptr,
              "4096x2032 did not report pixel-budget");
        std::printf("REFUSED 4096x2032 backend=cpu reason=%s\n",
                    result.effective.detail);
    }

    // Workspace budget also applies inside the pixel budget: 4K with a budget
    // below its 42-buffer resident total is refused before any factory.
    {
        const auto config = BaseConfig(3840, 2160, SessionBackend::CpuScalar, 64ull << 20);
        metal_calls = scalar_calls = cuda_calls = 0;
        const auto result = SelectBackend(config, host, factories);
        Check(!result && !result.frontend && metal_calls == 0 && scalar_calls == 0 &&
                  cuda_calls == 0,
              "4K workspace-budget refusal reached a factory");
        Check(result.effective.primary == CapabilityReason::MemoryBudgetExceeded &&
                  std::strstr(result.effective.detail, "workspace-budget") != nullptr,
              "4K tiny budget did not report workspace-budget");
        std::printf("REFUSED 4K/64MiB backend=cpu reason=%s\n", result.effective.detail);
    }

    // 4K CPU remains a possible session, and the admitted scalar factory gets
    // the requested 4K geometry.
    {
        const auto config = BaseConfig(3840, 2160, SessionBackend::CpuScalar);
        metal_calls = scalar_calls = cuda_calls = 0;
        const auto selected = SelectBackend(config, host, factories);
        Check(static_cast<bool>(selected) && selected.frontend && scalar_calls == 1 &&
                  metal_calls == 0 && cuda_calls == 0,
              "4K CPU selection/factory failed");
        Check(selected.frontend && selected.frontend->Geometry().width == 3840 &&
                  selected.frontend->Geometry().height == 2160 &&
                  selected.frontend->Backend() == FrontendBackend::Cpu &&
                  selected.fallback == ScalarFallbackReason::None &&
                  selected.effective.primary == CapabilityReason::ExperimentallySupported,
              "4K CPU lost geometry/backend/evidence");
        EncoderSession session(config, host);
        Check(session.active() && session.geometry().width == 3840 &&
                  session.geometry().height == 2160 && session.wavelet_isa() == WaveletIsa::Scalar,
              "4K CPU session did not keep geometry/ISA");
        std::printf("ADMITTED 4K cpu geometry=%dx%d\n", session.geometry().width,
                    session.geometry().height);
    }

    // MetalOrCpu may fall back only at initialization and keeps the requested
    // 4K geometry. Explicit Metal does not silently become CPU.
    {
        FilmScan3Encoder legacy(FilmScan3Backend::MetalOrCpu, FilmScan3Geometry{3840, 2160});
        Check(legacy.geometry().width == 3840 && legacy.geometry().height == 2160,
              "MetalOrCpu legacy fallback changed 4K geometry");
        Check(legacy.geometry().sample_capacity_bytes == 0,
              "MetalOrCpu legacy fallback invented a sample capacity");

        auto config = BaseConfig(3840, 2160, SessionBackend::Metal);
        config.allow_cpu_scalar_fallback = true;
        EncoderDevice absent = host;
        absent.metal_available = false;
        metal_calls = scalar_calls = cuda_calls = 0;
        const auto selected = SelectBackend(config, absent, factories);
        Check(static_cast<bool>(selected) && selected.frontend &&
                  selected.frontend->Backend() == FrontendBackend::Cpu &&
                  selected.frontend->Geometry().width == 3840 &&
                  selected.frontend->Geometry().height == 2160 &&
                  scalar_calls == 1 && metal_calls == 0 && cuda_calls == 0 &&
                  selected.fallback == ScalarFallbackReason::BackendNotPresent &&
                  selected.requested.fell_back_to_cpu_scalar,
              "MetalOrCpu session fallback lost 4K geometry/origin");
        std::printf("ADMITTED 4K MetalOrCpu-init-fallback geometry=%dx%d\n",
                    selected.frontend->Geometry().width, selected.frontend->Geometry().height);
    }
    {
        // Explicit Metal with a present, bounded device reaches the Metal
        // factory; its initialization failure is not repaired by a CPU fallback.
        auto config = BaseConfig(3840, 2160, SessionBackend::Metal);
        config.allow_cpu_scalar_fallback = true;
        factories.metal = MissingMetal;
        metal_calls = scalar_calls = cuda_calls = 0;
        const auto failed = SelectBackend(config, metal_device, factories);
        Check(!failed && !failed.frontend &&
                  failed.status == BackendSelectionStatus::InitializationFailed &&
                  metal_calls == 1 && scalar_calls == 0 && cuda_calls == 0,
              "explicit Metal factory failure fell back or skipped the factory");
        factories.metal = CountMetal;

        const auto probe = ProbeMetalEncoderDevice();
        if (!probe.metal_available) {
            bool threw = false;
            try {
                FilmScan3Encoder explicit_metal(FilmScan3Backend::Metal,
                                                FilmScan3Geometry{3840, 2160});
            } catch (const std::runtime_error&) {
                threw = true;
            }
            Check(threw, "explicit Metal silently fell back to CPU when unavailable");
        }
        std::printf("REFUSED explicit-Metal init failure without CPU fallback\n");
    }

    // After the first successful Encode there is no fallback: a dispatch failure
    // from the bound frontend propagates and the session stays on its frontend.
    {
        FilmScan3Encoder encoder(FilmScan3Backend::MetalOrCpu, FilmScan3Geometry{128, 24});
        auto failing = std::make_shared<FailAfterFirst>(FilmScan3Geometry{128, 24});
        FrontendAccess::Use(encoder, failing);
        auto input = MakeInput(128, 24);
        const auto first = encoder.Encode(input.data(), input.size(), 128u * 4u);
        Check(!first.sample.empty(), "first frame before injected failure failed");
        bool threw = false;
        try {
            (void)encoder.Encode(input.data(), input.size(), 128u * 4u);
        } catch (const std::runtime_error&) {
            threw = true;
        }
        Check(threw, "dispatch failure after the first frame fell back to CPU");
        Check(encoder.active() && encoder.geometry().width == 128 &&
                  encoder.geometry().height == 24,
              "post-frame failure changed the session geometry or activity");
        std::printf("REFUSED post-frame dispatch failure without fallback\n");
    }

    std::printf("FILMSCAN3-MEMORY-ADMISSION %s checks=%d failures=%d\n",
                failures == 0 ? "PASS" : "FAIL", checks, failures);
    return failures == 0 ? 0 : 1;
}
