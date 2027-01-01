// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Internal admission and geometry checks for the Vulkan P1 frontend (#419).
//
// This header deliberately includes neither <vulkan/vulkan.h> nor anything from
// the Vulkan loader. Every guard that decides "may this request run at all" is
// therefore a pure function of plain integers, so it can be exercised and
// mutation-tested on a host with no driver, no device and no loader.
//
// Reason codes are stable string literals, never formatted strings: a test can
// assert an exact code, and a caller can surface it without allocation.

#ifndef HYPERCINE_VULKAN_ADMISSION_H
#define HYPERCINE_VULKAN_ADMISSION_H

#include <cstddef>
#include <cstdint>

namespace hypercine {
namespace vulkan {
namespace admission {

// Every P1 compute shader is declared with local_size_x = 8, local_size_y = 8
// and local_size_z = 1.
constexpr uint64_t kLocalSizeX = 8;
constexpr uint64_t kLocalSizeY = 8;
constexpr uint64_t kLocalSizeZ = 1;
constexpr uint64_t kWorkgroupInvocations = kLocalSizeX * kLocalSizeY * kLocalSizeZ;

// Narrowed device limits, supplied by the caller. A zero field means "unknown"
// and is not checked, so the pure tests can run without a device.
struct Limits {
    uint64_t max_storage_buffer_range = 0;
    uint64_t max_compute_workgroup_invocations = 0;
    // VkPhysicalDeviceLimits::maxComputeWorkGroupCount[0..2].  A zero axis is
    // also "unknown" and is not checked.
    uint64_t max_compute_work_group_count[3] = {0, 0, 0};
};

// Restrict one device dispatch axis to a test-supplied ceiling. A positive
// ceiling may only lower a known positive device limit (a larger value is
// clamped to it); a zero ceiling adds no restriction and never disables a known
// device limit. A zero device limit means "unknown" and takes the positive
// ceiling as the conservative limit.
uint64_t restrict_axis_limit(uint64_t device_limit, uint64_t ceiling);

// Checked unsigned arithmetic. Return true when the operation overflowed.
bool mul_overflows_u64(uint64_t a, uint64_t b, uint64_t* out);
bool add_overflows_u64(uint64_t a, uint64_t b, uint64_t* out);

// The exact group counts passed to vkCmdDispatch. Admission computes and checks
// this once; recording passes this same value to the driver without recomputing
// the ceiling division or the limit comparisons.
struct DispatchGeometry {
    uint64_t x = 0;
    uint64_t y = 0;
    uint64_t z = 0;
};

// Plan one dispatch over `work_items_x/y/z` total invocations with the fixed
// shader local size (8, 8, 1). Writes zero to `geometry_out` on every refusal.
//
// Stable reason codes: "zero-work-items" (a dimension has no invocations),
// "dispatch-overflow" (ceil addition overflowed),
// "exceeds-max-compute-work-group-count-x/y/z" for each non-zero device axis,
// and "dispatch-geometry-overflow" when a checked group count exceeds
// UINT32_MAX and therefore cannot be recorded by vkCmdDispatch.
const char* plan_dispatch(uint64_t work_items_x, uint64_t work_items_y,
                          uint64_t work_items_z, const Limits& limits,
                          DispatchGeometry* geometry_out);

// Compact device frames use one band (width * height bytes) as the
// smallest descriptor stride. Larger planes use multiples of that stride.
// The same vertical plan is recorded once for each horizontal output.
struct ResidentPlan {
    DispatchGeometry color{}, horizontal{}, vertical{};
    uint64_t band_bytes = 0;
};

// Validate the full chain before allocation. Clear all results on refusal.
const char* plan_resident(int width, int height, int frames, uint64_t storage_alignment,
                          const Limits& limits, ResidentPlan& out);

// A single BGRA8 -> CG709 Y/Cr/Cb request, exactly as ConvertBgra receives it.
struct ConvertRequest {
    const void* data = nullptr;
    std::size_t bytes = 0;
    int width = 0;
    int height = 0;
    std::size_t stride = 0;
    const int16_t* y = nullptr;
    int y_stride = 0;
    const int16_t* cr = nullptr;
    const int16_t* cb = nullptr;
    int c_stride = 0;
    Limits limits{};
};

// nullptr when the request may run; otherwise a stable reason code.
// `peak_buffer_bytes`, when non-null, receives the largest device buffer this
// request would allocate, so the caller can report what it rejected.
// `geometry`, when non-null, receives the checked dispatch geometry on success
// and zeros on any refusal.
const char* check_convert(const ConvertRequest& r, uint64_t* peak_buffer_bytes,
                          DispatchGeometry* geometry = nullptr);

// One 1D 2-6 forward wavelet request, as ForwardHorizontal26/ForwardVertical26
// receive it.
struct WaveletRequest {
    const int16_t* src = nullptr;
    int width = 0;
    int height = 0;
    int src_stride = 0;
    int16_t* low = nullptr;
    int low_stride = 0;
    int16_t* high = nullptr;
    int high_stride = 0;
    Limits limits{};
};

const char* check_wavelet_horizontal(const WaveletRequest& r, uint64_t* peak_buffer_bytes,
                                     DispatchGeometry* geometry = nullptr);
const char* check_wavelet_vertical(const WaveletRequest& r, uint64_t* peak_buffer_bytes,
                                   DispatchGeometry* geometry = nullptr);

// Choose a memory type index for one specific buffer.
//
//   type_count        : VkPhysicalDeviceMemoryProperties::memoryTypeCount
//   property_flags[i] : memoryTypes[i].propertyFlags
//   memory_type_bits  : VkMemoryRequirements::memoryTypeBits for THIS buffer
//   required          : flags that must all be present
//   forbidden         : flags that must all be absent
//
// Returns -1 when no type satisfies the buffer's own mask and those flags.
// Selecting globally and ignoring `memory_type_bits` is the defect this
// function exists to make impossible.
int32_t select_memory_type(uint32_t type_count, const uint32_t* property_flags,
                           uint32_t memory_type_bits, uint32_t required,
                           uint32_t forbidden);

// The P1 buffer allocator's two-pass policy: prefer base_required plus
// preferred_extra (HOST_CACHED for the copy-out path), then fall back to
// base_required alone. Both passes still honour the buffer's own
// memory_type_bits, so a masked-off cached type can never be selected.
// Returns -1 when neither pass has an allowed type.
int32_t select_preferred_memory_type(uint32_t type_count,
                                     const uint32_t* property_flags,
                                     uint32_t memory_type_bits,
                                     uint32_t base_required,
                                     uint32_t preferred_extra,
                                     uint32_t forbidden);

// Session preflight host-memory report: the same two-pass policy applied
// across ALL memory types (memory_type_bits all ones), the call the session
// constructor admits with. type_index is 0xFFFFFFFF when no type satisfies
// base_required; preferred says whether that type carries preferred_extra.
// This is the preflight fact only: per-buffer allocation still calls
// select_preferred_memory_type() with the buffer's own memoryTypeBits, which
// may exclude the preflight type and fall back within that mask.
struct PreflightMemoryChoice {
    uint32_t type_index = 0xFFFFFFFFu;
    bool preferred = false;
};

PreflightMemoryChoice select_preflight_memory_type(uint32_t type_count,
                                                   const uint32_t* property_flags,
                                                   uint32_t base_required,
                                                   uint32_t preferred_extra);

} // namespace admission
} // namespace vulkan
} // namespace hypercine

#endif // HYPERCINE_VULKAN_ADMISSION_H
