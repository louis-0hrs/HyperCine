// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Probe executable for the #420 S3 capability-refusal matrix.
//
// It calls only the public Vulkan frontend API, prints one deterministic
// diagnostic line and returns a fixed exit code so that the Python matrix can
// compare the exact message and the exact exit status in a fresh process:
//
//   0  the requested call succeeded (usable device / accepted input)
//   10 DiscoverDevice() reported available == false
//   11 VulkanFrontend constructed with available == false
//   12 a frontend call threw std::runtime_error (message printed verbatim)
//   13 usage error (unknown mode or case)
//
// No files are created in the current working directory. No production code is
// modified: this probe is test-only.

#include "hypercine/vulkan_frontend.h"

#include <cstdio>
#include <cstring>
#include <exception>
#include <string>
#include <vector>

namespace {

int usage(const char* why) {
    std::printf("probe usage error: %s\n", why);
    return 13;
}

void print_notes(const char* what, bool available, const std::string& notes) {
    std::printf("probe %s available=%d notes=\"%s\"\n", what, available ? 1 : 0, notes.c_str());
}

// Small buffers for the contract checks. The values are never compared here:
// the call is expected to be rejected before any conversion or dispatch.
int use_color(const char* name) {
    hypercine::vulkan::VulkanFrontend vk;

    int width = 4;
    int height = 2;
    int stride = 16;
    std::vector<uint8_t> data(64, 0);
    std::vector<int16_t> y(8, 0), cr(4, 0), cb(4, 0);

    if (std::strcmp(name, "width_1") == 0) {
        width = 1;
        height = 2;
        stride = 4;
        data.assign(8, 0);
    } else if (std::strcmp(name, "stride") == 0) {
        width = 4;
        height = 2;
        stride = 8;  // < width * 4
        data.assign(64, 0);
    } else if (std::strcmp(name, "bytes") == 0) {
        width = 4;
        height = 2;
        stride = 16;
        data.assign(20, 0);  // < stride * (height - 1) + width * 4
    } else {
        return usage("unknown color case");
    }

    try {
        vk.ConvertBgra(data.data(), data.size(), width, height, static_cast<std::size_t>(stride),
                       y.data(), 8, cr.data(), cb.data(), 4);
    } catch (const std::exception& e) {
        std::printf("probe use error=\"%s\"\n", e.what());
        return 12;
    }
    std::printf("probe use ok\n");
    return 0;
}

int use_wavelet(const char* axis) {
    hypercine::vulkan::VulkanFrontend vk;

    if (std::strcmp(axis, "h") == 0) {
        const int width = 5;  // < 6 -> invalid wavelet dimensions
        const int height = 2;
        std::vector<int16_t> src(static_cast<std::size_t>(width) * height, 0);
        std::vector<int16_t> low(static_cast<std::size_t>(width / 2 + 1) * height, 0);
        std::vector<int16_t> high(static_cast<std::size_t>(width / 2 + 1) * height, 0);
        try {
            vk.ForwardHorizontal26(src.data(), width, height, width,
                                   low.data(), width / 2 + 1, high.data(), width / 2 + 1);
        } catch (const std::exception& e) {
            std::printf("probe use error=\"%s\"\n", e.what());
            return 12;
        }
    } else if (std::strcmp(axis, "v") == 0) {
        const int width = 2;
        const int height = 5;  // < 6 -> invalid wavelet dimensions
        std::vector<int16_t> src(static_cast<std::size_t>(width) * height, 0);
        std::vector<int16_t> low(static_cast<std::size_t>(width) * (height / 2 + 1), 0);
        std::vector<int16_t> high(static_cast<std::size_t>(width) * (height / 2 + 1), 0);
        try {
            vk.ForwardVertical26(src.data(), width, height, width,
                                 low.data(), width, high.data(), width);
        } catch (const std::exception& e) {
            std::printf("probe use error=\"%s\"\n", e.what());
            return 12;
        }
    } else {
        return usage("unknown wavelet axis");
    }
    std::printf("probe use ok\n");
    return 0;
}

} // namespace

int main(int argc, char** argv) {
    if (argc < 2) return usage("missing mode");

    const char* mode = argv[1];

    if (std::strcmp(mode, "--discover") == 0) {
        const auto info = hypercine::vulkan::DiscoverDevice();
        print_notes("discover", info.available, info.notes);
        return info.available ? 0 : 10;
    }

    if (std::strcmp(mode, "--construct") == 0) {
        hypercine::vulkan::VulkanFrontend vk;
        print_notes("construct", vk.info().available, vk.info().notes);
        return vk.info().available ? 0 : 11;
    }

    if (std::strcmp(mode, "--use-color") == 0) {
        if (argc < 3) return usage("missing color case");
        return use_color(argv[2]);
    }

    if (std::strcmp(mode, "--use-wavelet") == 0) {
        if (argc < 3) return usage("missing wavelet axis");
        return use_wavelet(argv[2]);
    }

    return usage("unknown mode");
}
