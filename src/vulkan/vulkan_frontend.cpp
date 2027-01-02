// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Headless Vulkan compute backend for the HyperCine P1 slice.
//
// Design choices (all documented in docs/LINUX_VULKAN_BACKEND.md):
//   * libvulkan is loaded through dlopen so that a host without the Vulkan
//     loader at runtime still links the binary; discovery then reports
//     "unavailable" instead of aborting at load time.
//   * Buffers are host-visible + host-coherent for P1: correctness first. The
//     measured GPU time is the compute dispatch (timestamped), not the copy.
//   * Nothing here includes Vulkan headers in a public header; they live only
//     in this translation unit.

#include "../core/filmscan3_backend.h"
#include "vulkan_wavelet.h"

#include "hypercine/vulkan_frontend.h"
#ifdef HYPERCINE_VULKAN_INVERSE_AVAILABLE
#include "vulkan_inverse.h"
#endif

#include <vulkan/vulkan.h>

#include "vulkan_admission.h"
#include "vulkan_lifetime.h"
#include "vulkan_test_seam.h"

#include <algorithm>
#include <atomic>
#include <cstdint>
#include <cstring>
#include <sstream>
#include <stdexcept>
#include <string>
#include <type_traits>
#include <utility>
#include <vector>

#if defined(_WIN32)
#include <windows.h>
static void* vk_open(const char* p) { return reinterpret_cast<void*>(LoadLibraryA(p)); }
static void* vk_sym(void* h, const char* n) { return reinterpret_cast<void*>(GetProcAddress(reinterpret_cast<HMODULE>(h), n)); }
#else
#include <dlfcn.h>
static void* vk_open(const char* p) { return dlopen(p, RTLD_NOW | RTLD_LOCAL); }
static void* vk_sym(void* h, const char* n) { return dlsym(h, n); }
#endif

// The generated header ships static const arrays per shader.
#include "vulkan_shaders_generated.h"

namespace hypercine {
namespace vulkan {
namespace {

constexpr uint32_t kInvalid = 0xFFFFFFFFu;

// ---------------------------------------------------------------------------
// Internal fault seam (#419). With no plan installed these are one relaxed
// load each; the create/destroy counters are the evidence the fault test reads.
// ---------------------------------------------------------------------------
std::atomic<int> g_fail_stage{static_cast<int>(detail::Stage::None)};
// Result an armed fault reports when the frontend is allowed to simulate the
// driver's answer instead of throwing before the call (see fail_next_result).
std::atomic<int32_t> g_fail_result{0};
// Retry-only fault for a second wait after a reported failure (see
// fail_retry_result). Consumed once, like g_fail_stage.
std::atomic<int> g_fail_retry_stage{static_cast<int>(detail::Stage::None)};
std::atomic<int32_t> g_fail_retry_result{0};
std::atomic<uint64_t> g_objects_created{0};
std::atomic<uint64_t> g_objects_destroyed{0};
std::atomic<uint64_t> g_faults_fired{0};
std::atomic<uint64_t> g_objects_abandoned{0};
std::atomic<uint64_t> g_objects_lost{0};
std::atomic<uint64_t> g_queue_idle_waits{0};
// One-shot test-only ceiling for maxComputeWorkGroupCount[0..2]. The tuple is
// thread-local, so a session construction consumes the complete tuple set by
// the same thread and no other thread can observe or mix its axes.
struct ForcedDispatchAxisLimits {
    bool pending = false;
    uint64_t values[3] = {0, 0, 0};
};
thread_local ForcedDispatchAxisLimits t_forced_dispatch_axis_limits;
thread_local uint64_t t_resident_alignment = 0;

bool take_forced_dispatch_axis_limits(uint64_t out[3]) {
    if (!t_forced_dispatch_axis_limits.pending) return false;
    out[0] = t_forced_dispatch_axis_limits.values[0];
    out[1] = t_forced_dispatch_axis_limits.values[1];
    out[2] = t_forced_dispatch_axis_limits.values[2];
    t_forced_dispatch_axis_limits.pending = false;
    return true;
}

// Handles are opaque to the ledger. A dispatchable handle is a pointer, a
// non-dispatchable one is an integer, so the conversion has to branch.
template <typename H>
std::uint64_t handle_bits(H h) {
    if constexpr (std::is_pointer<H>::value) {
        return static_cast<std::uint64_t>(reinterpret_cast<std::uintptr_t>(h));
    } else {
        return static_cast<std::uint64_t>(h);
    }
}

template <typename H>
H handle_from(std::uint64_t v) {
    if constexpr (std::is_pointer<H>::value) {
        return reinterpret_cast<H>(static_cast<std::uintptr_t>(v));
    } else {
        return static_cast<H>(v);
    }
}

// VkResult names that may appear in a public message. Anything unknown is
// reported numerically so the actual value is never invented.
const char* vk_result_name(int32_t r) {
    switch (r) {
        case 0: return "VK_SUCCESS";
        case 1: return "VK_NOT_READY";
        case 2: return "VK_TIMEOUT";
        case 3: return "VK_EVENT_SET";
        case 4: return "VK_EVENT_RESET";
        case 5: return "VK_INCOMPLETE";
        case -1: return "VK_ERROR_OUT_OF_HOST_MEMORY";
        case -2: return "VK_ERROR_OUT_OF_DEVICE_MEMORY";
        case -3: return "VK_ERROR_INITIALIZATION_FAILED";
        case -4: return "VK_ERROR_DEVICE_LOST";
        case -5: return "VK_ERROR_MEMORY_MAP_FAILED";
        case -6: return "VK_ERROR_LAYER_NOT_PRESENT";
        case -7: return "VK_ERROR_EXTENSION_NOT_PRESENT";
        case -8: return "VK_ERROR_FEATURE_NOT_PRESENT";
        case -9: return "VK_ERROR_INCOMPATIBLE_DRIVER";
        case -10: return "VK_ERROR_TOO_MANY_OBJECTS";
        case -11: return "VK_ERROR_FORMAT_NOT_SUPPORTED";
        case -12: return "VK_ERROR_FRAGMENTED_POOL";
        case -1000000000: return "VK_ERROR_SURFACE_LOST_KHR";
        case -1000000001: return "VK_ERROR_NATIVE_WINDOW_IN_USE_KHR";
        default: return nullptr;
    }
}

std::string vk_result_text(int32_t r) {
    if (const char* n = vk_result_name(r)) return std::string(n);
    return std::string("VkResult(") + std::to_string(r) + ")";
}

bool take_fault(detail::Stage s, int32_t* injected = nullptr) {
    int expected = static_cast<int>(s);
    if (g_fail_stage.load(std::memory_order_relaxed) != expected) return false;
    if (!g_fail_stage.compare_exchange_strong(expected, static_cast<int>(detail::Stage::None))) return false;
    if (injected) *injected = g_fail_result.load(std::memory_order_relaxed);
    g_faults_fired.fetch_add(1, std::memory_order_relaxed);
    return true;
}

bool take_retry_fault(detail::Stage s, int32_t* injected = nullptr) {
    int expected = static_cast<int>(s);
    if (g_fail_retry_stage.load(std::memory_order_relaxed) != expected) return false;
    if (!g_fail_retry_stage.compare_exchange_strong(expected, static_cast<int>(detail::Stage::None))) return false;
    if (injected) *injected = g_fail_retry_result.load(std::memory_order_relaxed);
    g_faults_fired.fetch_add(1, std::memory_order_relaxed);
    return true;
}

PFN_vkGetInstanceProcAddr fp_vkGetInstanceProcAddr = nullptr;

#define VK_FN_LIST(X) \
    X(vkGetPhysicalDeviceProperties) \
    X(vkGetPhysicalDeviceMemoryProperties) \
    X(vkGetPhysicalDeviceQueueFamilyProperties) \
    X(vkCreateDevice) \
    X(vkEnumeratePhysicalDevices) \
    X(vkDestroyInstance) \
    X(vkGetDeviceQueue) \
    X(vkCreateBuffer) \
    X(vkDestroyBuffer) \
    X(vkGetBufferMemoryRequirements) \
    X(vkAllocateMemory) \
    X(vkFreeMemory) \
    X(vkBindBufferMemory) \
    X(vkMapMemory) \
    X(vkUnmapMemory) \
    X(vkCreateShaderModule) \
    X(vkDestroyShaderModule) \
    X(vkCreateDescriptorSetLayout) \
    X(vkDestroyDescriptorSetLayout) \
    X(vkCreatePipelineLayout) \
    X(vkDestroyPipelineLayout) \
    X(vkCreateComputePipelines) \
    X(vkDestroyPipeline) \
    X(vkCreateDescriptorPool) \
    X(vkDestroyDescriptorPool) \
    X(vkAllocateDescriptorSets) \
    X(vkUpdateDescriptorSets) \
    X(vkCreateCommandPool) \
    X(vkDestroyCommandPool) \
    X(vkAllocateCommandBuffers) \
    X(vkBeginCommandBuffer) \
    X(vkCmdBindPipeline) \
    X(vkCmdBindDescriptorSets) \
    X(vkCmdPushConstants) \
    X(vkCmdDispatch) \
    X(vkCmdPipelineBarrier) \
    X(vkEndCommandBuffer) \
    X(vkQueueSubmit) \
    X(vkQueueWaitIdle) \
    X(vkDestroyDevice) \
    X(vkCreateQueryPool) \
    X(vkDestroyQueryPool) \
    X(vkCmdWriteTimestamp) \
    X(vkGetQueryPoolResults) \
    X(vkCmdResetQueryPool)

struct Api {
    void* handle = nullptr;
#define DECL(f) PFN_##f f = nullptr;
    VK_FN_LIST(DECL)
#undef DECL
    PFN_vkCreateInstance vkCreateInstance = nullptr;

    bool load() {
#if defined(_WIN32)
        const char* libs[] = {"vulkan-1.dll"};
#else
        const char* libs[] = {"libvulkan.so.1", "libvulkan.so"};
#endif
        for (const char* l : libs) { handle = vk_open(l); if (handle) break; }
        if (!handle) return false;
        fp_vkGetInstanceProcAddr = reinterpret_cast<PFN_vkGetInstanceProcAddr>(vk_sym(handle, "vkGetInstanceProcAddr"));
        if (!fp_vkGetInstanceProcAddr) return false;
        vkCreateInstance = reinterpret_cast<PFN_vkCreateInstance>(fp_vkGetInstanceProcAddr(nullptr, "vkCreateInstance"));
        if (!vkCreateInstance) return false;
        return true;
    }
};

Api g_api;
bool ensure_api() {
    static const bool loaded = g_api.load();
    return loaded;
}

// Resolve a device-level function through the loader once a device is live.
void* dev_proc(VkInstance instance, const char* name) {
    return reinterpret_cast<void*>(fp_vkGetInstanceProcAddr(instance, name));
}

std::string version_string(uint32_t v) {
    std::ostringstream ss;
    ss << VK_VERSION_MAJOR(v) << "." << VK_VERSION_MINOR(v) << "." << VK_VERSION_PATCH(v);
    return ss.str();
}

struct InstanceBundle {
    VkInstance instance = VK_NULL_HANDLE;
    InstanceBundle() = default;
    InstanceBundle(const InstanceBundle&) = delete;
    InstanceBundle& operator=(const InstanceBundle&) = delete;
    ~InstanceBundle() {
        if (instance && g_api.vkDestroyInstance) {
            g_api.vkDestroyInstance(instance, nullptr);
            g_objects_destroyed.fetch_add(1, std::memory_order_relaxed);
        }
    }
    std::vector<VkPhysicalDevice> devices;
    VkPhysicalDevice chosen = VK_NULL_HANDLE;
    uint32_t chosen_index = kInvalid;
    VkPhysicalDeviceProperties props{};
    VkPhysicalDeviceMemoryProperties mem{};
    uint32_t compute_family = kInvalid;
};

bool open_instance(InstanceBundle& out, std::string& why, uint32_t index = kInvalid) {
    if (!ensure_api()) { why = "libvulkan could not be loaded"; return false; }

    // Instance-level entry points must be queried with a live VkInstance;
    // vkGetInstanceProcAddr(nullptr, ...) only returns global commands.
    VkApplicationInfo app{};
    app.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO;
    app.pApplicationName = "HyperCine";
    app.apiVersion = VK_API_VERSION_1_0;

    VkInstanceCreateInfo ci{};
    ci.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO;
    ci.pApplicationInfo = &app;

    // VK_KHR_portability_enumeration is needed on some platforms (e.g. macOS
    // MoltenVK) to enumerate non-conformant devices; harmless when absent.
    std::vector<const char*> exts;
#if defined(__APPLE__)
    exts.push_back("VK_KHR_portability_enumeration");
#endif
    ci.enabledExtensionCount = static_cast<uint32_t>(exts.size());
    ci.ppEnabledExtensionNames = exts.empty() ? nullptr : exts.data();

    VkInstance instance = VK_NULL_HANDLE;
    if (g_api.vkCreateInstance(&ci, nullptr, &instance) != VK_SUCCESS) {
        why = "vkCreateInstance failed";
        out.instance = VK_NULL_HANDLE;
        return false;
    }
    out.instance = instance;
    g_objects_created.fetch_add(1, std::memory_order_relaxed);
    // Every early return below now has to give the instance back: the previous
    // code left a live VkInstance behind on each of these paths, and the
    // constructor's catch block only deleted the Impl.
    auto abandon = [&](const char* reason) {
        why = reason;
        if (out.instance) {
            auto destroy = reinterpret_cast<PFN_vkDestroyInstance>(
                fp_vkGetInstanceProcAddr(out.instance, "vkDestroyInstance"));
            if (destroy) destroy(out.instance, nullptr);
            g_objects_destroyed.fetch_add(1, std::memory_order_relaxed);
            out.instance = VK_NULL_HANDLE;
        }
        out.devices.clear();
        out.chosen = VK_NULL_HANDLE;
        out.compute_family = kInvalid;
        return false;
    };

    // Load instance-level commands now that an instance exists.
    g_api.vkEnumeratePhysicalDevices = reinterpret_cast<PFN_vkEnumeratePhysicalDevices>(fp_vkGetInstanceProcAddr(out.instance, "vkEnumeratePhysicalDevices"));
    g_api.vkGetPhysicalDeviceProperties = reinterpret_cast<PFN_vkGetPhysicalDeviceProperties>(fp_vkGetInstanceProcAddr(out.instance, "vkGetPhysicalDeviceProperties"));
    g_api.vkGetPhysicalDeviceMemoryProperties = reinterpret_cast<PFN_vkGetPhysicalDeviceMemoryProperties>(fp_vkGetInstanceProcAddr(out.instance, "vkGetPhysicalDeviceMemoryProperties"));
    g_api.vkGetPhysicalDeviceQueueFamilyProperties = reinterpret_cast<PFN_vkGetPhysicalDeviceQueueFamilyProperties>(fp_vkGetInstanceProcAddr(out.instance, "vkGetPhysicalDeviceQueueFamilyProperties"));
    g_api.vkCreateDevice = reinterpret_cast<PFN_vkCreateDevice>(fp_vkGetInstanceProcAddr(out.instance, "vkCreateDevice"));
    g_api.vkDestroyInstance = reinterpret_cast<PFN_vkDestroyInstance>(fp_vkGetInstanceProcAddr(out.instance, "vkDestroyInstance"));
    if (!g_api.vkEnumeratePhysicalDevices || !g_api.vkGetPhysicalDeviceProperties ||
        !g_api.vkGetPhysicalDeviceMemoryProperties || !g_api.vkGetPhysicalDeviceQueueFamilyProperties ||
        !g_api.vkCreateDevice || !g_api.vkDestroyInstance) {
        why = "Vulkan instance commands unavailable from the loader";
        return abandon("Vulkan instance commands unavailable from the loader");
    }

    uint32_t count = 0;
    if (g_api.vkEnumeratePhysicalDevices(out.instance, &count, nullptr) != VK_SUCCESS || count == 0) {
        return abandon("no Vulkan physical devices");
    }
    out.devices.resize(count);
    // The second enumeration is a separate call with its own result: a loader in
    // a race can return fewer devices here, so the count is re-read and clamped.
    VkResult enum2 = g_api.vkEnumeratePhysicalDevices(out.instance, &count, out.devices.data());
    if (enum2 != VK_SUCCESS) {
        return abandon("second vkEnumeratePhysicalDevices failed");
    }
    if (count < out.devices.size()) out.devices.resize(count);
    if (index != kInvalid && index >= out.devices.size())
        return abandon("Vulkan physical device index unavailable");

    // Prefer a discrete GPU with a compute queue; fall back to integrated, then
    // anything with a compute queue. Never silently pick a CPU device if a
    // real GPU is present.
    int best_score = -1;
    const uint32_t device_count = static_cast<uint32_t>(out.devices.size());
    for (uint32_t di = 0; di < device_count; ++di) {
        if (index != kInvalid && di != index) continue;
        VkPhysicalDevice d = out.devices[di];
        VkPhysicalDeviceProperties p{};
        g_api.vkGetPhysicalDeviceProperties(d, &p);
        uint32_t qcount = 0;
        g_api.vkGetPhysicalDeviceQueueFamilyProperties(d, &qcount, nullptr);
        std::vector<VkQueueFamilyProperties> qs(qcount);
        g_api.vkGetPhysicalDeviceQueueFamilyProperties(d, &qcount, qs.data());
        uint32_t fam = kInvalid;
        for (uint32_t q = 0; q < qcount; ++q) {
            if (qs[q].queueFlags & VK_QUEUE_COMPUTE_BIT) { fam = q; break; }
        }
        if (fam == kInvalid) continue;
        int score = 0;
        if (p.deviceType == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU) score = 3;
        else if (p.deviceType == VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU) score = 2;
        else if (p.deviceType == VK_PHYSICAL_DEVICE_TYPE_CPU) score = 0;
        else score = 1;
        if (score > best_score) {
            best_score = score;
            out.chosen = d;
            out.chosen_index = di;
            out.props = p;
            out.compute_family = fam;
        }
    }
    if (out.chosen == VK_NULL_HANDLE) return abandon("no compute-capable queue family");
    g_api.vkGetPhysicalDeviceMemoryProperties(out.chosen, &out.mem);
    return true;
}

// Per-buffer host-visible and host-coherent selection for P1. The buffer's own
// memoryTypeBits decide which types are legal for it: choosing one global type
// and hoping it is allowed for every buffer is the defect this replaced.
// Prefer HOST_CACHED when the device offers an allowed cached type, and fall
// back to plain HOST_VISIBLE|HOST_COHERENT when it does not.
uint32_t pick_buffer_memory_type(const VkPhysicalDeviceMemoryProperties& mem,
                                uint32_t memory_type_bits) {
    uint32_t flags[32];
    const uint32_t n = mem.memoryTypeCount > 32u ? 32u : mem.memoryTypeCount;
    for (uint32_t i = 0; i < n; ++i) flags[i] = mem.memoryTypes[i].propertyFlags;
    const uint32_t base = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
    const int32_t idx = admission::select_preferred_memory_type(
        n, flags, memory_type_bits, base, VK_MEMORY_PROPERTY_HOST_CACHED_BIT, 0u);
    return idx < 0 ? kInvalid : static_cast<uint32_t>(idx);
}

// A resident buffer counts as device-local only when the memory type is
// DEVICE_LOCAL and not host-visible. A CPU Vulkan device (e.g. llvmpipe) exposes
// its storage as DEVICE_LOCAL|HOST_VISIBLE; calling that device-local would be
// false, so it falls back to host memory and reports `device_local = false`.
uint32_t find_device_memory_type(const VkPhysicalDeviceMemoryProperties& mem) {
    const VkMemoryPropertyFlags local = VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT;
    const VkMemoryPropertyFlags host = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT;
    for (uint32_t i = 0; i < mem.memoryTypeCount; ++i) {
        if ((mem.memoryTypes[i].propertyFlags & local) &&
            !(mem.memoryTypes[i].propertyFlags & host)) return i;
    }
    return kInvalid;
}

// Device-local and not host-visible, but per THIS buffer's memoryTypeBits.
// Mirrors find_device_memory_type() while obeying the per-buffer mask (#419).
uint32_t pick_device_memory_type(const VkPhysicalDeviceMemoryProperties& mem,
                                 uint32_t memory_type_bits) {
    uint32_t flags[32];
    const uint32_t n = mem.memoryTypeCount > 32u ? 32u : mem.memoryTypeCount;
    for (uint32_t i = 0; i < n; ++i) flags[i] = mem.memoryTypes[i].propertyFlags;
    const int32_t idx = admission::select_memory_type(
        n, flags, memory_type_bits,
        VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT);
    return idx < 0 ? kInvalid : static_cast<uint32_t>(idx);
}

} // namespace

struct VulkanFrontend::Impl : lifetime::Sink {
    uint64_t dispatches = 0;
    double last_gpu_ns = -1.0;
    VkInstance instance = VK_NULL_HANDLE;
    VkPhysicalDevice physical = VK_NULL_HANDLE;
    VkDevice device = VK_NULL_HANDLE;
    VkQueue queue = VK_NULL_HANDLE;
    uint32_t queue_family = kInvalid;
    VkPhysicalDeviceProperties props{};
    VkPhysicalDeviceMemoryProperties mem{};
    admission::Limits limits{};
    uint64_t device_heap_bytes = 0;      // heap of that memory type
    uint64_t host_heap_bytes = 0;
    HostDeviceCounters counters;

    void count_write(uint64_t bytes) {
        ++counters.host_copy_calls;
        counters.host_write_bytes += bytes;
    }
    void count_read(uint64_t bytes) {
        ++counters.host_copy_calls;
        counters.host_read_bytes += bytes;
    }

    VkCommandPool cmd_pool = VK_NULL_HANDLE;
    VkDescriptorPool desc_pool = VK_NULL_HANDLE;
    VkQueryPool query_pool = VK_NULL_HANDLE;
    bool timestamps = false;

    // Ownership of every live object. A release is only performed when the
    // ledger's completion state allows it, so no destructor can free something
    // that may still be executing (#419).
    lifetime::Ledger ledger;

    // Completion observation is separate from first_error: first_error keeps
    // the first diagnosis, while the observer combines run()'s second wait and
    // teardown's last idle observation monotonically.
    lifetime::CompletionObserver completion_observer;

    // First error observed by this session, preserved across the teardown path.
    int32_t first_error = 0;
    std::uint64_t reported_abandoned = 0;
    std::uint64_t reported_lost = 0;

    // Route one wait/retry answer through the shared observer into the ledger.
    void observe_completion_result(int32_t result) {
        lifetime::observe_result(ledger, completion_observer, result);
    }

    // Refuse work on a session that can no longer complete any. The two terminal
    // states are not the same thing to a caller -- a lost device is a driver-level
    // event, an unresolved wait is an observation failure -- so the message names
    // which one stopped this session.
    void require_usable() const {
        switch (ledger.completion()) {
            case lifetime::Completion::Complete:
                if (ledger.disposable()) return;
                throw std::runtime_error(
                    "Vulkan session is unusable after a failed resource cleanup; construct a new "
                    "frontend");
            case lifetime::Completion::DeviceLost:
                throw std::runtime_error(
                    "Vulkan session is unusable after VK_ERROR_DEVICE_LOST: the device is lost, "
                    "no further work is admitted and teardown performs an explicit "
                    "dependency-ordered child-first cleanup; construct a new frontend");
            default:
                throw std::runtime_error(
                    "Vulkan session is unusable after an unresolved wait; construct a new frontend");
        }
    }

    // A successful creation made by this session: counted and owned.
    void record_new(lifetime::Kind kind, std::uint64_t handle) {
        if (handle == 0) return;
        ledger.record(kind, handle);
        g_objects_created.fetch_add(1, std::memory_order_relaxed);
    }

    // An object created before this session existed (the instance from
    // open_instance, which already counted itself).
    void adopt(lifetime::Kind kind, std::uint64_t handle) {
        if (handle == 0) return;
        ledger.record(kind, handle);
    }

    // device-level entry points
    PFN_vkGetDeviceQueue vkGetDeviceQueue = nullptr;
    PFN_vkCreateBuffer vkCreateBuffer = nullptr;
    PFN_vkDestroyBuffer vkDestroyBuffer = nullptr;
    PFN_vkGetBufferMemoryRequirements vkGetBufferMemoryRequirements = nullptr;
    PFN_vkAllocateMemory vkAllocateMemory = nullptr;
    PFN_vkFreeMemory vkFreeMemory = nullptr;
    PFN_vkBindBufferMemory vkBindBufferMemory = nullptr;
    PFN_vkMapMemory vkMapMemory = nullptr;
    PFN_vkUnmapMemory vkUnmapMemory = nullptr;
    PFN_vkCreateShaderModule vkCreateShaderModule = nullptr;
    PFN_vkDestroyShaderModule vkDestroyShaderModule = nullptr;
    PFN_vkCreateDescriptorSetLayout vkCreateDescriptorSetLayout = nullptr;
    PFN_vkDestroyDescriptorSetLayout vkDestroyDescriptorSetLayout = nullptr;
    PFN_vkCreatePipelineLayout vkCreatePipelineLayout = nullptr;
    PFN_vkDestroyPipelineLayout vkDestroyPipelineLayout = nullptr;
    PFN_vkCreateComputePipelines vkCreateComputePipelines = nullptr;
    PFN_vkDestroyPipeline vkDestroyPipeline = nullptr;
    PFN_vkCreateDescriptorPool vkCreateDescriptorPool = nullptr;
    PFN_vkDestroyDescriptorPool vkDestroyDescriptorPool = nullptr;
    PFN_vkResetDescriptorPool vkResetDescriptorPool = nullptr;
    PFN_vkAllocateDescriptorSets vkAllocateDescriptorSets = nullptr;
    PFN_vkFreeDescriptorSets vkFreeDescriptorSets = nullptr;
    PFN_vkUpdateDescriptorSets vkUpdateDescriptorSets = nullptr;
    PFN_vkCreateCommandPool vkCreateCommandPool = nullptr;
    PFN_vkDestroyCommandPool vkDestroyCommandPool = nullptr;
    PFN_vkAllocateCommandBuffers vkAllocateCommandBuffers = nullptr;
    PFN_vkFreeCommandBuffers vkFreeCommandBuffers = nullptr;
    PFN_vkBeginCommandBuffer vkBeginCommandBuffer = nullptr;
    PFN_vkCmdBindPipeline vkCmdBindPipeline = nullptr;
    PFN_vkCmdBindDescriptorSets vkCmdBindDescriptorSets = nullptr;
    PFN_vkCmdPushConstants vkCmdPushConstants = nullptr;
    PFN_vkCmdDispatch vkCmdDispatch = nullptr;
    PFN_vkCmdPipelineBarrier vkCmdPipelineBarrier = nullptr;
    PFN_vkCmdCopyBuffer vkCmdCopyBuffer = nullptr;
    PFN_vkEndCommandBuffer vkEndCommandBuffer = nullptr;
    PFN_vkQueueSubmit vkQueueSubmit = nullptr;
    PFN_vkQueueWaitIdle vkQueueWaitIdle = nullptr;
    PFN_vkCreateQueryPool vkCreateQueryPool = nullptr;
    PFN_vkCmdWriteTimestamp vkCmdWriteTimestamp = nullptr;
    PFN_vkGetQueryPoolResults vkGetQueryPoolResults = nullptr;
    PFN_vkCmdResetQueryPool vkCmdResetQueryPool = nullptr;
    PFN_vkDestroyQueryPool vkDestroyQueryPool = nullptr;
    PFN_vkDestroyDevice vkDestroyDevice = nullptr;

    // The single place a driver destroy is issued. Reached only through
    // Ledger::release/drain, i.e. only when the completion state allows it.
    // The reply reports whether the entry point exists and whether the call
    // actually ran and succeeded; the ledger counts anything else as retained.
    lifetime::SinkReply dispose(lifetime::Kind kind, std::uint64_t h) override {
        auto done = [&]() -> lifetime::SinkReply {
            g_objects_destroyed.fetch_add(1, std::memory_order_relaxed);
            return {true, true};
        };
        switch (kind) {
            case lifetime::Kind::Instance:
                if (!g_api.vkDestroyInstance) return {false, false};
                g_api.vkDestroyInstance(handle_from<VkInstance>(h), nullptr);
                return done();
            case lifetime::Kind::Device:
                if (!vkDestroyDevice) return {false, false};
                vkDestroyDevice(handle_from<VkDevice>(h), nullptr);
                return done();
            case lifetime::Kind::CommandPool:
                if (!vkDestroyCommandPool) return {false, false};
                vkDestroyCommandPool(device, handle_from<VkCommandPool>(h), nullptr);
                return done();
            case lifetime::Kind::DescriptorPool:
                if (!vkDestroyDescriptorPool) return {false, false};
                vkDestroyDescriptorPool(device, handle_from<VkDescriptorPool>(h), nullptr);
                return done();
            case lifetime::Kind::QueryPool:
                if (!vkDestroyQueryPool) return {false, false};
                vkDestroyQueryPool(device, handle_from<VkQueryPool>(h), nullptr);
                return done();
            case lifetime::Kind::ShaderModule:
                if (!vkDestroyShaderModule) return {false, false};
                vkDestroyShaderModule(device, handle_from<VkShaderModule>(h), nullptr);
                return done();
            case lifetime::Kind::DescriptorSetLayout:
                if (!vkDestroyDescriptorSetLayout) return {false, false};
                vkDestroyDescriptorSetLayout(device, handle_from<VkDescriptorSetLayout>(h), nullptr);
                return done();
            case lifetime::Kind::PipelineLayout:
                if (!vkDestroyPipelineLayout) return {false, false};
                vkDestroyPipelineLayout(device, handle_from<VkPipelineLayout>(h), nullptr);
                return done();
            case lifetime::Kind::Pipeline:
                if (!vkDestroyPipeline) return {false, false};
                vkDestroyPipeline(device, handle_from<VkPipeline>(h), nullptr);
                return done();
            case lifetime::Kind::Buffer:
                if (!vkDestroyBuffer) return {false, false};
                vkDestroyBuffer(device, handle_from<VkBuffer>(h), nullptr);
                return done();
            case lifetime::Kind::DeviceMemory:
                if (!vkFreeMemory) return {false, false};
                vkFreeMemory(device, handle_from<VkDeviceMemory>(h), nullptr);
                return done();
            case lifetime::Kind::DescriptorSet: {
                if (!vkFreeDescriptorSets) return {false, false};
                VkDescriptorSet set = handle_from<VkDescriptorSet>(h);
                if (vkFreeDescriptorSets(device, desc_pool, 1, &set) != VK_SUCCESS)
                    return {true, false};
                return done();
            }
            case lifetime::Kind::CommandBuffer: {
                if (!vkFreeCommandBuffers) return {false, false};
                VkCommandBuffer cb = handle_from<VkCommandBuffer>(h);
                vkFreeCommandBuffers(device, cmd_pool, 1, &cb);
                return done();
            }
            default:
                return {false, false};
        }
    }

    // The single place a tracked mapping is removed. Reached only through the
    // ledger before a buffer or memory is released under Complete and
    // confirmed DeviceLost. A missing entry point is reported as retained.
    lifetime::SinkReply unmap(std::uint64_t h) override {
        if (!vkUnmapMemory || device == VK_NULL_HANDLE) return {false, false};
        vkUnmapMemory(device, handle_from<VkDeviceMemory>(h));
        return {true, true};
    }

    template <typename T>
    void bind(const char* name, T& slot) {
        slot = reinterpret_cast<T>(dev_proc(instance, name));
        if (!slot) throw std::runtime_error(std::string("Vulkan device function missing: ") + name);
    }

    // --- resource helpers ---
    struct Buffer {
        VkBuffer buffer = VK_NULL_HANDLE;
        VkDeviceMemory memory = VK_NULL_HANDLE;
        void* mapped = nullptr;
        VkDeviceSize size = 0;
        VkDeviceSize alloc_bytes = 0;   // real VkMemoryRequirements::size
        bool device_only = false;       // selected type is local and not host-visible
    };

    Buffer make_buffer(VkDeviceSize bytes, VkBufferUsageFlags usage, bool want_device = false) {
        if (!bytes ||
            ((usage & VK_BUFFER_USAGE_STORAGE_BUFFER_BIT) &&
             bytes > props.limits.maxStorageBufferRange))
            throw std::length_error("unsupported storage buffer size");
        Buffer b;
        b.size = bytes;
        VkBufferCreateInfo bi{};
        bi.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO;
        bi.size = bytes;
        bi.usage = usage;
        bi.sharingMode = VK_SHARING_MODE_EXCLUSIVE;
        // Each step below rolls back exactly what it already created, so a
        // throw cannot leave a live VkBuffer or VkDeviceMemory behind.
        if (take_fault(detail::Stage::CreateBuffer)) {
            throw std::runtime_error("vkCreateBuffer failed (injected)");
        }
        if (vkCreateBuffer(device, &bi, nullptr, &b.buffer) != VK_SUCCESS)
            throw std::runtime_error("vkCreateBuffer failed");
        record_new(lifetime::Kind::Buffer, handle_bits(b.buffer));

        VkMemoryRequirements req{};
        vkGetBufferMemoryRequirements(device, b.buffer, &req);
        if (req.size == 0) {
            destroy(b);
            throw std::runtime_error("vkGetBufferMemoryRequirements returned size 0");
        }
        // A resident buffer asks for DEVICE_LOCAL (not host-visible) memory
        // that this particular buffer is allowed to use. If the device exposes
        // none, it falls back to the host-visible coherent type; the resident
        // stats then report device_local=false instead of claiming otherwise.
        uint32_t type_index = kInvalid;
        if (want_device) type_index = pick_device_memory_type(mem, req.memoryTypeBits);
        if (type_index == kInvalid) type_index = pick_buffer_memory_type(mem, req.memoryTypeBits);
        if (type_index == kInvalid) {
            destroy(b);
            throw std::runtime_error("no host-visible coherent memory type allowed for this buffer");
        }
        VkMemoryAllocateInfo ai{};
        ai.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO;
        ai.allocationSize = req.size;
        ai.memoryTypeIndex = type_index;
        if (take_fault(detail::Stage::AllocateMemory)) {
            destroy(b);
            throw std::runtime_error("vkAllocateMemory failed (injected)");
        }
        if (vkAllocateMemory(device, &ai, nullptr, &b.memory) != VK_SUCCESS) {
            destroy(b);
            throw std::runtime_error("vkAllocateMemory failed");
        }
        b.alloc_bytes = req.size;
        const auto flags = mem.memoryTypes[ai.memoryTypeIndex].propertyFlags;
        b.device_only = (flags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT) &&
                        !(flags & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT);
        record_new(lifetime::Kind::DeviceMemory, handle_bits(b.memory));

        if (take_fault(detail::Stage::BindBufferMemory)) {
            destroy(b);
            throw std::runtime_error("vkBindBufferMemory failed (injected)");
        }
        if (vkBindBufferMemory(device, b.buffer, b.memory, 0) != VK_SUCCESS) {
            destroy(b);
            throw std::runtime_error("vkBindBufferMemory failed");
        }
        // Device-local memory stays unmapped: transfers go through staging.
        if (!want_device) {
            if (take_fault(detail::Stage::MapMemory)) {
                destroy(b);
                throw std::runtime_error("vkMapMemory failed (injected)");
            }
            if (vkMapMemory(device, b.memory, 0, VK_WHOLE_SIZE, 0, &b.mapped) != VK_SUCCESS) {
                destroy(b);
                throw std::runtime_error("vkMapMemory failed");
            }
            // The mapping belongs to the memory and is now tracked by the ledger.
            // Release and drain remove it exactly once before buffer/memory release.
            ledger.map_memory(handle_bits(b.memory));
        }
        return b;
    }

    void barrier(VkCommandBuffer cmd, VkPipelineStageFlags src_stage, VkAccessFlags src,
                 VkPipelineStageFlags dst_stage, VkAccessFlags dst) {
        if (!vkCmdPipelineBarrier) throw std::runtime_error("vkCmdPipelineBarrier unavailable");
        VkMemoryBarrier mb{};
        mb.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER;
        mb.srcAccessMask = src;
        mb.dstAccessMask = dst;
        vkCmdPipelineBarrier(cmd, src_stage, dst_stage, 0,
                             1, &mb, 0, nullptr, 0, nullptr);
    }

    void copy(VkCommandBuffer cmd, const Buffer& src, VkDeviceSize src_off,
              const Buffer& dst, VkDeviceSize dst_off, VkDeviceSize bytes) {
        VkBufferCopy r{};
        r.srcOffset = src_off;
        r.dstOffset = dst_off;
        r.size = bytes;
        vkCmdCopyBuffer(cmd, src.buffer, dst.buffer, 1, &r);
    }

    void destroy(Buffer& b) {
        // Ownership, including the memory mapping, stays in the ledger. Releasing
        // a buffer or its memory removes the tracked mapping through the sink
        // before the destroy/free call; under an unknown completion or a lost
        // device release() refuses and nothing is unmapped.
        if (b.buffer) {
            ledger.release(*this, lifetime::Kind::Buffer, handle_bits(b.buffer));
            b.buffer = VK_NULL_HANDLE;
        }
        if (b.memory) {
            ledger.release(*this, lifetime::Kind::DeviceMemory, handle_bits(b.memory));
            b.memory = VK_NULL_HANDLE;
        }
        b.mapped = nullptr;
    }

    struct Pipeline {
        VkShaderModule module = VK_NULL_HANDLE;
        VkDescriptorSetLayout dsl = VK_NULL_HANDLE;
        VkPipelineLayout layout = VK_NULL_HANDLE;
        VkPipeline pipeline = VK_NULL_HANDLE;
    };

    Pipeline make_pipeline(const uint32_t* spv, unsigned words, uint32_t binding_count,
                          uint32_t push_bytes) {
        Pipeline p;
        auto rollback = [&](const char* reason) {
            std::string msg(reason);
            destroy_pipeline(p);
            throw std::runtime_error(msg);
        };
        VkShaderModuleCreateInfo mi{};
        mi.sType = VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO;
        mi.codeSize = static_cast<size_t>(words) * 4u;
        mi.pCode = spv;
        if (take_fault(detail::Stage::CreateShaderModule)) rollback("vkCreateShaderModule failed (injected)");
        if (vkCreateShaderModule(device, &mi, nullptr, &p.module) != VK_SUCCESS)
            rollback("vkCreateShaderModule failed");
        record_new(lifetime::Kind::ShaderModule, handle_bits(p.module));

        std::vector<VkDescriptorSetLayoutBinding> b(binding_count);
        for (uint32_t i = 0; i < binding_count; ++i) {
            b[i].binding = i;
            b[i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
            b[i].descriptorCount = 1;
            b[i].stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
        }
        VkDescriptorSetLayoutCreateInfo dl{};
        dl.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO;
        dl.bindingCount = binding_count;
        dl.pBindings = b.data();
        if (take_fault(detail::Stage::CreateDescriptorSetLayout))
            rollback("vkCreateDescriptorSetLayout failed (injected)");
        if (vkCreateDescriptorSetLayout(device, &dl, nullptr, &p.dsl) != VK_SUCCESS)
            rollback("vkCreateDescriptorSetLayout failed");
        record_new(lifetime::Kind::DescriptorSetLayout, handle_bits(p.dsl));

        VkPushConstantRange range{};
        range.stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
        range.offset = 0;
        range.size = push_bytes;
        VkPipelineLayoutCreateInfo pl{};
        pl.sType = VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO;
        pl.setLayoutCount = 1;
        pl.pSetLayouts = &p.dsl;
        pl.pushConstantRangeCount = push_bytes ? 1u : 0u;
        pl.pPushConstantRanges = push_bytes ? &range : nullptr;
        if (take_fault(detail::Stage::CreatePipelineLayout))
            rollback("vkCreatePipelineLayout failed (injected)");
        if (vkCreatePipelineLayout(device, &pl, nullptr, &p.layout) != VK_SUCCESS)
            rollback("vkCreatePipelineLayout failed");
        record_new(lifetime::Kind::PipelineLayout, handle_bits(p.layout));

        VkComputePipelineCreateInfo cp{};
        cp.sType = VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO;
        cp.stage.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
        cp.stage.stage = VK_SHADER_STAGE_COMPUTE_BIT;
        cp.stage.module = p.module;
        cp.stage.pName = "main";
        cp.layout = p.layout;
        if (take_fault(detail::Stage::CreateComputePipelines))
            rollback("vkCreateComputePipelines failed (injected)");
        if (vkCreateComputePipelines(device, VK_NULL_HANDLE, 1, &cp, nullptr, &p.pipeline) != VK_SUCCESS)
            rollback("vkCreateComputePipelines failed");
        record_new(lifetime::Kind::Pipeline, handle_bits(p.pipeline));
        return p;
    }

    void destroy_pipeline(Pipeline& p) {
        if (p.pipeline) {
            ledger.release(*this, lifetime::Kind::Pipeline, handle_bits(p.pipeline));
        }
        if (p.layout) {
            ledger.release(*this, lifetime::Kind::PipelineLayout, handle_bits(p.layout));
        }
        if (p.dsl) {
            ledger.release(*this, lifetime::Kind::DescriptorSetLayout, handle_bits(p.dsl));
        }
        if (p.module) {
            ledger.release(*this, lifetime::Kind::ShaderModule, handle_bits(p.module));
        }
        p = Pipeline{};
    }

    // One dispatch: upload `input` into buffer 0, run, download all writable
    // buffers back into the provided host pointers via a caller-supplied copy.
    struct DispatchResult {
        double gpu_ns = -1.0; // -1 when timestamps are unavailable
    };

    void note_error(int32_t r) {
        if (r != 0 && first_error == 0) first_error = r;
    }

    [[noreturn]] void throw_device_lost() {
        throw std::runtime_error(
            "vkQueueWaitIdle reported VK_ERROR_DEVICE_LOST; the device is lost, the session "
            "cannot be reused, and teardown performs an explicit dependency-ordered child-first "
            "cleanup");
    }

    // Completion failed twice. The completion observer keeps the strongest
    // observation of the pair: a non-loss first result followed by
    // VK_ERROR_DEVICE_LOST is DeviceLost, not Unknown. first_error stays the
    // first diagnostic value.
    [[noreturn]] void throw_after_failed_completion(int32_t first, int32_t second) {
        lifetime::observe_failed_pair_result(ledger, completion_observer, first, second);
        if (completion_observer.completion() == lifetime::Completion::DeviceLost) {
            throw_device_lost();
        }
        throw std::runtime_error(
            "vkQueueWaitIdle failed twice with " + vk_result_text(first) + " then " +
            vk_result_text(second) +
            "; completion is unknown, so the session is quarantined: nothing is freed, no further "
            "dispatch is admitted, and the device-level bundle is retained. Construct a new frontend.");
    }

    void check_result(VkResult result, const char* operation) {
        if (result == VK_SUCCESS) return;
        note_error(static_cast<int32_t>(result));
        if (result == VK_ERROR_DEVICE_LOST)
            observe_completion_result(static_cast<int32_t>(result));
        throw std::runtime_error(std::string(operation) + " failed: " +
                                 vk_result_text(static_cast<int32_t>(result)));
    }

    void submit(VkCommandBuffer cmd) {
        VkSubmitInfo si{};
        si.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
        si.commandBufferCount = 1;
        si.pCommandBuffers = &cmd;
        // An injected result models the driver's answer; an injected fault with no
        // result models a call that never reached the driver at all.
        int32_t injected_submit = 0;
        const bool submit_injected = take_fault(detail::Stage::QueueSubmit, &injected_submit);
        if (submit_injected && injected_submit == 0)
            throw std::runtime_error("vkQueueSubmit failed (injected)");
        const VkResult submit = submit_injected
                                    ? static_cast<VkResult>(injected_submit)
                                    : vkQueueSubmit(queue, 1, &si, VK_NULL_HANDLE);
        // A failed submit may still report a lost device. In that case the
        // ledger retains all children for ordered teardown.
        check_result(submit, "vkQueueSubmit");
    }

    void wait_for_queue() {
        // An injected fault here models "the wait reported failure", not "the
        // call was skipped": the retry below performs the real wait unless a
        // retry fault is armed. An injected result reports that failure with
        // the driver's own answer, which is how a real VK_ERROR_DEVICE_LOST is
        // modelled; zero keeps the old behaviour.
        int32_t injected_wait = 0;
        bool wait_reported_failure = take_fault(detail::Stage::QueueWaitIdle, &injected_wait);
        VkResult wait_result = VK_SUCCESS;
        if (wait_reported_failure) {
            wait_result = static_cast<VkResult>(injected_wait);
        } else {
            g_queue_idle_waits.fetch_add(1, std::memory_order_relaxed);
            wait_result = vkQueueWaitIdle(queue);
            wait_reported_failure = wait_result != VK_SUCCESS;
        }
        if (wait_reported_failure) {
            note_error(static_cast<int32_t>(wait_result));
            // Device loss is permanent: a subsequent "success" must not be read
            // as the work having completed.
            if (wait_result == VK_ERROR_DEVICE_LOST) {
                observe_completion_result(static_cast<int32_t>(wait_result));
                throw_device_lost();
            }
            // One reported failure is not proof that the work is still running,
            // so it is retried once before the session is declared unusable.
            int32_t injected_retry = 0;
            VkResult second = VK_SUCCESS;
            if (take_retry_fault(detail::Stage::QueueWaitIdle, &injected_retry)) {
                second = static_cast<VkResult>(injected_retry);
            } else {
                g_queue_idle_waits.fetch_add(1, std::memory_order_relaxed);
                second = vkQueueWaitIdle(queue);
            }
            if (second != VK_SUCCESS) {
                note_error(static_cast<int32_t>(second));
                // Both wait results feed the completion observer: a non-loss
                // first failure followed by VK_ERROR_DEVICE_LOST is DeviceLost,
                // and the first diagnosis stays in first_error.
                throw_after_failed_completion(static_cast<int32_t>(wait_result),
                                               static_cast<int32_t>(second));
            }
        }
    }

    double timestamp_elapsed_ns() {
        if (timestamps) {
            uint64_t ts[2] = {0, 0};
            const VkResult result = vkGetQueryPoolResults(
                device, query_pool, 0, 2, sizeof(ts), ts, sizeof(uint64_t),
                VK_QUERY_RESULT_64_BIT | VK_QUERY_RESULT_WAIT_BIT);
            if (result == VK_ERROR_DEVICE_LOST) {
                note_error(static_cast<int32_t>(result));
                observe_completion_result(static_cast<int32_t>(result));
                throw std::runtime_error("device lost during Vulkan timestamp readback");
            }
            if (result == VK_SUCCESS) {
                const double period = static_cast<double>(props.limits.timestampPeriod);
                return static_cast<double>(ts[1] - ts[0]) * period;
            }
        }
        return -1.0;
    }

    DispatchResult run(Pipeline& pipe, uint32_t binding_count,
                       std::vector<VkDeviceSize> sizes,
                       const std::vector<Buffer>& buffers,
                       const void* push, uint32_t push_bytes,
                       const admission::DispatchGeometry& geometry,
                       bool host_readback = false) {
        if (host_readback && !vkCmdPipelineBarrier)
            throw std::runtime_error("Vulkan inverse requires vkCmdPipelineBarrier");
        // descriptor set
        VkDescriptorSetAllocateInfo ai{};
        ai.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO;
        ai.descriptorPool = desc_pool;
        ai.descriptorSetCount = 1;
        ai.pSetLayouts = &pipe.dsl;
        VkDescriptorSet set = VK_NULL_HANDLE;
        VkCommandBuffer cmd = VK_NULL_HANDLE;
        // Releases whatever this dispatch has taken so far, on both the success
        // and the throw path. It has no submitted/idle flags any more: ownership
        // moved into the ledger, and the ledger refuses to release while
        // completion is unknown, so a guard that frees a pending command buffer
        // during unwinding is not expressible (#419).
        struct DispatchGuard {
            Impl* self;
            VkCommandBuffer* cmd;
            VkDescriptorSet* set;
            ~DispatchGuard() {
                if (*cmd) {
                    self->ledger.release(*self, lifetime::Kind::CommandBuffer, handle_bits(*cmd));
                    *cmd = VK_NULL_HANDLE;
                }
                if (*set) {
                    self->ledger.release(*self, lifetime::Kind::DescriptorSet, handle_bits(*set));
                    *set = VK_NULL_HANDLE;
                }
            }
        };

        if (take_fault(detail::Stage::AllocateDescriptorSets))
            throw std::runtime_error("vkAllocateDescriptorSets failed (injected)");
        if (vkAllocateDescriptorSets(device, &ai, &set) != VK_SUCCESS)
            throw std::runtime_error("vkAllocateDescriptorSets failed");
        record_new(lifetime::Kind::DescriptorSet, handle_bits(set));
        DispatchGuard guard{this, &cmd, &set};

        std::vector<VkDescriptorBufferInfo> infos(binding_count);
        std::vector<VkWriteDescriptorSet> writes(binding_count);
        for (uint32_t i = 0; i < binding_count; ++i) {
            infos[i].buffer = buffers[i].buffer;
            infos[i].offset = 0;
            infos[i].range = VK_WHOLE_SIZE;
            writes[i].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
            writes[i].dstSet = set;
            writes[i].dstBinding = i;
            writes[i].descriptorCount = 1;
            writes[i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
            writes[i].pBufferInfo = &infos[i];
        }
        vkUpdateDescriptorSets(device, binding_count, writes.data(), 0, nullptr);

        VkCommandBufferAllocateInfo cbai{};
        cbai.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO;
        cbai.commandPool = cmd_pool;
        cbai.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
        cbai.commandBufferCount = 1;
        if (take_fault(detail::Stage::AllocateCommandBuffers))
            throw std::runtime_error("vkAllocateCommandBuffers failed (injected)");
        if (vkAllocateCommandBuffers(device, &cbai, &cmd) != VK_SUCCESS)
            throw std::runtime_error("vkAllocateCommandBuffers failed");
        record_new(lifetime::Kind::CommandBuffer, handle_bits(cmd));

        VkCommandBufferBeginInfo bi{};
        bi.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
        bi.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        // Begin/end were previously recorded but never checked: a rejected begin
        // made every following command a no-op that still returned "success".
        if (take_fault(detail::Stage::BeginCommandBuffer))
            throw std::runtime_error("vkBeginCommandBuffer failed (injected)");
        if (vkBeginCommandBuffer(cmd, &bi) != VK_SUCCESS)
            throw std::runtime_error("vkBeginCommandBuffer failed");
        // Query reset is a recording-time command; it must sit between
        // vkBeginCommandBuffer and vkEndCommandBuffer.
        if (timestamps) vkCmdResetQueryPool(cmd, query_pool, 0, 2);
        if (timestamps)
            vkCmdWriteTimestamp(cmd, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, query_pool, 0);
        vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_COMPUTE, pipe.pipeline);
        vkCmdBindDescriptorSets(cmd, VK_PIPELINE_BIND_POINT_COMPUTE, pipe.layout, 0, 1, &set, 0, nullptr);
        if (push_bytes) vkCmdPushConstants(cmd, pipe.layout, VK_SHADER_STAGE_COMPUTE_BIT, 0, push_bytes, push);
        // Record exactly the geometry admission accepted; never recompute or
        // independently clamp the axis counts here.
        vkCmdDispatch(cmd, static_cast<uint32_t>(geometry.x),
                      static_cast<uint32_t>(geometry.y),
                      static_cast<uint32_t>(geometry.z));
        ++counters.dispatches;
        if (timestamps)
            vkCmdWriteTimestamp(cmd, VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT, query_pool, 1);
        if (host_readback) {
            VkMemoryBarrier barrier{};
            barrier.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER;
            barrier.srcAccessMask = VK_ACCESS_SHADER_WRITE_BIT;
            barrier.dstAccessMask = VK_ACCESS_HOST_READ_BIT;
            vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                                 VK_PIPELINE_STAGE_HOST_BIT, 0, 1, &barrier, 0, nullptr, 0, nullptr);
        }
        if (take_fault(detail::Stage::EndCommandBuffer))
            throw std::runtime_error("vkEndCommandBuffer failed (injected)");
        if (vkEndCommandBuffer(cmd) != VK_SUCCESS)
            throw std::runtime_error("vkEndCommandBuffer failed");

        // A dispatch whose wait does not succeed must not leave the previous
        // dispatch's GPU time readable as if it belonged to this one.
        last_gpu_ns = -1.0;
        submit(cmd);
        ++counters.submits;
        wait_for_queue();
        ++counters.queue_waits;

        DispatchResult res{timestamp_elapsed_ns()};
        last_gpu_ns = res.gpu_ns;
        ++dispatches;
        return res;
    }

    void create_device(const InstanceBundle& b) {
        float prio = 1.0f;
        VkDeviceQueueCreateInfo qci{};
        qci.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO;
        qci.queueFamilyIndex = b.compute_family;
        qci.queueCount = 1;
        qci.pQueuePriorities = &prio;
        VkDeviceCreateInfo dci{};
        dci.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO;
        dci.queueCreateInfoCount = 1;
        dci.pQueueCreateInfos = &qci;
        bind("vkDestroyDevice", vkDestroyDevice);
        VkDevice created = VK_NULL_HANDLE;
        if (g_api.vkCreateDevice(b.chosen, &dci, nullptr, &created) != VK_SUCCESS)
            throw std::runtime_error("vkCreateDevice failed");
        device = created;
        record_new(lifetime::Kind::Device, handle_bits(device));

        auto load_dev = [&](const char* n) { return dev_proc(instance, n); };
        // The teardown entry point is acquired before any other fallible load.
        // A device whose destroy function is only resolved later can be left
        // live by an earlier missing function, and teardown would then have no
        // legal way to dispose it.
        vkDestroyDevice = reinterpret_cast<PFN_vkDestroyDevice>(load_dev("vkDestroyDevice"));
        if (!vkDestroyDevice) {
            // No disposal path exists for this device: retain it explicitly
            // rather than leaking it silently or calling destroy with children.
            ledger.abandon_all();
            publish_totals();
            throw std::runtime_error("missing device fn vkDestroyDevice");
        }
#define LOADDEV(f) f = reinterpret_cast<PFN_##f>(load_dev(#f)); if (!f) throw std::runtime_error(std::string("missing device fn ") + #f);
        LOADDEV(vkGetDeviceQueue)
        LOADDEV(vkCreateBuffer)
        LOADDEV(vkDestroyBuffer)
        LOADDEV(vkGetBufferMemoryRequirements)
        LOADDEV(vkAllocateMemory)
        LOADDEV(vkFreeMemory)
        LOADDEV(vkBindBufferMemory)
        LOADDEV(vkMapMemory)
        LOADDEV(vkUnmapMemory)
        LOADDEV(vkCreateShaderModule)
        LOADDEV(vkDestroyShaderModule)
        LOADDEV(vkCreateDescriptorSetLayout)
        LOADDEV(vkDestroyDescriptorSetLayout)
        LOADDEV(vkCreatePipelineLayout)
        LOADDEV(vkDestroyPipelineLayout)
        LOADDEV(vkCreateComputePipelines)
        LOADDEV(vkDestroyPipeline)
        LOADDEV(vkCreateDescriptorPool)
        LOADDEV(vkDestroyDescriptorPool)
        LOADDEV(vkAllocateDescriptorSets)
        LOADDEV(vkFreeDescriptorSets)
        LOADDEV(vkUpdateDescriptorSets)
        LOADDEV(vkCreateCommandPool)
        LOADDEV(vkDestroyCommandPool)
        LOADDEV(vkAllocateCommandBuffers)
        LOADDEV(vkFreeCommandBuffers)
        LOADDEV(vkBeginCommandBuffer)
        LOADDEV(vkCmdBindPipeline)
        LOADDEV(vkCmdBindDescriptorSets)
        LOADDEV(vkCmdPushConstants)
        LOADDEV(vkCmdDispatch)
        LOADDEV(vkEndCommandBuffer)
        LOADDEV(vkQueueSubmit)
        LOADDEV(vkQueueWaitIdle)
#undef LOADDEV
        // optional
        vkCmdPipelineBarrier = reinterpret_cast<PFN_vkCmdPipelineBarrier>(load_dev("vkCmdPipelineBarrier"));
        vkCreateQueryPool = reinterpret_cast<PFN_vkCreateQueryPool>(load_dev("vkCreateQueryPool"));
        vkCmdWriteTimestamp = reinterpret_cast<PFN_vkCmdWriteTimestamp>(load_dev("vkCmdWriteTimestamp"));
        vkGetQueryPoolResults = reinterpret_cast<PFN_vkGetQueryPoolResults>(load_dev("vkGetQueryPoolResults"));
        vkCmdResetQueryPool = reinterpret_cast<PFN_vkCmdResetQueryPool>(load_dev("vkCmdResetQueryPool"));
        vkCmdCopyBuffer = reinterpret_cast<PFN_vkCmdCopyBuffer>(load_dev("vkCmdCopyBuffer"));
        vkResetDescriptorPool = reinterpret_cast<PFN_vkResetDescriptorPool>(load_dev("vkResetDescriptorPool"));
        vkDestroyQueryPool = reinterpret_cast<PFN_vkDestroyQueryPool>(load_dev("vkDestroyQueryPool"));

        vkGetDeviceQueue(device, b.compute_family, 0, &queue);

        VkCommandPoolCreateInfo cp{};
        cp.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO;
        cp.flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
        cp.queueFamilyIndex = b.compute_family;
        VkCommandPool commands = VK_NULL_HANDLE;
        if (vkCreateCommandPool(device, &cp, nullptr, &commands) != VK_SUCCESS)
            throw std::runtime_error("vkCreateCommandPool failed");
        cmd_pool = commands;
        record_new(lifetime::Kind::CommandPool, handle_bits(cmd_pool));

        // Resident buffers prefer real device-local memory; a host-visible-only
        // device (e.g. a CPU Vulkan implementation) is reported honestly.
        const uint32_t dev_type = find_device_memory_type(mem);
        const uint32_t host_type = pick_buffer_memory_type(mem, 0xFFFFFFFFu);
        const uint32_t device_memory = dev_type != kInvalid ? dev_type : host_type;
        device_heap_bytes =
            device_memory == kInvalid
                ? 0
                : mem.memoryHeaps[mem.memoryTypes[device_memory].heapIndex].size;
        host_heap_bytes =
            host_type == kInvalid ? 0 : mem.memoryHeaps[mem.memoryTypes[host_type].heapIndex].size;

        VkDescriptorPoolSize size{};
        size.type = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
        size.descriptorCount = 1024;
        VkDescriptorPoolCreateInfo dp{};
        dp.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO;
        // Sets are freed after each dispatch; the flag is mandatory for that.
        dp.flags = VK_DESCRIPTOR_POOL_CREATE_FREE_DESCRIPTOR_SET_BIT;
        dp.maxSets = 256;
        dp.poolSizeCount = 1;
        dp.pPoolSizes = &size;
        VkDescriptorPool descriptors = VK_NULL_HANDLE;
        if (vkCreateDescriptorPool(device, &dp, nullptr, &descriptors) != VK_SUCCESS)
            throw std::runtime_error("vkCreateDescriptorPool failed");
        desc_pool = descriptors;
        record_new(lifetime::Kind::DescriptorPool, handle_bits(desc_pool));

        uint32_t qcount = 0;
        g_api.vkGetPhysicalDeviceQueueFamilyProperties(physical, &qcount, nullptr);
        std::vector<VkQueueFamilyProperties> qs(qcount);
        g_api.vkGetPhysicalDeviceQueueFamilyProperties(physical, &qcount, qs.data());
        const bool ts_ok = timestamps = (b.compute_family < qcount && qs[b.compute_family].timestampValidBits > 0)
                          && vkCreateQueryPool && vkCmdWriteTimestamp && vkGetQueryPoolResults && vkCmdResetQueryPool && vkDestroyQueryPool;
        if (ts_ok) {
            VkQueryPoolCreateInfo qi{};
            qi.sType = VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO;
            qi.queryType = VK_QUERY_TYPE_TIMESTAMP;
            qi.queryCount = 2;
            if (vkCreateQueryPool(device, &qi, nullptr, &query_pool) != VK_SUCCESS) {
                query_pool = VK_NULL_HANDLE;
                timestamps = false;
            } else {
                record_new(lifetime::Kind::QueryPool, handle_bits(query_pool));
            }
        }
    }
    // Accounting bridge: ledger totals -> seam counters. A test can then assert
    // created - destroyed == abandoned + lost, i.e. no object is unaccounted for.
    void publish_totals() {
        const auto& t = ledger.totals();
        if (t.abandoned > reported_abandoned) {
            g_objects_abandoned.fetch_add(t.abandoned - reported_abandoned, std::memory_order_relaxed);
            reported_abandoned = t.abandoned;
        }
        if (t.lost > reported_lost) {
            g_objects_lost.fetch_add(t.lost - reported_lost, std::memory_order_relaxed);
            reported_lost = t.lost;
        }
    }

    ~Impl() override { teardown(); }

    // Single teardown path for both the destructor and a failed constructor.
    // Idempotent: every handle is nulled and the ledger ends empty.
    void teardown() {
        if (vkQueueWaitIdle && queue != VK_NULL_HANDLE &&
            ledger.completion() == lifetime::Completion::Unknown) {
            // Deferred disposal: the bundle was retained because completion could
            // not be established. One more idle observation is the only thing
            // that can make the release legal; it feeds the shared completion
            // observer so a teardown device loss is not discarded.
            g_queue_idle_waits.fetch_add(1, std::memory_order_relaxed);
            lifetime::observe_teardown_result(
                ledger, completion_observer,
                static_cast<int32_t>(vkQueueWaitIdle(queue)));
        } else if (vkQueueWaitIdle && queue != VK_NULL_HANDLE &&
                   ledger.completion() == lifetime::Completion::DeviceLost) {
            // A wait that reported VK_ERROR_DEVICE_LOST never returned from a
            // successful idle observation: the submission it covered may still
            // be executing in the driver (a real loss invalidates it, but an
            // injected loss does not). Complete the idle observation before
            // the child-first cleanup so no command buffer or pipeline is
            // freed under pending work. The result is deliberately ignored:
            // the session stays lost and nothing is reopened.
            g_queue_idle_waits.fetch_add(1, std::memory_order_relaxed);
            (void)vkQueueWaitIdle(queue);
        }
        // While the ledger is still quarantined (unknown completion), drain()
        // performs no driver call and retains the whole bundle. A confirmed
        // device loss and a complete session both perform the explicit
        // dependency-ordered child-first cleanup.
        ledger.drain(*this);
        publish_totals();
        queue = VK_NULL_HANDLE;
        query_pool = VK_NULL_HANDLE;
        desc_pool = VK_NULL_HANDLE;
        cmd_pool = VK_NULL_HANDLE;
        device = VK_NULL_HANDLE;
        instance = VK_NULL_HANDLE;
    }
};

namespace {
const char* device_type_name(uint32_t t) {
    switch (t) {
        case 1: return "integrated-gpu";
        case 2: return "discrete-gpu";
        case 3: return "virtual-gpu";
        case 4: return "cpu";
        default: return "other";
    }
}

} // namespace

// ---------------------------------------------------------------------------
// Internal fault seam definitions (#419). See src/vulkan/vulkan_test_seam.h.
// ---------------------------------------------------------------------------
namespace detail {

const char* stage_name(Stage s) {
    switch (s) {
        case Stage::None: return "none";
        case Stage::ReserveLedger: return "ledger-reserve";
        case Stage::CreateBuffer: return "vkCreateBuffer";
        case Stage::AllocateMemory: return "vkAllocateMemory";
        case Stage::BindBufferMemory: return "vkBindBufferMemory";
        case Stage::MapMemory: return "vkMapMemory";
        case Stage::CreateShaderModule: return "vkCreateShaderModule";
        case Stage::CreateDescriptorSetLayout: return "vkCreateDescriptorSetLayout";
        case Stage::CreatePipelineLayout: return "vkCreatePipelineLayout";
        case Stage::CreateComputePipelines: return "vkCreateComputePipelines";
        case Stage::AllocateDescriptorSets: return "vkAllocateDescriptorSets";
        case Stage::AllocateCommandBuffers: return "vkAllocateCommandBuffers";
        case Stage::BeginCommandBuffer: return "vkBeginCommandBuffer";
        case Stage::EndCommandBuffer: return "vkEndCommandBuffer";
        case Stage::QueueSubmit: return "vkQueueSubmit";
        case Stage::QueueWaitIdle: return "vkQueueWaitIdle";
        default: return "unknown";
    }
}

void fail_next(Stage s) {
    g_fail_result.store(0, std::memory_order_relaxed);
    g_fail_stage.store(static_cast<int>(s), std::memory_order_relaxed);
}

void fail_next_result(Stage s, int32_t result) {
    g_fail_result.store(result, std::memory_order_relaxed);
    g_fail_stage.store(static_cast<int>(s), std::memory_order_relaxed);
}

void fail_retry_result(Stage s, int32_t result) {
    g_fail_retry_result.store(result, std::memory_order_relaxed);
    g_fail_retry_stage.store(static_cast<int>(s), std::memory_order_relaxed);
}

void force_next_resident_alignment(uint64_t bytes) {
    if (!bytes || (bytes & (bytes - 1)))
        throw std::invalid_argument("resident: test alignment must be a power of two");
    t_resident_alignment = bytes;
}

void force_next_dispatch_axis_limits(uint64_t x, uint64_t y, uint64_t z) {
    t_forced_dispatch_axis_limits.values[0] = x;
    t_forced_dispatch_axis_limits.values[1] = y;
    t_forced_dispatch_axis_limits.values[2] = z;
    t_forced_dispatch_axis_limits.pending = true;
}

Counters counters() {
    Counters c;
    c.created = g_objects_created.load(std::memory_order_relaxed);
    c.destroyed = g_objects_destroyed.load(std::memory_order_relaxed);
    c.faults = g_faults_fired.load(std::memory_order_relaxed);
    c.abandoned = g_objects_abandoned.load(std::memory_order_relaxed);
    c.lost = g_objects_lost.load(std::memory_order_relaxed);
    c.idle_waits = g_queue_idle_waits.load(std::memory_order_relaxed);
    return c;
}

void reset_counters() {
    g_objects_created.store(0, std::memory_order_relaxed);
    g_objects_destroyed.store(0, std::memory_order_relaxed);
    g_faults_fired.store(0, std::memory_order_relaxed);
    g_objects_abandoned.store(0, std::memory_order_relaxed);
    g_objects_lost.store(0, std::memory_order_relaxed);
    g_queue_idle_waits.store(0, std::memory_order_relaxed);
    g_fail_stage.store(static_cast<int>(Stage::None), std::memory_order_relaxed);
    g_fail_result.store(0, std::memory_order_relaxed);
    g_fail_retry_stage.store(static_cast<int>(Stage::None), std::memory_order_relaxed);
    g_fail_retry_result.store(0, std::memory_order_relaxed);
}

} // namespace detail

namespace {

// Build the public device report from the properties of one concrete physical
// device. Discovery and the opened session both go through this, but a session
// refreshes its report after the device has been reopened and the logical
// device exists, so callers never see stale identities from a separate
// discovery enumeration.
DeviceInfo device_info_from_properties(const VkPhysicalDeviceProperties& props,
                                       uint32_t compute_family) {
    DeviceInfo out;
    out.available = true;
    out.device_name = props.deviceName;
    out.vendor_id = props.vendorID;
    out.device_id = props.deviceID;
    out.device_type = static_cast<uint32_t>(props.deviceType);
    out.software_device = (props.deviceType == VK_PHYSICAL_DEVICE_TYPE_CPU) ||
                          (props.deviceType == VK_PHYSICAL_DEVICE_TYPE_OTHER);
    out.api_version = props.apiVersion;
    out.driver_version = props.driverVersion;
    out.compute_queue_family = compute_family;
    out.max_storage_buffer_range = props.limits.maxStorageBufferRange;
    out.max_compute_workgroup_invocations = props.limits.maxComputeWorkGroupInvocations;
    out.max_compute_work_group_count[0] = props.limits.maxComputeWorkGroupCount[0];
    out.max_compute_work_group_count[1] = props.limits.maxComputeWorkGroupCount[1];
    out.max_compute_work_group_count[2] = props.limits.maxComputeWorkGroupCount[2];
    return out;
}

DeviceInfo describe(const InstanceBundle& b) {
    DeviceInfo out = device_info_from_properties(b.props, b.compute_family);
    out.physical_device_index = b.chosen_index;
    for (uint32_t i = 0; i < b.mem.memoryTypeCount; ++i) {
        if (b.mem.memoryTypes[i].propertyFlags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT) {
            out.device_local_memory = true;
            break;
        }
    }
    return out;
}

// The one population helper for the two host-memory report fields. Discovery
// passes the memory properties of the device it enumerated; the opened
// session passes properties queried again from the physical device it
// actually reopened and used to create its logical device. The fields report
// the preflight choice across all memory types; per-buffer allocation still
// intersects each buffer's own memoryTypeBits via pick_buffer_memory_type().
void populate_host_memory_fields(DeviceInfo& info,
                                 const VkPhysicalDeviceMemoryProperties& mem) {
    uint32_t flags[32];
    const uint32_t n = mem.memoryTypeCount > 32u ? 32u : mem.memoryTypeCount;
    for (uint32_t i = 0; i < n; ++i) flags[i] = mem.memoryTypes[i].propertyFlags;
    const uint32_t base = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
    const admission::PreflightMemoryChoice choice = admission::select_preflight_memory_type(
        n, flags, base, VK_MEMORY_PROPERTY_HOST_CACHED_BIT);
    info.host_memory_type_index = choice.type_index;
    info.host_memory_cached = choice.preferred;
}

} // namespace

VulkanFrontend::VulkanFrontend() : VulkanFrontend(kInvalid) {}

VulkanFrontend::VulkanFrontend(uint32_t index) : impl_(nullptr) {
    // Probe first, as before, so an unavailable system fails before the session
    // bundle is built. The report filled here is provisional and is replaced
    // below from the physical device this session actually reopens.
    info_ = DiscoverDevice();
    if (!info_.available) return;
    InstanceBundle b;
    std::string why;
    if (!open_instance(b, why, index)) { info_.available = false; info_.notes = why; return; }
    // The instance is owned from here on, before anything that can throw. The
    // previous code assigned it only after `new Impl()`; a throw there leaked a
    // live VkInstance that no guard knew about.
    struct InstanceOwner {
        InstanceBundle* bundle;
        bool armed = true;
        ~InstanceOwner() {
            if (!armed || !bundle->instance) return;
            auto destroy = reinterpret_cast<PFN_vkDestroyInstance>(
                fp_vkGetInstanceProcAddr(bundle->instance, "vkDestroyInstance"));
            if (destroy) destroy(bundle->instance, nullptr);
            g_objects_destroyed.fetch_add(1, std::memory_order_relaxed);
            bundle->instance = VK_NULL_HANDLE;
        }
    } instance_owner{&b, true};

    // Report the same physical device passed to vkCreateDevice.
    info_ = device_info_from_properties(b.props, b.compute_family);
    try {
        // Constructor-level capability admission: without any host-visible
        // coherent type no P1 buffer can ever be created. Per-buffer selection
        // below still intersects the buffer's own memoryTypeBits.
        if (pick_buffer_memory_type(b.mem, 0xFFFFFFFFu) == kInvalid)
            throw std::runtime_error("no host-visible memory type");
        impl_ = std::make_shared<Impl>();
        impl_->instance = b.instance;
        // Reserve ledger capacity before the first session child exists, so no
        // successfully created handle can be lost to a later allocation. If the
        // reservation fails, no device child is created and the already created
        // instance is released through the InstanceOwner guard above.
        if (take_fault(detail::Stage::ReserveLedger) ||
            !impl_->ledger.reserve(lifetime::kSessionCapacity)) {
            throw std::runtime_error("Vulkan session ledger capacity unavailable");
        }
        // The instance was already counted by open_instance; the ledger takes
        // ownership without counting it a second time.
        impl_->adopt(lifetime::Kind::Instance, handle_bits(b.instance));
        b.instance = VK_NULL_HANDLE;
        instance_owner.armed = false;
        impl_->physical = b.chosen;
        impl_->props = b.props;
        impl_->mem = b.mem;
        impl_->queue_family = b.compute_family;
        impl_->limits.max_storage_buffer_range = b.props.limits.maxStorageBufferRange;
        impl_->limits.max_compute_workgroup_invocations =
            b.props.limits.maxComputeWorkGroupInvocations;
        impl_->limits.max_compute_work_group_count[0] = b.props.limits.maxComputeWorkGroupCount[0];
        impl_->limits.max_compute_work_group_count[1] = b.props.limits.maxComputeWorkGroupCount[1];
        impl_->limits.max_compute_work_group_count[2] = b.props.limits.maxComputeWorkGroupCount[2];
        impl_->create_device(b);
        // Confirm the identity of this actual session from the physical device
        // that was just reopened and used to create the logical device. Do not
        // reuse the separate discovery enumeration that ran before the reopen.
        VkPhysicalDeviceProperties session_props{};
        g_api.vkGetPhysicalDeviceProperties(impl_->physical, &session_props);
        VkPhysicalDeviceMemoryProperties session_mem{};
        g_api.vkGetPhysicalDeviceMemoryProperties(impl_->physical, &session_mem);
        impl_->props = session_props;
        // Re-derive the session limits and report from that same refreshed
        // identity before any test-seam restriction is applied.
        impl_->mem = session_mem;
        impl_->limits.max_storage_buffer_range = session_props.limits.maxStorageBufferRange;
        impl_->limits.max_compute_workgroup_invocations =
            session_props.limits.maxComputeWorkGroupInvocations;
        impl_->limits.max_compute_work_group_count[0] = session_props.limits.maxComputeWorkGroupCount[0];
        impl_->limits.max_compute_work_group_count[1] = session_props.limits.maxComputeWorkGroupCount[1];
        impl_->limits.max_compute_work_group_count[2] = session_props.limits.maxComputeWorkGroupCount[2];
        info_ = device_info_from_properties(session_props, impl_->queue_family);
        info_.physical_device_index = b.chosen_index;
        // Report the S29 preflight host-memory choice from the same reopened
        // physical device whose properties were just refreshed.
        populate_host_memory_fields(info_, session_mem);
        // Report device-local capability from the reopened session's physical
        // device, alongside its refreshed hardware identity.
        for (uint32_t i = 0; i < impl_->mem.memoryTypeCount; ++i) {
            if (impl_->mem.memoryTypes[i].propertyFlags &
                VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT) {
                info_.device_local_memory = true;
                break;
            }
        }
        // The test seam only ever lowers the limits; apply it after the refresh
        // so the report and enforcement both see the effective session limits.
        uint64_t forced_limits[3] = {0, 0, 0};
        if (take_forced_dispatch_axis_limits(forced_limits)) {
            for (int axis = 0; axis < 3; ++axis) {
                const uint64_t effective = admission::restrict_axis_limit(
                    impl_->limits.max_compute_work_group_count[axis], forced_limits[axis]);
                impl_->limits.max_compute_work_group_count[axis] = effective;
                info_.max_compute_work_group_count[axis] = effective;
            }
        }
    } catch (const std::exception& e) {
        info_.available = false;
        info_.notes = e.what();
        // A half-built session used to be deleted without its device, pools and
        // instance: every failed construction leaked a live VkDevice. The
        // teardown is the same one the destructor runs, and it is idempotent.
        impl_.reset();
        // If allocating the implementation itself threw, the instance guard above still owns it.
    }
}

VulkanFrontend::~VulkanFrontend() = default;

DeviceInfo DiscoverDevice() {
    InstanceBundle b;
    std::string why;
    if (!open_instance(b, why)) {
        DeviceInfo out;
        out.notes = why;
        return out;
    }
    DeviceInfo out = describe(b);
    populate_host_memory_fields(out, b.mem);
    if (b.instance && g_api.vkDestroyInstance) {
        g_api.vkDestroyInstance(b.instance, nullptr);
        g_objects_destroyed.fetch_add(1, std::memory_order_relaxed);
        b.instance = VK_NULL_HANDLE;
    }
    return out;
}

const char* DeviceTypeName(uint32_t device_type) { return device_type_name(device_type); }

bool VulkanFrontend::is_hardware_gpu() const noexcept {
    if (!impl_) return false;
    const auto type = impl_->props.deviceType;
    return type == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU ||
           type == VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU;
}

uint64_t VulkanFrontend::completed_dispatches() const noexcept {
    return impl_ ? impl_->dispatches : 0;
}

bool IsAvailable() { return DiscoverDevice().available; }

double VulkanFrontend::last_dispatch_gpu_ns() const {
    return impl_ ? impl_->last_gpu_ns : -1.0;
}

const HostDeviceCounters& VulkanFrontend::counters() const {
    static const HostDeviceCounters empty;
    return impl_ ? impl_->counters : empty;
}

void VulkanFrontend::ResetCounters() {
    if (impl_) impl_->counters = HostDeviceCounters{};
}

std::unique_ptr<VulkanFrontend::ResidentSession>
VulkanFrontend::CreateResidentSession(const ResidentConfig& cfg) {
    if (!impl_) throw std::runtime_error("Vulkan frontend not available: " + info_.notes);
    return std::unique_ptr<ResidentSession>(new ResidentSession(impl_, cfg));
}

standalone::WaveletLevel ForwardLevel26(VulkanFrontend& gpu, const standalone::Plane& src,
                                        int prescale) {
    using standalone::Plane;
    standalone::detail::ValidateWaveletInput(src, prescale);
    if (!gpu.impl_) throw std::runtime_error("Vulkan frontend unavailable: " + gpu.info_.notes);
    const int w = src.width / 2;
    const int h = src.height / 2;
    Plane low(w, src.height), high(w, src.height);
    standalone::WaveletLevel level{{Plane(w, h), Plane(w, h), Plane(w, h), Plane(w, h)}};
    gpu.forward_horizontal(src.pixels.data(), src.width, src.height, src.stride,
                           low.pixels.data(), low.stride, high.pixels.data(), high.stride, prescale);
    auto vertical = [&](const Plane& input, Plane& lo, Plane& hi) {
        gpu.ForwardVertical26(input.pixels.data(), input.width, input.height, input.stride,
                              lo.pixels.data(), lo.stride, hi.pixels.data(), hi.stride);
    };
    vertical(low, level.bands[0], level.bands[2]);
    vertical(high, level.bands[1], level.bands[3]);
    return level;
}

std::string VulkanFrontend::ShaderFingerprint() const {
    std::ostringstream ss;
    ss << "color_cg709 words " << color_cg709_spv_words << " fnv1a64 "
       << std::hex << color_cg709_spv_fnv1a64 << std::dec << "\n";
    ss << "wavelet_h26 words " << wavelet_h26_spv_words << " fnv1a64 "
       << std::hex << wavelet_h26_spv_fnv1a64 << std::dec << "\n";
    ss << "wavelet_v26 words " << wavelet_v26_spv_words << " fnv1a64 "
       << std::hex << wavelet_v26_spv_fnv1a64 << std::dec << "\n";
#ifdef HYPERCINE_VULKAN_INVERSE_AVAILABLE
    ss << "inverse_spatial26 words " << inverse_spatial26_spv_words << " fnv1a64 "
       << std::hex << inverse_spatial26_spv_fnv1a64 << std::dec << "\n";
#endif
    return ss.str();
}

// Every entry point below runs the same three steps in the same order:
//   1. admit the request from plain integers (no allocation, no driver call)
//   2. create resources behind a guard that releases them on any throw
//   3. dispatch, download, and release via the same guard
// A rejected request therefore never allocates, never dispatches and never
// writes to a caller's output buffer.

void VulkanFrontend::ConvertBgra(const uint8_t* data, std::size_t bytes,
                                 int width, int height, std::size_t stride,
                                 int16_t* y, int y_stride,
                                 int16_t* cr, int16_t* cb, int c_stride) {
    if (!impl_) throw std::runtime_error("Vulkan frontend not available: " + info_.notes);
    impl_->require_usable();

    admission::ConvertRequest req;
    req.data = data;
    req.bytes = bytes;
    req.width = width;
    req.height = height;
    req.stride = stride;
    req.y = y;
    req.y_stride = y_stride;
    req.cr = cr;
    req.cb = cb;
    req.c_stride = c_stride;
    req.limits = impl_->limits;
    uint64_t peak = 0;
    admission::DispatchGeometry geometry;
    if (const char* why = admission::check_convert(req, &peak, &geometry)) {
        throw std::runtime_error(std::string("color request rejected: ") + why);
    }

    // Input: one uint per pixel (b | g<<8 | r<<16), stride in uints.
    const uint32_t in_stride = static_cast<uint32_t>(width);
    const uint32_t y_str = static_cast<uint32_t>(y_stride);
    // The stride is used exactly as admitted above. It is no longer silently
    // widened here while the download kept the caller's smaller value: that
    // mismatch is what made a short chroma stride look safe.
    const uint32_t c_str = static_cast<uint32_t>(c_stride);

    struct Buffers {
        Impl* self;
        std::vector<Impl::Buffer> items;
        ~Buffers() { for (auto& b : items) self->destroy(b); }
    } owned{impl_.get(), {}};
    owned.items.reserve(4);
    const VkDeviceSize in_bytes = static_cast<VkDeviceSize>(in_stride) * height * 4u;
    owned.items.push_back(impl_->make_buffer(in_bytes, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT));
    owned.items.push_back(impl_->make_buffer(static_cast<VkDeviceSize>(y_str) * height * 4u, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT));
    owned.items.push_back(impl_->make_buffer(static_cast<VkDeviceSize>(c_str) * height * 4u, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT));
    owned.items.push_back(impl_->make_buffer(static_cast<VkDeviceSize>(c_str) * height * 4u, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT));
    auto& in_buf = owned.items[0];
    auto& y_buf = owned.items[1];
    auto& cr_buf = owned.items[2];
    auto& cb_buf = owned.items[3];
    // Pack directly into mapped host-visible storage (avoids redundant host vector + memcpy).
    uint32_t* packed = static_cast<uint32_t*>(in_buf.mapped);
    for (int row = 0; row < height; ++row) {
        const uint8_t* src = data + static_cast<size_t>(row) * stride;
        uint32_t* dst_row = packed + static_cast<size_t>(row) * in_stride;
        for (int x = 0; x < width; ++x) {
            const uint8_t* p = src + static_cast<size_t>(x) * 4u;
            dst_row[x] =
                static_cast<uint32_t>(p[0]) | (static_cast<uint32_t>(p[1]) << 8) | (static_cast<uint32_t>(p[2]) << 16);
        }
    }
    impl_->count_write(static_cast<uint64_t>(in_bytes));

    struct Push { uint32_t width, height, in_stride, y_stride, c_stride; } push{};
    push.width = static_cast<uint32_t>(width);
    push.height = static_cast<uint32_t>(height);
    push.in_stride = in_stride;
    push.y_stride = y_str;
    push.c_stride = c_str;

    std::vector<Impl::Buffer> bufs{in_buf, y_buf, cr_buf, cb_buf};
    auto pipe = impl_->make_pipeline(color_cg709_spv, color_cg709_spv_words, 4, sizeof(Push));
    struct PipeGuard {
        Impl* self;
        Impl::Pipeline* p;
        ~PipeGuard() { self->destroy_pipeline(*p); }
    } pipe_guard{impl_.get(), &pipe};

    impl_->run(pipe, 4, {}, bufs, &push, sizeof(Push), geometry);

    // Download int16 planes from the int32 device planes.
    auto copy_out = [&](const Impl::Buffer& src, int16_t* dst, int dw, int dh, int dstride) {
        const int32_t* mp = static_cast<const int32_t*>(src.mapped);
        const size_t row_elems = static_cast<size_t>(src.size) / 4u / static_cast<size_t>(dh);
        for (int row = 0; row < dh; ++row)
            for (int x = 0; x < dw; ++x)
                dst[static_cast<size_t>(row) * dstride + x] =
                    static_cast<int16_t>(mp[static_cast<size_t>(row) * row_elems + x]);
        impl_->count_read(static_cast<uint64_t>(dw) * static_cast<uint64_t>(dh) * sizeof(int16_t));
    };
    copy_out(y_buf, y, width, height, y_stride);
    copy_out(cr_buf, cr, width / 2, height, c_stride);
    copy_out(cb_buf, cb, width / 2, height, c_stride);
}

void VulkanFrontend::ForwardHorizontal26(const int16_t* src, int width, int height, int src_stride,
                                         int16_t* low, int low_stride,
                                         int16_t* high, int high_stride) {
    forward_horizontal(src, width, height, src_stride, low, low_stride, high, high_stride, 0);
}

void VulkanFrontend::forward_horizontal(const int16_t* src, int width, int height, int src_stride,
                                        int16_t* low, int low_stride, int16_t* high, int high_stride,
                                        int prescale) {
    if (!impl_) throw std::runtime_error("Vulkan frontend not available: " + info_.notes);
    impl_->require_usable();

    admission::WaveletRequest req;
    req.src = src;
    req.width = width;
    req.height = height;
    req.src_stride = src_stride;
    req.low = low;
    req.low_stride = low_stride;
    req.high = high;
    req.high_stride = high_stride;
    req.limits = impl_->limits;
    uint64_t peak = 0;
    admission::DispatchGeometry geometry;
    if (const char* why = admission::check_wavelet_horizontal(req, &peak, &geometry)) {
        throw std::runtime_error(std::string("horizontal wavelet request rejected: ") + why);
    }

    const uint32_t src_str = static_cast<uint32_t>(src_stride);
    const uint32_t low_str = static_cast<uint32_t>(low_stride);
    const uint32_t high_str = static_cast<uint32_t>(high_stride);
    const size_t in_elems = static_cast<size_t>(src_str) * static_cast<size_t>(height);

    struct Buffers {
        Impl* self;
        std::vector<Impl::Buffer> items;
        ~Buffers() { for (auto& b : items) self->destroy(b); }
    } owned{impl_.get(), {}};
    owned.items.reserve(3);
    owned.items.push_back(impl_->make_buffer(static_cast<VkDeviceSize>(in_elems) * 4u, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT));
    owned.items.push_back(impl_->make_buffer(static_cast<VkDeviceSize>(low_str) * height * 4u, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT));
    owned.items.push_back(impl_->make_buffer(static_cast<VkDeviceSize>(high_str) * height * 4u, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT));
    auto& in_buf = owned.items[0];
    auto& low_buf = owned.items[1];
    auto& high_buf = owned.items[2];
    int32_t* in = static_cast<int32_t*>(in_buf.mapped);
    for (int row = 0; row < height; ++row) {
        const int16_t* src_row = src + static_cast<size_t>(row) * src_stride;
        int32_t* dst_row = in + static_cast<size_t>(row) * src_str;
        for (int x = 0; x < width; ++x) dst_row[x] = src_row[x];
        if (src_str > static_cast<uint32_t>(width))
            std::fill_n(dst_row + width, src_str - static_cast<uint32_t>(width), 0);
    }
    impl_->count_write(static_cast<uint64_t>(in_elems) * 4u);

    struct Push { uint32_t width, height, src_stride, low_stride, high_stride, prescale; } push{};
    push.prescale = static_cast<uint32_t>(prescale);
    push.width = static_cast<uint32_t>(width);
    push.height = static_cast<uint32_t>(height);
    push.src_stride = src_str;
    push.low_stride = low_str;
    push.high_stride = high_str;

    std::vector<Impl::Buffer> bufs{in_buf, low_buf, high_buf};
    auto pipe = impl_->make_pipeline(wavelet_h26_spv, wavelet_h26_spv_words, 3, sizeof(Push));
    struct PipeGuard {
        Impl* self;
        Impl::Pipeline* p;
        ~PipeGuard() { self->destroy_pipeline(*p); }
    } pipe_guard{impl_.get(), &pipe};

    impl_->run(pipe, 3, {}, bufs, &push, sizeof(Push), geometry);

    auto download = [&](const Impl::Buffer& b, int16_t* dst, int dw, int dh, int dstride) {
        const int32_t* mp = static_cast<const int32_t*>(b.mapped);
        const size_t row_elems = static_cast<size_t>(b.size) / 4u / static_cast<size_t>(dh);
        for (int row = 0; row < dh; ++row)
            for (int x = 0; x < dw; ++x)
                dst[static_cast<size_t>(row) * dstride + x] =
                    static_cast<int16_t>(mp[static_cast<size_t>(row) * row_elems + x]);
        impl_->count_read(static_cast<uint64_t>(dw) * static_cast<uint64_t>(dh) * sizeof(int16_t));
    };
    download(low_buf, low, width / 2, height, low_stride);
    download(high_buf, high, width / 2, height, high_stride);
}

void VulkanFrontend::ForwardVertical26(const int16_t* src, int width, int height, int src_stride,
                                       int16_t* low, int low_stride,
                                       int16_t* high, int high_stride) {
    if (!impl_) throw std::runtime_error("Vulkan frontend not available: " + info_.notes);
    impl_->require_usable();

    admission::WaveletRequest req;
    req.src = src;
    req.width = width;
    req.height = height;
    req.src_stride = src_stride;
    req.low = low;
    req.low_stride = low_stride;
    req.high = high;
    req.high_stride = high_stride;
    req.limits = impl_->limits;
    uint64_t peak = 0;
    admission::DispatchGeometry geometry;
    if (const char* why = admission::check_wavelet_vertical(req, &peak, &geometry)) {
        throw std::runtime_error(std::string("vertical wavelet request rejected: ") + why);
    }

    const uint32_t src_str = static_cast<uint32_t>(src_stride);
    const uint32_t low_str = static_cast<uint32_t>(low_stride);
    const uint32_t high_str = static_cast<uint32_t>(high_stride);
    const uint32_t half_h = static_cast<uint32_t>(height / 2);
    const size_t in_elems = static_cast<size_t>(src_str) * static_cast<size_t>(height);

    struct Buffers {
        Impl* self;
        std::vector<Impl::Buffer> items;
        ~Buffers() { for (auto& b : items) self->destroy(b); }
    } owned{impl_.get(), {}};
    owned.items.reserve(3);
    owned.items.push_back(impl_->make_buffer(static_cast<VkDeviceSize>(in_elems) * 4u, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT));
    owned.items.push_back(impl_->make_buffer(static_cast<VkDeviceSize>(low_str) * half_h * 4u, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT));
    owned.items.push_back(impl_->make_buffer(static_cast<VkDeviceSize>(high_str) * half_h * 4u, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT));
    auto& in_buf = owned.items[0];
    auto& low_buf = owned.items[1];
    auto& high_buf = owned.items[2];
    int32_t* in = static_cast<int32_t*>(in_buf.mapped);
    for (int row = 0; row < height; ++row) {
        const int16_t* src_row = src + static_cast<size_t>(row) * src_stride;
        int32_t* dst_row = in + static_cast<size_t>(row) * src_str;
        for (int x = 0; x < width; ++x) dst_row[x] = src_row[x];
        if (src_str > static_cast<uint32_t>(width))
            std::fill_n(dst_row + width, src_str - static_cast<uint32_t>(width), 0);
    }
    impl_->count_write(static_cast<uint64_t>(in_elems) * 4u);

    struct Push { uint32_t width, height, src_stride, low_stride, high_stride, pad0; } push{};
    push.width = static_cast<uint32_t>(width);
    push.height = static_cast<uint32_t>(height);
    push.src_stride = src_str;
    push.low_stride = low_str;
    push.high_stride = high_str;

    std::vector<Impl::Buffer> bufs{in_buf, low_buf, high_buf};
    auto pipe = impl_->make_pipeline(wavelet_v26_spv, wavelet_v26_spv_words, 3, sizeof(Push));
    struct PipeGuard {
        Impl* self;
        Impl::Pipeline* p;
        ~PipeGuard() { self->destroy_pipeline(*p); }
    } pipe_guard{impl_.get(), &pipe};

    impl_->run(pipe, 3, {}, bufs, &push, sizeof(Push), geometry);

    auto download = [&](const Impl::Buffer& b, int16_t* dst, int dw, int dh, int dstride) {
        const int32_t* mp = static_cast<const int32_t*>(b.mapped);
        const size_t row_elems = static_cast<size_t>(b.size) / 4u / static_cast<size_t>(dh);
        for (int row = 0; row < dh; ++row)
            for (int x = 0; x < dw; ++x)
                dst[static_cast<size_t>(row) * dstride + x] =
                    static_cast<int16_t>(mp[static_cast<size_t>(row) * row_elems + x]);
        impl_->count_read(static_cast<uint64_t>(dw) * static_cast<uint64_t>(dh) * sizeof(int16_t));
    };
    download(low_buf, low, width, height / 2, low_stride);
    download(high_buf, high, width, height / 2, high_stride);
}


// ---------------------------------------------------------------------------
// Resident buffers and batching (issue #420 milestone after #545)
// ---------------------------------------------------------------------------
//
// The P1 entry points above allocate, upload, dispatch, wait and download per
// call. This session allocates device-local storage once for a fixed geometry and
// records the whole color -> L1 horizontal -> L1 vertical chain for every frame
// into a single command buffer, with one queue submit and one queue wait.
//
// Honest accounting:
//   * every counter in ResidentStats comes from a real allocation, a real copy or
//     a real submitted command buffer - no value is estimated;
//   * InputDomain::HostUploaded copies each frame from the staging buffer into
//     device-local memory inside the batch, and those bytes are counted;
//   * InputDomain::DeviceResident performs no upload in the batch. The one-time
//     SeedResidentInput() copy is counted, and the batch delta is reported
//     separately, so "no zero-copy claim without measurement" holds;
//   * diagnostic read-back (download_color/download_bands) is part of the same
//     submission, so its cost is visible when hashing is on;
//   * device_bytes is the sum of the real VkMemoryRequirements sizes.

namespace {

void check_output_stride(int stride, int width, int rows, const char* message) {
    if (stride < width) throw std::runtime_error(message);
    const auto remaining = SIZE_MAX / sizeof(int16_t) - static_cast<size_t>(width);
    if (static_cast<size_t>(stride) > remaining / static_cast<size_t>(rows - 1))
        throw std::runtime_error("resident: output span overflow");
}

} // namespace

struct VulkanFrontend::ResidentSession::State {
    std::weak_ptr<Impl> owner;

    std::shared_ptr<Impl> require_owner() const {
        auto im = owner.lock();
        if (!im) throw std::runtime_error("resident: owning Vulkan frontend was destroyed");
        im->require_usable();
        return im;
    }

    struct Command {
        Impl& im;
        VkCommandBuffer cmd = VK_NULL_HANDLE;

        explicit Command(Impl& im) : im(im) {
            VkCommandBufferAllocateInfo ai{};
            ai.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO;
            ai.commandPool = im.cmd_pool;
            ai.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
            ai.commandBufferCount = 1;
            im.check_result(im.vkAllocateCommandBuffers(im.device, &ai, &cmd),
                            "resident: vkAllocateCommandBuffers");
            im.record_new(lifetime::Kind::CommandBuffer, handle_bits(cmd));
        }
        Command(const Command&) = delete;
        Command& operator=(const Command&) = delete;
        ~Command() { im.ledger.release(im, lifetime::Kind::CommandBuffer, handle_bits(cmd)); }

        void begin() {
            VkCommandBufferBeginInfo bi{};
            bi.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
            bi.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
            im.check_result(im.vkBeginCommandBuffer(cmd, &bi), "resident: vkBeginCommandBuffer");
        }

        void submit_and_wait(ResidentStats& stats) {
            im.check_result(im.vkEndCommandBuffer(cmd), "resident: vkEndCommandBuffer");
            im.submit(cmd);
            ++stats.submits;
            im.wait_for_queue();
            ++stats.queue_waits;
        }
    };
    ResidentConfig cfg{};
    ResidentStats stats{};
    admission::ResidentPlan plan{};

    // Per-frame byte sizes (dense, no row padding inside a resident plane).
    VkDeviceSize in_frame = 0;    // BGRA packed to uint
    VkDeviceSize y_frame = 0;
    VkDeviceSize c_frame = 0;
    VkDeviceSize low_frame = 0;   // low/high of the horizontal pass
    VkDeviceSize band_frame = 0;  // one L1 band
    VkDeviceSize stage_frame = 0; // per-frame staging span

    Impl::Buffer in, y, cr, cb, low, high, ll, lh, hl, hh, stage;
    Impl::Pipeline color, wh, wv;
    VkDescriptorPool set_pool = VK_NULL_HANDLE;
    std::vector<uint8_t> uploaded;
    bool seeded = false;
    bool ran = false;

    void dispatch(Impl& im, VkCommandBuffer cmd, Impl::Pipeline& p, uint32_t n,
                  const VkDescriptorBufferInfo* infos,
                  const void* push, uint32_t push_bytes, const admission::DispatchGeometry& groups) {
        VkDescriptorSetAllocateInfo ai{};
        ai.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO;
        ai.descriptorPool = set_pool;
        ai.descriptorSetCount = 1;
        ai.pSetLayouts = &p.dsl;
        VkDescriptorSet set = VK_NULL_HANDLE;
        // The sets are owned implicitly by the ledger-tracked pool. Reset or
        // destroy that pool only once completion is known.
        im.check_result(im.vkAllocateDescriptorSets(im.device, &ai, &set),
                        "resident: vkAllocateDescriptorSets");

        std::vector<VkDescriptorBufferInfo> copy(n);
        std::vector<VkWriteDescriptorSet> writes(n);
        for (uint32_t i = 0; i < n; ++i) {
            copy[i] = infos[i];
            writes[i].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
            writes[i].dstSet = set;
            writes[i].dstBinding = i;
            writes[i].descriptorCount = 1;
            writes[i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
            writes[i].pBufferInfo = &copy[i];
        }
        im.vkUpdateDescriptorSets(im.device, n, writes.data(), 0, nullptr);
        im.vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_COMPUTE, p.pipeline);
        im.vkCmdBindDescriptorSets(cmd, VK_PIPELINE_BIND_POINT_COMPUTE, p.layout,
                                       0, 1, &set, 0, nullptr);
        if (push_bytes)
            im.vkCmdPushConstants(cmd, p.layout, VK_SHADER_STAGE_COMPUTE_BIT,
                                      0, push_bytes, push);
        im.vkCmdDispatch(cmd, static_cast<uint32_t>(groups.x),
                        static_cast<uint32_t>(groups.y), static_cast<uint32_t>(groups.z));
        ++stats.dispatches;
    }

    void destroy(Impl& im) {
        if (set_pool) {
            im.ledger.release(im, lifetime::Kind::DescriptorPool, handle_bits(set_pool));
            set_pool = VK_NULL_HANDLE;
        }
        for (Impl::Buffer* b : {&in, &y, &cr, &cb, &low, &high, &ll, &lh, &hl, &hh, &stage})
            im.destroy(*b);
        im.destroy_pipeline(color);
        im.destroy_pipeline(wh);
        im.destroy_pipeline(wv);
    }
};

VulkanFrontend::ResidentSession::ResidentSession(const std::shared_ptr<Impl>& owner,
                                                 const ResidentConfig& cfg) {
    if (!owner || !owner->device)
        throw std::runtime_error("resident: Vulkan frontend is not available");
    owner->require_usable();
    if (!owner->vkCmdCopyBuffer || !owner->vkCmdPipelineBarrier || !owner->vkResetDescriptorPool)
        throw std::runtime_error("resident: missing Vulkan copy, barrier, or descriptor-pool reset");
    const uint64_t actual = owner->props.limits.minStorageBufferOffsetAlignment;
    const auto forced = std::exchange(t_resident_alignment, uint64_t{0});
    const uint64_t alignment = actual ? (std::max)(actual, forced) : 0;
    admission::ResidentPlan plan{};
    if (const char* reason = admission::plan_resident(cfg.width, cfg.height, cfg.frames,
                                                      alignment, owner->limits, plan))
        throw std::runtime_error(std::string("resident: ") + reason);

    st_ = new State();
    st_->owner = owner;
    st_->cfg = cfg;
    try {
        State& st = *st_;
        st.plan = plan;
        const uint64_t frames = static_cast<uint64_t>(cfg.frames);
        // All device offsets below are multiples of the aligned band span.
        // Admission caps the frame count at 64 and each band at 8294400 bytes.
        st.band_frame = plan.band_bytes;
        st.low_frame = st.c_frame = 2 * st.band_frame;
        st.in_frame = st.y_frame = 4 * st.band_frame;
        st.stage_frame = st.in_frame + st.y_frame + 2ull * st.c_frame + 4ull * st.band_frame;

        const uint64_t total = frames * (st.in_frame + st.y_frame + 2ull * st.c_frame +
                                        2ull * st.low_frame + 4ull * st.band_frame);
        const uint64_t staged = frames * st.stage_frame;
        const uint64_t widest = (std::max)({frames * st.in_frame, frames * st.y_frame,
                                           frames * st.c_frame, frames * st.band_frame});
        const uint64_t wire = static_cast<uint64_t>(owner->props.limits.maxStorageBufferRange);
        if (widest > wire)
            throw std::runtime_error("resident: buffer exceeds maxStorageBufferRange (" +
                                     std::to_string(wire) + " bytes)");
        if (total > owner->device_heap_bytes)
            throw std::runtime_error("resident: total device bytes exceed the heap (" +
                                     std::to_string(owner->device_heap_bytes) + " bytes)");
        if (staged > SIZE_MAX)
            throw std::runtime_error("resident: staging span overflow");
        if (staged > owner->host_heap_bytes)
            throw std::runtime_error("resident: staging exceeds the host heap (" +
                                     std::to_string(owner->host_heap_bytes) + " bytes)");

        // Reserve before allocating any resource so recording ownership cannot
        // throw after creation. Keep room for ordinary dispatches on this owner.
        constexpr size_t resident_entries = 2 * 11 + 4 * 3 + 1; // buffers/memory, pipelines, pool
        if (!owner->ledger.reserve(owner->ledger.live() + resident_entries +
                                   lifetime::kSessionCapacity))
            throw std::runtime_error("resident: ledger capacity unavailable");

        const VkBufferUsageFlags usage = VK_BUFFER_USAGE_STORAGE_BUFFER_BIT |
                                         VK_BUFFER_USAGE_TRANSFER_SRC_BIT |
                                         VK_BUFFER_USAGE_TRANSFER_DST_BIT;
        st.in = owner->make_buffer(frames * st.in_frame, usage, true);
        st.y = owner->make_buffer(frames * st.y_frame, usage, true);
        st.cr = owner->make_buffer(frames * st.c_frame, usage, true);
        st.cb = owner->make_buffer(frames * st.c_frame, usage, true);
        st.low = owner->make_buffer(frames * st.low_frame, usage, true);
        st.high = owner->make_buffer(frames * st.low_frame, usage, true);
        st.ll = owner->make_buffer(frames * st.band_frame, usage, true);
        st.lh = owner->make_buffer(frames * st.band_frame, usage, true);
        st.hl = owner->make_buffer(frames * st.band_frame, usage, true);
        st.hh = owner->make_buffer(frames * st.band_frame, usage, true);
        st.stage = owner->make_buffer(frames * st.stage_frame,
                                      VK_BUFFER_USAGE_TRANSFER_SRC_BIT |
                                      VK_BUFFER_USAGE_TRANSFER_DST_BIT, false);

        st.stats.device_local = true;
        for (const Impl::Buffer* b : {&st.in, &st.y, &st.cr, &st.cb, &st.low, &st.high,
                                     &st.ll, &st.lh, &st.hl, &st.hh}) {
            st.stats.device_local &= b->device_only;
            st.stats.device_bytes += b->alloc_bytes;
        }
        st.stats.staging_bytes = st.stage.alloc_bytes;

        st.color = owner->make_pipeline(color_cg709_spv, color_cg709_spv_words, 4, 20);
        st.wh = owner->make_pipeline(wavelet_h26_spv, wavelet_h26_spv_words, 3, 24);
        st.wv = owner->make_pipeline(wavelet_v26_spv, wavelet_v26_spv_words, 3, 24);

        const uint32_t max_sets = 5u * static_cast<uint32_t>(cfg.frames) + 8u;
        VkDescriptorPoolSize size{};
        size.type = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
        size.descriptorCount = 4u * max_sets;
        VkDescriptorPoolCreateInfo dp{};
        dp.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO;
        dp.maxSets = max_sets;
        dp.poolSizeCount = 1;
        dp.pPoolSizes = &size;
        owner->check_result(owner->vkCreateDescriptorPool(owner->device, &dp, nullptr, &st.set_pool),
                            "resident: vkCreateDescriptorPool");
        owner->record_new(lifetime::Kind::DescriptorPool, handle_bits(st.set_pool));

        st.uploaded.assign(static_cast<size_t>(cfg.frames), 0);
    } catch (...) {
        st_->destroy(*owner);
        delete st_;
        st_ = nullptr;
        throw;
    }
}

VulkanFrontend::ResidentSession::~ResidentSession() {
    if (!st_) return;
    if (auto owner = st_->owner.lock()) st_->destroy(*owner);
    delete st_;
    st_ = nullptr;
}

const ResidentConfig& VulkanFrontend::ResidentSession::config() const noexcept {
    return st_->cfg;
}

const ResidentStats& VulkanFrontend::ResidentSession::stats() const noexcept {
    static const ResidentStats empty;
    return st_ ? st_->stats : empty;
}

void VulkanFrontend::ResidentSession::UploadColorFrame(int frame, const uint8_t* data,
                                                      std::size_t bytes, std::size_t stride) {
    State& st = *st_;
    const auto owner = st.require_owner();
    if (frame < 0 || frame >= st.cfg.frames)
        throw std::runtime_error("resident: frame out of range");
    if (!data) throw std::runtime_error("resident: null input");
    const std::size_t row = static_cast<std::size_t>(st.cfg.width) * 4u;
    if (stride < row) throw std::runtime_error("resident: input stride too small");
    const auto preceding = static_cast<std::size_t>(st.cfg.height - 1);
    if (stride > (SIZE_MAX - row) / preceding)
        throw std::runtime_error("resident: input span overflow");
    if (bytes < stride * preceding + row)
        throw std::runtime_error("resident: input bytes too small");

    auto* dst = static_cast<uint8_t*>(st.stage.mapped) +
                static_cast<std::size_t>(frame) * st.stage_frame;
    auto* packed = reinterpret_cast<uint32_t*>(dst);
    for (int y = 0; y < st.cfg.height; ++y) {
        const uint8_t* src = data + static_cast<std::size_t>(y) * stride;
        for (int x = 0; x < st.cfg.width; ++x) {
            const uint8_t* p = src + static_cast<std::size_t>(x) * 4u;
            packed[static_cast<size_t>(y) * st.cfg.width + x] =
                static_cast<uint32_t>(p[0]) |
                (static_cast<uint32_t>(p[1]) << 8) |
                (static_cast<uint32_t>(p[2]) << 16);
        }
    }
    // One host write for the packed input plane of this frame.
    ++st.stats.host_copy_calls;
    st.stats.host_write_bytes += static_cast<uint64_t>(st.in_frame);
    st.uploaded[static_cast<size_t>(frame)] = 1;
}

void VulkanFrontend::ResidentSession::SeedResidentInput() {
    State& st = *st_;
    const auto im = st.require_owner();
    if (st.cfg.input != InputDomain::DeviceResident)
        throw std::runtime_error("resident: seeding requires DeviceResident input");
    for (int f = 0; f < st.cfg.frames; ++f)
        if (!st.uploaded[static_cast<size_t>(f)])
            throw std::runtime_error("resident: frame not uploaded before seeding");

    st.ran = false;
    st.seeded = false;
    State::Command work(*im);
    work.begin();
    const VkCommandBuffer cmd = work.cmd;
    // Host writes into the mapped staging buffer are visible to the copy.
    im->barrier(cmd, VK_PIPELINE_STAGE_HOST_BIT, VK_ACCESS_HOST_WRITE_BIT,
                VK_PIPELINE_STAGE_TRANSFER_BIT, VK_ACCESS_TRANSFER_READ_BIT);
    for (int f = 0; f < st.cfg.frames; ++f)
        im->copy(cmd, st.stage, static_cast<VkDeviceSize>(f) * st.stage_frame,
                 st.in, static_cast<VkDeviceSize>(f) * st.in_frame, st.in_frame);
    st.stats.host_transfer_bytes +=
        static_cast<uint64_t>(st.cfg.frames) * st.in_frame;
    st.stats.host_copy_calls += static_cast<uint64_t>(st.cfg.frames);
    im->barrier(cmd, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_ACCESS_TRANSFER_WRITE_BIT,
                VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_ACCESS_SHADER_READ_BIT);
    work.submit_and_wait(st.stats);
    st.seeded = true;
}

void VulkanFrontend::ResidentSession::RunBatch() {
    State& st = *st_;
    const auto im = st.require_owner();
    st.ran = false;
    st.stats.gpu_batch_ns = -1.0;
    const int frames = st.cfg.frames;
    if (st.cfg.input == InputDomain::HostUploaded) {
        for (int f = 0; f < frames; ++f)
            if (!st.uploaded[static_cast<size_t>(f)])
                throw std::runtime_error("resident: frame not uploaded: " + std::to_string(f));
    } else if (!st.seeded) {
        throw std::runtime_error("resident: device input was not seeded");
    }

    const uint32_t w = static_cast<uint32_t>(st.cfg.width);
    const uint32_t h = static_cast<uint32_t>(st.cfg.height);
    const uint32_t hw = w / 2u;

    // A previous batch may have allocated sets, even if its submit failed.
    // require_owner() ensured no earlier submission can still be pending.
    im->check_result(im->vkResetDescriptorPool(im->device, st.set_pool, 0),
                     "resident: vkResetDescriptorPool");
    State::Command work(*im);
    work.begin();
    const VkCommandBuffer cmd = work.cmd;
    if (im->timestamps) {
        im->vkCmdResetQueryPool(cmd, im->query_pool, 0, 2);
        im->vkCmdWriteTimestamp(cmd, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, im->query_pool, 0);
    }

    // Staging writes from the host are visible to the transfer stage.
    im->barrier(cmd, VK_PIPELINE_STAGE_HOST_BIT, VK_ACCESS_HOST_WRITE_BIT,
                VK_PIPELINE_STAGE_TRANSFER_BIT | VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                VK_ACCESS_TRANSFER_READ_BIT | VK_ACCESS_SHADER_READ_BIT);
    if (st.cfg.input == InputDomain::HostUploaded) {
        for (int f = 0; f < frames; ++f)
            im->copy(cmd, st.stage, static_cast<VkDeviceSize>(f) * st.stage_frame,
                     st.in, static_cast<VkDeviceSize>(f) * st.in_frame, st.in_frame);
        st.stats.host_transfer_bytes += static_cast<uint64_t>(frames) * st.in_frame;
        st.stats.host_copy_calls += static_cast<uint64_t>(frames);
        im->barrier(cmd, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_ACCESS_TRANSFER_WRITE_BIT,
                    VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_ACCESS_SHADER_READ_BIT);
    }

    const VkDeviceSize y_off = st.in_frame;
    const VkDeviceSize cr_off = st.in_frame + st.y_frame;
    const VkDeviceSize cb_off = cr_off + st.c_frame;
    const VkDeviceSize band_off = st.in_frame + st.y_frame + 2u * st.c_frame;

    const uint64_t dispatches_before = st.stats.dispatches;
    struct ColorPush { uint32_t width, height, in_stride, y_stride, c_stride; };
    struct WavePush { uint32_t width, height, src_stride, low_stride, high_stride, pad0; };

    for (int f = 0; f < frames; ++f) {
        const VkDeviceSize foff = static_cast<VkDeviceSize>(f) * st.stage_frame;
        VkDescriptorBufferInfo ci[4];
        ci[0] = {st.in.buffer, static_cast<VkDeviceSize>(f) * st.in_frame, st.in_frame};
        ci[1] = {st.y.buffer, static_cast<VkDeviceSize>(f) * st.y_frame, st.y_frame};
        ci[2] = {st.cr.buffer, static_cast<VkDeviceSize>(f) * st.c_frame, st.c_frame};
        ci[3] = {st.cb.buffer, static_cast<VkDeviceSize>(f) * st.c_frame, st.c_frame};
        ColorPush cp{w, h, w, w, hw};
        st.dispatch(*im, cmd, st.color, 4, ci, &cp, sizeof(cp), st.plan.color);
        im->barrier(cmd, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_ACCESS_SHADER_WRITE_BIT,
                    VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_ACCESS_SHADER_READ_BIT);

        VkDescriptorBufferInfo hi[3];
        hi[0] = {st.y.buffer, static_cast<VkDeviceSize>(f) * st.y_frame, st.y_frame};
        hi[1] = {st.low.buffer, static_cast<VkDeviceSize>(f) * st.low_frame, st.low_frame};
        hi[2] = {st.high.buffer, static_cast<VkDeviceSize>(f) * st.low_frame, st.low_frame};
        WavePush hp{w, h, w, hw, hw, 0};
        st.dispatch(*im, cmd, st.wh, 3, hi, &hp, sizeof(hp), st.plan.horizontal);
        im->barrier(cmd, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_ACCESS_SHADER_WRITE_BIT,
                    VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_ACCESS_SHADER_READ_BIT);

        VkDescriptorBufferInfo vi[3];
        vi[0] = {st.low.buffer, static_cast<VkDeviceSize>(f) * st.low_frame, st.low_frame};
        vi[1] = {st.ll.buffer, static_cast<VkDeviceSize>(f) * st.band_frame, st.band_frame};
        vi[2] = {st.hl.buffer, static_cast<VkDeviceSize>(f) * st.band_frame, st.band_frame};
        WavePush vp{hw, h, hw, hw, hw, 0};
        st.dispatch(*im, cmd, st.wv, 3, vi, &vp, sizeof(vp), st.plan.vertical);
        im->barrier(cmd, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_ACCESS_SHADER_WRITE_BIT,
                    VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_ACCESS_SHADER_READ_BIT);

        vi[0] = {st.high.buffer, static_cast<VkDeviceSize>(f) * st.low_frame, st.low_frame};
        vi[1] = {st.lh.buffer, static_cast<VkDeviceSize>(f) * st.band_frame, st.band_frame};
        vi[2] = {st.hh.buffer, static_cast<VkDeviceSize>(f) * st.band_frame, st.band_frame};
        st.dispatch(*im, cmd, st.wv, 3, vi, &vp, sizeof(vp), st.plan.vertical);
        im->barrier(cmd, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_ACCESS_SHADER_WRITE_BIT,
                    VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_ACCESS_SHADER_READ_BIT);

        // Diagnostic read-back inside the same submission: it is measured, not free.
        if (st.cfg.download_color) {
            st.stats.diagnostic_bytes_staged += st.y_frame + 2u * st.c_frame;
            im->barrier(cmd, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_ACCESS_SHADER_WRITE_BIT,
                        VK_PIPELINE_STAGE_TRANSFER_BIT, VK_ACCESS_TRANSFER_READ_BIT);
            im->copy(cmd, st.y, static_cast<VkDeviceSize>(f) * st.y_frame,
                     st.stage, foff + y_off, st.y_frame);
            im->copy(cmd, st.cr, static_cast<VkDeviceSize>(f) * st.c_frame,
                     st.stage, foff + cr_off, st.c_frame);
            im->copy(cmd, st.cb, static_cast<VkDeviceSize>(f) * st.c_frame,
                     st.stage, foff + cb_off, st.c_frame);
        }
        if (st.cfg.download_bands) {
            st.stats.diagnostic_bytes_staged += 4u * st.band_frame;
            im->barrier(cmd, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_ACCESS_SHADER_WRITE_BIT,
                        VK_PIPELINE_STAGE_TRANSFER_BIT, VK_ACCESS_TRANSFER_READ_BIT);
            im->copy(cmd, st.ll, static_cast<VkDeviceSize>(f) * st.band_frame,
                     st.stage, foff + band_off + 0u * st.band_frame, st.band_frame);
            im->copy(cmd, st.lh, static_cast<VkDeviceSize>(f) * st.band_frame,
                     st.stage, foff + band_off + 1u * st.band_frame, st.band_frame);
            im->copy(cmd, st.hl, static_cast<VkDeviceSize>(f) * st.band_frame,
                     st.stage, foff + band_off + 2u * st.band_frame, st.band_frame);
            im->copy(cmd, st.hh, static_cast<VkDeviceSize>(f) * st.band_frame,
                     st.stage, foff + band_off + 3u * st.band_frame, st.band_frame);
        }
    }
    // Only a diagnostic read-back performs transfer writes that the host reads.
    // With both downloads disabled the batch performs no host read, so the
    // submission needs only its queue completion before returning.
    if (st.cfg.download_color || st.cfg.download_bands) {
        im->barrier(cmd, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_ACCESS_TRANSFER_WRITE_BIT,
                    VK_PIPELINE_STAGE_HOST_BIT, VK_ACCESS_HOST_READ_BIT);
    }
    if (im->timestamps)
        im->vkCmdWriteTimestamp(cmd, VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT, im->query_pool, 1);
    work.submit_and_wait(st.stats);

    st.stats.gpu_batch_ns = im->timestamp_elapsed_ns();
    im->dispatches += st.stats.dispatches - dispatches_before;
    st.ran = true;
}

void VulkanFrontend::ResidentSession::DownloadColor(int frame, int16_t* y, int y_stride,
                                                   int16_t* cr, int16_t* cb, int c_stride) {
    State& st = *st_;
    const auto owner = st.require_owner();
    if (!st.ran) throw std::runtime_error("resident: RunBatch has not completed");
    if (!st.cfg.download_color)
        throw std::runtime_error("resident: download_color is not enabled");
    if (frame < 0 || frame >= st.cfg.frames)
        throw std::runtime_error("resident: frame out of range");
    if (!y || !cr || !cb) throw std::runtime_error("resident: null output");

    const int w = st.cfg.width, h = st.cfg.height, hw = w / 2;
    check_output_stride(y_stride, w, h, "resident: luma stride too small");
    check_output_stride(c_stride, hw, h, "resident: chroma stride too small");
    const uint8_t* base = static_cast<const uint8_t*>(st.stage.mapped) +
                          static_cast<size_t>(frame) * st.stage_frame;
    const auto* yp = reinterpret_cast<const int32_t*>(base + st.in_frame);
    const auto* crp = yp + static_cast<size_t>(h) * static_cast<size_t>(w);
    const auto* cbp = crp + static_cast<size_t>(h) * static_cast<size_t>(hw);
    for (int row = 0; row < h; ++row) {
        for (int x = 0; x < w; ++x)
            y[static_cast<size_t>(row) * y_stride + x] =
                static_cast<int16_t>(yp[static_cast<size_t>(row) * w + x]);
        for (int x = 0; x < hw; ++x) {
            cr[static_cast<size_t>(row) * c_stride + x] =
                static_cast<int16_t>(crp[static_cast<size_t>(row) * hw + x]);
            cb[static_cast<size_t>(row) * c_stride + x] =
                static_cast<int16_t>(cbp[static_cast<size_t>(row) * hw + x]);
        }
    }
    st.stats.host_copy_calls += 3;
    st.stats.host_read_bytes +=
        static_cast<uint64_t>(h) * static_cast<uint64_t>(w + 2 * hw) * sizeof(int16_t);
}

void VulkanFrontend::ResidentSession::DownloadBands(int frame, int16_t* ll, int16_t* lh,
                                                   int16_t* hl, int16_t* hh, int band_stride) {
    State& st = *st_;
    const auto owner = st.require_owner();
    if (!st.ran) throw std::runtime_error("resident: RunBatch has not completed");
    if (!st.cfg.download_bands)
        throw std::runtime_error("resident: download_bands is not enabled");
    if (frame < 0 || frame >= st.cfg.frames)
        throw std::runtime_error("resident: frame out of range");
    if (!ll || !lh || !hl || !hh) throw std::runtime_error("resident: null output");

    const int hw = st.cfg.width / 2, hh_rows = st.cfg.height / 2;
    check_output_stride(band_stride, hw, hh_rows, "resident: band stride too small");
    const size_t band_off = static_cast<size_t>(st.in_frame) + st.y_frame + 2u * st.c_frame;
    const uint8_t* base = static_cast<const uint8_t*>(st.stage.mapped) +
                          static_cast<size_t>(frame) * st.stage_frame + band_off;
    int16_t* dst[4] = {ll, lh, hl, hh};
    for (int b = 0; b < 4; ++b) {
        const auto* p = reinterpret_cast<const int32_t*>(
            base + static_cast<size_t>(b) * st.band_frame);
        for (int row = 0; row < hh_rows; ++row)
            for (int x = 0; x < hw; ++x)
                dst[b][static_cast<size_t>(row) * band_stride + x] =
                    static_cast<int16_t>(p[static_cast<size_t>(row) * hw + x]);
    }
    st.stats.host_copy_calls += 4;
    st.stats.host_read_bytes +=
        static_cast<uint64_t>(4) * static_cast<uint64_t>(hh_rows) *
        static_cast<uint64_t>(hw) * sizeof(int16_t);
}
#ifdef HYPERCINE_VULKAN_INVERSE_AVAILABLE
standalone::Plane InverseSpatial26(VulkanFrontend& frontend, const standalone::WaveletLevel& level,
                                   InverseMode mode) {
    const int width = level.bands[0].width;
    const int height = level.bands[0].height;
    // Bound all products and the shader's indices before looking at storage.
    if (mode != InverseMode::Spatial26 && mode != InverseMode::CfhdWavelet5To4)
        throw std::invalid_argument("unsupported Vulkan inverse mode or band shape");
    if (width < 3 || width > 960 || height < 3 || height > 540)
        throw std::invalid_argument("Vulkan inverse subband geometry out of bounds");
    const bool cfhd = mode == InverseMode::CfhdWavelet5To4;
    if (cfhd && (width < 16 || width > 480 || height < 4 || height > 270 || width % 8 != 0))
        throw std::invalid_argument("Vulkan CFHD inverse subband geometry out of bounds");
    for (const auto& band : level.bands) {
        if (band.width != width || band.height != height)
            throw std::invalid_argument("Vulkan inverse subband shapes differ");
        if (band.stride < width || band.stride % 8 != 0 ||
            !standalone::PlaneStorageFits(band.stride, height))
            throw std::invalid_argument("Vulkan inverse subband stride is invalid");
        if (band.pixels.size() < static_cast<std::size_t>(band.stride) * height)
            throw std::invalid_argument("Vulkan inverse subband storage is truncated");
    }

    auto* impl = frontend.impl_.get();
    if (!impl)
        throw InverseSpatial26Unavailable("Vulkan inverse has no usable device: " + frontend.info().notes);
    impl->require_usable();
    const auto type = impl->props.deviceType;
    if (type != VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU && type != VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU)
        throw InverseSpatial26Unavailable(std::string("Vulkan inverse requires a physical GPU; selected ") +
                                          impl->props.deviceName);

    const std::size_t band_size = static_cast<std::size_t>(width) * height;
    const auto bytes = 4 * band_size * sizeof(int32_t); // identical upload and download sizes
    const auto& limits = impl->props.limits;
    if (bytes > limits.maxStorageBufferRange || limits.maxComputeWorkGroupSize[0] < 8 ||
        limits.maxComputeWorkGroupSize[1] < 8 || limits.maxComputeWorkGroupInvocations < 64)
        throw std::runtime_error("Vulkan inverse exceeds device dispatch limits");
    // Admit the dispatch once against the session limits (including the
    // restricted test seam) and record that exact geometry below.
    admission::DispatchGeometry geometry;
    if (admission::plan_dispatch(static_cast<uint64_t>(width),
                                 static_cast<uint64_t>(height), 1u,
                                 impl->limits, &geometry))
        throw std::runtime_error("Vulkan inverse exceeds device dispatch limits");

    // Each input is owning, aligned storage. Only compact active rows cross
    // the device boundary; no device-specific stride is exposed to callers.
    std::vector<int32_t> packed(4 * band_size);
    for (std::size_t b = 0; b < level.bands.size(); ++b) {
        const auto& band = level.bands[b];
        for (int y = 0; y < height; ++y)
            for (int x = 0; x < width; ++x)
                packed[b * band_size + static_cast<std::size_t>(y) * width + x] =
                    band.pixels[static_cast<std::size_t>(y) * band.stride + x];
    }
    standalone::Plane result(2 * width, 2 * height); // zero-initialized, including padding

    struct Buffers {
        VulkanFrontend::Impl* self;
        std::vector<VulkanFrontend::Impl::Buffer> items;
        ~Buffers() { for (auto& b : items) self->destroy(b); }
    } owned{impl, {}};
    owned.items.reserve(2);
    owned.items.push_back(impl->make_buffer(bytes, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT));
    owned.items.push_back(impl->make_buffer(bytes, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT));
    auto& input = owned.items[0];
    auto& output = owned.items[1];

    struct Push { uint32_t width, height, cfhd; } push{
        static_cast<uint32_t>(width), static_cast<uint32_t>(height), cfhd ? 1u : 0u};
    auto pipe = impl->make_pipeline(inverse_spatial26_spv, inverse_spatial26_spv_words, 2, sizeof(Push));
    struct PipeGuard {
        VulkanFrontend::Impl* self;
        VulkanFrontend::Impl::Pipeline* p;
        ~PipeGuard() { self->destroy_pipeline(*p); }
    } pipe_guard{impl, &pipe};

    std::memcpy(input.mapped, packed.data(), bytes);
    impl->run(pipe, 2, {}, {input, output}, &push, sizeof(Push), geometry, true);
    std::memcpy(packed.data(), output.mapped, bytes);
    for (int y = 0; y < result.height; ++y)
        for (int x = 0; x < result.width; ++x)
            result.pixels[static_cast<std::size_t>(y) * result.stride + x] =
                static_cast<int16_t>(packed[static_cast<std::size_t>(y) * result.width + x]);
    return result;
}
#endif

}} // namespace hypercine::vulkan
