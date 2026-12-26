// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include "hypercine/standalone.h"
#include "hypercine/vulkan_frontend.h"

namespace hypercine::vulkan {
// One spatial level in LL, LH, HL, HH order. Accepts the same aligned
// input and prescale (0 or 2) as standalone::ForwardLevel. No CPU fallback.
standalone::WaveletLevel ForwardLevel26(VulkanFrontend&, const standalone::Plane&, int prescale);
} // namespace hypercine::vulkan
