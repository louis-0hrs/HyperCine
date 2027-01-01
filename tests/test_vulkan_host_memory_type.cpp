// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// S29: device-bound HOST_CACHED type proof for the chosen host-visible memory
// type. S24's cached-first selection is already visible only through wall time
// (S25/S28); this test reads the two additive DeviceInfo fields and prints the
// actual chosen type index for the device this process runs on.
//
// The opened session must report the same two fields as discovery: its
// constructor replaces the provisional report after reopening the device and
// populates these fields with the same helper from the reopened device's own
// memory properties. A session whose info() still carries the defaults, or
// disagrees with discovery, is red.
//
// The wrapper test_vulkan_host_memory_type_devices.py starts two fresh child
// processes, one per configured ICD, and pins the exact discovery and session
// lines for each device. Another host with a different type number is red,
// never a skip: a missing device or a non-cached type is Exit 1, not 77.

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

    hypercine::vulkan::VulkanFrontend session;
    const hypercine::vulkan::DeviceInfo& session_info = session.info();
    if (!session_info.available) {
        std::printf("S29 RESULT: FAIL (no Vulkan session)%s%s\n",
                    session_info.notes.empty() ? "" : ": ",
                    session_info.notes.c_str());
        return 1;
    }
    if (session_info.device_name != info.device_name) {
        std::printf("S29 RESULT: FAIL (session device %s differs from discovery %s)\n",
                    session_info.device_name.c_str(), info.device_name.c_str());
        return 1;
    }
    if (session_info.host_memory_type_index != info.host_memory_type_index ||
        session_info.host_memory_cached != info.host_memory_cached) {
        std::printf(
            "S29 RESULT: FAIL (session host memory differs: discovery index=%u "
            "cached=%d, session index=%u cached=%d)\n",
            info.host_memory_type_index, info.host_memory_cached ? 1 : 0,
            session_info.host_memory_type_index,
            session_info.host_memory_cached ? 1 : 0);
        return 1;
    }

    std::printf("S29 device=\"%s\" type_index=%u cached=1\n",
                info.device_name.c_str(), info.host_memory_type_index);
    std::printf("S29 session device=\"%s\" type_index=%u cached=1\n",
                session_info.device_name.c_str(),
                session_info.host_memory_type_index);
    return 0;
}
