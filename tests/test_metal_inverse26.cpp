// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

#include "metal_inverse.h"
#include "hypercine/wavelet.h"

#include <algorithm>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {
using hypercine::detail::MetalInverseDeviceName;
using hypercine::detail::MetalInverseDevicePresent;
using hypercine::detail::MetalInverseHorizontal26;
using hypercine::detail::MetalInverseLastError;
using hypercine::detail::MetalInverseSpatial2D;
using hypercine::detail::MetalInverseTestForceUnavailable;
using hypercine::detail::MetalInverseVertical26;

struct Buf {
    int width = 0;
    int height = 0;
    int stride = 0;
    std::vector<int16_t> samples;

    static Buf Alloc(int width, int height, int stride, int16_t fill) {
        if (width <= 0 || height <= 0 || stride < width) throw std::logic_error("bad fixture");
        Buf out;
        out.width = width;
        out.height = height;
        out.stride = stride;
        out.samples.assign(static_cast<std::size_t>(stride) * static_cast<std::size_t>(height), fill);
        return out;
    }
    int16_t& At(int x, int y) { return samples[static_cast<std::size_t>(y) * stride + x]; }
    int16_t At(int x, int y) const { return samples[static_cast<std::size_t>(y) * stride + x]; }
};

uint32_t Next(uint32_t& seed) {
    seed = seed * 1664525u + 1013904223u;
    return seed;
}

void Fill(Buf& plane, uint32_t seed, int16_t padding) {
    std::fill(plane.samples.begin(), plane.samples.end(), padding);
    for (int y = 0; y < plane.height; ++y) {
        for (int x = 0; x < plane.width; ++x) {
            const uint32_t bits = Next(seed) & 65535u;
            plane.At(x, y) = static_cast<int16_t>(static_cast<int32_t>(bits) - 32768);
        }
    }
}

void FillValue(Buf& plane, int16_t value, int16_t padding) {
    std::fill(plane.samples.begin(), plane.samples.end(), padding);
    for (int y = 0; y < plane.height; ++y)
        for (int x = 0; x < plane.width; ++x) plane.At(x, y) = value;
}

void FillChecker(Buf& plane, int16_t padding) {
    std::fill(plane.samples.begin(), plane.samples.end(), padding);
    for (int y = 0; y < plane.height; ++y)
        for (int x = 0; x < plane.width; ++x)
            plane.At(x, y) = ((x + y) & 1) ? static_cast<int16_t>(-32768) : static_cast<int16_t>(32767);
}

struct Stats {
    std::size_t vertical = 0, horizontal = 0, spatial = 0;
    std::size_t samples = 0, padding = 0, negative = 0, positive = 0, zero = 0;
    std::size_t regions[9] = {};
};

void Compare(const std::string& name, const Buf& expected, const Buf& actual, Stats& stats, bool spatial) {
    if (expected.width != actual.width || expected.height != actual.height || expected.stride != actual.stride ||
        expected.samples.size() != actual.samples.size())
        throw std::runtime_error(name + ": shape mismatch");
    for (int y = 0; y < actual.height; ++y) {
        for (int x = 0; x < actual.stride; ++x) {
            const auto want = expected.At(x, y);
            const auto got = actual.At(x, y);
            if (want != got)
                throw std::runtime_error(name + ": S16 mismatch at (" + std::to_string(x) + "," + std::to_string(y) +
                                         ") expected " + std::to_string(want) + " got " + std::to_string(got));
            if (x >= actual.width) {
                ++stats.padding;
                continue;
            }
            ++stats.samples;
            if (got < 0) ++stats.negative;
            else if (got > 0) ++stats.positive;
            else ++stats.zero;
            if (spatial) {
                const int rx = x < 2 ? 0 : (x >= actual.width - 2 ? 2 : 1);
                const int ry = y < 2 ? 0 : (y >= actual.height - 2 ? 2 : 1);
                ++stats.regions[ry * 3 + rx];
            }
        }
    }
}

void Require(HyperCineStatus status, const std::string& name) {
    if (status != HYPERCINE_STATUS_SUCCESS)
        throw std::runtime_error(name + ": status " + std::to_string(static_cast<int>(status)) + " " +
                                 MetalInverseLastError());
}

void CheckVertical(const Buf& low, const Buf& high, int dst_stride, int16_t pad, Stats& stats, const std::string& name) {
    Buf cpu = Buf::Alloc(low.width, low.height * 2, dst_stride, pad);
    Buf gpu = cpu;
    const auto cpu_status = HyperCine_InverseVertical26_CPU(low.samples.data(), low.stride, high.samples.data(),
                                                            high.stride, low.width, low.height, cpu.samples.data(),
                                                            cpu.stride);
    const auto gpu_status = MetalInverseVertical26(low.samples.data(), low.stride, high.samples.data(), high.stride,
                                                   low.width, low.height, gpu.samples.data(), gpu.stride);
    if (cpu_status != HYPERCINE_STATUS_SUCCESS || gpu_status != cpu_status)
        throw std::runtime_error(name + ": vertical status cpu " + std::to_string(cpu_status) + " gpu " +
                                 std::to_string(gpu_status));
    Compare(name, cpu, gpu, stats, false);
    ++stats.vertical;
}

void CheckHorizontal(const Buf& low, const Buf& high, int dst_stride, int16_t pad, Stats& stats, const std::string& name) {
    Buf cpu = Buf::Alloc(low.width * 2, low.height, dst_stride, pad);
    Buf gpu = cpu;
    const auto cpu_status = HyperCine_InverseHorizontal26_CPU(low.samples.data(), low.stride, high.samples.data(),
                                                              high.stride, low.width, low.height, cpu.samples.data(),
                                                              cpu.stride);
    const auto gpu_status = MetalInverseHorizontal26(low.samples.data(), low.stride, high.samples.data(), high.stride,
                                                     low.width, low.height, gpu.samples.data(), gpu.stride);
    if (cpu_status != HYPERCINE_STATUS_SUCCESS || gpu_status != cpu_status)
        throw std::runtime_error(name + ": horizontal status cpu " + std::to_string(cpu_status) + " gpu " +
                                 std::to_string(gpu_status));
    Compare(name, cpu, gpu, stats, false);
    ++stats.horizontal;
}

void CheckSpatial(const Buf bands[4], int dst_stride, int16_t pad, Stats& stats, const std::string& name) {
    const int w = bands[0].width, h = bands[0].height;
    Buf cpu = Buf::Alloc(w * 2, h * 2, dst_stride, pad);
    Buf gpu = cpu;
    const auto cpu_status = HyperCine_InverseSpatial2D_CPU(
        bands[0].samples.data(), bands[0].stride, bands[1].samples.data(), bands[1].stride, bands[2].samples.data(),
        bands[2].stride, bands[3].samples.data(), bands[3].stride, w, h, cpu.samples.data(), cpu.stride);
    const auto gpu_status = MetalInverseSpatial2D(
        bands[0].samples.data(), bands[0].stride, bands[1].samples.data(), bands[1].stride, bands[2].samples.data(),
        bands[2].stride, bands[3].samples.data(), bands[3].stride, w, h, gpu.samples.data(), gpu.stride);
    if (cpu_status != HYPERCINE_STATUS_SUCCESS || gpu_status != cpu_status)
        throw std::runtime_error(name + ": spatial status cpu " + std::to_string(cpu_status) + " gpu " +
                                 std::to_string(gpu_status) + " " + MetalInverseLastError());
    Compare(name, cpu, gpu, stats, true);
    ++stats.spatial;
}

std::size_t RejectUnchanged(const char* name, const Buf& before, HyperCineStatus cpu, HyperCineStatus gpu, const Buf& after) {
    if (cpu != HYPERCINE_STATUS_INVALID_ARGUMENT || gpu != cpu)
        throw std::runtime_error(std::string(name) + ": expected invalid from both, cpu " + std::to_string(cpu) +
                                 " gpu " + std::to_string(gpu));
    if (before.samples != after.samples) throw std::runtime_error(std::string(name) + ": output was written");
    return 1;
}

std::size_t InvalidControls() {
    std::size_t n = 0;
    const int16_t pad = -23456;
    Buf low = Buf::Alloc(8, 6, 8, pad);
    Buf high = Buf::Alloc(8, 6, 10, pad);
    Fill(low, 1u, pad);
    Fill(high, 2u, pad);
    Buf dst = Buf::Alloc(8, 12, 12, pad);
    const Buf original = dst;
    n += RejectUnchanged("null low", original,
                         HyperCine_InverseVertical26_CPU(nullptr, low.stride, high.samples.data(), high.stride, 8, 6,
                                                         dst.samples.data(), dst.stride),
                         MetalInverseVertical26(nullptr, low.stride, high.samples.data(), high.stride, 8, 6,
                                                dst.samples.data(), dst.stride),
                         dst);
    n += RejectUnchanged("short height", original,
                         HyperCine_InverseVertical26_CPU(low.samples.data(), low.stride, high.samples.data(), high.stride,
                                                         8, 2, dst.samples.data(), dst.stride),
                         MetalInverseVertical26(low.samples.data(), low.stride, high.samples.data(), high.stride, 8, 2,
                                                dst.samples.data(), dst.stride),
                         dst);
    n += RejectUnchanged("vertical stride", original,
                         HyperCine_InverseVertical26_CPU(low.samples.data(), 4, high.samples.data(), high.stride, 8, 6,
                                                         dst.samples.data(), dst.stride),
                         MetalInverseVertical26(low.samples.data(), 4, high.samples.data(), high.stride, 8, 6,
                                                dst.samples.data(), dst.stride),
                         dst);
    Buf wide = Buf::Alloc(16, 4, 16, pad);
    const Buf wide_before = wide;
    n += RejectUnchanged(
        "narrow horizontal", wide_before,
        HyperCine_InverseHorizontal26_CPU(low.samples.data(), low.stride, high.samples.data(), high.stride, 2, 6,
                                          wide.samples.data(), wide.stride),
        MetalInverseHorizontal26(low.samples.data(), low.stride, high.samples.data(), high.stride, 2, 6,
                                 wide.samples.data(), wide.stride),
        wide);
    Buf spatial_dst = Buf::Alloc(8, 8, 8, pad);
    const Buf spatial_original = spatial_dst;
    n += RejectUnchanged(
        "spatial 2x2", spatial_original,
        HyperCine_InverseSpatial2D_CPU(low.samples.data(), 8, high.samples.data(), 8, low.samples.data(), 8,
                                       high.samples.data(), 8, 2, 2, spatial_dst.samples.data(), spatial_dst.stride),
        MetalInverseSpatial2D(low.samples.data(), 8, high.samples.data(), 8, low.samples.data(), 8, high.samples.data(),
                              8, 2, 2, spatial_dst.samples.data(), spatial_dst.stride),
        spatial_dst);
    n += RejectUnchanged(
        "null hh", spatial_original,
        HyperCine_InverseSpatial2D_CPU(low.samples.data(), low.stride, high.samples.data(), high.stride, low.samples.data(),
                                       low.stride, nullptr, 8, 4, 4, spatial_dst.samples.data(), spatial_dst.stride),
        MetalInverseSpatial2D(low.samples.data(), low.stride, high.samples.data(), high.stride, low.samples.data(),
                              low.stride, nullptr, 8, 4, 4, spatial_dst.samples.data(), spatial_dst.stride),
        spatial_dst);
    std::cout << "PASS invalid refusals=" << n << " output unchanged\n";
    return n;
}

void ForceClosed() {
    Buf low = Buf::Alloc(4, 4, 6, 7);
    Buf high = Buf::Alloc(4, 4, 5, 9);
    Fill(low, 9u, 7);
    Fill(high, 11u, 9);
    Buf dst = Buf::Alloc(8, 8, 10, -1234);
    const auto original = dst.samples;
    MetalInverseTestForceUnavailable(true);
    const auto status = MetalInverseSpatial2D(low.samples.data(), low.stride, high.samples.data(), high.stride,
                                              low.samples.data(), low.stride, high.samples.data(), high.stride, 4, 4,
                                              dst.samples.data(), dst.stride);
    MetalInverseTestForceUnavailable(false);
    if (status != HYPERCINE_STATUS_NOT_SUPPORTED || dst.samples != original)
        throw std::runtime_error("forced unavailable did not fail closed");
    const auto invalid = MetalInverseVertical26(nullptr, 4, high.samples.data(), high.stride, 4, 4, dst.samples.data(),
                                                dst.stride);
    if (invalid != HYPERCINE_STATUS_INVALID_ARGUMENT) throw std::runtime_error("null is not invalid");
    std::cout << "PASS forced-unavailable fail-closed, destination unchanged\n";
}

void Parity(Stats& stats) {
    const int16_t pads[] = {-23456, 23456, 0};
    const int v_widths[] = {1, 2, 3, 5, 7, 8, 17, 31, 33};
    const int v_heights[] = {3, 4, 5, 8, 15};
    const int pads_s[] = {0, 1, 7};
    uint32_t seed = 0x1337beefu;
    for (int w : v_widths) {
        for (int h : v_heights) {
            for (int extra : pads_s) {
                for (int16_t pad : pads) {
                    Buf low = Buf::Alloc(w, h, w + extra, pad);
                    Buf high = Buf::Alloc(w, h, w + extra + 1, pad);
                    Fill(low, seed++, pad);
                    Fill(high, seed++, pad);
                    CheckVertical(low, high, w + extra + 3, pad, stats,
                                  "vertical " + std::to_string(w) + "x" + std::to_string(h));
                }
            }
        }
    }
    const int h_widths[] = {3, 4, 5, 7, 8, 17, 33};
    const int h_heights[] = {1, 2, 3, 5, 9, 16};
    for (int w : h_widths) {
        for (int h : h_heights) {
            for (int extra : pads_s) {
                Buf low = Buf::Alloc(w, h, w + extra, -1);
                Buf high = Buf::Alloc(w, h, w + (extra == 0 ? 3 : extra), -1);
                Fill(low, seed++, -1);
                Fill(high, seed++, -1);
                CheckHorizontal(low, high, w * 2 + extra, -1, stats,
                                "horizontal " + std::to_string(w) + "x" + std::to_string(h));
            }
        }
    }
    const int s_widths[] = {3, 4, 5, 7, 8, 17, 33};
    const int s_heights[] = {3, 4, 5, 8, 15};
    for (int w : s_widths) {
        for (int h : s_heights) {
            for (int extra : pads_s) {
                Buf bands[4];
                for (int b = 0; b < 4; ++b) {
                    bands[b] = Buf::Alloc(w, h, w + extra + b, static_cast<int16_t>(-20000 + b));
                    Fill(bands[b], seed + static_cast<uint32_t>(b * 17 + w + h), static_cast<int16_t>(-20000 + b));
                }
                seed += 4;
                CheckSpatial(bands, w * 2 + extra, static_cast<int16_t>(-2718), stats,
                             "spatial " + std::to_string(w) + "x" + std::to_string(h) + "+" + std::to_string(extra));
            }
        }
    }
    Buf extreme[4];
    for (int b = 0; b < 4; ++b) {
        extreme[b] = Buf::Alloc(9, 6, 12 + b, 111);
        FillChecker(extreme[b], 111);
    }
    CheckSpatial(extreme, 20, 111, stats, "spatial saturation checker");
    for (int b = 0; b < 4; ++b) FillValue(extreme[b], b & 1 ? static_cast<int16_t>(-32768) : static_cast<int16_t>(32767), 111);
    CheckSpatial(extreme, 24, -22222, stats, "spatial constants");
    Buf tall_low = Buf::Alloc(6, 40, 8, 3);
    Buf tall_high = Buf::Alloc(6, 40, 9, 3);
    Fill(tall_low, 0xabcdefu, 3);
    Fill(tall_high, 0x123456u, 3);
    CheckVertical(tall_low, tall_high, 11, 3, stats, "vertical tail 6x40");
    Buf wide_low = Buf::Alloc(48, 3, 48, 4);
    Buf wide_high = Buf::Alloc(48, 3, 52, 4);
    Fill(wide_low, 99u, 4);
    Fill(wide_high, 100u, 4);
    CheckHorizontal(wide_low, wide_high, 97, 4, stats, "horizontal tail 48x3");
    Buf big[4];
    for (int b = 0; b < 4; ++b) {
        big[b] = Buf::Alloc(96, 54, 96 + (b == 2 ? 5 : 0), -7);
        Fill(big[b], 0x9e3779b9u + static_cast<uint32_t>(b * 1000), -7);
    }
    CheckSpatial(big, 192, -7, stats, "spatial 96x54");
    Buf base[4];
    for (int b = 0; b < 4; ++b) {
        base[b] = Buf::Alloc(12, 9, 16, 5);
        Fill(base[b], 0x505da5u + static_cast<uint32_t>(b), 5);
    }
    Buf first = Buf::Alloc(24, 18, 24, 5);
    Buf second = first;
    Require(HyperCine_InverseSpatial2D_CPU(base[0].samples.data(), base[0].stride, base[1].samples.data(), base[1].stride,
                                           base[2].samples.data(), base[2].stride, base[3].samples.data(), base[3].stride,
                                           12, 9, first.samples.data(), first.stride),
            "cpu delta");
    base[3].At(1, 1) = static_cast<int16_t>(base[3].At(1, 1) ^ 0x00ff);
    Require(MetalInverseSpatial2D(base[0].samples.data(), base[0].stride, base[1].samples.data(), base[1].stride,
                                  base[2].samples.data(), base[2].stride, base[3].samples.data(), base[3].stride, 12, 9,
                                  second.samples.data(), second.stride),
            "gpu delta");
    if (first.samples == second.samples) throw std::runtime_error("HH perturbation did not change the reconstruction");
    Buf cpu_delta = first;
    Require(HyperCine_InverseSpatial2D_CPU(base[0].samples.data(), base[0].stride, base[1].samples.data(), base[1].stride,
                                           base[2].samples.data(), base[2].stride, base[3].samples.data(), base[3].stride,
                                           12, 9, cpu_delta.samples.data(), cpu_delta.stride),
            "cpu delta again");
    Compare("spatial perturbation", cpu_delta, second, stats, true);
    ++stats.spatial;
}

}  // namespace

int main() {
    try {
        const auto refusals = InvalidControls();
        if (!refusals) throw std::runtime_error("no invalid controls");
        if (!MetalInverseDevicePresent()) {
            std::cerr << "SKIP: no Metal device\n";
            return 77;
        }
        ForceClosed();
        Stats stats;
        Parity(stats);
        if (!stats.vertical || !stats.horizontal || !stats.spatial || !stats.negative || !stats.positive || !stats.padding)
            throw std::runtime_error("coverage missing");
        for (std::size_t i = 0; i < 9; ++i)
            if (!stats.regions[i]) throw std::runtime_error("spatial region coverage missing");
        std::cout << "Metal device: " << MetalInverseDeviceName() << '\n';
        std::cout << "PASS inverse26 vertical=" << stats.vertical << " horizontal=" << stats.horizontal
                  << " spatial=" << stats.spatial << " samples=" << stats.samples << " negative=" << stats.negative
                  << " positive=" << stats.positive << " zero=" << stats.zero << " padding=" << stats.padding << '\n';
        std::cout << "Spatial regions:";
        for (std::size_t n : stats.regions) std::cout << ' ' << n;
        std::cout << '\n';
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "FAIL: " << e.what() << '\n';
        return 1;
    }
}
