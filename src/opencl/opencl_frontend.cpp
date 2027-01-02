// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Consolidated OpenCL stage frontend for issue #421: one implementation that
// keeps #426's strict validation, poison-on-failed-read contract and injected
// final-read seam, and takes #442's SDK-free runtime ICD loader, diagnostics
// and resource accounting. No OpenCL SDK header is included and no OpenCL
// library is linked; the loader is resolved at runtime.
#include "opencl_frontend.h"
#include "opencl_api.h"
#include "filmscan3_opencl.h"

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <limits>
#include <memory>
#include <new>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#if defined(_WIN32)
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <dlfcn.h>
#endif

namespace hypercine { namespace opencl {
namespace {
using namespace detail;

constexpr size_t kHostLimit = size_t{512} * 1024 * 1024;
const char* kBuildOptions = "-cl-std=CL1.2";

template<class T> struct AlignedAllocator {
    using value_type = T;
    AlignedAllocator() noexcept = default;
    template<class U> AlignedAllocator(const AlignedAllocator<U>&) noexcept {}
    T* allocate(size_t n) {
        if(n > std::numeric_limits<size_t>::max()/sizeof(T)) throw std::bad_alloc();
        return static_cast<T*>(::operator new(n*sizeof(T), std::align_val_t{16}));
    }
    void deallocate(T* p, size_t) noexcept { ::operator delete(p, std::align_val_t{16}); }
};
template<class T, class U> bool operator==(const AlignedAllocator<T>&, const AlignedAllocator<U>&) { return true; }
template<class T, class U> bool operator!=(const AlignedAllocator<T>&, const AlignedAllocator<U>&) { return false; }
template<class T> using AlignedVector = std::vector<T, AlignedAllocator<T>>;

size_t padded(size_t n, size_t alignment) {
    if (n > std::numeric_limits<size_t>::max() - (alignment - 1)) throw std::length_error("stride overflow");
    return (n + alignment - 1) / alignment * alignment;
}
size_t mul(size_t a, size_t b) {
    if (b && a > std::numeric_limits<size_t>::max() / b) throw std::length_error("extent overflow");
    return a * b;
}
size_t extent(size_t stride, size_t rows, size_t active) {
    if (stride < active || !rows) throw std::invalid_argument("invalid stride or height");
    const size_t prefix = mul(stride, rows - 1);
    if (active > std::numeric_limits<size_t>::max() - prefix) throw std::length_error("extent overflow");
    return prefix + active;
}
void plane_extent(size_t stride, size_t rows, size_t active) {
    if (extent(stride, rows, active) > size_t(std::numeric_limits<std::ptrdiff_t>::max()) / sizeof(int16_t))
        throw std::length_error("plane pointer extent overflow");
}

// ---------------------------------------------------------------------------
// Runtime ICD loader (from #442): no CL header, no link-time OpenCL dependency
// ---------------------------------------------------------------------------

void* OpenLibrary(const char* name) {
#if defined(_WIN32)
    return reinterpret_cast<void*>(LoadLibraryA(name));
#else
    return dlopen(name, RTLD_NOW | RTLD_LOCAL);
#endif
}
void* LookupSymbol(void* handle, const char* name) {
#if defined(_WIN32)
    return reinterpret_cast<void*>(GetProcAddress(reinterpret_cast<HMODULE>(handle), name));
#else
    return dlsym(handle, name);
#endif
}
std::vector<const char*> LoaderNames() {
#if defined(_WIN32)
    return {"OpenCL.dll"};
#elif defined(__APPLE__)
    // A framework-only macOS host has no libOpenCL.dylib; the framework itself
    // is the ICD loader there. Both names are tried, in this order.
    return {"/System/Library/Frameworks/OpenCL.framework/OpenCL", "libOpenCL.dylib"};
#else
    // libOpenCL.so.1 is the ICD loader itself; libOpenCL.so is its development
    // symlink and is absent from runtime-only installations.
    return {"libOpenCL.so.1", "libOpenCL.so"};
#endif
}
template <class Fn> void Bind(void* handle, Fn& slot, const char* name) {
    slot = reinterpret_cast<Fn>(LookupSymbol(handle, name));
}
struct LoadState { Api api; bool ok = false; std::string error; };
const LoadState& Runtime() {
    static const LoadState state = [] {
        LoadState s;
        std::string tried;
        for (const char* name : LoaderNames()) {
            void* handle = OpenLibrary(name);
            if (handle) { s.api.handle = handle; tried += std::string("loaded ") + name; break; }
            tried += std::string(tried.empty() ? "" : ", ") + name;
        }
        if (!s.api.handle) {
            s.error = "no OpenCL ICD loader library could be loaded (" + tried + ")";
            return s;
        }
        Api& a = s.api;
        Bind(a.handle, a.clGetPlatformIDs, "clGetPlatformIDs");
        Bind(a.handle, a.clGetPlatformInfo, "clGetPlatformInfo");
        Bind(a.handle, a.clGetDeviceIDs, "clGetDeviceIDs");
        Bind(a.handle, a.clGetDeviceInfo, "clGetDeviceInfo");
        Bind(a.handle, a.clCreateContext, "clCreateContext");
        Bind(a.handle, a.clReleaseContext, "clReleaseContext");
        Bind(a.handle, a.clCreateCommandQueue, "clCreateCommandQueue");
        Bind(a.handle, a.clCreateCommandQueueWithProperties, "clCreateCommandQueueWithProperties");
        Bind(a.handle, a.clReleaseCommandQueue, "clReleaseCommandQueue");
        Bind(a.handle, a.clFinish, "clFinish");
        Bind(a.handle, a.clCreateBuffer, "clCreateBuffer");
        Bind(a.handle, a.clReleaseMemObject, "clReleaseMemObject");
        Bind(a.handle, a.clCreateProgramWithSource, "clCreateProgramWithSource");
        Bind(a.handle, a.clBuildProgram, "clBuildProgram");
        Bind(a.handle, a.clGetProgramBuildInfo, "clGetProgramBuildInfo");
        Bind(a.handle, a.clReleaseProgram, "clReleaseProgram");
        Bind(a.handle, a.clCreateKernel, "clCreateKernel");
        Bind(a.handle, a.clReleaseKernel, "clReleaseKernel");
        Bind(a.handle, a.clSetKernelArg, "clSetKernelArg");
        Bind(a.handle, a.clEnqueueNDRangeKernel, "clEnqueueNDRangeKernel");
        Bind(a.handle, a.clEnqueueReadBuffer, "clEnqueueReadBuffer");
#if defined(__APPLE__)
        Bind(a.handle, a.clEnqueueMapBuffer, "clEnqueueMapBuffer");
        Bind(a.handle, a.clEnqueueUnmapMemObject, "clEnqueueUnmapMemObject");
        if (!a.clEnqueueMapBuffer || !a.clEnqueueUnmapMemObject) {
            s.error = "Apple OpenCL requires buffer mapping and unmapping for readback";
            return s;
        }
#endif
        if (!a.clGetPlatformIDs || !a.clGetPlatformInfo || !a.clGetDeviceIDs || !a.clGetDeviceInfo ||
            !a.clCreateContext || !a.clReleaseContext || !a.clCreateBuffer ||
            !a.clReleaseMemObject || !a.clCreateProgramWithSource || !a.clBuildProgram ||
            !a.clGetProgramBuildInfo || !a.clReleaseProgram || !a.clCreateKernel ||
            !a.clReleaseKernel || !a.clSetKernelArg || !a.clEnqueueNDRangeKernel ||
            !a.clEnqueueReadBuffer || !a.clFinish || !a.clReleaseCommandQueue) {
            s.error = "the OpenCL ICD loader does not export the required 1.2 entry points";
            return s;
        }
        if (!a.clCreateCommandQueue && !a.clCreateCommandQueueWithProperties) {
            s.error = "the OpenCL ICD loader exports neither clCreateCommandQueue nor "
                      "clCreateCommandQueueWithProperties";
            return s;
        }
        s.ok = true;
        return s;
    }();
    return state;
}

std::string Trim(std::string text) {
    const auto first = text.find_first_not_of(" \t\r\n");
    if (first == std::string::npos) return {};
    const auto last = text.find_last_not_of(" \t\r\n");
    return text.substr(first, last - first + 1);
}
std::string PlatformText(const Api& api, cl_platform_id platform, cl_platform_info param) {
    std::size_t size = 0;
    if (api.clGetPlatformInfo(platform, param, 0, nullptr, &size) != CL_SUCCESS || size == 0) return {};
    std::string text(size, '\0');
    if (api.clGetPlatformInfo(platform, param, size, &text[0], nullptr) != CL_SUCCESS) return {};
    return Trim(text.substr(0, text.find('\0')));
}
std::string DeviceText(const Api& api, cl_device_id device, cl_device_info param) {
    std::size_t size = 0;
    if (api.clGetDeviceInfo(device, param, 0, nullptr, &size) != CL_SUCCESS || size == 0) return {};
    std::string text(size, '\0');
    if (api.clGetDeviceInfo(device, param, size, &text[0], nullptr) != CL_SUCCESS) return {};
    return Trim(text.substr(0, text.find('\0')));
}
template <class T>
bool DeviceValue(const Api& api, cl_device_id device, cl_device_info param, T* out) {
    return api.clGetDeviceInfo(device, param, sizeof(T), out, nullptr) == CL_SUCCESS;
}
std::string DeviceTypeName(cl_device_type type) {
    std::string name;
    auto add = [&name](const char* part) { if (!name.empty()) name += "|"; name += part; };
    if (type & CL_DEVICE_TYPE_GPU) add("gpu");
    if (type & CL_DEVICE_TYPE_CPU) add("cpu");
    if (type & CL_DEVICE_TYPE_ACCELERATOR) add("accelerator");
    if (type & CL_DEVICE_TYPE_DEFAULT) add("default");
    return name.empty() ? "custom" : name;
}
const char* PolicyName(DevicePolicy policy) {
    switch (policy) {
    case DevicePolicy::PreferGpu: return "prefer-gpu";
    case DevicePolicy::GpuOnly: return "gpu-only";
    case DevicePolicy::CpuOnly: return "cpu-only";
    }
    return "prefer-gpu";
}
std::vector<cl_device_type> PolicyOrder(DevicePolicy policy) {
    switch (policy) {
    case DevicePolicy::PreferGpu: return {CL_DEVICE_TYPE_GPU, CL_DEVICE_TYPE_CPU};
    case DevicePolicy::GpuOnly: return {CL_DEVICE_TYPE_GPU};
    case DevicePolicy::CpuOnly: return {CL_DEVICE_TYPE_CPU};
    }
    return {CL_DEVICE_TYPE_GPU, CL_DEVICE_TYPE_CPU};
}

bool FindDevice(DevicePolicy policy, DeviceInfo* info, cl_platform_id* platform_out,
                cl_device_id* device_out, std::string* error) {
    const Api* api = LoadApi(error);
    if (!api) return false;
    cl_uint platform_count = 0;
    cl_int status = api->clGetPlatformIDs(0, nullptr, &platform_count);
    if (status != CL_SUCCESS || platform_count == 0) {
        *error = "clGetPlatformIDs found no OpenCL platform: " + ErrorName(status);
        return false;
    }
    std::vector<cl_platform_id> platforms(platform_count);
    status = api->clGetPlatformIDs(platform_count, platforms.data(), nullptr);
    if (status != CL_SUCCESS) {
        *error = "clGetPlatformIDs (enumerate) failed: " + ErrorName(status);
        return false;
    }
    const std::vector<cl_device_type> order = PolicyOrder(policy);
    std::ostringstream seen;
    for (cl_uint p = 0; p < platform_count; ++p) {
        const std::string platform_name = PlatformText(*api, platforms[p], CL_PLATFORM_NAME_INFO);
        for (cl_device_type requested : order) {
            cl_uint count = 0;
            status = api->clGetDeviceIDs(platforms[p], requested, 0, nullptr, &count);
            if (status == CL_DEVICE_NOT_FOUND) continue;
            if (status != CL_SUCCESS) {
                *error = "clGetDeviceIDs(" + DeviceTypeName(requested) + ") failed on platform '" +
                         platform_name + "': " + ErrorName(status);
                return false;
            }
            if (count == 0) continue;
            std::vector<cl_device_id> devices(count);
            status = api->clGetDeviceIDs(platforms[p], requested, count, devices.data(), nullptr);
            if (status != CL_SUCCESS) {
                *error = "clGetDeviceIDs(" + DeviceTypeName(requested) + ", enumerate) failed on platform '" +
                         platform_name + "': " + ErrorName(status);
                return false;
            }
            for (cl_uint d = 0; d < count; ++d) {
                cl_bool available = CL_TRUE, compiler = CL_TRUE;
                if (!DeviceValue(*api, devices[d], CL_DEVICE_AVAILABLE, &available) ||
                    !DeviceValue(*api, devices[d], CL_DEVICE_COMPILER_AVAILABLE, &compiler)) {
                    seen << (seen.tellp() > 0 ? "; " : "") << "device " << d << " does not report availability";
                    continue;
                }
                if (available != CL_TRUE) {
                    seen << (seen.tellp() > 0 ? "; " : "") << "device " << d << " is unavailable";
                    continue;
                }
                if (compiler != CL_TRUE) {
                    seen << (seen.tellp() > 0 ? "; " : "") << "device " << d << " has no online compiler";
                    continue;
                }
                cl_device_type actual_type = 0;
                if (!DeviceValue(*api, devices[d], CL_DEVICE_TYPE_INFO, &actual_type) ||
                    !(actual_type & requested)) {
                    seen << (seen.tellp() > 0 ? "; " : "") << "device " << d << " has an unexpected type";
                    continue;
                }
                DeviceInfo found;
                found.available = true;
                found.is_gpu = (actual_type & CL_DEVICE_TYPE_GPU) != 0;
                found.platform_index = p;
                found.device_index = d;
                found.platform_name = platform_name;
                found.platform_version = PlatformText(*api, platforms[p], CL_PLATFORM_VERSION);
                found.platform_vendor = PlatformText(*api, platforms[p], CL_PLATFORM_VENDOR);
                found.device_name = DeviceText(*api, devices[d], CL_DEVICE_NAME_INFO);
                found.device_version = DeviceText(*api, devices[d], CL_DEVICE_VERSION_INFO);
                found.driver_version = DeviceText(*api, devices[d], CL_DRIVER_VERSION);
                found.device_vendor = DeviceText(*api, devices[d], CL_DEVICE_VENDOR);
                found.opencl_c_version = DeviceText(*api, devices[d], CL_DEVICE_OPENCL_C_VERSION);
                found.device_type = DeviceTypeName(actual_type);
                cl_uint vendor_id = 0, units = 0;
                cl_ulong global_mem = 0, max_alloc = 0, local_mem = 0;
                std::size_t max_group = 0;
                DeviceValue(*api, devices[d], CL_DEVICE_VENDOR_ID, &vendor_id);
                DeviceValue(*api, devices[d], CL_DEVICE_MAX_COMPUTE_UNITS, &units);
                DeviceValue(*api, devices[d], CL_DEVICE_GLOBAL_MEM_SIZE, &global_mem);
                DeviceValue(*api, devices[d], CL_DEVICE_MAX_MEM_ALLOC_SIZE, &max_alloc);
                DeviceValue(*api, devices[d], CL_DEVICE_LOCAL_MEM_SIZE, &local_mem);
                DeviceValue(*api, devices[d], CL_DEVICE_MAX_WORK_GROUP_SIZE, &max_group);
                found.vendor_id = vendor_id;
                found.max_compute_units = units;
                found.global_mem_bytes = global_mem;
                found.max_alloc_bytes = max_alloc;
                found.local_mem_bytes = local_mem;
                found.max_work_group_size = max_group;
                found.notes = std::string("selected by policy ") + PolicyName(policy);
                if (platform_out) *platform_out = platforms[p];
                if (device_out) *device_out = devices[d];
                *info = found;
                return true;
            }
        }
    }
    *error = std::string("no usable OpenCL device for policy ") + PolicyName(policy);
    if (seen.tellp() > 0) *error += " (" + seen.str() + ")";
    return false;
}

// Kernel source (from #426): integer arithmetic only, floor division spelled
// out, 16-bit wrap explicit.
const char* kSource = R"CLC(
int fd(int v,int d){return v>=0?v/d:-((-v+d-1)/d);}
int sat(int v){return clamp(v,-32768,32767);}
int channel(int r,int g,int b,int rc,int gc,int bc,int off){
 int v=fd((r<<7)*rc,65536); v=sat(v+fd((g<<7)*gc,65536)); v=sat(v+fd((b<<7)*bc,65536));
 uint u=((uint)v*4u)&65535u; v=u<=32767u?(int)u:(int)u-65536; v=sat(v+off); v=sat(v+16383);
 u=(uint)v; uint n=u<16383u?0u:u-16383u; return (int)((n*4u)>>6);
}
__kernel void color(__global const uchar* src,__global short* Y,__global short* Cr,__global short* Cb,int w,int h,int stride,int ystride,int cstride){
 int x=(int)get_global_id(0),y=(int)get_global_id(1); if(x>=w||y>=h)return;
 int p=(h-1-y)*stride+x*4; int b=src[p],g=src[p+1],r=src[p+2];
 Y[y*ystride+x]=(short)channel(r,g,b,1499,5029,507,1024);
 if(!(x&1)){int i=y*cstride+x/2; Cr[i]=(short)channel(r,g,b,3596,-3268,-327,8192); Cb[i]=(short)channel(r,g,b,-827,-2768,3596,8192);}
}
int tap(int value, int prescale) { return prescale == 2 ? fd(value + 3, 4) : value; }
__kernel void wave(__global const short* src, __global short* lo, __global short* hi,
                   int w, int h, int vertical, int istride, int ostride, int prescale) {
 int x = (int)get_global_id(0), y = (int)get_global_id(1);
 if (x >= (vertical ? w : w/2) || y >= (vertical ? h/2 : h)) return;
 int n = vertical ? h : w, c = vertical ? y : x;
 int step = vertical ? istride : 1, base = vertical ? x : y*istride;
 // The two edges use one-sided six-tap filters. n is even and at least 6.
 int start = clamp(2*c - 2, 0, n - 6);
 __global const short* line = src + base + start*step;
 int t0 = tap(line[0], prescale),      t1 = tap(line[step], prescale);
 int t2 = tap(line[2*step], prescale), t3 = tap(line[3*step], prescale);
 int t4 = tap(line[4*step], prescale), t5 = tap(line[5*step], prescale);
 int high;
 if (c == 0) high = fd(5*t0 - 11*t1 + 4*t2 + 4*t3 - t4 - t5 + 4, 8);
 else if (c == n/2 - 1) high = fd(t0 + t1 - 4*t2 - 4*t3 + 11*t4 - 5*t5 + 4, 8);
 else high = fd(-t0 - t1 + t4 + t5 + 4, 8) + t2 - t3;
 // Lowpass rounds the original pair once, never the two rounded taps.
 int pair = base + 2*c*step, i = y*ostride + x;
 lo[i] = (short)sat(tap((int)src[pair] + src[pair + step], prescale));
 hi[i] = (short)sat(high);
}
)CLC";

constexpr uint64_t Fnv1a64(const char* data, size_t bytes) {
    uint64_t hash = 14695981039346656037ull;
    for (size_t i = 0; i < bytes; ++i) {
        hash ^= static_cast<unsigned char>(data[i]);
        hash *= 1099511628211ull;
    }
    return hash;
}
static_assert(Fnv1a64("hello", 5) == 0xa430d84680aabd0bull, "OpenCL source fingerprint");

struct Staging {
    AlignedVector<uint8_t> bytes;
    AlignedVector<int16_t> first, second, third;
};
} // namespace

std::string detail::ErrorName(cl_int status) {
    struct Entry { cl_int code; const char* name; };
    static const Entry table[] = {
        {0, "CL_SUCCESS"}, {-1, "CL_DEVICE_NOT_FOUND"}, {-2, "CL_DEVICE_NOT_AVAILABLE"},
        {-4, "CL_MEM_OBJECT_ALLOCATION_FAILURE"}, {-5, "CL_OUT_OF_RESOURCES"},
        {-6, "CL_OUT_OF_HOST_MEMORY"}, {-11, "CL_BUILD_PROGRAM_FAILURE"}, {-12, "CL_MAP_FAILURE"},
        {-30, "CL_INVALID_VALUE"}, {-31, "CL_INVALID_DEVICE_TYPE"}, {-33, "CL_INVALID_DEVICE"},
        {-34, "CL_INVALID_CONTEXT"}, {-36, "CL_INVALID_COMMAND_QUEUE"},
        {-38, "CL_INVALID_MEM_OBJECT"}, {-44, "CL_INVALID_PROGRAM"},
        {-46, "CL_INVALID_KERNEL_NAME"}, {-48, "CL_INVALID_KERNEL"},
        {-49, "CL_INVALID_ARG_INDEX"}, {-50, "CL_INVALID_ARG_VALUE"},
        {-51, "CL_INVALID_ARG_SIZE"}, {-52, "CL_INVALID_KERNEL_ARGS"},
        {-53, "CL_INVALID_WORK_DIMENSION"}, {-54, "CL_INVALID_WORK_GROUP_SIZE"},
        {-55, "CL_INVALID_WORK_ITEM_SIZE"}, {-57, "CL_INVALID_GLOBAL_WORK_SIZE"},
        {-58, "CL_INVALID_PROPERTY"}, {-61, "CL_INVALID_BUFFER_SIZE"},
        {-1001, "CL_PLATFORM_NOT_FOUND_KHR"},
    };
    for (const Entry& entry : table) {
        if (entry.code == status) return std::string(entry.name) + " (" + std::to_string(status) + ")";
    }
    return "CL error " + std::to_string(status);
}

const detail::Api* detail::LoadApi(std::string* error) {
    const LoadState& state = Runtime();
    if (!state.ok) { if (error) *error = state.error; return nullptr; }
    return &state.api;
}

DeviceInfo DiscoverDevice(DevicePolicy policy) {
    DeviceInfo info;
    std::string error;
    try {
        if (!FindDevice(policy, &info, nullptr, nullptr, &error)) { info.available = false; info.notes = error; }
    } catch (const std::exception& e) {
        info.available = false;
        info.notes = std::string("device discovery failed: ") + e.what();
    }
    return info;
}

struct OpenCLFrontend::Impl {
    const detail::Api* api = nullptr;
    DeviceInfo info;
    cl_device_id device = nullptr;
    cl_context context = nullptr;
    cl_command_queue queue = nullptr;
    cl_program program = nullptr;
    cl_kernel color_kernel = nullptr;
    cl_kernel wave_kernel = nullptr;
    size_t limit = 0;
    uint64_t dispatches = 0, successful_reads = 0, injected_failures = 0;
    bool is_poisoned = false, fail_final_read = false;
#if defined(__APPLE__)
    bool fail_final_unmap = false;
    uint64_t direct_uploads = 0, direct_upload_bytes = 0;
    uint64_t private_reads = 0, private_read_bytes = 0;
#endif
    unsigned buffers_live = 0, buffers_created = 0;
    size_t bytes_live = 0, peak_bytes = 0;
    std::string build_log, fingerprint;
    std::unique_ptr<Staging> staging;

    struct Mem {
        Impl* owner = nullptr;
        cl_mem mem = nullptr;
        size_t bytes = 0;
        Mem() = default;
        Mem(Impl* o, cl_mem m, size_t b) : owner(o), mem(m), bytes(b) {}
        Mem(const Mem&) = delete;
        Mem& operator=(const Mem&) = delete;
        Mem(Mem&& other) noexcept : owner(other.owner), mem(other.mem), bytes(other.bytes) {
            other.owner = nullptr; other.mem = nullptr; other.bytes = 0;
        }
        Mem& operator=(Mem&&) = delete;
        ~Mem() { if (mem && owner) owner->release(mem, bytes); }
    };

    void check(cl_int e, const std::string& what) const {
        if (e != CL_SUCCESS) throw std::runtime_error("OpenCL " + what + " failed: " + detail::ErrorName(e));
    }
    void release(cl_mem m, size_t n) noexcept {
        if (api && api->clReleaseMemObject) api->clReleaseMemObject(m);
        if (buffers_live) --buffers_live;
        bytes_live = n <= bytes_live ? bytes_live - n : 0;
    }
    void cleanup() noexcept {
        if (api) {
            if (color_kernel) api->clReleaseKernel(color_kernel);
            if (wave_kernel) api->clReleaseKernel(wave_kernel);
            if (program) api->clReleaseProgram(program);
            if (queue) api->clReleaseCommandQueue(queue);
            if (context) api->clReleaseContext(context);
        }
        color_kernel = nullptr; wave_kernel = nullptr; program = nullptr; queue = nullptr; context = nullptr;
    }
    ~Impl() {
        if (api && queue && api->clFinish) api->clFinish(queue);
        cleanup();
    }
    void ensure_healthy() const {
        if (is_poisoned) throw std::runtime_error("OpenCL frontend is poisoned after read failure");
    }
    void budget(size_t n) const {
        if (!n || n > limit || n > size_t(std::numeric_limits<int>::max()))
            throw std::length_error("OpenCL buffer exceeds bounded device budget");
    }
    Mem make_buffer(cl_mem_flags flags, size_t n, const void* ptr, const char* what) {
        budget(n);
        cl_int e = CL_SUCCESS;
        cl_mem_flags use = ptr ? (flags | CL_MEM_COPY_HOST_PTR) : flags;
        cl_mem m = api->clCreateBuffer(context, use, n, const_cast<void*>(ptr), &e);
        if (e != CL_SUCCESS || !m) {
            if (m) api->clReleaseMemObject(m);
            throw std::runtime_error(std::string("OpenCL ") + what + " buffer allocation failed: " +
                                     detail::ErrorName(e));
        }
        ++buffers_live; ++buffers_created; bytes_live += n;
        peak_bytes = std::max(peak_bytes, bytes_live);
        return Mem(this, m, n);
    }
    // CL_MEM_COPY_HOST_PTR snapshots the source synchronously at creation. Only a
    // complete, aligned, padding-free plane can be passed as-is. Enabled on all
    // platforms to avoid redundant row-by-row host staging copies for tight inputs.
    template<class T>
    Mem upload(const T* src, size_t stride, size_t width, size_t pitch, size_t rows,
               AlignedVector<T>& staging, const char* what) {
        const auto count = mul(pitch, rows);
        const auto bytes = mul(count, sizeof(T));
        if (stride == width && width == pitch && reinterpret_cast<std::uintptr_t>(src) % 16 == 0) {
            auto buffer = make_buffer(CL_MEM_READ_ONLY, bytes, src, what);
#if defined(__APPLE__)
            ++direct_uploads;
            direct_upload_bytes += bytes;
#endif
            return buffer;
        }
        staging.resize(count);
        for (size_t y = 0; y < rows; ++y)
            std::copy_n(src + y * stride, width, staging.data() + y * pitch);
        return make_buffer(CL_MEM_READ_ONLY, bytes, staging.data(), what);
    }

    struct Output {
        AlignedVector<int16_t>& staging;
        int16_t* out;
        size_t stride, width, rows, pitch;
        bool private_plane = false;

        Output(Destination destination, AlignedVector<int16_t>& scratch, int16_t* data,
               size_t step, size_t w, size_t h, size_t gpu_pitch)
            : staging(scratch), out(data), stride(step), width(w), rows(h), pitch(gpu_pitch) {
            // A failed session drops these freshly allocated planes without
            // publishing them. Never copy unwritten GPU row padding into a Plane.
            // Caller buffers still stage so read failures never partially publish.
            private_plane = destination == Destination::PendingSession && stride == width &&
                            width == pitch && reinterpret_cast<std::uintptr_t>(out) % 16 == 0;
            if (!private_plane) staging.resize(mul(pitch, rows));
        }
        int16_t* data() const { return private_plane ? out : staging.data(); }
        void publish() const {
            if (private_plane) return;
            for (size_t y = 0; y < rows; ++y)
                std::copy_n(staging.data() + y * pitch, width, out + y * stride);
        }
    };

    void arg(cl_kernel k, cl_uint i, size_t n, const void* v) { check(api->clSetKernelArg(k, i, n, v), "kernel argument"); }
    void run(cl_kernel k, size_t x, size_t y) {
        const size_t global[2] = {x, y};
        check(api->clEnqueueNDRangeKernel(queue, k, 2, nullptr, global, nullptr, 0, nullptr, nullptr),
              "enqueue kernel");
        ++dispatches;
    }
#if defined(__APPLE__)
    // The Apple OpenCL blocking buffer read retained a Metal copy pipeline
    // per queue on M2 Pro. A read-only map avoids that copy path. Keep the
    // caller's storage untouched until all maps have been released.
    cl_int read_mapped(cl_mem m, size_t n, void* staging_dst, bool final) {
        cl_int status = CL_SUCCESS;
        void* ptr = api->clEnqueueMapBuffer(queue, m, CL_TRUE, CL_MAP_READ, 0, n,
                                            0, nullptr, nullptr, &status);
        if (status != CL_SUCCESS) return status;
        if (!ptr) return CL_MAP_FAILURE;
        // On an early exit or a rejected unmap enqueue, make one cleanup
        // attempt while the buffer and its in-order queue are still alive.
        auto cleanup_map = [this, m](void* address) noexcept {
            if (api->clEnqueueUnmapMemObject(queue, m, address, 0, nullptr, nullptr) == CL_SUCCESS)
                api->clFinish(queue);
        };
        std::unique_ptr<void, decltype(cleanup_map)> mapping(ptr, cleanup_map);
        std::memcpy(staging_dst, mapping.get(), n);
        if (final && fail_final_unmap) {
            fail_final_unmap = false;
            ++injected_failures;
            return CL_OUT_OF_RESOURCES;
        }
        status = api->clEnqueueUnmapMemObject(queue, m, mapping.get(), 0, nullptr, nullptr);
        if (status != CL_SUCCESS) return status;
        mapping.release(); // The queue now owns the unmap. Never enqueue it twice.
        return api->clFinish(queue);
    }
#endif
    void read(const Mem& buffer, const Output& output, bool final) {
        const auto m = buffer.mem;
        const auto n = buffer.bytes;
        if (n != mul(mul(output.pitch, output.rows), sizeof(int16_t)))
            throw std::logic_error("OpenCL output buffer size mismatch");
        auto* p = output.data();
        cl_int e;
        if (final && fail_final_read) {
            fail_final_read = false;
            ++injected_failures;
            // Emulate an unsuccessful enqueue, without submitting this read.
            e = CL_OUT_OF_RESOURCES;
        } else {
#if defined(__APPLE__)
            e = read_mapped(m, n, p, final);
#else
            e = api->clEnqueueReadBuffer(queue, m, CL_TRUE, 0, n, p, 0, nullptr, nullptr);
#endif
        }
        if (e != CL_SUCCESS) {
            // Preserve staging and refuse reuse after a real read failure.
            is_poisoned = true;
            throw std::runtime_error("OpenCL read buffer failed: " + detail::ErrorName(e));
        }
        ++successful_reads;
#if defined(__APPLE__)
        if (output.private_plane) {
            ++private_reads;
            private_read_bytes += n;
        }
#endif
    }

    explicit Impl(DevicePolicy policy) {
        std::string error;
        cl_platform_id platform = nullptr;
        if (!FindDevice(policy, &info, &platform, &device, &error))
            throw std::runtime_error("OpenCL unavailable: " + error);
        api = detail::LoadApi(&error);
        if (!api) throw std::runtime_error("OpenCL unavailable: " + error);
        try {
            cl_ulong max_alloc = 0, global = 0;
            check(api->clGetDeviceInfo(device, CL_DEVICE_MAX_MEM_ALLOC_SIZE, sizeof(max_alloc), &max_alloc, nullptr),
                  "max allocation query");
            check(api->clGetDeviceInfo(device, CL_DEVICE_GLOBAL_MEM_SIZE, sizeof(global), &global, nullptr),
                  "global memory query");
            limit = static_cast<size_t>(std::min<cl_ulong>(std::min(max_alloc, global / 4), kHostLimit));
            if (!limit) throw std::runtime_error("OpenCL device has no usable memory budget");
            cl_int e = CL_SUCCESS;
            context = api->clCreateContext(nullptr, 1, &device, nullptr, nullptr, &e);
            check(e, "context creation");
            if (!context) throw std::runtime_error("OpenCL context creation returned no context");
            if (api->clCreateCommandQueue) {
                queue = api->clCreateCommandQueue(context, device, 0, &e);
            } else {
                const cl_queue_properties properties = 0;
                queue = api->clCreateCommandQueueWithProperties(context, device, &properties, &e);
            }
            check(e, "command-queue creation");
            if (!queue) throw std::runtime_error("OpenCL command-queue creation returned no queue");
            const char* source = kSource;
            program = api->clCreateProgramWithSource(context, 1, &source, nullptr, &e);
            check(e, "program creation");
            if (!program) throw std::runtime_error("OpenCL program creation returned no program");
            e = api->clBuildProgram(program, 1, &device, kBuildOptions, nullptr, nullptr);
            size_t log_size = 0;
            if (api->clGetProgramBuildInfo(program, device, CL_PROGRAM_BUILD_LOG, 0, nullptr, &log_size) == CL_SUCCESS &&
                log_size > 1) {
                std::string log(log_size, '\0');
                if (api->clGetProgramBuildInfo(program, device, CL_PROGRAM_BUILD_LOG, log_size, &log[0], nullptr) == CL_SUCCESS) {
                    build_log = Trim(log.substr(0, log.find('\0')));
                }
            }
            check(e, "kernel build");
            color_kernel = api->clCreateKernel(program, "color", &e);
            check(e, "color kernel creation");
            if (!color_kernel) throw std::runtime_error("OpenCL color kernel creation returned no kernel");
            wave_kernel = api->clCreateKernel(program, "wave", &e);
            check(e, "wave kernel creation");
            if (!wave_kernel) throw std::runtime_error("OpenCL wave kernel creation returned no kernel");
            std::ostringstream fp;
            fp << "opencl kernels fnv1a64 " << std::hex << Fnv1a64(kSource, std::strlen(kSource)) << std::dec
               << " source_bytes=" << std::strlen(kSource)
               << " device=\"" << info.device_name << "\" type=" << info.device_type
               << " driver=\"" << info.driver_version << "\" options=\"" << kBuildOptions << "\"";
            fingerprint = fp.str();
        } catch (...) { cleanup(); throw; }
    }
};

OpenCLFrontend::OpenCLFrontend(DevicePolicy policy) : impl_(new Impl(policy)) {}
OpenCLFrontend::~OpenCLFrontend() = default;
const DeviceInfo& OpenCLFrontend::info() const noexcept { return impl_->info; }
std::string OpenCLFrontend::KernelFingerprint() const { return impl_->fingerprint; }
std::string OpenCLFrontend::BuildLog() const { return impl_->build_log; }
ResourceCounters OpenCLFrontend::resources() const noexcept {
    ResourceCounters r;
    r.buffers_live = impl_->buffers_live;
    r.buffers_created = impl_->buffers_created;
    r.bytes_live = impl_->bytes_live;
    r.peak_bytes = impl_->peak_bytes;
    r.dispatches = impl_->dispatches;
    r.reads = impl_->successful_reads;
#if defined(__APPLE__)
    r.direct_uploads = impl_->direct_uploads;
    r.direct_upload_bytes = impl_->direct_upload_bytes;
    r.private_reads = impl_->private_reads;
    r.private_read_bytes = impl_->private_read_bytes;
#endif
    return r;
}
uint64_t OpenCLFrontend::dispatch_count() const noexcept { return impl_->dispatches; }
void OpenCLFrontend::fail_next_final_read_for_testing() {
    impl_->ensure_healthy();
    impl_->fail_final_read = true;
}
#if defined(__APPLE__)
void OpenCLFrontend::fail_next_final_unmap_for_testing() {
    impl_->ensure_healthy();
    impl_->fail_final_unmap = true;
}
#endif
uint64_t OpenCLFrontend::successful_read_count() const noexcept { return impl_->successful_reads; }
uint64_t OpenCLFrontend::injected_failure_count() const noexcept { return impl_->injected_failures; }
bool OpenCLFrontend::poisoned() const noexcept { return impl_->is_poisoned; }

void OpenCLFrontend::ConvertBgra(const uint8_t* data, size_t bytes, int w, int h, size_t stride,
                                 int16_t* y, int ys, int16_t* cr, int16_t* cb, int cs) {
    convert(Destination::Caller, data, bytes, w, h, stride, y, ys, cr, cb, cs);
}
void OpenCLFrontend::convert(Destination dest, const uint8_t* data, size_t bytes, int w, int h,
                             size_t stride, int16_t* y, int ys, int16_t* cr, int16_t* cb, int cs) {
    impl_->ensure_healthy();
    if (!data || !y || !cr || !cb || w < 2 || (w & 1) || h < 1 || ys < w || cs < w / 2)
        throw std::invalid_argument("invalid color geometry, pointers or strides");
    size_t input = extent(stride, size_t(h), mul(size_t(w), 4));
    if (input > bytes) throw std::invalid_argument("invalid source extent");
    if (input > size_t(std::numeric_limits<std::ptrdiff_t>::max()) ||
        input > size_t(std::numeric_limits<int>::max()) ||
        stride > size_t(std::numeric_limits<int>::max()))
        throw std::length_error("invalid source extent");
    plane_extent(size_t(ys), size_t(h), size_t(w));
    plane_extent(size_t(cs), size_t(h), size_t(w / 2));
    size_t is = padded(mul(size_t(w), 4), 16), yst = padded(size_t(w), 8), cst = padded(size_t(w / 2), 8);
    size_t ibytes = mul(is, size_t(h)), ybytes = mul(mul(yst, size_t(h)), sizeof(int16_t));
    size_t cbytes = mul(mul(cst, size_t(h)), sizeof(int16_t));
    impl_->budget(ibytes); impl_->budget(ybytes); impl_->budget(cbytes);
    if (ibytes > kHostLimit - ybytes || cbytes > (kHostLimit - ibytes - ybytes) / 2)
        throw std::length_error("total memory budget exceeded");
    if (!impl_->staging) impl_->staging.reset(new Staging);
    auto& temp = *impl_->staging;
    Impl::Output vy(dest, temp.first, y, ys, w, h, yst);
    Impl::Output vr(dest, temp.second, cr, cs, w / 2, h, cst);
    Impl::Output vb(dest, temp.third, cb, cs, w / 2, h, cst);
    Impl::Mem a = impl_->upload(data, stride, size_t(w) * 4, is, h, temp.bytes, "convert input");
    Impl::Mem b = impl_->make_buffer(CL_MEM_READ_WRITE, ybytes, nullptr, "convert Y");
    Impl::Mem c = impl_->make_buffer(CL_MEM_READ_WRITE, cbytes, nullptr, "convert Cr");
    Impl::Mem d = impl_->make_buffer(CL_MEM_READ_WRITE, cbytes, nullptr, "convert Cb");
    int st = int(is), ypitch = int(yst), cpitch = int(cst);
    cl_kernel k = impl_->color_kernel;
    impl_->arg(k, 0, sizeof(a.mem), &a.mem);
    impl_->arg(k, 1, sizeof(b.mem), &b.mem);
    impl_->arg(k, 2, sizeof(c.mem), &c.mem);
    impl_->arg(k, 3, sizeof(d.mem), &d.mem);
    impl_->arg(k, 4, sizeof(w), &w);
    impl_->arg(k, 5, sizeof(h), &h);
    impl_->arg(k, 6, sizeof(st), &st);
    impl_->arg(k, 7, sizeof(ypitch), &ypitch);
    impl_->arg(k, 8, sizeof(cpitch), &cpitch);
    impl_->run(k, size_t(w), size_t(h));
    impl_->read(b, vy, false);
    impl_->read(c, vr, false);
    impl_->read(d, vb, true);
    vy.publish();
    vr.publish();
    vb.publish();
}
void OpenCLFrontend::ForwardHorizontal26(const int16_t* src, int w, int h, int ss, int16_t* low,
                                         int ls, int16_t* high, int hs, int prescale) {
    horizontal(Destination::Caller, src, w, h, ss, low, ls, high, hs, prescale);
}
void OpenCLFrontend::horizontal(Destination dest, const int16_t* src, int w, int h, int ss,
                                int16_t* low, int ls, int16_t* high, int hs, int prescale) {
    impl_->ensure_healthy();
    if (prescale != 0 && prescale != 2)
        throw std::invalid_argument("OpenCL horizontal prescale must be 0 or 2");
    if (!src || !low || !high || w < 6 || (w & 1) || h < 1 || ss < w || ls < w / 2 || hs < w / 2)
        throw std::invalid_argument("invalid horizontal geometry, pointers or strides");
    plane_extent(size_t(ss), size_t(h), size_t(w));
    plane_extent(size_t(ls), size_t(h), size_t(w / 2));
    plane_extent(size_t(hs), size_t(h), size_t(w / 2));
    size_t ip = padded(size_t(w), 8), op = padded(size_t(w / 2), 8);
    size_t inbytes = mul(mul(ip, size_t(h)), sizeof(int16_t));
    size_t outbytes = mul(mul(op, size_t(h)), sizeof(int16_t));
    impl_->budget(inbytes); impl_->budget(outbytes);
    if (outbytes > (kHostLimit - inbytes) / 2) throw std::length_error("total memory budget exceeded");
    if (!impl_->staging) impl_->staging.reset(new Staging);
    auto& temp = *impl_->staging;
    Impl::Output l(dest, temp.second, low, ls, w / 2, h, op);
    Impl::Output r(dest, temp.third, high, hs, w / 2, h, op);
    Impl::Mem a = impl_->upload(src, ss, w, ip, h, temp.first, "horizontal input");
    Impl::Mem b = impl_->make_buffer(CL_MEM_READ_WRITE, outbytes, nullptr, "horizontal low");
    Impl::Mem c = impl_->make_buffer(CL_MEM_READ_WRITE, outbytes, nullptr, "horizontal high");
    int vertical = 0, istride = int(ip), ostride = int(op);
    cl_kernel k = impl_->wave_kernel;
    impl_->arg(k, 0, sizeof(a.mem), &a.mem);
    impl_->arg(k, 1, sizeof(b.mem), &b.mem);
    impl_->arg(k, 2, sizeof(c.mem), &c.mem);
    impl_->arg(k, 3, sizeof(w), &w);
    impl_->arg(k, 4, sizeof(h), &h);
    impl_->arg(k, 5, sizeof(vertical), &vertical);
    impl_->arg(k, 6, sizeof(istride), &istride);
    impl_->arg(k, 7, sizeof(ostride), &ostride);
    impl_->arg(k, 8, sizeof(prescale), &prescale);
    impl_->run(k, size_t(w / 2), size_t(h));
    impl_->read(b, l, false);
    impl_->read(c, r, true);
    l.publish();
    r.publish();
}
void OpenCLFrontend::ForwardVertical26(const int16_t* src, int w, int h, int ss, int16_t* low,
                                       int ls, int16_t* high, int hs) {
    vertical(Destination::Caller, src, w, h, ss, low, ls, high, hs);
}
void OpenCLFrontend::vertical(Destination dest, const int16_t* src, int w, int h, int ss,
                              int16_t* low, int ls, int16_t* high, int hs) {
    impl_->ensure_healthy();
    if (!src || !low || !high || w < 1 || h < 6 || (h & 1) || ss < w || ls < w || hs < w)
        throw std::invalid_argument("invalid vertical geometry, pointers or strides");
    plane_extent(size_t(ss), size_t(h), size_t(w));
    plane_extent(size_t(ls), size_t(h / 2), size_t(w));
    plane_extent(size_t(hs), size_t(h / 2), size_t(w));
    size_t pitch = padded(size_t(w), 8);
    size_t inbytes = mul(mul(pitch, size_t(h)), sizeof(int16_t)), outbytes = inbytes / 2;
    impl_->budget(inbytes); impl_->budget(outbytes);
    if (outbytes > (kHostLimit - inbytes) / 2) throw std::length_error("total memory budget exceeded");
    if (!impl_->staging) impl_->staging.reset(new Staging);
    auto& temp = *impl_->staging;
    Impl::Output l(dest, temp.second, low, ls, w, h / 2, pitch);
    Impl::Output r(dest, temp.third, high, hs, w, h / 2, pitch);
    Impl::Mem a = impl_->upload(src, ss, w, pitch, h, temp.first, "vertical input");
    Impl::Mem b = impl_->make_buffer(CL_MEM_READ_WRITE, outbytes, nullptr, "vertical low");
    Impl::Mem c = impl_->make_buffer(CL_MEM_READ_WRITE, outbytes, nullptr, "vertical high");
    int vertical = 1, istride = int(pitch), ostride = int(pitch), prescale = 0;
    cl_kernel k = impl_->wave_kernel;
    impl_->arg(k, 0, sizeof(a.mem), &a.mem);
    impl_->arg(k, 1, sizeof(b.mem), &b.mem);
    impl_->arg(k, 2, sizeof(c.mem), &c.mem);
    impl_->arg(k, 3, sizeof(w), &w);
    impl_->arg(k, 4, sizeof(h), &h);
    impl_->arg(k, 5, sizeof(vertical), &vertical);
    impl_->arg(k, 6, sizeof(istride), &istride);
    impl_->arg(k, 7, sizeof(ostride), &ostride);
    impl_->arg(k, 8, sizeof(prescale), &prescale);
    impl_->run(k, size_t(w), size_t(h / 2));
    impl_->read(b, l, false);
    impl_->read(c, r, true);
    l.publish();
    r.publish();
}

namespace {
standalone::FilmScan3Geometry checked_geometry(standalone::FilmScan3Geometry g) {
    standalone::ValidateFilmScan3Geometry(g);
    if (g.width > standalone::kMaxDimension || g.height > standalone::kMaxDimension)
        throw std::invalid_argument("OpenCL geometry exceeds host plane dimensions");
    return g;
}
}

FilmScanFrontend::FilmScanFrontend(standalone::FilmScan3Geometry geometry, DevicePolicy policy)
    : geometry_(checked_geometry(geometry)), stages_(policy) {}

standalone::Planes FilmScanFrontend::Convert(const uint8_t* input, size_t bytes, int w, int h,
                                            size_t stride) {
    if (w != geometry_.width || h != geometry_.height)
        throw std::invalid_argument("OpenCL BGRA geometry differs from session");
    standalone::detail::ValidateFilmScan3Input(input, bytes, w, h, stride);
    using standalone::Plane;
    standalone::Planes color{Plane(w, h), Plane(w / 2, h), Plane(w / 2, h)};
    stages_.convert(OpenCLFrontend::Destination::PendingSession, input, bytes, w, h, stride,
                    color[0].pixels.data(), color[0].stride, color[1].pixels.data(),
                    color[2].pixels.data(), color[1].stride);
    return color;
}

standalone::WaveletLevel FilmScanFrontend::Forward(const standalone::Plane& input, int prescale) {
    standalone::detail::ValidateWaveletInput(input, prescale);
    using standalone::Plane;
    const int w = input.width / 2, h = input.height / 2;
    Plane low(w, input.height), high(w, input.height);
    constexpr auto dest = OpenCLFrontend::Destination::PendingSession;
    stages_.horizontal(dest, input.pixels.data(), input.width, input.height, input.stride,
                       low.pixels.data(), low.stride, high.pixels.data(), high.stride, prescale);
    standalone::WaveletLevel level{{Plane(w, h), Plane(w, h), Plane(w, h), Plane(w, h)}};
    auto& bands = level.bands;
    stages_.vertical(dest, low.pixels.data(), w, input.height, low.stride,
                     bands[0].pixels.data(), bands[0].stride, bands[2].pixels.data(), bands[2].stride);
    stages_.vertical(dest, high.pixels.data(), w, input.height, high.stride,
                     bands[1].pixels.data(), bands[1].stride, bands[3].pixels.data(), bands[3].stride);
    return level;
}

standalone::detail::FrontendFrame FilmScanFrontend::TransformPlanes(
    const standalone::Planes& planes, bool audit) {
    standalone::ValidateFilmScan3Planes(planes, geometry_);
    return standalone::detail::WaveletPyramid(*this, planes, audit);
}
}}
