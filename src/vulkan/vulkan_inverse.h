// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include "hypercine/standalone.h"
#include "hypercine/vulkan_frontend.h"

namespace hypercine::vulkan {
// Arithmetic only. Inputs are ordered, dequantized LL/LH/HL/HH bands.
// Spatial26 matches HyperCine_InverseSpatial2D_CPU (3..960 by 3..540).
// CfhdWavelet5To4 matches the scale-zero research stage, including its
// LL endpoint and narrowing rules (16..480 in steps of 8 by 4..270).
// The caller remains responsible for source identity and readiness.
enum class InverseMode { Spatial26, CfhdWavelet5To4 };

// All four aligned planes must have the same active shape. Padding is
// ignored on input and zero on output. Returns only a complete result.
standalone::Plane InverseSpatial26(VulkanFrontend&, const standalone::WaveletLevel&, InverseMode);
} // namespace hypercine::vulkan
