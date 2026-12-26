// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #34 slice S7: per-device real measurement and measured backend choice.
//
// Every number in the artifact is measured on this host in this process.
// The CPU record and the CUDA record are separate devices; a CPU number is
// never converted into a GPU claim (and the reverse). The CUDA section runs
// the production HyperCine_GpuSlot launch/sync path twice per geometry:
//   - pinned: the slot-owned registered host planes, so transfers are explicit;
//   - pageable: plain caller vectors, so the driver stages the H2D copy and
//     synchronizes with the host; the slot reports those bytes and syncs in
//     HyperCineGpuTiming (h2d_staging_bytes, implicit_sync_count).
// The slot-owned device allocation is checked against the exact byte sum the
// slot allocates for that geometry, so vram_bytes cannot be a placeholder.
// The measured selection seam then ranks the admitted measured devices for the
// same operation, precision and exact geometry by their own measured times.
#include "hypercine/gpu_pyramid.h"
#include "hypercine/wavelet.h"
#include "../src/core/measured_backend_selection.h"
#include "bench_host.h"

#include <cuda_runtime.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <limits>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

#if defined(_MSC_VER)
#include <intrin.h>
#endif

namespace {

using hypercine::standalone::detail::MeasuredBackendKind;
using hypercine::standalone::detail::MeasuredDevice;
using hypercine::standalone::detail::MeasuredOperation;
using hypercine::standalone::detail::MeasuredPrecision;
using hypercine::standalone::detail::MeasuredSelection;
using hypercine::standalone::detail::MeasuredSelectionReason;
using hypercine::standalone::detail::MeasuredSelectionRequest;
using hypercine::standalone::detail::MeasurementKey;
using hypercine::standalone::detail::PerformanceSample;
using hypercine::standalone::detail::SelectFastestMeasuredBackend;

struct Geometry {
    const char* name;
    int width;
    int height;
    int warmup;
    int timed;
};

struct GpuMeasurement {
    bool ok = false;
    double total_ms = 0.0;
    double h2d_ms = 0.0;
    double compute_ms = 0.0;
    double d2h_ms = 0.0;
    double wait_ms = 0.0;
    size_t h2d_bytes = 0;
    size_t d2h_bytes = 0;
    size_t h2d_staging_bytes = 0;
    size_t d2h_staging_bytes = 0;
    size_t vram_bytes = 0;
    int implicit_sync_count = 0;
    int host_sync_count = 0;
    int band_count = 0;
    int runs = 0;
    std::string error;
};

struct CpuMeasurement {
    bool ok = false;
    double total_ms = 0.0;
    int runs = 0;
    std::string error;
};

struct SelectionRecord {
    int width = 0;
    int height = 0;
    MeasuredSelection selection;
    bool cpu_measured = false;
    bool cuda_measured = false;
    double cpu_ms = 0.0;
    double cuda_ms = 0.0;
};

double NowMs() {
    using clock = std::chrono::steady_clock;
    return std::chrono::duration<double, std::milli>(clock::now().time_since_epoch()).count();
}

std::string CpuModelName() {
#if defined(_MSC_VER)
    int info[4] = {-1};
    char brand[0x40] = {};
    __cpuid(info, 0x80000000);
    const unsigned int extended = static_cast<unsigned int>(info[0]);
    if (extended >= 0x80000004u) {
        __cpuid(reinterpret_cast<int*>(brand), 0x80000002);
        __cpuid(reinterpret_cast<int*>(brand + 16), 0x80000003);
        __cpuid(reinterpret_cast<int*>(brand + 32), 0x80000004);
        std::string text(brand);
        const size_t first = text.find_first_not_of(' ');
        const size_t last = text.find_last_not_of(' ');
        if (first == std::string::npos) return "x86_64 CPU";
        return text.substr(first, last - first + 1);
    }
#endif
    return "x86_64 CPU";
}

std::string JsonEscape(const std::string& text) {
    std::string out;
    out.reserve(text.size() + 8);
    for (char ch : text) {
        switch (ch) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (static_cast<unsigned char>(ch) < 0x20) {
                    char buffer[8] = {};
                    std::snprintf(buffer, sizeof(buffer), "\\u%04x", ch & 0xff);
                    out += buffer;
                } else {
                    out += ch;
                }
        }
    }
    return out;
}

const char* KindName(MeasuredBackendKind kind) {
    switch (kind) {
        case MeasuredBackendKind::CpuScalar: return "cpu_scalar";
        case MeasuredBackendKind::Cuda: return "cuda";
        case MeasuredBackendKind::Metal: return "metal";
        case MeasuredBackendKind::Vulkan: return "vulkan";
    }
    return "unknown";
}

const char* ReasonName(MeasuredSelectionReason reason) {
    switch (reason) {
        case MeasuredSelectionReason::None: return "none";
        case MeasuredSelectionReason::InvalidRequest: return "invalid_request";
        case MeasuredSelectionReason::NoCandidates: return "no_candidates";
        case MeasuredSelectionReason::NoAdmittedCandidate: return "no_admitted_candidate";
        case MeasuredSelectionReason::DuplicateMeasurement: return "duplicate_measurement";
        case MeasuredSelectionReason::InvalidMeasurement: return "invalid_measurement";
        case MeasuredSelectionReason::NoMeasuredSample: return "no_measured_sample";
        case MeasuredSelectionReason::AmbiguousTie: return "ambiguous_tie";
    }
    return "unknown";
}

void FillPlane(int16_t* plane, int width, int height, int channel) {
    for (int y = 0; y < height; ++y) {
        for (int x = 0; x < width; ++x) {
            const int value = ((x * 31 + y * 17 + channel * 7) % 2041) - 1020;
            plane[static_cast<size_t>(y) * static_cast<size_t>(width) + static_cast<size_t>(x)] =
                static_cast<int16_t>(value);
        }
    }
}

size_t PlaneElements(int width, int height) {
    return static_cast<size_t>(width) * static_cast<size_t>(height);
}

// Exactly the device bytes HyperCine_GpuSlotCreate allocates for this geometry.
size_t ExpectedSlotVramBytes(int width, int height) {
    size_t bytes = PlaneElements(width, height) * 4u;  // d_bgra
    bytes += 2u * PlaneElements(width / 2, height) * sizeof(int16_t);  // d_horiz_low/high
    for (int channel = 0; channel < 3; ++channel) {
        int w = (channel == 0) ? width : width / 2;
        int h = height;
        bytes += PlaneElements(w, h) * sizeof(int16_t);  // source plane
        for (int level = 0; level < 3; ++level) {
            const int bw = w / 2;
            const int bh = h / 2;
            bytes += 4u * PlaneElements(bw, bh) * sizeof(int16_t);  // four band buffers
            for (int band = 0; band < 4; ++band) {
                bytes += 3u * sizeof(int);  // d_minmax
                if (band != 0 || level == 2) {
                    bytes += PlaneElements(bw, bh);  // d_i8 for published bands
                }
            }
            w = bw;
            h = bh;
        }
    }
    return bytes;
}

void ExpectedTransferShape(int width, int height, size_t* h2d_bytes, size_t* d2h_bytes,
                           int* band_count) {
    size_t h2d = 0;
    size_t d2h = 0;
    int published = 0;
    for (int channel = 0; channel < 3; ++channel) {
        int w = (channel == 0) ? width : width / 2;
        int h = height;
        h2d += PlaneElements(w, h) * sizeof(int16_t);
        for (int level = 0; level < 3; ++level) {
            const int bw = w / 2;
            const int bh = h / 2;
            for (int band = 0; band < 4; ++band) {
                if (band != 0 || level == 2) {
                    d2h += PlaneElements(bw, bh) * sizeof(int16_t);
                    ++published;
                }
            }
            w = bw;
            h = bh;
        }
    }
    if (h2d_bytes) *h2d_bytes = h2d;
    if (d2h_bytes) *d2h_bytes = d2h;
    if (band_count) *band_count = published;
}

GpuMeasurement MeasureGpu(int width, int height, bool pageable, int warmup, int timed) {
    GpuMeasurement result;
    HyperCineGpuSlot* slot = HyperCine_GpuSlotCreate(width, height);
    if (!slot) {
        result.error = "HyperCine_GpuSlotCreate failed";
        return result;
    }

    int widths[3] = {width, width / 2, width / 2};
    int heights[3] = {height, height, height};
    int prescale[3] = {0, 0, 0};
    int quant[36];
    for (int& value : quant) value = 1;  // identity: both devices run the plain 2-6 pyramid

    std::vector<std::vector<int16_t>> pageable_planes;
    const int16_t* planes[3] = {};
    if (pageable) {
        pageable_planes.resize(3);
        for (int channel = 0; channel < 3; ++channel) {
            pageable_planes[channel].resize(PlaneElements(widths[channel], heights[channel]));
            FillPlane(pageable_planes[channel].data(), widths[channel], heights[channel], channel);
            planes[channel] = pageable_planes[channel].data();
        }
    } else {
        for (int channel = 0; channel < 3; ++channel) {
            int capacity = 0;
            int16_t* host = HyperCine_GpuSlotHostPlane(slot, channel, &capacity);
            if (!host || capacity < static_cast<int>(PlaneElements(widths[channel], heights[channel]))) {
                HyperCine_GpuSlotDestroy(slot);
                result.error = "slot host plane unavailable";
                return result;
            }
            FillPlane(host, widths[channel], heights[channel], channel);
            planes[channel] = host;
        }
    }

    const size_t expected_h2d_checked = PlaneElements(width, height) * 2u + 2u * PlaneElements(width / 2, height) * 2u;
    size_t expected_h2d = 0;
    size_t expected_d2h = 0;
    int expected_bands = 0;
    ExpectedTransferShape(width, height, &expected_h2d, &expected_d2h, &expected_bands);
    if (expected_h2d != expected_h2d_checked) {
        HyperCine_GpuSlotDestroy(slot);
        result.error = "transfer shape helpers disagree";
        return result;
    }
    const size_t expected_vram = ExpectedSlotVramBytes(width, height);

    double total_sum = 0.0, h2d_sum = 0.0, compute_sum = 0.0, d2h_sum = 0.0, wait_sum = 0.0;
    for (int run = 0; run < warmup + timed; ++run) {
        const double start = NowMs();
        const int launch = HyperCine_GpuSlotLaunch(slot, planes, widths, heights, prescale, quant, 1);
        if (launch != 0) {
            HyperCine_GpuSlotDestroy(slot);
            result.error = "HyperCine_GpuSlotLaunch failed";
            return result;
        }
        HyperCineGpuTiming timing{};
        const int sync = HyperCine_GpuSlotSync(slot, &timing);
        const double elapsed = NowMs() - start;
        if (sync != 0) {
            HyperCine_GpuSlotDestroy(slot);
            result.error = "HyperCine_GpuSlotSync failed";
            return result;
        }
        if (!std::isfinite(timing.h2d_ms) || !std::isfinite(timing.compute_ms) ||
            !std::isfinite(timing.d2h_ms) || !std::isfinite(timing.wait_ms) ||
            timing.h2d_ms < 0.0f || timing.compute_ms < 0.0f || timing.d2h_ms < 0.0f ||
            timing.wait_ms < 0.0f) {
            HyperCine_GpuSlotDestroy(slot);
            result.error = "slot reported a non-finite or negative timing";
            return result;
        }
        const bool shape_ok = timing.h2d_bytes == expected_h2d &&
                              timing.d2h_bytes == expected_d2h &&
                              timing.band_count == expected_bands &&
                              timing.vram_bytes == expected_vram &&
                              timing.vram_bytes > 0 &&
                              timing.host_sync_count == 1;
        const bool copies_ok = pageable
            ? (timing.h2d_staging_bytes == expected_h2d && timing.d2h_staging_bytes == 0 &&
               timing.implicit_sync_count == 3)
            : (timing.h2d_staging_bytes == 0 && timing.d2h_staging_bytes == 0 &&
               timing.implicit_sync_count == 0);
        if (!shape_ok || !copies_ok) {
            HyperCine_GpuSlotDestroy(slot);
            result.error = "slot timing accounting disagreed with the geometry";
            return result;
        }
        result.h2d_bytes = timing.h2d_bytes;
        result.d2h_bytes = timing.d2h_bytes;
        result.h2d_staging_bytes = timing.h2d_staging_bytes;
        result.d2h_staging_bytes = timing.d2h_staging_bytes;
        result.implicit_sync_count = timing.implicit_sync_count;
        result.host_sync_count = timing.host_sync_count;
        result.vram_bytes = timing.vram_bytes;
        result.band_count = timing.band_count;
        if (run >= warmup) {
            total_sum += elapsed;
            h2d_sum += timing.h2d_ms;
            compute_sum += timing.compute_ms;
            d2h_sum += timing.d2h_ms;
            wait_sum += timing.wait_ms;
        }
    }
    HyperCine_GpuSlotDestroy(slot);

    result.runs = timed;
    result.total_ms = total_sum / timed;
    result.h2d_ms = h2d_sum / timed;
    result.compute_ms = compute_sum / timed;
    result.d2h_ms = d2h_sum / timed;
    result.wait_ms = wait_sum / timed;
    result.ok = std::isfinite(result.total_ms) && result.total_ms > 0.0;
    if (!result.ok) result.error = "non-positive average total time";
    return result;
}

struct CpuWorkspace {
    std::vector<int16_t> planes[3];
    std::vector<int16_t> low[3][3];
    std::vector<int16_t> high[3][3];
    std::vector<int16_t> ll[3][3];
    std::vector<int16_t> lh[3][3];
    std::vector<int16_t> hl[3][3];
    std::vector<int16_t> hh[3][3];
};

bool RunCpuPyramid(CpuWorkspace& workspace, int width, int height) {
    for (int channel = 0; channel < 3; ++channel) {
        int w = (channel == 0) ? width : width / 2;
        int h = height;
        const int16_t* src = workspace.planes[channel].data();
        for (int level = 0; level < 3; ++level) {
            const int hw = w / 2;
            const int hh = h / 2;
            if (HyperCine_ForwardHorizontal26_CPU(
                    src, w, h, w,
                    workspace.low[channel][level].data(), hw,
                    workspace.high[channel][level].data(), hw) != HYPERCINE_STATUS_SUCCESS) {
                return false;
            }
            if (HyperCine_ForwardVertical26_CPU(
                    workspace.low[channel][level].data(), hw, h, hw,
                    workspace.ll[channel][level].data(), hw,
                    workspace.hl[channel][level].data(), hw) != HYPERCINE_STATUS_SUCCESS) {
                return false;
            }
            if (HyperCine_ForwardVertical26_CPU(
                    workspace.high[channel][level].data(), hw, h, hw,
                    workspace.lh[channel][level].data(), hw,
                    workspace.hh[channel][level].data(), hw) != HYPERCINE_STATUS_SUCCESS) {
                return false;
            }
            src = workspace.ll[channel][level].data();
            w = hw;
            h = hh;
        }
    }
    return true;
}

CpuMeasurement MeasureCpu(int width, int height, int warmup, int timed) {
    CpuMeasurement result;
    CpuWorkspace workspace;
    for (int channel = 0; channel < 3; ++channel) {
        int w = (channel == 0) ? width : width / 2;
        int h = height;
        workspace.planes[channel].resize(PlaneElements(w, h));
        FillPlane(workspace.planes[channel].data(), w, h, channel);
        for (int level = 0; level < 3; ++level) {
            const int hw = w / 2;
            const int hh = h / 2;
            workspace.low[channel][level].resize(PlaneElements(hw, h));
            workspace.high[channel][level].resize(PlaneElements(hw, h));
            workspace.ll[channel][level].resize(PlaneElements(hw, hh));
            workspace.lh[channel][level].resize(PlaneElements(hw, hh));
            workspace.hl[channel][level].resize(PlaneElements(hw, hh));
            workspace.hh[channel][level].resize(PlaneElements(hw, hh));
            w = hw;
            h = hh;
        }
    }
    double total_sum = 0.0;
    for (int run = 0; run < warmup + timed; ++run) {
        const double start = NowMs();
        const bool ok = RunCpuPyramid(workspace, width, height);
        const double elapsed = NowMs() - start;
        if (!ok) {
            result.error = "CPU scalar pyramid returned an error";
            return result;
        }
        if (run >= warmup) total_sum += elapsed;
    }
    result.runs = timed;
    result.total_ms = total_sum / timed;
    result.ok = std::isfinite(result.total_ms) && result.total_ms > 0.0;
    if (!result.ok) result.error = "non-positive average CPU total time";
    return result;
}

}  // namespace

int main(int argc, char** argv) {
    std::string json_path = "benchmarks/results/media_measurement.json";
    for (int i = 1; i < argc; ++i) {
        const std::string argument = argv[i];
        if (!argument.empty() && argument[0] != '-') {
            json_path = argument;
        }
    }

    if (!HyperCine_IsCUDAAvailable()) {
        std::cerr << "CUDA runtime not available; the NVIDIA device cannot be measured\n";
        return 1;
    }
    HyperCineCUDADeviceInfo device_info{};
    if (HyperCine_GetCUDADeviceInfo(&device_info) != HYPERCINE_STATUS_SUCCESS) {
        std::cerr << "HyperCine_GetCUDADeviceInfo failed\n";
        return 1;
    }
    cudaDeviceProp properties{};
    if (cudaGetDeviceProperties(&properties, 0) != cudaSuccess) {
        std::cerr << "cudaGetDeviceProperties failed\n";
        return 1;
    }
    const std::string cpu_model = CpuModelName();
    const int thread_count = static_cast<int>(std::thread::hardware_concurrency());

    const Geometry geometries[] = {
        {"128x24", 128, 24, 2, 8},
        {"1280x720", 1280, 720, 2, 6},
        {"1920x1080", 1920, 1080, 2, 6},
        {"3840x2160", 3840, 2160, 1, 3},
    };

    std::vector<std::string> measurement_json;
    std::vector<SelectionRecord> selections;
    bool failed = false;
    std::string failure;

    std::cout << std::fixed << std::setprecision(3);
    std::cout << "=== HyperCine media measurement (issue #34 S7) ===\n";
    std::cout << "CPU: " << cpu_model << " (" << thread_count << " threads)\n";
    std::cout << "CUDA device 0: " << device_info.device_name
              << " | compute " << device_info.major << '.' << device_info.minor
              << " | " << device_info.multiprocessor_count << " SMs"
              << " | VRAM " << device_info.total_global_mem
              << " | driver " << device_info.cuda_driver_version
              << " | runtime " << device_info.cuda_runtime_version << "\n";

    for (const Geometry& geometry : geometries) {
        const GpuMeasurement pinned = MeasureGpu(geometry.width, geometry.height, false,
                                                 geometry.warmup, geometry.timed);
        if (!pinned.ok) {
            failed = true;
            failure = std::string("pinned GPU measurement failed at ") + geometry.name + ": " + pinned.error;
            break;
        }
        const GpuMeasurement pageable = MeasureGpu(geometry.width, geometry.height, true,
                                                   geometry.warmup, geometry.timed);
        if (!pageable.ok) {
            failed = true;
            failure = std::string("pageable GPU measurement failed at ") + geometry.name + ": " + pageable.error;
            break;
        }
        const CpuMeasurement cpu = MeasureCpu(geometry.width, geometry.height,
                                              geometry.warmup, geometry.timed);
        if (!cpu.ok) {
            failed = true;
            failure = std::string("CPU measurement failed at ") + geometry.name + ": " + cpu.error;
            break;
        }

        std::cout << geometry.name
                  << " | cuda pinned total=" << pinned.total_ms << " ms"
                  << " (h2d=" << pinned.h2d_ms << " compute=" << pinned.compute_ms
                  << " d2h=" << pinned.d2h_ms << " wait=" << pinned.wait_ms << ")"
                  << " vram=" << pinned.vram_bytes << " B"
                  << " | cuda pageable total=" << pageable.total_ms << " ms"
                  << " (staging=" << pageable.h2d_staging_bytes << " B, implicit_syncs="
                  << pageable.implicit_sync_count << ")"
                  << " | cpu total=" << cpu.total_ms << " ms\n";

        std::ostringstream pinned_entry;
        pinned_entry << std::fixed << std::setprecision(6);
        pinned_entry << "    {\n"
                     << "      \"device_id\": \"cuda0\",\n"
                     << "      \"kind\": \"cuda\",\n"
                     << "      \"device_index\": 0,\n"
                     << "      \"operation\": \"wavelet_pyramid\",\n"
                     << "      \"precision\": \"int16\",\n"
                     << "      \"width\": " << geometry.width << ",\n"
                     << "      \"height\": " << geometry.height << ",\n"
                     << "      \"input_mode\": \"pinned\",\n"
                     << "      \"classification\": \"measured\",\n"
                     << "      \"runs\": " << pinned.runs << ",\n"
                     << "      \"total_ms\": " << pinned.total_ms << ",\n"
                     << "      \"h2d_ms\": " << pinned.h2d_ms << ",\n"
                     << "      \"compute_ms\": " << pinned.compute_ms << ",\n"
                     << "      \"d2h_ms\": " << pinned.d2h_ms << ",\n"
                     << "      \"wait_ms\": " << pinned.wait_ms << ",\n"
                     << "      \"h2d_bytes\": " << pinned.h2d_bytes << ",\n"
                     << "      \"d2h_bytes\": " << pinned.d2h_bytes << ",\n"
                     << "      \"h2d_staging_bytes\": " << pinned.h2d_staging_bytes << ",\n"
                     << "      \"d2h_staging_bytes\": " << pinned.d2h_staging_bytes << ",\n"
                     << "      \"implicit_sync_count\": " << pinned.implicit_sync_count << ",\n"
                     << "      \"host_sync_count\": " << pinned.host_sync_count << ",\n"
                     << "      \"vram_bytes\": " << pinned.vram_bytes << ",\n"
                     << "      \"band_count\": " << pinned.band_count << "\n"
                     << "    }";
        std::ostringstream pageable_entry;
        pageable_entry << std::fixed << std::setprecision(6);
        pageable_entry << "    {\n"
                       << "      \"device_id\": \"cuda0\",\n"
                       << "      \"kind\": \"cuda\",\n"
                       << "      \"device_index\": 0,\n"
                       << "      \"operation\": \"wavelet_pyramid\",\n"
                       << "      \"precision\": \"int16\",\n"
                       << "      \"width\": " << geometry.width << ",\n"
                       << "      \"height\": " << geometry.height << ",\n"
                       << "      \"input_mode\": \"pageable\",\n"
                       << "      \"classification\": \"measured\",\n"
                       << "      \"runs\": " << pageable.runs << ",\n"
                       << "      \"total_ms\": " << pageable.total_ms << ",\n"
                       << "      \"h2d_ms\": " << pageable.h2d_ms << ",\n"
                       << "      \"compute_ms\": " << pageable.compute_ms << ",\n"
                       << "      \"d2h_ms\": " << pageable.d2h_ms << ",\n"
                       << "      \"wait_ms\": " << pageable.wait_ms << ",\n"
                       << "      \"h2d_bytes\": " << pageable.h2d_bytes << ",\n"
                       << "      \"d2h_bytes\": " << pageable.d2h_bytes << ",\n"
                       << "      \"h2d_staging_bytes\": " << pageable.h2d_staging_bytes << ",\n"
                       << "      \"d2h_staging_bytes\": " << pageable.d2h_staging_bytes << ",\n"
                       << "      \"implicit_sync_count\": " << pageable.implicit_sync_count << ",\n"
                       << "      \"host_sync_count\": " << pageable.host_sync_count << ",\n"
                       << "      \"vram_bytes\": " << pageable.vram_bytes << ",\n"
                       << "      \"band_count\": " << pageable.band_count << "\n"
                       << "    }";
        std::ostringstream cpu_entry;
        cpu_entry << std::fixed << std::setprecision(6);
        cpu_entry << "    {\n"
                  << "      \"device_id\": \"cpu0\",\n"
                  << "      \"kind\": \"cpu_scalar\",\n"
                  << "      \"device_index\": 0,\n"
                  << "      \"operation\": \"wavelet_pyramid\",\n"
                  << "      \"precision\": \"int16\",\n"
                  << "      \"width\": " << geometry.width << ",\n"
                  << "      \"height\": " << geometry.height << ",\n"
                  << "      \"input_mode\": \"host\",\n"
                  << "      \"classification\": \"measured\",\n"
                  << "      \"runs\": " << cpu.runs << ",\n"
                  << "      \"total_ms\": " << cpu.total_ms << ",\n"
                  << "      \"compute_ms\": " << cpu.total_ms << "\n"
                  << "    }";
        measurement_json.push_back(pinned_entry.str());
        measurement_json.push_back(pageable_entry.str());
        measurement_json.push_back(cpu_entry.str());

        MeasurementKey key;
        key.operation = MeasuredOperation::WaveletPyramid;
        key.precision = MeasuredPrecision::Int16;
        key.width = geometry.width;
        key.height = geometry.height;
        MeasuredSelectionRequest request;
        request.key = key;
        request.candidates.push_back(MeasuredDevice{MeasuredBackendKind::CpuScalar, 0, true});
        request.candidates.push_back(MeasuredDevice{MeasuredBackendKind::Cuda, 0, true});
        PerformanceSample cpu_sample;
        cpu_sample.key = key;
        cpu_sample.kind = MeasuredBackendKind::CpuScalar;
        cpu_sample.device_index = 0;
        cpu_sample.measured = true;
        cpu_sample.milliseconds = cpu.total_ms;
        PerformanceSample cuda_sample;
        cuda_sample.key = key;
        cuda_sample.kind = MeasuredBackendKind::Cuda;
        cuda_sample.device_index = 0;
        cuda_sample.measured = true;
        cuda_sample.milliseconds = pinned.total_ms;  // pinned mode is the resident-path sample
        request.samples.push_back(cpu_sample);
        request.samples.push_back(cuda_sample);
        SelectionRecord record;
        record.width = geometry.width;
        record.height = geometry.height;
        record.selection = SelectFastestMeasuredBackend(request);
        record.cpu_measured = cpu.ok;
        record.cuda_measured = pinned.ok;
        record.cpu_ms = cpu.total_ms;
        record.cuda_ms = pinned.total_ms;
        selections.push_back(record);
        if (record.selection.selected()) {
            std::cout << "  selection: " << KindName(record.selection.kind) << " device "
                      << record.selection.device_index << " at "
                      << record.selection.milliseconds << " ms\n";
        } else {
            std::cout << "  selection: refused (" << ReasonName(record.selection.reason) << ")\n";
        }
    }

    if (failed) {
        std::cerr << "Media measurement failed: " << failure << "\n";
        return 1;
    }

    std::ostringstream out;
    out << std::fixed << std::setprecision(6);
    out << "{\n";
    out << "  \"tool\": \"benchmark_media_measurement\",\n";
    out << "  \"schema\": \"hypercine.media_measurement.v1\",\n";
    out << "  \"scope\": \"measured on this host in this process; CPU and CUDA records are separate devices and never converted into each other\",\n";
    out << "  \"operation\": \"wavelet_pyramid\",\n";
    out << "  \"precision\": \"int16\",\n";
    out << "  \"configuration\": {\n";
    out << "    \"pyramid_levels\": 3,\n";
    out << "    \"channels\": 3,\n";
    out << "    \"prescale\": [0, 0, 0],\n";
    out << "    \"quant\": \"identity (all divisors 1)\",\n";
    out << "    \"pattern\": \"deterministic ((x*31+y*17+c*7) mod 2041) - 1020\",\n";
    out << "    \"gpu_launch\": \"HyperCine_GpuSlotLaunch(async) + HyperCine_GpuSlotSync\",\n";
    out << "    \"cpu_path\": \"HyperCine_ForwardHorizontal26_CPU + HyperCine_ForwardVertical26_CPU, 3 levels x 3 channels\",\n";
    out << "    \"gpu_selection_sample\": \"pinned input_mode total_ms\"\n";
    out << "  },\n";
    out << "  \"system\": {\n";
    out << "    \"cpu_model\": \"" << JsonEscape(cpu_model) << "\",\n";
    out << "    \"thread_count\": " << thread_count << ",\n";
    out << "    \"gpu_model\": \"" << JsonEscape(device_info.device_name) << "\",\n";
    out << "    \"compute_capability\": \"" << device_info.major << '.' << device_info.minor << "\",\n";
    out << "    \"cuda_driver_version\": " << device_info.cuda_driver_version << ",\n";
    out << "    \"cuda_runtime_version\": " << device_info.cuda_runtime_version << ",\n";
    out << "    \"gpu_total_vram_bytes\": " << device_info.total_global_mem << ",\n";
    hypercine::bench::WriteCompilerField(out);
    out << "    \"build_type\": \"" << hypercine::bench::BuildTypeName("Release") << "\"\n";
    out << "  },\n";
    out << "  \"devices\": [\n";
    out << "    {\n";
    out << "      \"device_id\": \"cpu0\",\n";
    out << "      \"kind\": \"cpu_scalar\",\n";
    out << "      \"device_index\": 0,\n";
    out << "      \"name\": \"" << JsonEscape(cpu_model) << "\",\n";
    out << "      \"classification\": \"measured\"\n";
    out << "    },\n";
    out << "    {\n";
    out << "      \"device_id\": \"cuda0\",\n";
    out << "      \"kind\": \"cuda\",\n";
    out << "      \"device_index\": 0,\n";
    out << "      \"name\": \"" << JsonEscape(device_info.device_name) << "\",\n";
    out << "      \"compute_capability\": \"" << device_info.major << '.' << device_info.minor << "\",\n";
    out << "      \"multiprocessor_count\": " << device_info.multiprocessor_count << ",\n";
    out << "      \"total_vram_bytes\": " << device_info.total_global_mem << ",\n";
    out << "      \"classification\": \"measured\"\n";
    out << "    }\n";
    out << "  ],\n";
    out << "  \"measurements\": [\n";
    for (size_t i = 0; i < measurement_json.size(); ++i) {
        out << measurement_json[i] << (i + 1 < measurement_json.size() ? ",\n" : "\n");
    }
    out << "  ],\n";
    out << "  \"selection\": [\n";
    for (size_t i = 0; i < selections.size(); ++i) {
        const SelectionRecord& record = selections[i];
        out << "    {\n";
        out << "      \"operation\": \"wavelet_pyramid\",\n";
        out << "      \"precision\": \"int16\",\n";
        out << "      \"width\": " << record.width << ",\n";
        out << "      \"height\": " << record.height << ",\n";
        out << "      \"status\": \"" << (record.selection.selected() ? "selected" : "refused") << "\",\n";
        out << "      \"reason\": \"" << ReasonName(record.selection.reason) << "\",\n";
        if (record.selection.selected()) {
            out << "      \"kind\": \"" << KindName(record.selection.kind) << "\",\n";
            out << "      \"device_index\": " << record.selection.device_index << ",\n";
            out << "      \"milliseconds\": " << record.selection.milliseconds << ",\n";
        } else {
            out << "      \"kind\": null,\n";
            out << "      \"device_index\": null,\n";
            out << "      \"milliseconds\": null,\n";
        }
        out << "      \"cpu_sample_ms\": " << record.cpu_ms << ",\n";
        out << "      \"cuda_sample_ms\": " << record.cuda_ms << "\n";
        out << "    }" << (i + 1 < selections.size() ? ",\n" : "\n");
    }
    out << "  ]\n";
    out << "}\n";

    if (!hypercine::bench::WriteCompleteFile(json_path, out.str())) {
        std::cerr << "Media measurement artifact was not written as a regular file: " << json_path << "\n";
        return 1;
    }
    std::cout << "Saved media measurement to: " << json_path << "\n";
    return 0;
}
