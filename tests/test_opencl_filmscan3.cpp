// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Independent CPU <-> OpenCL parity harness for the #421 P1 stage slice.
//
// Contract:
//   * compares every Y/Cr/Cb p10 sample and every unquantized L1 LL/LH/HL/HH
//     value against the SDK-free CPU reference, with zero tolerance;
//   * a "--gpu-required" run fails closed when no OpenCL device is usable; it
//     never falls back to a CPU implementation and never skips silently;
//   * output padding and guard zones must stay byte-identical, so a kernel that
//     writes outside the active extent is caught even if the active samples
//     happen to match;
//   * negative controls assert the specific exception type for null, odd,
//     undersized and over-budget arguments;
//   * the requested device class is enforced: CpuOnly/GpuOnly refuse instead of
//     silently degrading.
//
// Exit codes: 0 = PASS, 1 = mismatch/failure, 77 = skipped (no device, optional)

#include "hypercine/opencl_frontend.h"
#include "hypercine/standalone.h"
#include "hypercine/filmscan3.h"
#include "hypercine/wavelet.h"

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <random>
#include <stdexcept>
#include <string>
#include <typeinfo>
#include <vector>

namespace {

int g_failures = 0;

uint64_t fnv1a64(const void* data, size_t n) {
    const auto* p = static_cast<const uint8_t*>(data);
    uint64_t h = 1469598103934665603ull;
    for (size_t i = 0; i < n; ++i) { h ^= p[i]; h *= 1099511628211ull; }
    return h;
}

struct CompareStats {
    uint64_t compared = 0;
};

bool compare_active(const int16_t* cpu, int cpu_stride, const int16_t* gpu, int gpu_stride,
                    int width, int height, const char* label, uint64_t frame) {
    CompareStats stats;
    for (int y = 0; y < height; ++y) {
        for (int x = 0; x < width; ++x) {
            const int16_t expected = cpu[static_cast<size_t>(y) * cpu_stride + x];
            const int16_t actual = gpu[static_cast<size_t>(y) * gpu_stride + x];
            ++stats.compared;
            if (expected != actual) {
                std::printf("MISMATCH frame=%llu,label=%s,x=%d,y=%d,expected=%d,actual=%d\n",
                            static_cast<unsigned long long>(frame), label, x, y,
                            static_cast<int>(expected), static_cast<int>(actual));
                ++g_failures;
                return false;
            }
        }
    }
    return true;
}

std::vector<uint8_t> make_bgra(int w, int h, size_t stride, int pattern, uint32_t seed) {
    std::vector<uint8_t> buf(stride * static_cast<size_t>(h), 0);
    std::mt19937 rng(seed);
    std::uniform_int_distribution<int> noise(0, 255);
    for (int y = 0; y < h; ++y) {
        for (int x = 0; x < w; ++x) {
            uint8_t* p = buf.data() + static_cast<size_t>(y) * stride + static_cast<size_t>(x) * 4;
            switch (pattern) {
                case 0: p[0] = 20; p[1] = 128; p[2] = 200; p[3] = 255; break;
                case 1: p[0] = static_cast<uint8_t>(x); p[1] = static_cast<uint8_t>(y);
                        p[2] = static_cast<uint8_t>(x + y); p[3] = 255; break;
                case 2: p[0] = static_cast<uint8_t>((x * 7 + y * 13) & 0xFF);
                        p[1] = static_cast<uint8_t>((x * 3 - y * 5) & 0xFF);
                        p[2] = static_cast<uint8_t>((x ^ y) & 0xFF); p[3] = 255; break;
                case 3: { bool imp = (x == w / 2 && y == h / 2);
                          p[0] = p[1] = p[2] = imp ? 255 : 0; p[3] = 255; break; }
                case 4: { uint8_t c = ((x / 8 + y / 8) & 1) ? 255 : 0;
                          p[0] = p[1] = p[2] = c; p[3] = 255; break; }
                default: { p[0] = static_cast<uint8_t>(noise(rng));
                           p[1] = static_cast<uint8_t>(noise(rng));
                           p[2] = static_cast<uint8_t>(noise(rng)); p[3] = 255; break; }
            }
        }
    }
    return buf;
}

std::vector<int16_t> make_plane(int w, int h, int stride, int pattern, uint32_t seed) {
    std::vector<int16_t> p(static_cast<size_t>(stride) * h, 0);
    std::mt19937 rng(seed);
    std::uniform_int_distribution<int> full(-32768, 32767);
    std::uniform_int_distribution<int> extreme(0, 1);
    for (int y = 0; y < h; ++y) {
        for (int x = 0; x < w; ++x) {
            int v;
            switch (pattern) {
                case 0: v = 0; break;
                case 1: v = (x * 16 + y * 8) - 4096; break;
                case 2: v = ((x ^ y) * 37) & 0x7FFF; break;
                case 3: v = (x == w / 2 && y == h / 2) ? 32767 : 0; break;
                case 4: v = ((x / 4 + y / 4) & 1) ? 32767 : -32768; break;
                case 5: v = full(rng); break;
                default: v = extreme(rng) ? 32767 : -32768; break;
            }
            p[static_cast<size_t>(y) * stride + x] = static_cast<int16_t>(v);
        }
    }
    return p;
}

// Sentinel-filled output storage with a guard margin on both sides. The active
// area is checked against the reference; every element outside the active area
// (row padding, guard margin, rows past the active height) must still carry the
// sentinel after the call.
constexpr int16_t kSentinel = 0x5A5A;

struct Guarded {
    std::vector<int16_t> storage;
    int16_t* data = nullptr;
    int stride = 0;
    int width = 0;
    int height = 0;
    int margin = 0;

    Guarded(int w, int h, int st, int guard = 64)
        : storage(static_cast<size_t>(h) * st + 2 * guard, kSentinel),
          data(storage.data() + guard), stride(st), width(w), height(h), margin(guard) {}

    bool intact(const char* label, uint64_t frame) const {
        const size_t begin = 0;
        const size_t end = storage.size();
        const size_t active_begin = static_cast<size_t>(margin);
        for (size_t i = begin; i < active_begin; ++i) {
            if (storage[i] != kSentinel) {
                std::printf("GUARD CORRUPTION frame=%llu,label=%s,index=%zu,before\n",
                            static_cast<unsigned long long>(frame), label, i);
                ++g_failures;
                return false;
            }
        }
        for (int y = 0; y < height; ++y) {
            const size_t row = active_begin + static_cast<size_t>(y) * stride;
            for (int x = width; x < stride; ++x) {
                if (storage[row + static_cast<size_t>(x)] != kSentinel) {
                    std::printf("GUARD CORRUPTION frame=%llu,label=%s,row=%d,x=%d (row padding)\n",
                                static_cast<unsigned long long>(frame), label, y, x);
                    ++g_failures;
                    return false;
                }
            }
        }
        const size_t active_end = active_begin + static_cast<size_t>(height) * stride;
        for (size_t i = active_end; i < end; ++i) {
            if (storage[i] != kSentinel) {
                std::printf("GUARD CORRUPTION frame=%llu,label=%s,index=%zu,after\n",
                            static_cast<unsigned long long>(frame), label, i);
                ++g_failures;
                return false;
            }
        }
        return true;
    }
};

int run_color(hypercine::opencl::OpenClFrontend& cl, int w, int h, int pattern,
              size_t pad_bytes, uint32_t seed, uint64_t frame) {
    const size_t stride = static_cast<size_t>(w) * 4 + pad_bytes;
    auto bgra = make_bgra(w, h, stride, pattern, seed);

    const int y_stride = ((w + 7) & ~7) + 8;
    const int c_stride = (((w / 2) + 7) & ~7) + 8;
    Guarded y(w, h, y_stride), cr(w / 2, h, c_stride), cb(w / 2, h, c_stride);

    auto cpu = hypercine::standalone::ConvertFilmScan3Bgra(
        bgra.data(), bgra.size(), w, h, stride);
    cl.ConvertBgra(bgra.data(), bgra.size(), w, h, stride,
                   y.data, y_stride, cr.data, cb.data, c_stride);

    bool ok = true;
    ok &= compare_active(cpu[0].pixels.data(), cpu[0].stride, y.data, y_stride, w, h, "Y", frame);
    ok &= compare_active(cpu[1].pixels.data(), cpu[1].stride, cr.data, c_stride, w / 2, h,
                         "Cr", frame);
    ok &= compare_active(cpu[2].pixels.data(), cpu[2].stride, cb.data, c_stride, w / 2, h,
                         "Cb", frame);
    ok &= y.intact("Y", frame);
    ok &= cr.intact("Cr", frame);
    ok &= cb.intact("Cb", frame);
    if (ok) {
        std::printf("color PASS pattern=%d %dx%d pad=%zu in=%016llx\n", pattern, w, h, pad_bytes,
                    static_cast<unsigned long long>(fnv1a64(bgra.data(), bgra.size())));
    }
    return ok ? 0 : 1;
}

int run_horizontal(hypercine::opencl::OpenClFrontend& cl, int w, int h, int pattern,
                   int pad, uint32_t seed, uint64_t frame) {
    const int stride = w + pad;
    auto src = make_plane(w, h, stride, pattern, seed);
    const int half = w / 2;
    const int ostride = half + 8;
    Guarded low(half, h, ostride), high(half, h, ostride);

    HyperCine_ForwardHorizontal26_CPU(src.data(), w, h, stride, low.data, ostride,
                                      high.data, ostride);
    // CPU reference writes into the guarded buffers; re-snapshot it before the
    // GPU call overwrites the same storage.
    std::vector<int16_t> cpu_low(low.storage), cpu_high(high.storage);
    std::fill(low.storage.begin(), low.storage.end(), kSentinel);
    std::fill(high.storage.begin(), high.storage.end(), kSentinel);

    cl.ForwardHorizontal26(src.data(), w, h, stride, low.data, ostride, high.data, ostride);

    bool ok = true;
    ok &= compare_active(cpu_low.data() + low.margin, ostride, low.data, ostride, half, h,
                         "lowH", frame);
    ok &= compare_active(cpu_high.data() + high.margin, ostride, high.data, ostride, half, h,
                         "highH", frame);
    ok &= low.intact("lowH", frame);
    ok &= high.intact("highH", frame);
    if (ok) std::printf("horizontal PASS pattern=%d %dx%d pad=%d\n", pattern, w, h, pad);
    return ok ? 0 : 1;
}

int run_vertical(hypercine::opencl::OpenClFrontend& cl, int w, int h, int pattern,
                 int pad, uint32_t seed, uint64_t frame) {
    const int stride = w + pad;
    auto src = make_plane(w, h, stride, pattern, seed);
    const int half = h / 2;
    const int ostride = w + 8;
    Guarded low(w, half, ostride), high(w, half, ostride);

    HyperCine_ForwardVertical26_CPU(src.data(), w, h, stride, low.data, ostride,
                                    high.data, ostride);
    std::vector<int16_t> cpu_low(low.storage), cpu_high(high.storage);
    std::fill(low.storage.begin(), low.storage.end(), kSentinel);
    std::fill(high.storage.begin(), high.storage.end(), kSentinel);

    cl.ForwardVertical26(src.data(), w, h, stride, low.data, ostride, high.data, ostride);

    bool ok = true;
    ok &= compare_active(cpu_low.data() + low.margin, ostride, low.data, ostride, w, half,
                         "lowV", frame);
    ok &= compare_active(cpu_high.data() + high.margin, ostride, high.data, ostride, w, half,
                         "highV", frame);
    ok &= low.intact("lowV", frame);
    ok &= high.intact("highV", frame);
    if (ok) std::printf("vertical PASS pattern=%d %dx%d pad=%d\n", pattern, w, h, pad);
    return ok ? 0 : 1;
}

// Composed L1 parity against ForwardLevel(..., 0), the shared three-level entry.
int run_forward_level(hypercine::opencl::OpenClFrontend& cl, int w, int h, int pattern,
                      uint32_t seed, uint64_t frame) {
    const size_t bstride = static_cast<size_t>(w) * 4;
    auto bgra = make_bgra(w, h, bstride, pattern, seed);
    auto planes = hypercine::standalone::ConvertFilmScan3Bgra(
        bgra.data(), bgra.size(), w, h, bstride);
    auto cpu = hypercine::standalone::ForwardLevel(planes[0], 0);

    const int hw = w / 2, hh = h / 2;
    const int lstride = hw + 8;
    Guarded low(hw, h, lstride), high(hw, h, lstride);
    cl.ForwardHorizontal26(planes[0].pixels.data(), w, h, planes[0].stride,
                           low.data, lstride, high.data, lstride);

    const int bstride_out = hw + 8;
    Guarded ll(hw, hh, bstride_out), lh(hw, hh, bstride_out);
    Guarded hl(hw, hh, bstride_out), hhb(hw, hh, bstride_out);
    cl.ForwardVertical26(low.data, hw, h, lstride, ll.data, bstride_out, hl.data, bstride_out);
    cl.ForwardVertical26(high.data, hw, h, lstride, lh.data, bstride_out, hhb.data, bstride_out);

    bool ok = true;
    ok &= compare_active(cpu.bands[0].pixels.data(), cpu.bands[0].stride, ll.data, bstride_out,
                         hw, hh, "LL", frame);
    ok &= compare_active(cpu.bands[1].pixels.data(), cpu.bands[1].stride, lh.data, bstride_out,
                         hw, hh, "LH", frame);
    ok &= compare_active(cpu.bands[2].pixels.data(), cpu.bands[2].stride, hl.data, bstride_out,
                         hw, hh, "HL", frame);
    ok &= compare_active(cpu.bands[3].pixels.data(), cpu.bands[3].stride, hhb.data, bstride_out,
                         hw, hh, "HH", frame);
    ok &= ll.intact("LL", frame) && lh.intact("LH", frame) &&
          hl.intact("HL", frame) && hhb.intact("HH", frame);
    if (ok) std::printf("forward_level PASS pattern=%d %dx%d composition=H+V\n", pattern, w, h);
    return ok ? 0 : 1;
}

template <class Exception, class Fn>
bool expect_exception(const char* label, Fn&& fn) {
    try {
        fn();
    } catch (const Exception&) {
        std::printf("negative PASS %s (%s)\n", label, typeid(Exception).name());
        return true;
    } catch (const std::exception& e) {
        std::printf("negative FAIL %s: wrong exception type: %s\n", label, e.what());
        ++g_failures;
        return false;
    }
    std::printf("negative FAIL %s: no exception\n", label);
    ++g_failures;
    return false;
}

void negative_controls(hypercine::opencl::OpenClFrontend& cl) {
    const int w = 128, h = 24;
    std::vector<int16_t> y(static_cast<size_t>(w) * h), cr(static_cast<size_t>(w / 2) * h),
        cb(static_cast<size_t>(w / 2) * h);
    std::vector<uint8_t> bgra(static_cast<size_t>(w) * h * 4, 0);

    expect_exception<std::invalid_argument>("null BGRA input", [&] {
        cl.ConvertBgra(nullptr, bgra.size(), w, h, static_cast<size_t>(w) * 4,
                       y.data(), w, cr.data(), cb.data(), w / 2);
    });
    expect_exception<std::invalid_argument>("odd BGRA width", [&] {
        cl.ConvertBgra(bgra.data(), bgra.size(), w + 1, h, static_cast<size_t>(w + 1) * 4,
                       y.data(), w, cr.data(), cb.data(), w / 2);
    });
    expect_exception<std::invalid_argument>("BGRA stride below width*4", [&] {
        cl.ConvertBgra(bgra.data(), bgra.size(), w, h, static_cast<size_t>(w) * 4 - 4,
                       y.data(), w, cr.data(), cb.data(), w / 2);
    });
    expect_exception<std::invalid_argument>("short BGRA buffer", [&] {
        cl.ConvertBgra(bgra.data(), static_cast<size_t>(w) * 4, w, h,
                       static_cast<size_t>(w) * 4, y.data(), w, cr.data(), cb.data(), w / 2);
    });
    expect_exception<std::invalid_argument>("null horizontal input", [&] {
        cl.ForwardHorizontal26(nullptr, w, h, w, y.data(), w / 2, cr.data(), w / 2);
    });
    expect_exception<std::invalid_argument>("horizontal odd width", [&] {
        cl.ForwardHorizontal26(y.data(), w + 1, h, w, cr.data(), (w + 1) / 2, cb.data(),
                               (w + 1) / 2);
    });
    expect_exception<std::invalid_argument>("horizontal stride below width", [&] {
        cl.ForwardHorizontal26(y.data(), w, h, w - 2, cr.data(), w / 2, cb.data(), w / 2);
    });
    expect_exception<std::invalid_argument>("vertical odd height", [&] {
        cl.ForwardVertical26(y.data(), w, h + 1, w, cr.data(), w, cb.data(), w);
    });
    expect_exception<std::invalid_argument>("vertical stride below width", [&] {
        cl.ForwardVertical26(y.data(), w, h, w - 2, cr.data(), w, cb.data(), w);
    });
    // Bounded-budget refusal must happen before any allocation.
    expect_exception<std::length_error>("over-budget horizontal extent", [&] {
        cl.ForwardHorizontal26(y.data(), 8192, 4096, 8192, cr.data(), 4096, cb.data(), 4096);
    });

    const auto cpu = hypercine::opencl::DiscoverDevice(hypercine::opencl::DevicePolicy::CpuOnly);
    if (!cpu.available) {
        expect_exception<std::runtime_error>("CpuOnly refuses without a CPU device", [&] {
            hypercine::opencl::OpenClFrontend refused(hypercine::opencl::DevicePolicy::CpuOnly);
        });
    } else {
        std::printf("negative NOTE CpuOnly device present; refusal arm not applicable\n");
    }
}

} // namespace

int main(int argc, char** argv) {
    bool gpu_required = false;
    for (int i = 1; i < argc; ++i) {
        if (std::strcmp(argv[i], "--gpu-required") == 0) gpu_required = true;
    }

    const auto info = hypercine::opencl::DiscoverDevice(hypercine::opencl::DevicePolicy::PreferGpu);
    if (!info.available) {
        std::printf("OpenCL device unavailable: %s\n", info.notes.c_str());
        if (gpu_required) {
            std::printf("GPU REQUIRED run: FAIL (no OpenCL device)\n");
            return 1;
        }
        std::printf("SKIP (no OpenCL device; not required)\n");
        return 77;
    }

    std::printf("OpenCL platform: %s (%s, %s)\n", info.platform_name.c_str(),
                info.platform_vendor.c_str(), info.platform_version.c_str());
    std::printf("OpenCL device: %s [%s] vendor=0x%04x units=%u max_group=%zu "
                "global=%llu max_alloc=%llu local=%llu\n",
                info.device_name.c_str(), info.device_type.c_str(), info.vendor_id,
                info.max_compute_units, info.max_work_group_size,
                static_cast<unsigned long long>(info.global_mem_bytes),
                static_cast<unsigned long long>(info.max_alloc_bytes),
                static_cast<unsigned long long>(info.local_mem_bytes));
    std::printf("OpenCL versions: device=%s driver=%s c=%s\n", info.device_version.c_str(),
                info.driver_version.c_str(), info.opencl_c_version.c_str());

    try {
        hypercine::opencl::OpenClFrontend cl;
        std::printf("%s\n", cl.KernelFingerprint().c_str());
        if (!cl.BuildLog().empty()) std::printf("build log:\n%s\n", cl.BuildLog().c_str());

        uint64_t frame = 0;
        const int widths[] = {128, 256, 1920};
        const size_t pads[] = {0, 16};

        for (int w : widths) {
            const int h = (w == 1920) ? 1088 : w;
            for (int pattern = 0; pattern <= 5; ++pattern) {
                for (size_t pad : pads) {
                    run_color(cl, w, h, pattern, pad, 0xC0FFEEu + w + pattern, frame++);
                }
            }
        }

        for (int w : widths) {
            const int h = (w == 1920) ? 1088 : w;
            for (int pattern = 0; pattern <= 6; ++pattern) {
                const int pad = (pattern & 1) ? 16 : 0;
                run_horizontal(cl, w, h, pattern, pad, 0xABCDEFu + w + pattern, frame++);
                run_vertical(cl, w, h, pattern, pad, 0x123456u + w + pattern, frame++);
            }
        }

        for (int w : {256, 1920}) {
            const int h = (w == 1920) ? 1088 : 256;
            for (int pattern = 0; pattern <= 5; ++pattern) {
                run_forward_level(cl, w, h, pattern, 0x778899u + w + pattern, frame++);
            }
        }

        negative_controls(cl);

        const auto resources = cl.resources();
        if (resources.buffers_live != 0 || resources.bytes_live != 0) {
            std::printf("RESOURCE FAIL live buffers=%u bytes=%zu\n", resources.buffers_live,
                        resources.bytes_live);
            ++g_failures;
        } else {
            std::printf("resources PASS buffers_created=%u peak_bytes=%zu dispatches=%u reads=%u "
                        "live=0\n",
                        resources.buffers_created, resources.peak_bytes, resources.dispatches,
                        resources.reads);
        }
    } catch (const std::exception& e) {
        std::printf("OpenCL frontend failure: %s\n", e.what());
        return 1;
    }

    if (g_failures) {
        std::printf("RESULT: FAIL (%d failures)\n", g_failures);
        return 1;
    }
    std::printf("RESULT: PASS (all samples bit-exact, guards intact)\n");
    return 0;
}