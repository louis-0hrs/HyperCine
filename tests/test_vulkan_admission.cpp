// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Deterministic admission controls for the Vulkan P1 frontend (#419).
//
// No Vulkan, no device, no driver: every case here is a plain function call, so
// the same binary runs everywhere including a host with no loader installed.
//
// The five memory masks and the two stride cases are the exact set named in the
// issue body. Each rejection case is paired with the positive control that must
// still be accepted, so a guard that rejects everything is not a pass.
//
// Exit 0 = every case behaved as specified. Exit 1 = at least one case did not.

#include "../src/vulkan/vulkan_admission.h"

#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <memory>
#include <string>
#include <thread>
#include <vector>

namespace {

int g_failures = 0;
int g_cases = 0;

void expect_ok(const char* name, const char* got) {
    ++g_cases;
    if (got != nullptr) {
        std::printf("FAIL %-52s expected accepted, got \"%s\"\n", name, got);
        ++g_failures;
    }
}

void expect_code(const char* name, const char* got, const char* want) {
    ++g_cases;
    if (got == nullptr) {
        std::printf("FAIL %-52s expected \"%s\", got accepted\n", name, want);
        ++g_failures;
        return;
    }
    if (std::strcmp(got, want) != 0) {
        std::printf("FAIL %-52s expected \"%s\", got \"%s\"\n", name, want, got);
        ++g_failures;
    }
}

// ---------------------------------------------------------------------------
// Memory type selection: the issue's five masks, with coherent type 0,
// host-visible-only type 1, and visible+coherent type 2.
//
// A mask says which types are legal for THIS buffer. Picking a type globally is
// the defect; these cases make the wrong answer observable.
// ---------------------------------------------------------------------------
constexpr uint32_t kCoherent = 0x1u;         // HOST_VISIBLE | HOST_COHERENT
constexpr uint32_t kVisibleOnly = 0x2u;      // HOST_VISIBLE only
constexpr uint32_t kDeviceLocal = 0x4u;      // neither

void memory_type_cases() {
    const uint32_t flags[3] = {kCoherent, kVisibleOnly, kDeviceLocal};
    const uint32_t req = kCoherent;

    // Mask 1: only type 0 is legal and it satisfies the requirement.
    expect_ok("memmask 1 -> type 0", nullptr);
    if (hypercine::vulkan::admission::select_memory_type(3, flags, 0x1u, req, 0u) != 0) {
        std::printf("FAIL %-52s got a different type index\n", "memmask 1 -> type 0");
        ++g_failures;
    }
    ++g_cases;

    // Mask 2: type 0 is forbidden for this buffer; only visible-only type 1 is
    // legal, so the request must be REFUSED rather than handed type 0.
    ++g_cases;
    if (hypercine::vulkan::admission::select_memory_type(3, flags, 0x2u, req, 0u) != -1) {
        std::printf("FAIL %-52s accepted a type that is not coherent\n", "memmask 2 -> refuse");
        ++g_failures;
    }

    // Mask 4: only device-local type 2 is legal -> refuse.
    ++g_cases;
    if (hypercine::vulkan::admission::select_memory_type(3, flags, 0x4u, req, 0u) != -1) {
        std::printf("FAIL %-52s accepted a device-local-only buffer\n", "memmask 4 -> refuse");
        ++g_failures;
    }

    // Mask 0: the driver allows no type at all -> refuse.
    ++g_cases;
    if (hypercine::vulkan::admission::select_memory_type(3, flags, 0x0u, req, 0u) != -1) {
        std::printf("FAIL %-52s accepted an empty mask\n", "memmask 0 -> refuse");
        ++g_failures;
    }

    // Mask 3: types 0 and 1 are legal; the first coherent one (0) wins.
    ++g_cases;
    if (hypercine::vulkan::admission::select_memory_type(3, flags, 0x3u, req, 0u) != 0) {
        std::printf("FAIL %-52s did not prefer the coherent type\n", "memmask 3 -> type 0");
        ++g_failures;
    }

    // The original selector returned type 0 for every one of the five masks.
    // These two lines state that the new one does not.
    const int32_t with_mask2 = hypercine::vulkan::admission::select_memory_type(3, flags, 0x2u, req, 0u);
    const int32_t with_mask4 = hypercine::vulkan::admission::select_memory_type(3, flags, 0x4u, req, 0u);
    ++g_cases;
    if (with_mask2 == 0 || with_mask4 == 0) {
        std::printf("FAIL %-52s the global type leaked through\n", "memmask discrimination");
        ++g_failures;
    }

    // A forbidden-flag argument must also be honoured (used for device-local).
    ++g_cases;
    if (hypercine::vulkan::admission::select_memory_type(3, flags, 0x3u, kVisibleOnly, 0u) != 1) {
        std::printf("FAIL %-52s visible-only requirement picked the wrong type\n", "memmask 3 visible-only");
        ++g_failures;
    }
    ++g_cases;
    if (hypercine::vulkan::admission::select_memory_type(3, flags, 0x3u, 0u, kCoherent) != 1) {
        std::printf("FAIL %-52s forbidden flag was ignored\n", "memmask 3 forbid coherent");
        ++g_failures;
    }
    // Type count above 32 must not shift into undefined bit positions.
    ++g_cases;
    if (hypercine::vulkan::admission::select_memory_type(64, flags, 0xFFFFFFFFu, req, 0u) != 0) {
        std::printf("FAIL %-52s type count > 32 mishandled\n", "memmask count clamp");
        ++g_failures;
    }
    // A null property array is refused, not dereferenced.
    ++g_cases;
    if (hypercine::vulkan::admission::select_memory_type(3, nullptr, 0x1u, req, 0u) != -1) {
        std::printf("FAIL %-52s null property array accepted\n", "memmask null flags");
        ++g_failures;
    }
}

// ---------------------------------------------------------------------------
// Checked arithmetic.
// ---------------------------------------------------------------------------
void arithmetic_cases() {
    uint64_t out = 0;
    ++g_cases;
    if (!hypercine::vulkan::admission::mul_overflows_u64(UINT64_MAX, 2u, &out)) {
        std::printf("FAIL %-52s max*2 did not overflow\n", "arith mul overflow");
        ++g_failures;
    }
    ++g_cases;
    if (hypercine::vulkan::admission::mul_overflows_u64(0u, UINT64_MAX, &out) || out != 0) {
        std::printf("FAIL %-52s 0*max mishandled\n", "arith mul zero");
        ++g_failures;
    }
    ++g_cases;
    if (hypercine::vulkan::admission::mul_overflows_u64(1ull << 31, 1ull << 31, &out) || out != (1ull << 62)) {
        std::printf("FAIL %-52s 2^31*2^31 must be representable\n", "arith mul 2^62 edge");
        ++g_failures;
    }
    ++g_cases;
    if (!hypercine::vulkan::admission::mul_overflows_u64(1ull << 32, 1ull << 32, &out)) {
        std::printf("FAIL %-52s 2^32*2^32 must overflow\n", "arith mul 2^64 edge");
        ++g_failures;
    }
    ++g_cases;
    if (!hypercine::vulkan::admission::add_overflows_u64(UINT64_MAX, 1u, &out)) {
        std::printf("FAIL %-52s max+1 did not overflow\n", "arith add overflow");
        ++g_failures;
    }
}

// A base color request that must be accepted, so each case below can break
// exactly one field.
struct ColorFixture {
    std::vector<uint8_t> data;
    std::vector<int16_t> y, cr, cb;
    hypercine::vulkan::admission::ConvertRequest req;

    ColorFixture(int w, int h) {
        data.assign(static_cast<size_t>(w) * 4u * static_cast<size_t>(h), 0x80);
        y.assign(static_cast<size_t>(w) * h, 0);
        cr.assign(static_cast<size_t>(w / 2) * h, 0);
        cb.assign(static_cast<size_t>(w / 2) * h, 0);
        req.data = data.data();
        req.bytes = data.size();
        req.width = w;
        req.height = h;
        req.stride = static_cast<size_t>(w) * 4u;
        req.y = y.data();
        req.y_stride = w;
        req.cr = cr.data();
        req.cb = cb.data();
        req.c_stride = w / 2;
    }
};

void color_cases() {
    using namespace hypercine::vulkan::admission;

    {
        ColorFixture f(128, 64);
        expect_ok("color tight 128x64", check_convert(f.req, nullptr));
    }
    {
        // Positive control with padding on every plane.
        ColorFixture f(128, 64);
        const int pad = 16;
        f.data.assign(static_cast<size_t>(128 + pad) * 4u * 64u, 0x80);
        f.y.assign(static_cast<size_t>(128 + pad) * 64u, 0);
        f.cr.assign(static_cast<size_t>(64 + pad) * 64u, 0);
        f.cb.assign(static_cast<size_t>(64 + pad) * 64u, 0);
        f.req.data = f.data.data();
        f.req.bytes = f.data.size();
        f.req.stride = static_cast<size_t>(128 + pad) * 4u;
        f.req.y = f.y.data();
        f.req.y_stride = 128 + pad;
        f.req.cr = f.cr.data();
        f.req.cb = f.cb.data();
        f.req.c_stride = 64 + pad;
        expect_ok("color padded 128+16 / 64+16", check_convert(f.req, nullptr));
    }

    // The two stride cases named in the issue.
    {
        ColorFixture f(128, 64);
        f.req.c_stride = 64 - 1;   // short chroma stride: previously silently widened on the device side
        expect_code("chroma stride short of width/2", check_convert(f.req, nullptr), "chroma-stride-too-small");
    }
    {
        ColorFixture f(128, 64);
        f.req.y_stride = 128 - 1;
        expect_code("luma stride short of width", check_convert(f.req, nullptr), "luma-stride-too-small");
    }
    {
        ColorFixture f(6, 2);
        f.data.assign(static_cast<size_t>(5) * 4u * 2u, 0x80);
        f.req.data = f.data.data();
        f.req.bytes = f.data.size();
        f.req.stride = 5u * 4u;   // source stride 5 pixels, width 6
        expect_code("source stride 5 for width 6", check_convert(f.req, nullptr), "source-stride-too-small");
    }

    // Null / zero / negative / odd.
    {
        ColorFixture f(128, 64);
        f.req.data = nullptr;
        expect_code("null input", check_convert(f.req, nullptr), "null-input");
    }
    {
        ColorFixture f(128, 64);
        f.req.y = nullptr;
        expect_code("null luma plane", check_convert(f.req, nullptr), "null-luma-plane");
    }
    {
        ColorFixture f(128, 64);
        f.req.cr = nullptr;
        expect_code("null chroma plane", check_convert(f.req, nullptr), "null-chroma-plane");
    }
    {
        ColorFixture f(128, 64);
        f.req.cb = nullptr;
        expect_code("null second chroma plane", check_convert(f.req, nullptr), "null-chroma-plane");
    }
    {
        ColorFixture f(128, 64);
        f.req.width = 0;
        expect_code("zero width", check_convert(f.req, nullptr), "color-width-too-small");
    }
    {
        ColorFixture f(128, 64);
        f.req.width = -128;
        expect_code("negative width", check_convert(f.req, nullptr), "color-width-too-small");
    }
    {
        ColorFixture f(128, 64);
        f.req.height = 0;
        expect_code("zero height", check_convert(f.req, nullptr), "height-too-small");
    }
    {
        ColorFixture f(128, 64);
        f.req.height = -1;
        expect_code("negative height", check_convert(f.req, nullptr), "height-too-small");
    }
    {
        ColorFixture f(127, 64);
        expect_code("odd color width", check_convert(f.req, nullptr), "odd-color-width");
    }
    {
        ColorFixture f(128, 64);
        f.req.bytes = f.data.size() - 4;
        expect_code("input bytes one pixel short", check_convert(f.req, nullptr), "source-bytes-too-small");
    }

    // Overflow: a stride that cannot be multiplied by the height.
    {
        ColorFixture f(128, 64);
        f.req.height = 0x7FFFFFFF;
        f.req.bytes = SIZE_MAX;
        f.req.stride = UINT64_MAX / 2u;
        const char* c = check_convert(f.req, nullptr);
        ++g_cases;
        if (c == nullptr || std::strcmp(c, "size-overflow") != 0) {
            std::printf("FAIL %-52s expected \"size-overflow\", got \"%s\"\n",
                        "stride*height overflow", c ? c : "accepted");
            ++g_failures;
        }
    }

    // Device limits: the same request that passes must be refused when the
    // reported maxStorageBufferRange is smaller than its largest buffer.
    {
        ColorFixture f(128, 64);
        Limits lim;
        lim.max_storage_buffer_range = 4096;
        lim.max_compute_workgroup_invocations = 64;
        f.req.limits = lim;
        uint64_t peak = 0;
        expect_code("buffer over maxStorageBufferRange", check_convert(f.req, &peak),
                    "exceeds-max-storage-buffer-range");
        ++g_cases;
        if (peak <= 4096) {
            std::printf("FAIL %-52s reported peak %llu does not exceed the limit\n",
                        "peak buffer reporting", static_cast<unsigned long long>(peak));
            ++g_failures;
        }
    }
    {
        ColorFixture f(128, 64);
        Limits lim;
        lim.max_compute_workgroup_invocations = 32;   // below the shaders' 8x8
        f.req.limits = lim;
        expect_code("workgroup limit below 64", check_convert(f.req, nullptr),
                    "exceeds-max-compute-workgroup-invocations");
    }
    {
        // Unknown limits (all zero) must not reject a valid request.
        ColorFixture f(128, 64);
        f.req.limits = Limits{};
        expect_ok("unknown limits are not enforced", check_convert(f.req, nullptr));
    }
}

struct WaveletFixture {
    std::vector<int16_t> src, low, high;
    hypercine::vulkan::admission::WaveletRequest req;

    WaveletFixture(int w, int h) {
        src.assign(static_cast<size_t>(w) * h, 0);
        low.assign(static_cast<size_t>(w / 2) * h, 0);
        high.assign(static_cast<size_t>(w / 2) * h, 0);
        req.src = src.data();
        req.width = w;
        req.height = h;
        req.src_stride = w;
        req.low = low.data();
        req.low_stride = w / 2;
        req.high = high.data();
        req.high_stride = w / 2;
    }
};

void wavelet_horizontal_cases() {
    using namespace hypercine::vulkan::admission;

    {
        WaveletFixture f(128, 64);
        expect_ok("wavelet h tight 128x64", check_wavelet_horizontal(f.req, nullptr));
    }
    {
        WaveletFixture f(128, 64);
        f.req.src_stride = 128 + 8;
        f.src.assign(static_cast<size_t>(136) * 64, 0);
        f.req.src = f.src.data();
        f.req.low_stride = 72;
        f.low.assign(static_cast<size_t>(72) * 64, 0);
        f.req.low = f.low.data();
        f.req.high_stride = 72;
        f.high.assign(static_cast<size_t>(72) * 64, 0);
        f.req.high = f.high.data();
        expect_ok("wavelet h padded", check_wavelet_horizontal(f.req, nullptr));
    }
    {
        WaveletFixture f(128, 64);
        f.req.src_stride = 127;
        expect_code("wavelet h source stride 127 for width 128",
                    check_wavelet_horizontal(f.req, nullptr), "source-stride-too-small");
    }
    {
        WaveletFixture f(128, 64);
        f.req.low_stride = 63;
        expect_code("wavelet h low stride short", check_wavelet_horizontal(f.req, nullptr),
                    "low-stride-too-small");
    }
    {
        WaveletFixture f(128, 64);
        f.req.high_stride = 63;
        expect_code("wavelet h high stride short", check_wavelet_horizontal(f.req, nullptr),
                    "high-stride-too-small");
    }
    {
        WaveletFixture f(128, 64);
        f.req.src = nullptr;
        expect_code("wavelet h null source", check_wavelet_horizontal(f.req, nullptr), "null-source-plane");
    }
    {
        WaveletFixture f(128, 64);
        f.req.low = nullptr;
        expect_code("wavelet h null low", check_wavelet_horizontal(f.req, nullptr), "null-low-plane");
    }
    {
        WaveletFixture f(128, 64);
        f.req.high = nullptr;
        expect_code("wavelet h null high", check_wavelet_horizontal(f.req, nullptr), "null-high-plane");
    }
    {
        WaveletFixture f(4, 64);
        expect_code("wavelet h width below 6", check_wavelet_horizontal(f.req, nullptr), "width-too-small");
    }
    {
        WaveletFixture f(129, 64);
        expect_code("wavelet h odd width", check_wavelet_horizontal(f.req, nullptr), "odd-width");
    }
    {
        WaveletFixture f(128, 64);
        // Keep the planes allocated: an empty vector can yield a null data()
        // pointer, which would trip the null-plane guard instead of the height
        // guard and make the case prove the wrong thing.
        f.req.height = 0;
        expect_code("wavelet h zero height", check_wavelet_horizontal(f.req, nullptr), "height-too-small");
    }
}

void wavelet_vertical_cases() {
    using namespace hypercine::vulkan::admission;

    // Vertical output planes are width x (height/2), so their stride is bounded
    // by the width, not by half of it.
    auto vertical_fixture = [](int w, int h) {
        WaveletFixture f(w, h);
        f.low.assign(static_cast<size_t>(w) * (h / 2 ? h / 2 : 1), 0);
        f.high.assign(static_cast<size_t>(w) * (h / 2 ? h / 2 : 1), 0);
        f.req.low = f.low.data();
        f.req.high = f.high.data();
        f.req.low_stride = w;
        f.req.high_stride = w;
        return f;
    };

    {
        auto f = vertical_fixture(128, 64);
        expect_ok("wavelet v tight 128x64", check_wavelet_vertical(f.req, nullptr));
    }
    {
        auto f = vertical_fixture(128, 64);
        f.req.src_stride = 127;
        expect_code("wavelet v source stride 127 for width 128",
                    check_wavelet_vertical(f.req, nullptr), "source-stride-too-small");
    }
    {
        auto f = vertical_fixture(128, 64);
        f.req.low_stride = 127;
        expect_code("wavelet v low stride short", check_wavelet_vertical(f.req, nullptr),
                    "low-stride-too-small");
    }
    {
        auto f = vertical_fixture(128, 64);
        f.req.high_stride = 127;
        expect_code("wavelet v high stride short", check_wavelet_vertical(f.req, nullptr),
                    "high-stride-too-small");
    }
    {
        auto f = vertical_fixture(128, 64);
        f.req.high = nullptr;
        expect_code("wavelet v null high", check_wavelet_vertical(f.req, nullptr), "null-high-plane");
    }
    {
        auto f = vertical_fixture(128, 64);
        f.req.height = 5;
        expect_code("wavelet v height below 6", check_wavelet_vertical(f.req, nullptr), "height-too-small");
    }
    {
        auto f = vertical_fixture(128, 64);
        f.req.height = 63;
        expect_code("wavelet v odd height", check_wavelet_vertical(f.req, nullptr), "odd-height");
    }
    {
        auto f = vertical_fixture(128, 64);
        f.req.width = 0;
        expect_code("wavelet v zero width", check_wavelet_vertical(f.req, nullptr), "width-too-small");
    }
}

// ---------------------------------------------------------------------------
// Dispatch geometry and per-axis device limits (final #423 review follow-up).
//
// The same pure calculation is used by admission and by the recording call, so
// these cases prove the exact ceiling division, all three VkPhysicalDeviceLimits
// maxComputeWorkGroupCount axes (including Z) and the one-beyond rejections that
// the color/horizontal/vertical callers depend on.
// ---------------------------------------------------------------------------
using hypercine::vulkan::admission::Limits;
using hypercine::vulkan::admission::DispatchGeometry;

void expect_geometry(const char* name, const char* got, const DispatchGeometry& g,
                     uint64_t x, uint64_t y, uint64_t z) {
    ++g_cases;
    if (got != nullptr) {
        std::printf("FAIL %-52s expected accepted, got \"%s\"\n", name, got);
        ++g_failures;
        return;
    }
    if (g.x != x || g.y != y || g.z != z) {
        std::printf("FAIL %-52s expected (%llu,%llu,%llu), got (%llu,%llu,%llu)\n", name,
                    static_cast<unsigned long long>(x), static_cast<unsigned long long>(y),
                    static_cast<unsigned long long>(z), static_cast<unsigned long long>(g.x),
                    static_cast<unsigned long long>(g.y), static_cast<unsigned long long>(g.z));
        ++g_failures;
    }
}

void expect_geometry_zero(const char* name, const char* got, const char* want,
                          const DispatchGeometry& g) {
    ++g_cases;
    if (got == nullptr) {
        std::printf("FAIL %-52s expected \"%s\", got accepted\n", name, want);
        ++g_failures;
        return;
    }
    if (std::strcmp(got, want) != 0) {
        std::printf("FAIL %-52s expected \"%s\", got \"%s\"\n", name, want, got);
        ++g_failures;
        return;
    }
    if (g.x != 0 || g.y != 0 || g.z != 0) {
        std::printf("FAIL %-52s refusal left geometry (%llu,%llu,%llu)\n", name,
                    static_cast<unsigned long long>(g.x),
                    static_cast<unsigned long long>(g.y),
                    static_cast<unsigned long long>(g.z));
        ++g_failures;
    }
}

void expect_u64(const char* name, uint64_t got, uint64_t want) {
    ++g_cases;
    if (got != want) {
        std::printf("FAIL %-52s expected %llu, got %llu\n", name,
                    static_cast<unsigned long long>(want),
                    static_cast<unsigned long long>(got));
        ++g_failures;
    }
}

Limits axis_limits(uint64_t x, uint64_t y, uint64_t z,
                   uint64_t storage = 1ull << 27, uint64_t invocations = 64) {
    Limits lim;
    lim.max_storage_buffer_range = storage;
    lim.max_compute_workgroup_invocations = invocations;
    lim.max_compute_work_group_count[0] = x;
    lim.max_compute_work_group_count[1] = y;
    lim.max_compute_work_group_count[2] = z;
    return lim;
}

void resident_cases() {
    using namespace hypercine::vulkan::admission;
    Limits limits{};
    ResidentPlan plan{};
    const auto exact = plan_resident(128, 24, 2, 256, limits, plan);
    expect_geometry("resident color", exact, plan.color, 16, 3, 1);
    expect_geometry("resident horizontal", exact, plan.horizontal, 8, 3, 1);
    expect_geometry("resident vertical", exact, plan.vertical, 8, 2, 1);

    // All single-frame descriptors start at zero. At frame 1 the
    // smallest compact stride is 130*24 = 3120, aligned to 16 but not 256.
    expect_ok("resident no frame offset", plan_resident(130, 24, 1, 256, limits, plan));
    expect_ok("resident aligned band offset", plan_resident(130, 24, 2, 16, limits, plan));
    const auto bad = plan_resident(130, 24, 2, 256, limits, plan);
    expect_geometry_zero("resident alignment clears color", bad, "storage-offset-alignment",
                         plan.color);
    expect_geometry_zero("resident alignment clears horizontal", bad, "storage-offset-alignment",
                         plan.horizontal);
    expect_geometry_zero("resident alignment clears vertical", bad, "storage-offset-alignment",
                         plan.vertical);
    // 144*24 leaves a 128-byte remainder while both 2x and 4x strides fit.
    expect_code("resident band alone unaligned", plan_resident(144, 24, 2, 256, limits, plan),
                "storage-offset-alignment");
    expect_code("resident missing alignment", plan_resident(128, 24, 2, 0, limits, plan),
                "storage-offset-alignment");
    limits.max_compute_work_group_count[0] = 15;
    expect_code("resident X too small", plan_resident(128, 24, 2, 256, limits, plan),
                "exceeds-max-compute-work-group-count-x");
    limits.max_compute_work_group_count[0] = 16;
    limits.max_compute_work_group_count[1] = 2;
    expect_code("resident mixed exact X, Y too small", plan_resident(128, 24, 2, 256, limits, plan),
                "exceeds-max-compute-work-group-count-y");
    limits.max_compute_work_group_count[1] = 3;
    limits.max_compute_work_group_count[2] = 1;
    expect_ok("resident retry at exact limits", plan_resident(128, 24, 2, 256, limits, plan));
    limits.max_compute_workgroup_invocations = 63;
    expect_code("resident workgroup size", plan_resident(128, 24, 2, 256, limits, plan),
                "exceeds-max-compute-workgroup-invocations");
}

void dispatch_geometry_cases() {
    using namespace hypercine::vulkan::admission;

    DispatchGeometry g;
    expect_geometry("plan 8x8x1 -> 1x1x1", plan_dispatch(8, 8, 1, Limits{}, &g), g, 1, 1, 1);
    expect_geometry("plan 1x1x1 -> 1x1x1", plan_dispatch(1, 1, 1, Limits{}, &g), g, 1, 1, 1);
    expect_geometry("plan 9x17x2 ceiling", plan_dispatch(9, 17, 2, Limits{}, &g), g, 2, 3, 2);
    expect_geometry("plan 16x16x1 exact", plan_dispatch(16, 16, 1, Limits{}, &g), g, 2, 2, 1);
    expect_geometry("plan unknown axes not enforced",
                    plan_dispatch(24, 24, 2, Limits{}, &g), g, 3, 3, 2);

    expect_code("plan zero X work items", plan_dispatch(0, 8, 1, Limits{}, &g),
                "zero-work-items");
    expect_code("plan zero Y work items", plan_dispatch(8, 0, 1, Limits{}, &g),
                "zero-work-items");
    expect_code("plan zero Z work items", plan_dispatch(8, 8, 0, Limits{}, &g),
                "zero-work-items");
    g = DispatchGeometry{7, 7, 7};
    expect_geometry_zero("plan zero Z clears output", plan_dispatch(8, 8, 0, Limits{}, &g),
                         "zero-work-items", g);
    expect_code("plan ceil addition overflow", plan_dispatch(UINT64_MAX, 8, 1, Limits{}, &g),
                "dispatch-overflow");

    // Each axis is checked independently at exact limit and one beyond.
    Limits lim = axis_limits(2, 3, 2);
    expect_geometry("plan all axes exact limit", plan_dispatch(16, 24, 2, lim, &g), g, 2, 3, 2);
    lim = axis_limits(1, 3, 2);
    g = DispatchGeometry{9, 9, 9};
    expect_geometry_zero("plan X one beyond", plan_dispatch(16, 24, 2, lim, &g),
                         "exceeds-max-compute-work-group-count-x", g);
    lim = axis_limits(2, 2, 2);
    expect_geometry_zero("plan Y one beyond", plan_dispatch(16, 24, 2, lim, &g),
                         "exceeds-max-compute-work-group-count-y", g);
    lim = axis_limits(2, 3, 1);
    expect_geometry_zero("plan Z one beyond", plan_dispatch(16, 24, 2, lim, &g),
                         "exceeds-max-compute-work-group-count-z", g);
    lim = axis_limits(2, 3, 2);
    expect_geometry("plan Z at limit", plan_dispatch(16, 24, 2, lim, &g), g, 2, 3, 2);

    // vkCmdDispatch records uint32 group counts. UINT32_MAX groups is the
    // largest representable geometry; one more must be refused even when the
    // device limits are unknown (or above UINT32_MAX).
    constexpr uint64_t kMaxU32Groups = UINT32_MAX;
    const uint64_t x_items_at_max = (uint64_t{1} << 35) - kLocalSizeX;
    expect_geometry("plan X UINT32_MAX groups",
                    plan_dispatch(x_items_at_max, 8, 1, Limits{}, &g), g,
                    kMaxU32Groups, 1, 1);
    g = DispatchGeometry{7, 7, 7};
    expect_geometry_zero("plan X UINT32_MAX+1 groups",
                         plan_dispatch(x_items_at_max + 1, 8, 1, Limits{}, &g),
                         "dispatch-geometry-overflow", g);
    expect_geometry("plan Y UINT32_MAX groups",
                    plan_dispatch(8, x_items_at_max, 1, Limits{}, &g), g,
                    1, kMaxU32Groups, 1);
    g = DispatchGeometry{7, 7, 7};
    expect_geometry_zero("plan Y UINT32_MAX+1 groups",
                         plan_dispatch(8, x_items_at_max + 1, 1, Limits{}, &g),
                         "dispatch-geometry-overflow", g);
    expect_geometry("plan Z UINT32_MAX groups",
                    plan_dispatch(8, 8, kMaxU32Groups, Limits{}, &g), g,
                    1, 1, kMaxU32Groups);
    g = DispatchGeometry{7, 7, 7};
    expect_geometry_zero("plan Z UINT32_MAX+1 groups",
                         plan_dispatch(8, 8, static_cast<uint64_t>(kMaxU32Groups) + 1u,
                                       Limits{}, &g),
                         "dispatch-geometry-overflow", g);
    lim = axis_limits(1ull << 33, 1ull << 33, 1ull << 33);
    g = DispatchGeometry{7, 7, 7};
    expect_geometry_zero("plan X above UINT32_MAX under huge limit",
                         plan_dispatch(x_items_at_max + 1, 8, 1, lim, &g),
                         "dispatch-geometry-overflow", g);

    ++g_cases;
    if (plan_dispatch(8, 8, 1, Limits{}, nullptr) != nullptr) {
        std::printf("FAIL %-52s null geometry pointer rejected\n", "plan null output pointer");
        ++g_failures;
    }
}

void restrict_axis_limit_cases() {
    using namespace hypercine::vulkan::admission;
    expect_u64("restrict zero ceiling keeps actual", restrict_axis_limit(65535, 0), 65535);
    expect_u64("restrict ceiling below actual lowers", restrict_axis_limit(65535, 2), 2);
    expect_u64("restrict ceiling equal actual", restrict_axis_limit(65535, 65535), 65535);
    expect_u64("restrict ceiling above actual clamps", restrict_axis_limit(65535, 65536), 65535);
    expect_u64("restrict unknown actual takes ceiling", restrict_axis_limit(0, 2), 2);
    expect_u64("restrict unknown actual zero ceiling", restrict_axis_limit(0, 0), 0);
    expect_u64("restrict one above actual clamps", restrict_axis_limit(1, 2), 1);
}

void color_axis_limit_cases() {
    using namespace hypercine::vulkan::admission;
    DispatchGeometry g;

    {
        ColorFixture f(128, 64);
        f.req.limits = axis_limits(16, 8, 1);
        uint64_t peak = 0;
        expect_geometry("color axis exact 16x8x1",
                        check_convert(f.req, &peak, &g), g, 16, 8, 1);
        ++g_cases;
        if (peak == 0) {
            std::printf("FAIL %-52s peak not reported\n", "color axis exact peak");
            ++g_failures;
        }
    }
    {
        // Padded positive control: padding changes bytes, not dispatch geometry.
        ColorFixture f(128, 64);
        const int pad = 16;
        f.data.assign(static_cast<size_t>(128 + pad) * 4u * 64u, 0x80);
        f.y.assign(static_cast<size_t>(128 + pad) * 64u, 0);
        f.cr.assign(static_cast<size_t>(64 + pad) * 64u, 0);
        f.cb.assign(static_cast<size_t>(64 + pad) * 64u, 0);
        f.req.data = f.data.data();
        f.req.bytes = f.data.size();
        f.req.stride = static_cast<size_t>(128 + pad) * 4u;
        f.req.y = f.y.data();
        f.req.y_stride = 128 + pad;
        f.req.cr = f.cr.data();
        f.req.cb = f.cb.data();
        f.req.c_stride = 64 + pad;
        f.req.limits = axis_limits(16, 8, 1);
        expect_geometry("color padded axis exact 16x8x1",
                        check_convert(f.req, nullptr, &g), g, 16, 8, 1);
    }
    {
        ColorFixture f(128, 64);
        f.req.limits = axis_limits(15, 8, 1);
        g = DispatchGeometry{3, 3, 3};
        expect_geometry_zero("color X guard one below 16", check_convert(f.req, nullptr, &g),
                             "exceeds-max-compute-work-group-count-x", g);
    }
    {
        ColorFixture f(128, 64);
        f.req.limits = axis_limits(16, 7, 1);
        g = DispatchGeometry{3, 3, 3};
        expect_geometry_zero("color Y guard one below 8", check_convert(f.req, nullptr, &g),
                             "exceeds-max-compute-work-group-count-y", g);
    }
    {
        ColorFixture f(128, 64);
        f.req.limits = axis_limits(16, 8, 1);
        expect_geometry("color Z limit one accepts z=1",
                        check_convert(f.req, nullptr, &g), g, 16, 8, 1);
    }

    // The exact X boundary from the #423 review: 524280/8 = 65535 is legal,
    // 524282 and 524288 reach group count 65536.
    {
        ColorFixture f(524280, 1);
        f.req.limits = axis_limits(65535, 65535, 65535);
        expect_geometry("color width 524280 X=65535",
                        check_convert(f.req, nullptr, &g), g, 65535, 1, 1);
    }
    {
        ColorFixture f(524282, 1);
        f.req.limits = axis_limits(65535, 65535, 65535);
        g = DispatchGeometry{9, 9, 9};
        expect_geometry_zero("color width 524282 X=65536", check_convert(f.req, nullptr, &g),
                             "exceeds-max-compute-work-group-count-x", g);
    }
    {
        ColorFixture f(524288, 1);
        f.req.limits = axis_limits(65535, 65535, 65535);
        expect_geometry_zero("color width 524288 X=65536", check_convert(f.req, nullptr, &g),
                             "exceeds-max-compute-work-group-count-x", g);
    }
    {
        ColorFixture f(8, 524280);
        f.req.limits = axis_limits(65535, 65535, 65535);
        expect_geometry("color height 524280 Y=65535",
                        check_convert(f.req, nullptr, &g), g, 1, 65535, 1);
    }
    {
        ColorFixture f(8, 524281);
        f.req.limits = axis_limits(65535, 65535, 65535);
        g = DispatchGeometry{9, 9, 9};
        expect_geometry_zero("color height 524281 Y=65536",
                             check_convert(f.req, nullptr, &g),
                             "exceeds-max-compute-work-group-count-y", g);
    }
}

void wavelet_horizontal_axis_limit_cases() {
    using namespace hypercine::vulkan::admission;
    DispatchGeometry g;

    {
        WaveletFixture f(128, 64);
        f.req.limits = axis_limits(8, 8, 1);
        expect_geometry("wavelet h axis exact 8x8x1",
                        check_wavelet_horizontal(f.req, nullptr, &g), g, 8, 8, 1);
    }
    {
        WaveletFixture f(128, 64);
        f.req.src_stride = 136;
        f.src.assign(static_cast<size_t>(136) * 64, 0);
        f.req.src = f.src.data();
        f.req.low_stride = 72;
        f.low.assign(static_cast<size_t>(72) * 64, 0);
        f.req.low = f.low.data();
        f.req.high_stride = 72;
        f.high.assign(static_cast<size_t>(72) * 64, 0);
        f.req.high = f.high.data();
        f.req.limits = axis_limits(8, 8, 1);
        expect_geometry("wavelet h padded axis exact 8x8x1",
                        check_wavelet_horizontal(f.req, nullptr, &g), g, 8, 8, 1);
    }
    {
        WaveletFixture f(128, 64);
        f.req.limits = axis_limits(7, 8, 1);
        g = DispatchGeometry{3, 3, 3};
        expect_geometry_zero("wavelet h X guard one below 8",
                             check_wavelet_horizontal(f.req, nullptr, &g),
                             "exceeds-max-compute-work-group-count-x", g);
    }
    {
        WaveletFixture f(128, 64);
        f.req.limits = axis_limits(8, 7, 1);
        g = DispatchGeometry{3, 3, 3};
        expect_geometry_zero("wavelet h Y guard one below 8",
                             check_wavelet_horizontal(f.req, nullptr, &g),
                             "exceeds-max-compute-work-group-count-y", g);
    }

    // Half dimension boundary: (width/2)/8 = 524280/8 = 65535.
    {
        WaveletFixture f(1048560, 1);
        f.req.limits = axis_limits(65535, 65535, 65535);
        expect_geometry("wavelet h width 1048560 X=65535",
                        check_wavelet_horizontal(f.req, nullptr, &g), g, 65535, 1, 1);
    }
    {
        WaveletFixture f(1048562, 1);
        f.req.limits = axis_limits(65535, 65535, 65535);
        g = DispatchGeometry{9, 9, 9};
        expect_geometry_zero("wavelet h width 1048562 X=65536",
                             check_wavelet_horizontal(f.req, nullptr, &g),
                             "exceeds-max-compute-work-group-count-x", g);
    }
    {
        WaveletFixture f(1048576, 1);
        f.req.limits = axis_limits(65535, 65535, 65535);
        expect_geometry_zero("wavelet h width 1048576 X=65536",
                             check_wavelet_horizontal(f.req, nullptr, &g),
                             "exceeds-max-compute-work-group-count-x", g);
    }
    {
        WaveletFixture f(8, 524280);
        f.req.limits = axis_limits(65535, 65535, 65535);
        expect_geometry("wavelet h height 524280 Y=65535",
                        check_wavelet_horizontal(f.req, nullptr, &g), g, 1, 65535, 1);
    }
    {
        WaveletFixture f(8, 524281);
        f.req.limits = axis_limits(65535, 65535, 65535);
        g = DispatchGeometry{9, 9, 9};
        expect_geometry_zero("wavelet h height 524281 Y=65536",
                             check_wavelet_horizontal(f.req, nullptr, &g),
                             "exceeds-max-compute-work-group-count-y", g);
    }
}

void wavelet_vertical_axis_limit_cases() {
    using namespace hypercine::vulkan::admission;
    DispatchGeometry g;

    auto vertical_fixture = [](int w, int h, const Limits& lim) {
        WaveletFixture f(w, h);
        f.low.assign(static_cast<size_t>(w) * (h / 2 ? h / 2 : 1), 0);
        f.high.assign(static_cast<size_t>(w) * (h / 2 ? h / 2 : 1), 0);
        f.req.low = f.low.data();
        f.req.high = f.high.data();
        f.req.low_stride = w;
        f.req.high_stride = w;
        f.req.limits = lim;
        return f;
    };

    {
        auto f = vertical_fixture(128, 64, axis_limits(16, 4, 1));
        expect_geometry("wavelet v axis exact 16x4x1",
                        check_wavelet_vertical(f.req, nullptr, &g), g, 16, 4, 1);
    }
    {
        // Padded vertical control: geometry depends on width, height/2 only.
        auto f = vertical_fixture(128, 64, axis_limits(16, 4, 1));
        f.req.src_stride = 136;
        f.src.assign(static_cast<size_t>(136) * 64, 0);
        f.req.src = f.src.data();
        f.req.low_stride = 136;
        f.low.assign(static_cast<size_t>(136) * 32, 0);
        f.req.low = f.low.data();
        f.req.high_stride = 136;
        f.high.assign(static_cast<size_t>(136) * 32, 0);
        f.req.high = f.high.data();
        expect_geometry("wavelet v padded axis exact 16x4x1",
                        check_wavelet_vertical(f.req, nullptr, &g), g, 16, 4, 1);
    }
    {
        auto f = vertical_fixture(128, 64, axis_limits(15, 4, 1));
        g = DispatchGeometry{3, 3, 3};
        expect_geometry_zero("wavelet v X guard one below 16",
                             check_wavelet_vertical(f.req, nullptr, &g),
                             "exceeds-max-compute-work-group-count-x", g);
    }
    {
        auto f = vertical_fixture(128, 64, axis_limits(16, 3, 1));
        g = DispatchGeometry{3, 3, 3};
        expect_geometry_zero("wavelet v Y guard one below 4",
                             check_wavelet_vertical(f.req, nullptr, &g),
                             "exceeds-max-compute-work-group-count-y", g);
    }

    // Half dimension boundary: (height/2)/8 = 524280/8 = 65535.
    {
        auto f = vertical_fixture(8, 1048560, axis_limits(65535, 65535, 65535));
        expect_geometry("wavelet v height 1048560 Y=65535",
                        check_wavelet_vertical(f.req, nullptr, &g), g, 1, 65535, 1);
    }
    {
        auto f = vertical_fixture(8, 1048562, axis_limits(65535, 65535, 65535));
        g = DispatchGeometry{9, 9, 9};
        expect_geometry_zero("wavelet v height 1048562 Y=65536",
                             check_wavelet_vertical(f.req, nullptr, &g),
                             "exceeds-max-compute-work-group-count-y", g);
    }
    {
        auto f = vertical_fixture(8, 1048576, axis_limits(65535, 65535, 65535));
        expect_geometry_zero("wavelet v height 1048576 Y=65536",
                             check_wavelet_vertical(f.req, nullptr, &g),
                             "exceeds-max-compute-work-group-count-y", g);
    }
    {
        auto f = vertical_fixture(524280, 8, axis_limits(65535, 65535, 65535));
        expect_geometry("wavelet v width 524280 X=65535",
                        check_wavelet_vertical(f.req, nullptr, &g), g, 65535, 1, 1);
    }
    {
        auto f = vertical_fixture(524281, 8, axis_limits(65535, 65535, 65535));
        g = DispatchGeometry{9, 9, 9};
        expect_geometry_zero("wavelet v width 524281 X=65536",
                             check_wavelet_vertical(f.req, nullptr, &g),
                             "exceeds-max-compute-work-group-count-x", g);
    }
    {
        auto f = vertical_fixture(524288, 8, axis_limits(65535, 65535, 65535));
        expect_geometry_zero("wavelet v width 524288 X=65536",
                             check_wavelet_vertical(f.req, nullptr, &g),
                             "exceeds-max-compute-work-group-count-x", g);
    }
}

// ---------------------------------------------------------------------------
// Result pointer contract: the helpers keep no shared state. A missing pointer
// must be harmless, an explicit one must always be written (0 on early
// refusal, the peak buffer size on success) and never leak between calls.
// ---------------------------------------------------------------------------
void expect_refused(const char* name, const char* got) {
    ++g_cases;
    if (got == nullptr) {
        std::printf("FAIL %-52s expected a refusal, got accepted\n", name);
        ++g_failures;
    }
}

template <typename Ok, typename Refuse>
void peak_pointer_cases(const char* tag, Ok call_ok, Refuse call_early_refusal) {
    const std::string t(tag);
    uint64_t peak = UINT64_MAX;
    expect_ok((t + " explicit pointer accepted").c_str(), call_ok(&peak));
    ++g_cases;
    const uint64_t first = peak;
    if (first == 0 || first == UINT64_MAX) {
        std::printf("FAIL %-52s peak not written on success (%llu)\n", (t + " peak written").c_str(),
                    static_cast<unsigned long long>(first));
        ++g_failures;
    }
    expect_ok((t + " null pointer accepted").c_str(), call_ok(nullptr));

    // An early refusal must overwrite a stale explicit value with 0.
    uint64_t stale = 12345u;
    expect_refused((t + " early refusal with pointer").c_str(), call_early_refusal(&stale));
    ++g_cases;
    if (stale != 0) {
        std::printf("FAIL %-52s stale peak survived refusal (%llu)\n", (t + " peak reset").c_str(),
                    static_cast<unsigned long long>(stale));
        ++g_failures;
    }
    expect_refused((t + " early refusal null pointer").c_str(), call_early_refusal(nullptr));

    // A null-pointer call in between must not change what the next explicit
    // call reports (no shared static scratch).
    uint64_t again = UINT64_MAX;
    (void)call_ok(&again);
    ++g_cases;
    if (again != first) {
        std::printf("FAIL %-52s peak %llu != %llu after null-pointer calls\n", (t + " peak stable").c_str(),
                    static_cast<unsigned long long>(again), static_cast<unsigned long long>(first));
        ++g_failures;
    }
}

void result_pointer_cases() {
    using namespace hypercine::vulkan::admission;
    {
        ColorFixture f(128, 64);
        ColorFixture bad(128, 64);
        bad.req.data = nullptr;
        peak_pointer_cases("color",
            [&](uint64_t* p) { return check_convert(f.req, p); },
            [&](uint64_t* p) { return check_convert(bad.req, p); });
    }
    {
        WaveletFixture f(128, 64);
        WaveletFixture bad(128, 64);
        bad.req.src = nullptr;
        peak_pointer_cases("wavelet h",
            [&](uint64_t* p) { return check_wavelet_horizontal(f.req, p); },
            [&](uint64_t* p) { return check_wavelet_horizontal(bad.req, p); });
    }
    {
        WaveletFixture f(128, 64);
        f.low.assign(static_cast<size_t>(128) * 32, 0);
        f.high.assign(static_cast<size_t>(128) * 32, 0);
        f.req.low = f.low.data();
        f.req.high = f.high.data();
        f.req.low_stride = 128;
        f.req.high_stride = 128;
        WaveletFixture bad = f;
        bad.req.src = nullptr;
        peak_pointer_cases("wavelet v",
            [&](uint64_t* p) { return check_wavelet_vertical(f.req, p); },
            [&](uint64_t* p) { return check_wavelet_vertical(bad.req, p); });
    }
}

// ---------------------------------------------------------------------------
// Concurrency contract: the three helpers above must keep no shared state.
// Four threads start together with independent requests (different widths) and
// call each helper with a null and with an explicit result pointer. With the
// old function-local `static scratch`, every null-pointer call wrote the same
// object; ThreadSanitizer reports that write/write race. With the per-call
// scratch the same binary is clean, and each thread still sees its own peak.
// ---------------------------------------------------------------------------
template <typename MakeCall>
void parallel_result_pointer_case(const char* tag, MakeCall make_call) {
    constexpr int kThreads = 4;
    constexpr int kIters = 2000;
    std::atomic<int> ready{0};
    std::atomic<int> go{0};
    std::atomic<int> done{0};
    std::atomic<int> failures{0};

    std::vector<std::thread> threads;
    for (int t = 0; t < kThreads; ++t) {
        threads.emplace_back([&, t] {
            auto call = make_call(t);
            uint64_t expected = 0;
            const bool accepted = call(&expected) == nullptr && expected != 0;
            if (!accepted) failures.fetch_add(1);
            ready.fetch_add(1);
            while (go.load() == 0) std::this_thread::yield();
            for (int i = 0; accepted && i < kIters; ++i) {
                // Null pointer: the path that would write a shared static.
                if (call(nullptr) != nullptr) {
                    failures.fetch_add(1);
                    break;
                }
                uint64_t peak = UINT64_MAX;
                if (call(&peak) != nullptr || peak != expected) {
                    failures.fetch_add(1);
                    break;
                }
            }
            done.fetch_add(1);
        });
    }
    while (ready.load() != kThreads) std::this_thread::yield();
    go.store(1);
    for (auto& thread : threads) thread.join();

    ++g_cases;
    if (failures.load() != 0 || done.load() != kThreads) {
        std::printf("FAIL %-52s %d threads, %d failures\n", tag, done.load(), failures.load());
        ++g_failures;
    } else {
        std::printf("ok   %-52s %d threads x %d calls\n", tag, kThreads, kIters);
    }
}

void result_pointer_parallel_cases() {
    using namespace hypercine::vulkan::admission;
    parallel_result_pointer_case("parallel color", [](int t) {
        auto f = std::make_shared<ColorFixture>(64 + 32 * t, 64);
        return [f](uint64_t* p) { return check_convert(f->req, p); };
    });
    parallel_result_pointer_case("parallel wavelet h", [](int t) {
        auto f = std::make_shared<WaveletFixture>(64 + 32 * t, 64);
        return [f](uint64_t* p) { return check_wavelet_horizontal(f->req, p); };
    });
    parallel_result_pointer_case("parallel wavelet v", [](int t) {
        const int w = 64 + 32 * t;
        auto f = std::make_shared<WaveletFixture>(w, 64);
        f->low.assign(static_cast<size_t>(w) * 32, 0);
        f->high.assign(static_cast<size_t>(w) * 32, 0);
        f->req.low = f->low.data();
        f->req.high = f->high.data();
        f->req.low_stride = w;
        f->req.high_stride = w;
        return [f](uint64_t* p) { return check_wavelet_vertical(f->req, p); };
    });
}

} // namespace

int main() {
    memory_type_cases();
    arithmetic_cases();
    color_cases();
    wavelet_horizontal_cases();
    wavelet_vertical_cases();
    dispatch_geometry_cases();
    resident_cases();
    restrict_axis_limit_cases();
    color_axis_limit_cases();
    wavelet_horizontal_axis_limit_cases();
    wavelet_vertical_axis_limit_cases();
    result_pointer_cases();
    result_pointer_parallel_cases();

    std::printf("admission cases: %d, failures: %d\n", g_cases, g_failures);
    if (g_failures) {
        std::printf("RESULT: FAIL\n");
        return 1;
    }
    std::printf("RESULT: PASS\n");
    return 0;
}
