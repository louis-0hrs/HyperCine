// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Per-stage Scalar vs AVX2/AVX-512 timing for the isolated 2-6 forward wavelet
// kernel (issue #65 S2).
//
// benchmark_wavelet_simd is registered only inside the standalone block, which
// returns before benchmarks/ is added, so the default (non-standalone) lane had
// no SIMD kernel timing target at all. This target links only
// hypercine_wavelet_simd and builds in both lanes.
//
// It measures the kernel stage alone: ForwardHorizontal26 / ForwardVertical26 on
// the full plane, one thread, no worker pool. It is a benchmark, not a session
// measurement: no FilmScan3 session, colour conversion, entropy or production
// dispatch is timed here, and the output says so. Correctness stays in
// tests/test_wavelet_simd.cpp; each row is checked against the scalar reference
// for the exact input. Every measured call must also overwrite two poisoned
// output samples with their expected values. The checks are outside timing.
#include "cpu/wavelet_simd.h"
#include "hypercine/standalone.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

using namespace hypercine::detail;
using namespace hypercine::standalone;
using Clock = std::chrono::steady_clock;

namespace {

// Seed from the existing SIMD benchmark/test so the timed input is the same
// deterministic full-range pattern rather than a flat plane (which would let
// either path look fast for the wrong reason).
constexpr uint32_t kSeed = 0x1337beefu;

const char* IsaName(CpuIsa isa) {
    switch (isa) {
    case CpuIsa::Scalar: return "Scalar";
    case CpuIsa::Avx2: return "Avx2";
    case CpuIsa::Avx512: return "Avx512";
    case CpuIsa::Neon: return "Neon";
    default: return "Unknown";
    }
}

// 95th percentile by nearest rank, ceil(0.95 * n) - 1. A naive `v[n*0.95]`
// lands on the maximum for short runs and reports p95 == max.
struct Stats { double min = 0, median = 0, p95 = 0, max = 0, mean = 0; };
Stats StatsOf(std::vector<double> times) {
    std::sort(times.begin(), times.end());
    Stats s;
    s.min = times.front();
    s.median = times[times.size() / 2];
    const std::size_t rank = static_cast<std::size_t>(
        std::ceil(0.95 * static_cast<double>(times.size())));
    s.p95 = times[rank ? rank - 1 : 0];
    s.max = times.back();
    double sum = 0;
    for (const double t : times) sum += t;
    s.mean = sum / static_cast<double>(times.size());
    return s;
}

using Kernel = HyperCineStatus (*)(CpuIsa, const int16_t*, int, int, int,
                                  int16_t*, int, int16_t*, int);

// Direction-specific shapes, matching the kernel contract: horizontal keeps
// height and halves each row; vertical halves the height at full width.
void Call(Kernel kernel, CpuIsa isa, bool vertical, const int16_t* src,
          int16_t* low, int16_t* high, int w, int h) {
    const HyperCineStatus status = vertical
        ? kernel(isa, src, w, h, w, low, w, high, w)
        : kernel(isa, src, w, h, w, low, w / 2, high, w / 2);
    if (status != HYPERCINE_STATUS_SUCCESS)
        throw std::runtime_error("kernel returned a non-success status");
}

double ElapsedMs(Clock::time_point start) {
    return std::chrono::duration<double, std::milli>(Clock::now() - start).count();
}

} // namespace

int main(int argc, char** argv) {
    try {
        int frames = 31;
        if (argc > 2) {
            std::cerr << "usage: benchmark_wavelet_simd_isolated [FRAMES]\n";
            return 2;
        }
        if (argc == 2) {
            const std::string text = argv[1];
            if (text.empty() || text.size() > 4 ||
                text.find_first_not_of("0123456789") != std::string::npos) {
                std::cerr << "FRAMES must be a decimal count in [1, 1000]\n";
                return 2;
            }
            frames = std::atoi(text.c_str());
            if (frames < 1 || frames > 1000) {
                std::cerr << "FRAMES must be in [1, 1000]\n";
                return 2;
            }
        }
        const int warmups = 3;
        const std::pair<int, int> geometries[] = {{1920, 1080}, {3840, 2160}};

        std::cout << "{\n"
                  << "\"measurement_boundary\":\"ForwardHorizontal26/ForwardVertical26 kernel stage only; "
                     "one thread; full plane; no FilmScan3 session, no production dispatch\",\n"
                  << "\"timing\":\"steady_clock per call; clocks/power OS-managed; affinity unpinned\",\n"
                  << "\"seed\":\"0x1337beef\",\n"
                  << "\"warmups\":" << warmups << ",\n"
                  << "\"frames\":" << frames << ",\n"
                  << "\"rows\":[\n";
        bool first = true;
        for (const auto& geometry : geometries) {
            const int w = geometry.first, h = geometry.second;
            for (const bool vertical : {false, true}) {
                const std::size_t input_elements = static_cast<std::size_t>(w) * h;
                const std::size_t output_elements = vertical
                    ? static_cast<std::size_t>(w) * (h / 2)
                    : static_cast<std::size_t>(w / 2) * h;
                AlignedVector<int16_t> src(input_elements), low(output_elements), high(output_elements);
                AlignedVector<int16_t> reference_low(output_elements), reference_high(output_elements);
                uint32_t seed = kSeed;
                for (auto& value : src) {
                    seed = seed * 1664525u + 1013904223u;
                    value = static_cast<int16_t>(static_cast<int>(seed >> 16) - 32768);
                }
                const Kernel kernel = vertical ? ForwardVertical26 : ForwardHorizontal26;

                // Scalar reference for this exact input; also times the Scalar row.
                Call(kernel, CpuIsa::Scalar, vertical, src.data(), reference_low.data(),
                     reference_high.data(), w, h);

                for (const CpuIsa isa : {CpuIsa::Scalar, CpuIsa::Avx2, CpuIsa::Avx512, CpuIsa::Neon}) {
                    if (!first) std::cout << ",\n";
                    first = false;
                    std::cout << "{\"stage\":\"" << (vertical ? "vertical" : "horizontal")
                              << "\",\"isa\":" << static_cast<int>(isa)
                              << ",\"isa_name\":\"" << IsaName(isa) << "\""
                              << ",\"width\":" << w << ",\"height\":" << h
                              << ",\"input_elements\":" << input_elements
                              << ",\"output_vector_size\":" << output_elements;
                    if (!WaveletSimdAvailable(isa)) {
                        std::cout << ",\"available\":false,\"unsupported\":\""
                                  << (isa == CpuIsa::Neon
                                      ? "NEON is not implemented by this isolated SIMD seam; no timing reported"
                                      : "kernel unavailable on this build/host; no timing reported")
                                  << "\"}";
                        continue;
                    }
                    // Verify the measured kernel matches the scalar reference
                    // for this exact input before timing it.
                    std::fill(low.begin(), low.end(), 0);
                    std::fill(high.begin(), high.end(), 0);
                    Call(kernel, isa, vertical, src.data(), low.data(), high.data(), w, h);
                    if (low != reference_low || high != reference_high)
                        throw std::runtime_error("kernel output differs from scalar reference");

                    for (int i = 0; i < warmups; ++i)
                        Call(kernel, isa, vertical, src.data(), low.data(), high.data(), w, h);
                    std::vector<double> times;
                    times.reserve(static_cast<std::size_t>(frames));
                    for (int i = 0; i < frames; ++i) {
                        // Poison just one sample in each output before the clock
                        // starts. A removed/no-op timed call must fail even
                        // though the warmup left correct values in the buffers.
                        const auto low_probe = static_cast<std::size_t>(i) * 4099u % output_elements;
                        const auto high_probe = output_elements - 1 - low_probe;
                        low[low_probe] = static_cast<int16_t>(~reference_low[low_probe]);
                        high[high_probe] = static_cast<int16_t>(~reference_high[high_probe]);
                        const auto start = Clock::now();
                        Call(kernel, isa, vertical, src.data(), low.data(), high.data(), w, h);
                        const double elapsed = ElapsedMs(start);
                        if (low[low_probe] != reference_low[low_probe] ||
                            high[high_probe] != reference_high[high_probe])
                            throw std::runtime_error("timed kernel did not restore expected output samples");
                        if (!std::isfinite(elapsed) || elapsed <= 0.0)
                            throw std::runtime_error("clock did not produce a positive finite duration");
                        times.push_back(elapsed);
                    }
                    const Stats stats = StatsOf(times);
                    std::cout << ",\"available\":true,\"matches_scalar\":true"
                              << ",\"warmups\":" << warmups << ",\"frames\":" << frames
                              << ",\"min_ms\":" << stats.min
                              << ",\"median_ms\":" << stats.median
                              << ",\"p95_ms\":" << stats.p95
                              << ",\"max_ms\":" << stats.max
                              << ",\"mean_ms\":" << stats.mean << "}";
                }
            }
        }
        std::cout << "\n]}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "FAIL: " << error.what() << '\n';
        return 1;
    }
}
