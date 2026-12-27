// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include <charconv>
#include <cstdint>
#include <stdexcept>
#include <string_view>

namespace hypercine_test {
struct VulkanOptions {
    bool required = false;
    uint32_t index = UINT32_MAX;
};

// Optional runs may skip absent devices. An explicit index is always a
// required run, so a missing second GPU cannot quietly use the first one.
inline VulkanOptions ParseVulkanOptions(int argc, char** argv) {
    if (argc == 1) return {};
    if (argc > 3 || std::string_view(argv[1]) != "--gpu-required")
        throw std::invalid_argument("expected --gpu-required [physical-device-index]");
    VulkanOptions options{true, UINT32_MAX};
    if (argc == 3) {
        const std::string_view arg(argv[2]);
        const auto end = arg.data() + arg.size();
        const auto result = std::from_chars(arg.data(), end, options.index);
        if (result.ec != std::errc{} || result.ptr != end || options.index == UINT32_MAX)
            throw std::invalid_argument("invalid Vulkan physical device index");
    }
    return options;
}
} // namespace hypercine_test
