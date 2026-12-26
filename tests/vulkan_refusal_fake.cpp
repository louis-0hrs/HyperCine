// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Test-only fake Vulkan loader for the #420 S3 capability-refusal matrix.
//
// Built as libvulkan.so.1 and loaded ONLY via LD_LIBRARY_PATH in fresh child
// processes. It models the three refusal situations that cannot be provoked
// deterministically with the real loader on a GPU host:
//
//   HYPERCINE_VULKAN_FAKE_MODE=null_devices         zero physical devices
//   HYPERCINE_VULKAN_FAKE_MODE=graphics_only_queue   one device, graphics queue only
//   HYPERCINE_VULKAN_FAKE_MODE=no_host_memory        one device + compute queue,
//                                                    memory types DEVICE_LOCAL only
//
// It never does real work: no queue submission, no memory, no dispatch. Every
// symbol except vkGetInstanceProcAddr is reached only through that entry point.
// No production code is modified.

#include <vulkan/vulkan.h>

#include <cstdint>
#include <cstdlib>
#include <cstring>

namespace {

constexpr uintptr_t kInstanceHandle = 0x1001;
constexpr uintptr_t kPhysicalHandle = 0x1002;
constexpr uintptr_t kDeviceHandle = 0x1003;

const char* fake_mode() {
    const char* m = std::getenv("HYPERCINE_VULKAN_FAKE_MODE");
    return m ? m : "";
}

bool null_devices() { return std::strcmp(fake_mode(), "null_devices") == 0; }
bool graphics_only_queue() { return std::strcmp(fake_mode(), "graphics_only_queue") == 0; }
bool no_host_memory() { return std::strcmp(fake_mode(), "no_host_memory") == 0; }

VKAPI_ATTR VkResult VKAPI_CALL fake_create_instance(const VkInstanceCreateInfo*,
                                                    const VkAllocationCallbacks*,
                                                    VkInstance* out) {
    if (!out) return VK_ERROR_INITIALIZATION_FAILED;
    *out = reinterpret_cast<VkInstance>(kInstanceHandle);
    return VK_SUCCESS;
}

VKAPI_ATTR VkResult VKAPI_CALL fake_enumerate_physical_devices(VkInstance, uint32_t* count,
                                                               VkPhysicalDevice* devices) {
    if (!count) return VK_ERROR_INITIALIZATION_FAILED;
    const uint32_t n = null_devices() ? 0u : 1u;
    if (!devices) {
        *count = n;
        return VK_SUCCESS;
    }
    if (*count < n) return VK_INCOMPLETE;
    if (n == 1u) devices[0] = reinterpret_cast<VkPhysicalDevice>(kPhysicalHandle);
    *count = n;
    return VK_SUCCESS;
}

VKAPI_ATTR void VKAPI_CALL fake_get_physical_device_properties(VkPhysicalDevice,
                                                               VkPhysicalDeviceProperties* out) {
    if (!out) return;
    VkPhysicalDeviceProperties p{};
    std::strncpy(p.deviceName, "S3 refusal fake device", VK_MAX_PHYSICAL_DEVICE_NAME_SIZE - 1);
    p.deviceType = VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU;
    p.vendorID = 0x1234;
    p.deviceID = 0x5678;
    p.apiVersion = VK_API_VERSION_1_0;
    p.driverVersion = 1;
    p.limits.maxStorageBufferRange = 1u << 26;
    p.limits.maxComputeWorkGroupInvocations = 1024;
    p.limits.maxComputeWorkGroupSize[0] = 1024;
    p.limits.maxComputeWorkGroupSize[1] = 1024;
    p.limits.maxComputeWorkGroupSize[2] = 64;
    *out = p;
}

VKAPI_ATTR void VKAPI_CALL fake_get_physical_device_queue_family_properties(
    VkPhysicalDevice, uint32_t* count, VkQueueFamilyProperties* props) {
    if (!count) return;
    if (!props) {
        *count = 1;
        return;
    }
    if (*count < 1) return;
    props[0] = VkQueueFamilyProperties{};
    props[0].queueFlags = graphics_only_queue() ? VK_QUEUE_GRAPHICS_BIT : VK_QUEUE_COMPUTE_BIT;
    props[0].queueCount = 1;
    props[0].timestampValidBits = 0;
    props[0].minImageTransferGranularity = VkExtent3D{1, 1, 1};
    *count = 1;
}

VKAPI_ATTR void VKAPI_CALL fake_get_physical_device_memory_properties(
    VkPhysicalDevice, VkPhysicalDeviceMemoryProperties* out) {
    if (!out) return;
    VkPhysicalDeviceMemoryProperties m{};
    m.memoryTypeCount = 1;
    m.memoryTypes[0].propertyFlags =
        no_host_memory() ? VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT
                         : (VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT);
    m.memoryTypes[0].heapIndex = 0;
    m.memoryHeapCount = 1;
    m.memoryHeaps[0].size = 1ull << 28;
    m.memoryHeaps[0].flags = VK_MEMORY_HEAP_DEVICE_LOCAL_BIT;
    *out = m;
}

VKAPI_ATTR VkResult VKAPI_CALL fake_create_device(VkPhysicalDevice, const VkDeviceCreateInfo*,
                                                  const VkAllocationCallbacks*, VkDevice* out) {
    if (!out) return VK_ERROR_INITIALIZATION_FAILED;
    *out = reinterpret_cast<VkDevice>(kDeviceHandle);
    return VK_SUCCESS;
}

VKAPI_ATTR void VKAPI_CALL fake_destroy_device(VkDevice, const VkAllocationCallbacks*) {}

VKAPI_ATTR void VKAPI_CALL fake_destroy_instance(VkInstance, const VkAllocationCallbacks*) {}

} // namespace

// The only exported symbol: everything else is resolved through this function.
extern "C" VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL vkGetInstanceProcAddr(VkInstance,
                                                                          const char* name) {
    if (!name) return nullptr;
    if (std::strcmp(name, "vkCreateInstance") == 0)
        return reinterpret_cast<PFN_vkVoidFunction>(&fake_create_instance);
    if (std::strcmp(name, "vkEnumeratePhysicalDevices") == 0)
        return reinterpret_cast<PFN_vkVoidFunction>(&fake_enumerate_physical_devices);
    if (std::strcmp(name, "vkGetPhysicalDeviceProperties") == 0)
        return reinterpret_cast<PFN_vkVoidFunction>(&fake_get_physical_device_properties);
    if (std::strcmp(name, "vkGetPhysicalDeviceQueueFamilyProperties") == 0)
        return reinterpret_cast<PFN_vkVoidFunction>(&fake_get_physical_device_queue_family_properties);
    if (std::strcmp(name, "vkGetPhysicalDeviceMemoryProperties") == 0)
        return reinterpret_cast<PFN_vkVoidFunction>(&fake_get_physical_device_memory_properties);
    if (std::strcmp(name, "vkCreateDevice") == 0)
        return reinterpret_cast<PFN_vkVoidFunction>(&fake_create_device);
    if (std::strcmp(name, "vkDestroyDevice") == 0)
        return reinterpret_cast<PFN_vkVoidFunction>(&fake_destroy_device);
    if (std::strcmp(name, "vkDestroyInstance") == 0)
        return reinterpret_cast<PFN_vkVoidFunction>(&fake_destroy_instance);
    return nullptr;
}
