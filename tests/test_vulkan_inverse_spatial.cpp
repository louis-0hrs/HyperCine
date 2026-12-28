// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

#include "vulkan_inverse.h"
#include "vulkan_test_seam.h"
#include "hypercine/wavelet.h"

#include <algorithm>
#include <array>
#include <iostream>
#include <limits>
#include <string>
#include <utility>
#include <vector>

namespace {
using hypercine::standalone::Plane;
using hypercine::standalone::WaveletLevel;
using hypercine::vulkan::InverseSpatial26;
using hypercine::vulkan::InverseSpatial26Unavailable;
using hypercine::vulkan::VulkanFrontend;

WaveletLevel fixture(int w, int h, uint32_t seed, int16_t padding = -23456) {
    WaveletLevel level{{Plane(w, h), Plane(w, h), Plane(w, h), Plane(w, h)}};
    for (std::size_t b = 0; b < level.bands.size(); ++b) {
        auto& band = level.bands[b];
        band.stride += 8 * static_cast<int>(b + 1);
        band.pixels.assign(static_cast<std::size_t>(band.stride) * h, padding);
        for (int y = 0; y < h; ++y) {
            for (int x = 0; x < w; ++x) {
                seed = seed * 1664525u + 1013904223u;
                band.pixels[static_cast<std::size_t>(y) * band.stride + x] =
                    static_cast<int16_t>(static_cast<int32_t>(seed >> 16) - 32768);
            }
        }
    }
    return level;
}

Plane scalar(const WaveletLevel& level) {
    const auto& b = level.bands;
    Plane out(2 * b[0].width, 2 * b[0].height);
    if (HyperCine_InverseSpatial2D_CPU(b[0].pixels.data(), b[0].stride,
                                    b[1].pixels.data(), b[1].stride,
                                    b[2].pixels.data(), b[2].stride,
                                    b[3].pixels.data(), b[3].stride,
                                    b[0].width, b[0].height, out.pixels.data(), out.stride)
        != HYPERCINE_STATUS_SUCCESS)
        throw std::runtime_error("scalar inverse rejected the fixture");
    return out;
}

struct Coverage {
    // The outer two samples per axis are produced by the border taps.
    std::array<std::size_t, 9> regions{};
    std::size_t negative = 0, positive = 0, padding = 0, dispatches = 0;

    void compare(const std::string& name, const Plane& expected, const Plane& actual) {
        if (expected.width != actual.width || expected.height != actual.height ||
            actual.stride < actual.width || actual.stride % 8 ||
            actual.pixels.size() != static_cast<std::size_t>(actual.stride) * actual.height)
            throw std::runtime_error(name + ": invalid output shape or storage");
        for (int y = 0; y < actual.height; ++y) {
            for (int x = 0; x < actual.width; ++x) {
                const int rx = x < 2 ? 0 : (x >= actual.width - 2 ? 2 : 1);
                const int ry = y < 2 ? 0 : (y >= actual.height - 2 ? 2 : 1);
                const auto want = expected.pixels[static_cast<std::size_t>(y) * expected.stride + x];
                const auto got = actual.pixels[static_cast<std::size_t>(y) * actual.stride + x];
                if (got != want)
                    throw std::runtime_error(name + ": exact S16 mismatch at (" +
                        std::to_string(x) + "," + std::to_string(y) + "), expected " +
                        std::to_string(want) + ", got " + std::to_string(got));
                ++regions[3 * ry + rx];
                negative += got < 0;
                positive += got > 0;
            }
            for (int x = actual.width; x < actual.stride; ++x) {
                if (actual.pixels[static_cast<std::size_t>(y) * actual.stride + x] != 0)
                    throw std::runtime_error(name + ": nonzero output padding");
                ++padding;
            }
        }
        ++dispatches;
    }
};

void compare_case(VulkanFrontend& gpu, Coverage& coverage, const std::string& name,
                  const WaveletLevel& level) {
    coverage.compare(name, scalar(level), InverseSpatial26(gpu, level));
}

void invalid_inputs(VulkanFrontend& gpu) {
    std::size_t count = 0;
    auto check = [&](const char* name, const char* expected, auto edit) {
        auto level = fixture(9, 5, 0x1337beefu);
        edit(level);
        try {
            (void)InverseSpatial26(gpu, level);
        } catch (const std::invalid_argument& e) {
            if (std::string(e.what()).find(expected) == std::string::npos)
                throw std::runtime_error(std::string(name) + ": wrong refusal: " + e.what());
            ++count;
            return;
        }
        throw std::runtime_error(std::string(name) + ": invalid input accepted");
    };
    check("minimum width", "geometry", [](auto& l) { l.bands[0].width = 2; });
    check("minimum height", "geometry", [](auto& l) { l.bands[0].height = 2; });
    check("maximum width", "geometry", [](auto& l) { l.bands[0].width = 961; });
    check("maximum height", "geometry", [](auto& l) { l.bands[0].height = 541; });
    check("width overflow", "geometry", [](auto& l) { l.bands[0].width = (std::numeric_limits<int>::max)(); });
    check("negative height", "geometry", [](auto& l) { l.bands[0].height = -1; });
    check("inconsistent width", "shapes", [](auto& l) { --l.bands[1].width; });
    check("inconsistent height", "shapes", [](auto& l) { --l.bands[2].height; });
    check("negative stride", "stride", [](auto& l) { l.bands[3].stride = -8; });
    check("short stride", "stride", [](auto& l) { l.bands[3].stride = 8; });
    check("unaligned stride", "stride", [](auto& l) { ++l.bands[2].stride; });
    check("stride exceeds budget", "stride", [](auto& l) { l.bands[2].stride = (std::numeric_limits<int>::max)() & ~7; });
    check("empty storage", "storage", [](auto& l) { l.bands[2].pixels.clear(); });
    for (std::size_t b = 0; b < 4; ++b)
        check("truncated storage", "storage", [b](auto& l) { l.bands[b].pixels.pop_back(); });
    std::cout << "PASS invalid input refusals=" << count << '\n';
}

Plane pyramid(VulkanFrontend& gpu, Coverage& coverage, bool perturb) {
    auto coefficients = fixture(240, 135, 0xcafe1234u);
    if (perturb) coefficients.bands[0].pixels[0] = -32768;
    for (int depth = 0; depth < 3; ++depth) {
        const Plane cpu = scalar(coefficients);
        Plane result = InverseSpatial26(gpu, coefficients);
        coverage.compare("pyramid level " + std::to_string(depth + 1), cpu, result);
        if (depth == 2) return result;
        coefficients = fixture(cpu.width, cpu.height, 0x9e3779b9u + static_cast<uint32_t>(depth));
        coefficients.bands[0] = std::move(result); // exact parity at the previous level already checked
    }
    throw std::logic_error("unreachable pyramid level");
}

void gpu_parity(VulkanFrontend& gpu, Coverage& coverage) {
    compare_case(gpu, coverage, "minimum 3x3", fixture(3, 3, 0x1337beefu));
    compare_case(gpu, coverage, "minimum width", fixture(3, 11, 0x505da5u));
    compare_case(gpu, coverage, "minimum height", fixture(17, 3, 0x1c3f55u));
    compare_case(gpu, coverage, "padded 17x10 A", fixture(17, 10, 0x1337beefu, -23456));
    compare_case(gpu, coverage, "padded 17x10 B", fixture(17, 10, 0x1337beefu, 23456));

    // Force both signs through the vertical S16 clamp at the top and bottom.
    auto extreme = fixture(5, 4, 0x678aa77u);
    for (auto& band : extreme.bands) {
        for (int y = 0; y < band.height; ++y)
            for (int x = 0; x < band.width; ++x)
                band.pixels[static_cast<std::size_t>(y) * band.stride + x] =
                    (x + y) % 2 ? -32768 : 32767;
    }
    compare_case(gpu, coverage, "vertical saturation", extreme);
    const auto base = pyramid(gpu, coverage, false);
    const auto perturbed = pyramid(gpu, coverage, true);
    if (base.width != 1920 || base.height != 1080 || base.pixels == perturbed.pixels)
        throw std::runtime_error("coarsest LL perturbation must propagate to 1920x1080");
}

// A forward call creates the full session bundle and dispatches once. Its wait
// is where the existing fault seam makes the session lost or quarantines it.
void forward_convert(VulkanFrontend& gpu) {
    constexpr int width = 64, height = 16, c_stride = 32;
    std::vector<uint8_t> bgra(static_cast<std::size_t>(width) * 4u * height, 0x40);
    std::vector<int16_t> y(static_cast<std::size_t>(width) * height, 0);
    std::vector<int16_t> cr(static_cast<std::size_t>(c_stride) * height, 0);
    std::vector<int16_t> cb(static_cast<std::size_t>(c_stride) * height, 0);
    gpu.ConvertBgra(bgra.data(), bgra.size(), width, height,
                    static_cast<std::size_t>(width) * 4u,
                    y.data(), width, cr.data(), cb.data(), c_stride);
}

void quarantine_arm(bool lost) {
    using hypercine::vulkan::detail::Stage;
    using hypercine::vulkan::detail::counters;
    const std::string name = lost ? "lost-wait" : "unknown-wait";
    const auto base = counters();
    {
        VulkanFrontend session;
        if (!session.info().available)
            throw std::runtime_error(name + ": a second frontend session is unavailable: " +
                                     session.info().notes);

        if (lost) {
            hypercine::vulkan::detail::fail_next_result(Stage::QueueWaitIdle, -4);
        } else {
            hypercine::vulkan::detail::fail_next_result(Stage::QueueWaitIdle, -1);
            hypercine::vulkan::detail::fail_retry_result(Stage::QueueWaitIdle, -1);
        }
        bool forward_threw = false;
        std::string forward_why;
        try {
            forward_convert(session);
        } catch (const std::exception& e) {
            forward_threw = true;
            forward_why = e.what();
        }
        if (!forward_threw)
            throw std::runtime_error(name + ": forward wait fault did not throw");
        const auto after_forward = counters();
        const uint64_t faults = after_forward.faults - base.faults;
        if (faults != (lost ? 1u : 2u))
            throw std::runtime_error(name + ": wait faults fired=" + std::to_string(faults));
        const std::string forward_marker = lost ? "VK_ERROR_DEVICE_LOST" : "completion is unknown";
        if (forward_why.find(forward_marker) == std::string::npos)
            throw std::runtime_error(name + ": forward refusal did not name '" + forward_marker +
                                     "': " + forward_why);

        // The entry guard must refuse before any driver object is created and
        // before a submit or wait can reach the queue.
        const auto before = counters();
        bool threw = false;
        std::string why;
        try {
            (void)InverseSpatial26(session, fixture(9, 5, 0x1337beefu));
        } catch (const std::exception& e) {
            threw = true;
            why = e.what();
        }
        const auto after = counters();
        if (!threw)
            throw std::runtime_error(name + ": inverse accepted a quarantined session");
        const std::string marker = lost ? "VK_ERROR_DEVICE_LOST" : "unresolved wait";
        if (why.find(marker) == std::string::npos)
            throw std::runtime_error(name + ": inverse refusal did not name '" + marker + "': " + why);
        if (after.created != before.created || after.destroyed != before.destroyed ||
            after.abandoned != before.abandoned)
            throw std::runtime_error(name + ": inverse refusal touched a driver object: created " +
                                     std::to_string(after.created - before.created) + " destroyed " +
                                     std::to_string(after.destroyed - before.destroyed) + " abandoned " +
                                     std::to_string(after.abandoned - before.abandoned));
        if (after.idle_waits != before.idle_waits || after.faults != before.faults)
            throw std::runtime_error(name + ": inverse refusal reached the queue: idle_waits " +
                                     std::to_string(after.idle_waits - before.idle_waits) + " faults " +
                                     std::to_string(after.faults - before.faults));
    }

    const auto after = counters();
    const uint64_t created = after.created - base.created;
    const uint64_t destroyed = after.destroyed - base.destroyed;
    const uint64_t lost_objects = after.lost - base.lost;
    const uint64_t abandoned = after.abandoned - base.abandoned;
    if (created != destroyed + lost_objects + abandoned || created != 20 ||
        lost_objects != 0 || abandoned != 0)
        throw std::runtime_error(name + ": teardown accounting does not close: created=" +
                                 std::to_string(created) + " destroyed=" + std::to_string(destroyed) +
                                 " lost=" + std::to_string(lost_objects) + " abandoned=" +
                                 std::to_string(abandoned));
    std::cout << "PASS " << name << " quarantine control created=" << created << '\n';
}

void quarantine_controls() {
    quarantine_arm(true);
    quarantine_arm(false);
}

// Independent mirror of the seam's restriction policy: a positive ceiling may
// only lower a known positive device limit.
uint64_t lower_limit(uint64_t actual, uint64_t ceiling) {
    if (ceiling == 0) return actual;
    if (actual == 0) return ceiling;
    return ceiling < actual ? ceiling : actual;
}

// Native A2 controls for the artificially lowered per-axis dispatch limits on
// the inverse stage. A 16x16 inverse level dispatches ceil(16/8)=2 workgroups on
// X and Y and 1 on Z, far inside the real A2 limits (2147483647, 65535, 65535).
// The seam can only lower limits, so every refused geometry is also a legal
// hardware geometry: the unforced retry below proves the refusal was caused by
// the restriction, never by exceeding the real device limits.
void forced_axis_controls(const VulkanFrontend& baseline) {
    using hypercine::vulkan::detail::force_next_dispatch_axis_limits;
    using hypercine::vulkan::detail::counters;
    const auto& real = baseline.info().max_compute_work_group_count;
    const uint64_t rx = real[0], ry = real[1], rz = real[2];
    std::cout << "forced-axis real limits=" << rx << ',' << ry << ',' << rz << '\n';
    const WaveletLevel level = fixture(16, 16, 0x1337beefu);
    const Plane expected = scalar(level);

    auto report_matches = [](const VulkanFrontend& s, uint64_t x, uint64_t y, uint64_t z) {
        const auto& g = s.info().max_compute_work_group_count;
        return g[0] == x && g[1] == y && g[2] == z;
    };

    // Refusal: the report must show the mixed override, the request must throw
    // the limit refusal, and no driver object or dispatch may be recorded.
    auto expect_refusal = [&](const char* name, uint64_t cx, uint64_t cy, uint64_t cz,
                              uint64_t want_x, uint64_t want_y, uint64_t want_z) {
        force_next_dispatch_axis_limits(cx, cy, cz);
        VulkanFrontend s;
        if (!s.info().available)
            throw std::runtime_error(std::string(name) + ": session unavailable: " + s.info().notes);
        if (!s.is_hardware_gpu() || s.info().software_device)
            throw std::runtime_error(std::string(name) + ": reopened session is not hardware: " +
                                     s.info().device_name);
        if (!report_matches(s, want_x, want_y, want_z))
            throw std::runtime_error(std::string(name) + ": report axis limits " +
                                     std::to_string(s.info().max_compute_work_group_count[0]) + ',' +
                                     std::to_string(s.info().max_compute_work_group_count[1]) + ',' +
                                     std::to_string(s.info().max_compute_work_group_count[2]));
        const auto base = counters();
        const uint64_t d0 = s.completed_dispatches();
        bool threw = false;
        std::string why;
        try {
            (void)InverseSpatial26(s, level);
        } catch (const std::exception& e) {
            threw = true;
            why = e.what();
        }
        if (!threw)
            throw std::runtime_error(std::string(name) + ": inverse accepted an over-limit dispatch");
        if (why.find("Vulkan inverse exceeds device dispatch limits") == std::string::npos)
            throw std::runtime_error(std::string(name) + ": wrong refusal: " + why);
        const auto after = counters();
        if (after.created != base.created || after.destroyed != base.destroyed ||
            after.faults != base.faults || after.abandoned != base.abandoned ||
            after.lost != base.lost || after.idle_waits != base.idle_waits)
            throw std::runtime_error(std::string(name) + ": refusal touched the driver: created " +
                                     std::to_string(after.created - base.created) + " destroyed " +
                                     std::to_string(after.destroyed - base.destroyed) + " idle_waits " +
                                     std::to_string(after.idle_waits - base.idle_waits));
        const uint64_t dispatched = s.completed_dispatches() - d0;
        if (dispatched != 0)
            throw std::runtime_error(std::string(name) + ": refusal dispatched " +
                                     std::to_string(dispatched));
        std::cout << "PASS " << name << " reported=" << want_x << ',' << want_y << ',' << want_z
                  << " created=0 destroyed=0 dispatches=0\n";
    };

    // Exact-at-limit: 2x2x1 groups against the lowered ceiling 2x2x1 succeeds
    // and records exactly one real dispatch with balanced resources.
    auto expect_exact = [&](const char* name, uint64_t cx, uint64_t cy, uint64_t cz,
                            uint64_t want_x, uint64_t want_y, uint64_t want_z) {
        force_next_dispatch_axis_limits(cx, cy, cz);
        VulkanFrontend s;
        if (!s.info().available)
            throw std::runtime_error(std::string(name) + ": session unavailable: " + s.info().notes);
        if (!s.is_hardware_gpu() || s.info().software_device)
            throw std::runtime_error(std::string(name) + ": reopened session is not hardware: " +
                                     s.info().device_name);
        if (!report_matches(s, want_x, want_y, want_z))
            throw std::runtime_error(std::string(name) + ": report axis limits " +
                                     std::to_string(s.info().max_compute_work_group_count[0]) + ',' +
                                     std::to_string(s.info().max_compute_work_group_count[1]) + ',' +
                                     std::to_string(s.info().max_compute_work_group_count[2]));
        const auto base = counters();
        const uint64_t d0 = s.completed_dispatches();
        const Plane out = InverseSpatial26(s, level);
        Coverage coverage;
        coverage.compare(std::string(name) + " parity", expected, out);
        if (s.completed_dispatches() != d0 + 1)
            throw std::runtime_error(std::string(name) + ": dispatches " +
                                     std::to_string(s.completed_dispatches() - d0));
        const auto after = counters();
        if (after.created - base.created != after.destroyed - base.destroyed ||
            after.created == base.created)
            throw std::runtime_error(std::string(name) + ": resources not balanced: created " +
                                     std::to_string(after.created - base.created) + " destroyed " +
                                     std::to_string(after.destroyed - base.destroyed));
        std::cout << "PASS " << name << " reported=" << want_x << ',' << want_y << ',' << want_z
                  << " created=" << (after.created - base.created)
                  << " destroyed=" << (after.destroyed - base.destroyed) << " dispatches=1\n";
    };

    // Mixed-axis report: only Y and Z are lowered; X keeps the actual limit.
    expect_refusal("inverse mixed X=actual Y=1 refuses Y=2", 0, 1, 1,
                   rx, lower_limit(ry, 1), lower_limit(rz, 1));
    // Exact at the lowered ceiling on all three axes.
    expect_exact("inverse exact 2x2x1 at lowered ceiling", 2, 2, 1,
                 lower_limit(rx, 2), lower_limit(ry, 2), lower_limit(rz, 1));
    // One beyond on X with Y exact at its lowered ceiling.
    expect_refusal("inverse X=1 refuses X=2", 1, 2, 1,
                   lower_limit(rx, 1), lower_limit(ry, 2), lower_limit(rz, 1));
    // One beyond on Y with X exact at its lowered ceiling.
    expect_refusal("inverse Y=1 refuses Y=2", 2, 1, 1,
                   lower_limit(rx, 2), lower_limit(ry, 1), lower_limit(rz, 1));

    // Causal bypass control and retry after reset: a fresh unforced session
    // reports the real hardware limits and dispatches the same 2x2x1 geometry
    // that the restrictions above refused. The geometry is therefore within
    // the real hardware limits; only the artificial ceiling caused the refusal.
    {
        VulkanFrontend s;
        if (!s.info().available)
            throw std::runtime_error("unforced retry session unavailable: " + s.info().notes);
        if (!s.is_hardware_gpu() || s.info().software_device)
            throw std::runtime_error("unforced retry reopened session is not hardware: " +
                                     s.info().device_name);
        if (!report_matches(s, rx, ry, rz))
            throw std::runtime_error("unforced retry did not reset to real axis limits");
        const auto base = counters();
        const uint64_t d0 = s.completed_dispatches();
        const Plane out = InverseSpatial26(s, level);
        Coverage coverage;
        coverage.compare("unforced retry parity", expected, out);
        if (s.completed_dispatches() != d0 + 1)
            throw std::runtime_error("unforced retry dispatches " +
                                     std::to_string(s.completed_dispatches() - d0));
        const auto after = counters();
        if (after.created - base.created != after.destroyed - base.destroyed)
            throw std::runtime_error("unforced retry resources not balanced");
        std::cout << "PASS inverse unforced retry after reset reported=" << rx << ',' << ry << ',' << rz
                  << " created=" << (after.created - base.created)
                  << " destroyed=" << (after.destroyed - base.destroyed) << " dispatches=1\n";
    }
}
} // namespace

int main(int argc, char** argv) {
    const std::string mode = argc == 2 ? argv[1] : "";
    if (argc > 2 || (argc == 2 && mode != "--invalid-only" && mode != "--expect-no-device" &&
                     mode != "--gpu-required" && mode != "--quarantine-only")) {
        std::cerr << "invalid test argument\n";
        return 1;
    }
    try {
        VulkanFrontend gpu;
        if (mode == "--gpu-required") {
            if (!gpu.info().available)
                throw std::runtime_error("GPU REQUIRED: opened session unavailable: " + gpu.info().notes);
            if (!gpu.is_hardware_gpu() || gpu.info().software_device ||
                gpu.info().device_type < 1u || gpu.info().device_type > 2u)
                throw std::runtime_error("GPU REQUIRED: opened session is not a discrete or integrated GPU: " +
                                         gpu.info().device_name + " type=" +
                                         hypercine::vulkan::DeviceTypeName(gpu.info().device_type));
            if (!gpu.info().device_local_memory)
                throw std::runtime_error("GPU REQUIRED: opened session reports no device-local memory");
        }
        if (mode == "--invalid-only") {
            invalid_inputs(gpu);
            return 0;
        }
        if (mode == "--expect-no-device") {
            if (gpu.info().available) throw std::runtime_error("expected no Vulkan device from the loader");
            try {
                (void)InverseSpatial26(gpu, fixture(3, 3, 0x1337beefu));
            } catch (const InverseSpatial26Unavailable& e) {
                std::cout << "PASS no-device refusal: " << e.what() << '\n';
                return 0;
            }
            throw std::runtime_error("valid inverse succeeded without a device");
        }
        if (mode == "--quarantine-only") {
            if (!gpu.info().available)
                throw InverseSpatial26Unavailable("Vulkan quarantine controls have no usable device: " +
                                                  gpu.info().notes);
            quarantine_controls();
            return 0;
        }
        if (gpu.info().available) quarantine_controls();
        if (gpu.info().available && !gpu.info().software_device &&
            (gpu.info().device_type == 1 || gpu.info().device_type == 2))
            forced_axis_controls(gpu);
        Coverage coverage;
        gpu_parity(gpu, coverage);
        if (!coverage.positive || !coverage.negative || !coverage.padding ||
            std::find(coverage.regions.begin(), coverage.regions.end(), 0) != coverage.regions.end())
            throw std::runtime_error("missing signed, padding or edge/corner coverage");
        const auto& device = gpu.info();
        std::cout << "Vulkan device: " << device.device_name << " vendor=" << std::hex << device.vendor_id
                  << " device=" << device.device_id << " driver(raw)=" << device.driver_version
                  << " api(raw)=" << device.api_version << std::dec << '\n' << gpu.ShaderFingerprint();
        std::cout << "PASS generic 2-6 dispatches=" << coverage.dispatches
                  << " positive=" << coverage.positive << " negative=" << coverage.negative
                  << " output-padding=" << coverage.padding << '\n';
        std::cout << "Active samples by region (top-left to bottom-right):";
        for (auto count : coverage.regions) std::cout << ' ' << count;
        std::cout << '\n';
        return 0;
    } catch (const InverseSpatial26Unavailable& e) {
        const bool optional = argc == 1 || mode == "--quarantine-only";
        std::cerr << (optional ? "SKIP: " : "FAIL: ") << e.what() << '\n';
        return optional ? 77 : 1;
    } catch (const std::exception& e) {
        std::cerr << "FAIL: " << e.what() << '\n';
        return 1;
    }
}
