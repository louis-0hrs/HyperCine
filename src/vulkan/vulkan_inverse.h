// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include <stdexcept>

#include "hypercine/standalone.h"
#include "hypercine/vulkan_frontend.h"

namespace hypercine::vulkan {

// Arithmetic only. Inputs are ordered, dequantized LL/LH/HL/HH bands.
// Spatial26 matches HyperCine_InverseSpatial2D_CPU (3..960 by 3..540).
// CfhdWavelet5To4 matches the scale-zero research stage, including its
// LL endpoint and narrowing rules (16..480 in steps of 8 by 4..270).
// The caller remains responsible for source identity and readiness.
enum class InverseMode { Spatial26, CfhdWavelet5To4 };

// Internal, opt-in arithmetic only. One level of ordered, dequantized
// LL/LH/HL/HH becomes a 2W x 2H plane. Input bands share an active shape, with
// independently padded, aligned owning storage. Ignore input padding; zero
// output padding. Strides are in samples, multiples of 8, and must cover every
// row in the owning vector. Malformed inputs throw invalid_argument, even
// without a device. Requires a discrete or integrated GPU; no software device,
// CPU fallback, or partial result. Like the forward methods, a session made
// unusable by a device loss, an unresolved wait or a failed cleanup throws
// runtime_error from the entry guard before any buffer or pipeline is created.
// Like the forward methods, calls on one frontend are serial. Multilevel
// callers supply the previous result as the next LL themselves.
struct InverseSpatial26Unavailable : std::runtime_error {
    using std::runtime_error::runtime_error;
};

// The explicit mode entry point. All four aligned planes must have the same
// active shape. Returns only a complete result.
standalone::Plane InverseSpatial26(VulkanFrontend&, const standalone::WaveletLevel&, InverseMode);

// The original Spatial26-only spelling, preserved for existing callers.
inline standalone::Plane InverseSpatial26(VulkanFrontend& frontend,
                                          const standalone::WaveletLevel& level) {
    return InverseSpatial26(frontend, level, InverseMode::Spatial26);
}

} // namespace hypercine::vulkan
