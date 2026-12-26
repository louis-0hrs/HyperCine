// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// S29: device-bound HOST_CACHED type proof for the chosen host-visible memory
// type. S24's cached-first selection is already visible only through wall time
// (S25/S28); this test reads the two additive DeviceInfo fields and prints the
// actual chosen type index for the device this process runs on.
//
// The wrapper test_vulkan_host_memory_type_devices.py starts two fresh child
// processes, one per ICD, and pins the exact line for each device. Another host
// with a different type number is red, never a skip: a missing device or a
// non-cached type is Exit 1, not 77.

#include "hypercine/vulkan_frontend.h"

#include <cstdint>
#include <cstdio>
#include <string>

int main() {
    const hypercine::vulkan::DeviceInfo info = hypercine::vulkan::DiscoverDevice();
    if (!info.available) {
        std::printf("S29 RESULT: FAIL (no Vulkan device)%s%s\n",
                     info.notes.empty() ? "" : ": ", info.notes.c_str());
        return 1;
    }
    if (info.host_memory_type_index == 0xFFFFFFFFu) {
        std::printf("S29 RESULT: FAIL (no host-visible memory type)\n");
        return 1;
    }
    if (!info.host_memory_cached) {
        std::printf("S29 RESULT: FAIL (selected host memory type is not HOST_CACHED)\n");
        return 1;
    }
    std::printf("S29 device=\"%s\" type_index=%u cached=1\n",
                info.device_name.c_str(), info.host_memory_type_index);
    return 0;
}
