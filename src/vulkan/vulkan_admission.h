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

// Every P1 compute shader is declared with local_size_x = 8, local_size_y = 8.
constexpr uint64_t kWorkgroupInvocations = 64;

// Narrowed device limits, supplied by the caller. A zero field means "unknown"
// and is not checked, so the pure tests can run without a device.
struct Limits {
    uint64_t max_storage_buffer_range = 0;
    uint64_t max_compute_workgroup_invocations = 0;
};

// Checked unsigned arithmetic. Return true when the operation overflowed.
bool mul_overflows_u64(uint64_t a, uint64_t b, uint64_t* out);
bool add_overflows_u64(uint64_t a, uint64_t b, uint64_t* out);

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
const char* check_convert(const ConvertRequest& r, uint64_t* peak_buffer_bytes);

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

const char* check_wavelet_horizontal(const WaveletRequest& r, uint64_t* peak_buffer_bytes);
const char* check_wavelet_vertical(const WaveletRequest& r, uint64_t* peak_buffer_bytes);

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
