// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Pure admission/geometry checks for the Vulkan P1 frontend (#419).
// No Vulkan types, no device, no allocation: see vulkan_admission.h.

#include "vulkan_admission.h"

namespace hypercine {
namespace vulkan {
namespace admission {
namespace {

// Every device-side plane element is int32 (4 bytes), as the shaders expect.
constexpr uint64_t kElementBytes = 4;

// Accept one candidate device buffer: overflow-checked byte count, then the
// narrowed device limits. Returns nullptr or a stable reason code.
const char* check_buffer_bytes(uint64_t elements, const Limits& limits, uint64_t* peak) {
    uint64_t bytes = 0;
    if (mul_overflows_u64(elements, kElementBytes, &bytes)) return "size-overflow";
    if (bytes > *peak) *peak = bytes;
    if (limits.max_storage_buffer_range != 0 && bytes > limits.max_storage_buffer_range)
        return "exceeds-max-storage-buffer-range";
    if (limits.max_compute_workgroup_invocations != 0 &&
        kWorkgroupInvocations > limits.max_compute_workgroup_invocations)
        return "exceeds-max-compute-workgroup-invocations";
    return nullptr;
}

// rows * stride, in elements, with overflow checking.
const char* plane_elements(uint64_t rows, uint64_t stride, uint64_t* out) {
    return mul_overflows_u64(rows, stride, out) ? "size-overflow" : nullptr;
}

// ceil(items / local) with the addition checked.
const char* ceil_groups(uint64_t items, uint64_t local, uint64_t* out) {
    uint64_t sum = 0;
    if (add_overflows_u64(items, local - 1u, &sum)) return "dispatch-overflow";
    *out = sum / local;
    return nullptr;
}

} // namespace

uint64_t restrict_axis_limit(uint64_t device_limit, uint64_t ceiling) {
    if (ceiling == 0) return device_limit;
    if (device_limit == 0) return ceiling;
    return ceiling < device_limit ? ceiling : device_limit;
}

bool mul_overflows_u64(uint64_t a, uint64_t b, uint64_t* out) {
    if (a != 0 && b > UINT64_MAX / a) return true;
    *out = a * b;
    return false;
}

bool add_overflows_u64(uint64_t a, uint64_t b, uint64_t* out) {
    if (b > UINT64_MAX - a) return true;
    *out = a + b;
    return false;
}

const char* plan_dispatch(uint64_t work_items_x, uint64_t work_items_y,
                          uint64_t work_items_z, const Limits& limits,
                          DispatchGeometry* geometry_out) {
    DispatchGeometry scratch; // per call: no state shared between threads
    DispatchGeometry* out = geometry_out ? geometry_out : &scratch;
    *out = DispatchGeometry{};

    if (work_items_x == 0 || work_items_y == 0 || work_items_z == 0)
        return "zero-work-items";

    uint64_t x = 0, y = 0, z = 0;
    const char* e = ceil_groups(work_items_x, kLocalSizeX, &x);
    if (e) return e;
    e = ceil_groups(work_items_y, kLocalSizeY, &y);
    if (e) return e;
    e = ceil_groups(work_items_z, kLocalSizeZ, &z);
    if (e) return e;

    if (limits.max_compute_work_group_count[0] != 0 &&
        x > limits.max_compute_work_group_count[0])
        return "exceeds-max-compute-work-group-count-x";
    if (limits.max_compute_work_group_count[1] != 0 &&
        y > limits.max_compute_work_group_count[1])
        return "exceeds-max-compute-work-group-count-y";
    if (limits.max_compute_work_group_count[2] != 0 &&
        z > limits.max_compute_work_group_count[2])
        return "exceeds-max-compute-work-group-count-z";

    // vkCmdDispatch records uint32_t group counts. Refuse an unrepresentable
    // count here, even when the device limits are unknown or above UINT32_MAX,
    // so the recording path can never narrow silently.
    if (x > UINT32_MAX || y > UINT32_MAX || z > UINT32_MAX)
        return "dispatch-geometry-overflow";

    out->x = x;
    out->y = y;
    out->z = z;
    return nullptr;
}

const char* plan_resident(int width, int height, int frames, uint64_t storage_alignment,
                          const Limits& limits, ResidentPlan& out) {
    out = {};
    if (width < 128 || width % 2) return "width must be even and >= 128";
    if (height < 24 || height % 8) return "height must be a multiple of 8 and >= 24";
    if (frames < 1 || frames > 64) return "frames must be 1..64";
    const auto w = static_cast<uint64_t>(width);
    const auto h = static_cast<uint64_t>(height);
    if (w * h > 8294400ull) return "geometry exceeds 8294400 pixels";

    ResidentPlan plan{};
    // Four bytes per sample at half width and half height. Frame zero
    // starts at offset zero. Every later offset must be aligned too.
    plan.band_bytes = w * h;
    if (!storage_alignment || (frames > 1 && plan.band_bytes % storage_alignment))
        return "storage-offset-alignment";
    if (limits.max_compute_workgroup_invocations &&
        kWorkgroupInvocations > limits.max_compute_workgroup_invocations)
        return "exceeds-max-compute-workgroup-invocations";
    if (const char* e = plan_dispatch(w, h, 1, limits, &plan.color)) return e;
    if (const char* e = plan_dispatch(w / 2, h, 1, limits, &plan.horizontal)) return e;
    if (const char* e = plan_dispatch(w / 2, h / 2, 1, limits, &plan.vertical)) return e;
    out = plan;
    return nullptr;
}

int32_t select_memory_type(uint32_t type_count, const uint32_t* property_flags,
                           uint32_t memory_type_bits, uint32_t required,
                           uint32_t forbidden) {
    if (!property_flags) return -1;
    if (type_count > 32u) type_count = 32u; // one bit per type
    for (uint32_t i = 0; i < type_count; ++i) {
        const uint32_t bit = 1u << i;
        if ((memory_type_bits & bit) == 0) continue;   // not allowed for this buffer
        const uint32_t flags = property_flags[i];
        if ((flags & required) != required) continue;  // missing a required property
        if ((flags & forbidden) != 0) continue;        // carries a forbidden property
        return static_cast<int32_t>(i);
    }
    return -1;
}

int32_t select_preferred_memory_type(uint32_t type_count,
                                     const uint32_t* property_flags,
                                     uint32_t memory_type_bits,
                                     uint32_t base_required,
                                     uint32_t preferred_extra,
                                     uint32_t forbidden) {
    // First pass: an allowed type that has both the base and preferred flags.
    // Second pass: the base alone, so a device without HOST_CACHED keeps its
    // old HOST_VISIBLE|HOST_COHERENT behaviour instead of failing admission.
    if (preferred_extra != 0u) {
        const int32_t preferred = select_memory_type(
            type_count, property_flags, memory_type_bits,
            base_required | preferred_extra, forbidden);
        if (preferred >= 0) return preferred;
    }
    return select_memory_type(type_count, property_flags, memory_type_bits,
                              base_required, forbidden);
}

PreflightMemoryChoice select_preflight_memory_type(uint32_t type_count,
                                                   const uint32_t* property_flags,
                                                   uint32_t base_required,
                                                   uint32_t preferred_extra) {
    PreflightMemoryChoice out;
    const int32_t idx = select_preferred_memory_type(
        type_count, property_flags, 0xFFFFFFFFu, base_required, preferred_extra, 0u);
    if (idx < 0) return out;
    out.type_index = static_cast<uint32_t>(idx);
    out.preferred = preferred_extra != 0u &&
                    (property_flags[idx] & preferred_extra) == preferred_extra;
    return out;
}

const char* check_convert(const ConvertRequest& r, uint64_t* peak_buffer_bytes,
                          DispatchGeometry* geometry) {
    uint64_t scratch = 0; // per call: no state shared between threads
    uint64_t* peak = peak_buffer_bytes ? peak_buffer_bytes : &scratch;
    *peak = 0;
    if (geometry) *geometry = DispatchGeometry{};

    if (!r.data) return "null-input";
    if (r.width < 2) return "color-width-too-small";
    if (r.height < 1) return "height-too-small";
    // The chroma planes are half-width. An odd colour width would silently drop
    // the last column pair, so it is refused rather than rounded.
    if ((r.width % 2) != 0) return "odd-color-width";

    uint64_t row_bytes = 0;
    if (mul_overflows_u64(static_cast<uint64_t>(r.width), 4u, &row_bytes)) return "size-overflow";
    if (static_cast<uint64_t>(r.stride) < row_bytes) return "source-stride-too-small";

    uint64_t last_row = 0, need_bytes = 0;
    if (mul_overflows_u64(static_cast<uint64_t>(r.stride), static_cast<uint64_t>(r.height) - 1u, &last_row))
        return "size-overflow";
    if (add_overflows_u64(last_row, row_bytes, &need_bytes)) return "size-overflow";
    if (static_cast<uint64_t>(r.bytes) < need_bytes) return "source-bytes-too-small";

    if (!r.y) return "null-luma-plane";
    if (!r.cr || !r.cb) return "null-chroma-plane";
    // A stride below the row width used to write one row into the next one and,
    // on the final row, past the caller's allocation.
    if (r.y_stride < r.width) return "luma-stride-too-small";
    if (r.c_stride < r.width / 2) return "chroma-stride-too-small";

    const uint64_t in_stride = static_cast<uint64_t>(r.width);
    const uint64_t y_stride = static_cast<uint64_t>(r.y_stride);
    const uint64_t c_stride = static_cast<uint64_t>(r.c_stride);
    const uint64_t height = static_cast<uint64_t>(r.height);

    uint64_t in_elems = 0, y_elems = 0, c_elems = 0;
    const char* e = plane_elements(height, in_stride, &in_elems);
    if (e) return e;
    e = plane_elements(height, y_stride, &y_elems);
    if (e) return e;
    e = plane_elements(height, c_stride, &c_elems);
    if (e) return e;

    e = check_buffer_bytes(in_elems, r.limits, peak);
    if (e) return e;
    e = check_buffer_bytes(y_elems, r.limits, peak);
    if (e) return e;
    e = check_buffer_bytes(c_elems, r.limits, peak);
    if (e) return e;
    return plan_dispatch(static_cast<uint64_t>(r.width), static_cast<uint64_t>(r.height),
                         1u, r.limits, geometry);
}

const char* check_wavelet_horizontal(const WaveletRequest& r, uint64_t* peak_buffer_bytes,
                                     DispatchGeometry* geometry) {
    uint64_t scratch = 0; // per call: no state shared between threads
    uint64_t* peak = peak_buffer_bytes ? peak_buffer_bytes : &scratch;
    *peak = 0;
    if (geometry) *geometry = DispatchGeometry{};

    if (!r.src) return "null-source-plane";
    if (!r.low) return "null-low-plane";
    if (!r.high) return "null-high-plane";
    if (r.width < 6) return "width-too-small";
    if ((r.width % 2) != 0) return "odd-width";
    if (r.height < 1) return "height-too-small";
    // A source stride below the width reads across the row boundary and, on the
    // final row, past the caller's plane.
    if (r.src_stride < r.width) return "source-stride-too-small";
    if (r.low_stride < r.width / 2) return "low-stride-too-small";
    if (r.high_stride < r.width / 2) return "high-stride-too-small";

    const uint64_t height = static_cast<uint64_t>(r.height);
    uint64_t src_elems = 0, low_elems = 0, high_elems = 0;
    const char* e = plane_elements(height, static_cast<uint64_t>(r.src_stride), &src_elems);
    if (e) return e;
    e = plane_elements(height, static_cast<uint64_t>(r.low_stride), &low_elems);
    if (e) return e;
    e = plane_elements(height, static_cast<uint64_t>(r.high_stride), &high_elems);
    if (e) return e;

    e = check_buffer_bytes(src_elems, r.limits, peak);
    if (e) return e;
    e = check_buffer_bytes(low_elems, r.limits, peak);
    if (e) return e;
    e = check_buffer_bytes(high_elems, r.limits, peak);
    if (e) return e;
    return plan_dispatch(static_cast<uint64_t>(r.width / 2), static_cast<uint64_t>(r.height),
                         1u, r.limits, geometry);
}

const char* check_wavelet_vertical(const WaveletRequest& r, uint64_t* peak_buffer_bytes,
                                   DispatchGeometry* geometry) {
    uint64_t scratch = 0; // per call: no state shared between threads
    uint64_t* peak = peak_buffer_bytes ? peak_buffer_bytes : &scratch;
    *peak = 0;
    if (geometry) *geometry = DispatchGeometry{};

    if (!r.src) return "null-source-plane";
    if (!r.low) return "null-low-plane";
    if (!r.high) return "null-high-plane";
    if (r.width < 1) return "width-too-small";
    if (r.height < 6) return "height-too-small";
    if ((r.height % 2) != 0) return "odd-height";
    if (r.src_stride < r.width) return "source-stride-too-small";
    if (r.low_stride < r.width) return "low-stride-too-small";
    if (r.high_stride < r.width) return "high-stride-too-small";

    const uint64_t height = static_cast<uint64_t>(r.height);
    const uint64_t out_rows = height / 2u;
    uint64_t src_elems = 0, low_elems = 0, high_elems = 0;
    const char* e = plane_elements(height, static_cast<uint64_t>(r.src_stride), &src_elems);
    if (e) return e;
    e = plane_elements(out_rows, static_cast<uint64_t>(r.low_stride), &low_elems);
    if (e) return e;
    e = plane_elements(out_rows, static_cast<uint64_t>(r.high_stride), &high_elems);
    if (e) return e;

    e = check_buffer_bytes(src_elems, r.limits, peak);
    if (e) return e;
    e = check_buffer_bytes(low_elems, r.limits, peak);
    if (e) return e;
    e = check_buffer_bytes(high_elems, r.limits, peak);
    if (e) return e;
    return plan_dispatch(static_cast<uint64_t>(r.width), static_cast<uint64_t>(r.height / 2),
                         1u, r.limits, geometry);
}

} // namespace admission
} // namespace vulkan
} // namespace hypercine
