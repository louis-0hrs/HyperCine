// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// SDK-free OpenCL compute frontend for the HyperCine P1 slice (issue #421).
//
// Scope of this slice, and nothing more: headless platform/device discovery,
// the frozen BGRA8 -> CG709 Y/Cr/Cb p10 conversion, and the 2-6 forward
// horizontal/vertical wavelet stages. Quantization, entropy, framing, the shared
// three-level session, the six quality profiles and external decoder
// qualification are explicitly NOT part of this change.
//
// Contract:
//   * the kernels reproduce src/cpu/filmscan3_frontend.cpp and
//     src/cpu/wavelet_cpu.cpp bit for bit: integer only, no floating point,
//     no nearest rounding, no tolerance;
//   * inputs are int16_t planes with an explicit element stride. Padding
//     elements are neither read nor written; outputs are written only for the
//     active width/height, so a caller's guard zones stay untouched;
//   * every OpenCL call is checked and every failure becomes
//     std::runtime_error naming the stage and the actual CL error code. There
//     is no CPU fallback in this class: a missing device or a failed dispatch
//     is an explicit error;
//   * buffers are bounded by hypercine::standalone::kMaxPlaneElements and by
//     the device's CL_DEVICE_MAX_MEM_ALLOC_SIZE before any allocation;
//   * no OpenCL handle outlives the object; context, queue, program and
//     kernels are released in reverse creation order, buffers per call.

#include "hypercine/opencl_frontend.h"
#include "hypercine/standalone.h"

#include "opencl_api.h"

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <limits>
#include <memory>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#if defined(_WIN32)
#include <windows.h>
#else
#include <dlfcn.h>
#endif

namespace hypercine {
namespace opencl {
namespace {

using namespace detail;

// ---------------------------------------------------------------------------
// Runtime loader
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

template <class Fn>
void Bind(void* handle, Fn& slot, const char* name) {
    slot = reinterpret_cast<Fn>(LookupSymbol(handle, name));
}

struct LoadState {
    Api api;
    bool ok = false;
    std::string error;
};

const LoadState& Runtime() {
    static const LoadState state = [] {
        LoadState s;
        std::string tried;
        for (const char* name : LoaderNames()) {
            void* handle = OpenLibrary(name);
            if (handle) {
                s.api.handle = handle;
                tried += std::string("loaded ") + name;
                break;
            }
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
        Bind(a.handle, a.clGetKernelWorkGroupInfo, "clGetKernelWorkGroupInfo");
        Bind(a.handle, a.clEnqueueNDRangeKernel, "clEnqueueNDRangeKernel");
        Bind(a.handle, a.clEnqueueReadBuffer, "clEnqueueReadBuffer");
        Bind(a.handle, a.clEnqueueWriteBuffer, "clEnqueueWriteBuffer");
        if (!a.clGetPlatformIDs || !a.clGetPlatformInfo || !a.clGetDeviceIDs || !a.clGetDeviceInfo ||
            !a.clCreateContext || !a.clReleaseContext || !a.clCreateBuffer ||
            !a.clReleaseMemObject || !a.clCreateProgramWithSource || !a.clBuildProgram ||
            !a.clGetProgramBuildInfo || !a.clReleaseProgram || !a.clCreateKernel ||
            !a.clReleaseKernel || !a.clSetKernelArg || !a.clEnqueueNDRangeKernel ||
            !a.clEnqueueReadBuffer || !a.clEnqueueWriteBuffer || !a.clFinish ||
            !a.clReleaseCommandQueue) {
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
    auto add = [&name](const char* part) {
        if (!name.empty()) name += "|";
        name += part;
    };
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

// Fills `info` and optionally the handles. Returns false with a precise reason.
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
        for (cl_device_type type : order) {
            cl_uint count = 0;
            status = api->clGetDeviceIDs(platforms[p], type, 0, nullptr, &count);
            if (status == CL_DEVICE_NOT_FOUND) continue;
            if (status != CL_SUCCESS) {
                *error = "clGetDeviceIDs(" + DeviceTypeName(type) + ") failed on platform '" +
                         platform_name + "': " + ErrorName(status);
                return false;
            }
            if (count == 0) continue;
            std::vector<cl_device_id> devices(count);
            status = api->clGetDeviceIDs(platforms[p], type, count, devices.data(), nullptr);
            if (status != CL_SUCCESS) {
                *error = "clGetDeviceIDs(" + DeviceTypeName(type) + ", enumerate) failed on platform '" +
                         platform_name + "': " + ErrorName(status);
                return false;
            }
            for (cl_uint d = 0; d < count; ++d) {
                cl_bool available = CL_TRUE;
                cl_bool compiler = CL_TRUE;
                if (!DeviceValue(*api, devices[d], CL_DEVICE_AVAILABLE, &available) ||
                    !DeviceValue(*api, devices[d], CL_DEVICE_COMPILER_AVAILABLE, &compiler)) {
                    seen << (seen.tellp() > 0 ? "; " : "") << "device " << d
                         << " does not report availability";
                    continue;
                }
                if (available != CL_TRUE) {
                    seen << (seen.tellp() > 0 ? "; " : "") << "device " << d << " is unavailable";
                    continue;
                }
                if (compiler != CL_TRUE) {
                    seen << (seen.tellp() > 0 ? "; " : "") << "device " << d
                         << " has no online compiler";
                    continue;
                }
                DeviceInfo found;
                found.available = true;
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
                cl_device_type actual_type = 0;
                DeviceValue(*api, devices[d], CL_DEVICE_TYPE_INFO, &actual_type);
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

// ---------------------------------------------------------------------------
// Checked sizes
// ---------------------------------------------------------------------------

// Elements for a bounded int16 plane. Raises before any allocation instead of
// overflowing a size_t multiplication.
std::size_t CheckedElements(int stride, int rows, const char* what) {
    if (stride <= 0 || rows <= 0) {
        throw std::invalid_argument(std::string(what) + ": stride and rows must be positive");
    }
    const std::size_t s = static_cast<std::size_t>(stride);
    const std::size_t r = static_cast<std::size_t>(rows);
    if (s > hypercine::standalone::kMaxPlaneElements / r) {
        throw std::length_error(std::string(what) + ": " + std::to_string(stride) + "x" +
                                std::to_string(rows) +
                                " exceeds this build's bounded plane budget");
    }
    return s * r;
}

std::size_t CheckedBytes(int stride, int rows, const char* what) {
    return CheckedElements(stride, rows, what) * sizeof(int16_t);
}

void CheckDeviceAlloc(std::size_t bytes, std::size_t max_alloc, const char* what) {
    if (max_alloc != 0 && bytes > max_alloc) {
        throw std::length_error(std::string(what) + ": " + std::to_string(bytes) +
                                " bytes exceeds the device CL_DEVICE_MAX_MEM_ALLOC_SIZE " +
                                std::to_string(max_alloc));
    }
}

void ValidateColorArgs(const uint8_t* data, std::size_t bytes, int width, int height,
                       std::size_t stride) {
    if (!data) throw std::invalid_argument("BGRA input is null");
    if (width <= 0 || height <= 0 || (width & 1) != 0) {
        throw std::invalid_argument(
            "BGRA input requires a positive even width and a positive height");
    }
    const std::size_t active = static_cast<std::size_t>(width) * 4;
    if (stride < active) {
        throw std::invalid_argument("BGRA row stride is smaller than width*4 bytes");
    }
    const std::size_t needed = static_cast<std::size_t>(height - 1) * stride + active;
    if (bytes < needed) {
        throw std::invalid_argument(
            "BGRA buffer is smaller than the declared rows and stride require");
    }
    CheckedElements(width, height, "BGRA Y output");
    CheckedElements(width / 2, height, "BGRA chroma output");
}

void ValidatePlaneArgs(const int16_t* src, int width, int height, int stride,
                       const char* label) {
    if (!src) throw std::invalid_argument(std::string(label) + " input is null");
    if (width < 6 || (width & 1) != 0 || height <= 0) {
        throw std::invalid_argument(
            std::string(label) + " input requires an even width >= 6 and a positive height");
    }
    if (stride < width) {
        throw std::invalid_argument(std::string(label) + " input stride is smaller than width");
    }
}

void ValidateVerticalArgs(const int16_t* src, int width, int height, int stride) {
    if (!src) throw std::invalid_argument("vertical-wavelet input is null");
    if (height < 6 || (height & 1) != 0 || width <= 0) {
        throw std::invalid_argument(
            "vertical-wavelet input requires an even height >= 6 and a positive width");
    }
    if (stride < width) {
        throw std::invalid_argument("vertical-wavelet input stride is smaller than width");
    }
}

// Copies only active elements into the caller buffer; padding stays untouched.
void CopyActive(const std::vector<int16_t>& src, int src_stride,
                int16_t* dst, int dst_stride, int width, int height) {
    for (int y = 0; y < height; ++y) {
        std::memcpy(dst + static_cast<std::size_t>(y) * dst_stride,
                    src.data() + static_cast<std::size_t>(y) * src_stride,
                    sizeof(int16_t) * static_cast<std::size_t>(width));
    }
}

std::uint64_t Fnv1a64(const void* data, std::size_t bytes) {
    const auto* p = static_cast<const unsigned char*>(data);
    std::uint64_t hash = 1469598103934665603ull;
    for (std::size_t i = 0; i < bytes; ++i) {
        hash ^= p[i];
        hash *= 1099511628211ull;
    }
    return hash;
}

const char* kBuildOptions = "-cl-std=CL1.2";

// ---------------------------------------------------------------------------
// Kernel source
//
// Integer arithmetic only. Floor division is spelled out because C division
// truncates toward zero while the reference uses a floor; 16-bit wrap is spelled
// as an explicit unsigned mask for the same reason. No sampler, no barrier, no
// floating point, no depends_on requirement: 2D ranges index independent
// elements.
// ---------------------------------------------------------------------------

const char* kKernelSource = R"CLC(
static inline int hc_floor_div(int v, int d) {
    return v >= 0 ? v / d : -((-v + d - 1) / d);
}
static inline int hc_sat(int v) {
    return v > 32767 ? 32767 : (v < -32768 ? -32768 : v);
}
static inline int hc_chan(int r, int g, int b, int cr, int cg, int cb, int offset) {
    int v = hc_floor_div((r << 7) * cr, 65536);
    v = hc_sat(v + hc_floor_div((g << 7) * cg, 65536));
    v = hc_sat(v + hc_floor_div((b << 7) * cb, 65536));
    unsigned w = ((unsigned)(unsigned short)v * 4u) & 0xFFFFu;
    v = (w <= 32767u) ? (int)w : (int)w - 65536;
    v = hc_sat(v + offset);
    v = hc_sat(v + 16383);
    unsigned u = ((unsigned)(unsigned short)v) & 0xFFFFu;
    unsigned n = (u < 16383u) ? 0u : (u - 16383u);
    return (int)((n * 4u) >> 6);
}

__kernel void hc_convert_bgra(__global const uchar* in, int width, int height, int in_stride,
                              __global short* y, int y_stride,
                              __global short* cr, __global short* cb, int c_stride) {
    const int x = get_global_id(0);
    const int row = get_global_id(1);
    if (x >= width || row >= height) return;
    const int src_row = height - 1 - row;
    const __global uchar* p = in + (long)src_row * in_stride + (long)x * 4;
    const int b = p[0], g = p[1], r = p[2];
    y[(long)row * y_stride + x] = (short)hc_chan(r, g, b, 1499, 5029, 507, 1024);
    if ((x & 1) == 0) {
        cr[(long)row * c_stride + (x >> 1)] = (short)hc_chan(r, g, b, 3596, -3268, -327, 8192);
        cb[(long)row * c_stride + (x >> 1)] = (short)hc_chan(r, g, b, -827, -2768, 3596, 8192);
    }
}

__kernel void hc_forward_h26(__global const short* in, int width, int height, int in_stride,
                             __global short* low, int low_stride,
                             __global short* high, int high_stride) {
    const int c = get_global_id(0);
    const int row = get_global_id(1);
    const int half_w = width >> 1;
    if (c >= half_w || row >= height) return;
    const __global short* r = in + (long)row * in_stride;
    const int x = c * 2;
    low[(long)row * low_stride + c] = (short)hc_sat((int)r[x] + (int)r[x + 1]);
    int v;
    if (c == 0) {
        int s = 5 * (int)r[0] - 11 * (int)r[1] + 4 * (int)r[2] + 4 * (int)r[3]
              - (int)r[4] - (int)r[5];
        v = hc_sat(hc_floor_div(s + 4, 8));
    } else if (c < half_w - 1) {
        int s = -(int)r[x - 2] - (int)r[x - 1] + (int)r[x + 2] + (int)r[x + 3];
        s = hc_floor_div(s + 4, 8) + (int)r[x] - (int)r[x + 1];
        v = hc_sat(s);
    } else {
        int s = 11 * (int)r[x] - 5 * (int)r[x + 1] - 4 * (int)r[x - 1] - 4 * (int)r[x - 2]
              + (int)r[x - 3] + (int)r[x - 4];
        v = hc_sat(hc_floor_div(s + 4, 8));
    }
    high[(long)row * high_stride + c] = (short)v;
}

__kernel void hc_forward_v26(__global const short* in, int width, int height, int in_stride,
                             __global short* low, int low_stride,
                             __global short* high, int high_stride) {
    const int x = get_global_id(0);
    const int row = get_global_id(1);
    const int half_h = height >> 1;
    if (x >= width || row >= half_h) return;
    const int y = row * 2;
    const __global short* r0 = in + (long)y * in_stride + x;
    const __global short* r1 = in + (long)(y + 1) * in_stride + x;
    low[(long)row * low_stride + x] = (short)hc_sat((int)r0[0] + (int)r1[0]);
    int v;
    if (row == 0) {
        const __global short* p = in + x;
        int s = 5 * (int)p[0] - 11 * (int)p[in_stride] + 4 * (int)p[2 * in_stride]
              + 4 * (int)p[3 * in_stride] - (int)p[4 * in_stride] - (int)p[5 * in_stride];
        v = hc_sat(hc_floor_div(s + 4, 8));
    } else if (row < half_h - 1) {
        int s = -(int)in[(long)(y - 2) * in_stride + x] - (int)in[(long)(y - 1) * in_stride + x]
              + (int)in[(long)(y + 2) * in_stride + x] + (int)in[(long)(y + 3) * in_stride + x];
        s = hc_floor_div(s + 4, 8) + (int)in[(long)y * in_stride + x]
            - (int)in[(long)(y + 1) * in_stride + x];
        v = hc_sat(s);
    } else {
        int s = 11 * (int)in[(long)y * in_stride + x]
              - 5 * (int)in[(long)(y + 1) * in_stride + x]
              - 4 * (int)in[(long)(y - 1) * in_stride + x]
              - 4 * (int)in[(long)(y - 2) * in_stride + x]
              + (int)in[(long)(y - 3) * in_stride + x]
              + (int)in[(long)(y - 4) * in_stride + x];
        v = hc_sat(hc_floor_div(s + 4, 8));
    }
    high[(long)row * high_stride + x] = (short)v;
}
)CLC";

} // namespace

std::string detail::ErrorName(cl_int status) {
    struct Entry { cl_int code; const char* name; };
    static const Entry table[] = {
        {0, "CL_SUCCESS"},
        {-1, "CL_DEVICE_NOT_FOUND"},
        {-2, "CL_DEVICE_NOT_AVAILABLE"},
        {-4, "CL_MEM_OBJECT_ALLOCATION_FAILURE"},
        {-5, "CL_OUT_OF_RESOURCES"},
        {-6, "CL_OUT_OF_HOST_MEMORY"},
        {-11, "CL_BUILD_PROGRAM_FAILURE"},
        {-30, "CL_INVALID_VALUE"},
        {-31, "CL_INVALID_DEVICE_TYPE"},
        {-33, "CL_INVALID_DEVICE"},
        {-34, "CL_INVALID_CONTEXT"},
        {-36, "CL_INVALID_COMMAND_QUEUE"},
        {-38, "CL_INVALID_MEM_OBJECT"},
        {-44, "CL_INVALID_PROGRAM"},
        {-46, "CL_INVALID_KERNEL_NAME"},
        {-48, "CL_INVALID_KERNEL"},
        {-49, "CL_INVALID_ARG_INDEX"},
        {-50, "CL_INVALID_ARG_VALUE"},
        {-51, "CL_INVALID_ARG_SIZE"},
        {-52, "CL_INVALID_KERNEL_ARGS"},
        {-53, "CL_INVALID_WORK_DIMENSION"},
        {-54, "CL_INVALID_WORK_GROUP_SIZE"},
        {-55, "CL_INVALID_WORK_ITEM_SIZE"},
        {-57, "CL_INVALID_GLOBAL_WORK_SIZE"},
        {-58, "CL_INVALID_PROPERTY"},
        {-61, "CL_INVALID_BUFFER_SIZE"},
        {-1001, "CL_PLATFORM_NOT_FOUND_KHR"},
    };
    for (const Entry& entry : table) {
        if (entry.code == status) {
            return std::string(entry.name) + " (" + std::to_string(status) + ")";
        }
    }
    return "CL error " + std::to_string(status);
}

const detail::Api* detail::LoadApi(std::string* error) {
    const LoadState& state = Runtime();
    if (!state.ok) {
        if (error) *error = state.error;
        return nullptr;
    }
    return &state.api;
}

DeviceInfo DiscoverDevice(DevicePolicy policy) {
    DeviceInfo info;
    std::string error;
    try {
        if (!FindDevice(policy, &info, nullptr, nullptr, &error)) {
            info.available = false;
            info.notes = error;
        }
    } catch (const std::exception& e) {
        info.available = false;
        info.notes = std::string("device discovery failed: ") + e.what();
    }
    return info;
}

bool IsAvailable() { return DiscoverDevice(DevicePolicy::PreferGpu).available; }

// ---------------------------------------------------------------------------
// Frontend
// ---------------------------------------------------------------------------

struct OpenClFrontend::Impl {
    const detail::Api* api = nullptr;
    cl_device_id device = nullptr;
    cl_context context = nullptr;
    cl_command_queue queue = nullptr;
    cl_program program = nullptr;
    cl_kernel convert_kernel = nullptr;
    cl_kernel horiz_kernel = nullptr;
    cl_kernel vert_kernel = nullptr;
    std::size_t max_alloc_bytes = 0;
    std::string build_log;
    std::string fingerprint;
    ResourceCounters counters;

    // One owned buffer. Release goes back through the owning Impl so the
    // resource counters cannot drift from the driver calls.
    struct Mem {
        Impl* owner = nullptr;
        cl_mem mem = nullptr;
        std::size_t bytes = 0;
        Mem() = default;
        Mem(Impl* o, cl_mem m, std::size_t b) : owner(o), mem(m), bytes(b) {}
        Mem(const Mem&) = delete;
        Mem& operator=(const Mem&) = delete;
        Mem(Mem&& other) noexcept : owner(other.owner), mem(other.mem), bytes(other.bytes) {
            other.owner = nullptr;
            other.mem = nullptr;
            other.bytes = 0;
        }
        Mem& operator=(Mem&&) = delete;
        ~Mem() {
            if (mem) owner->ReleaseBuffer(mem, bytes);
        }
    };

    void Check(cl_int status, const char* stage) const {
        if (status != CL_SUCCESS) {
            throw std::runtime_error(std::string("OpenCL ") + stage + " failed: " +
                                     detail::ErrorName(status));
        }
    }

    void ReleaseBuffer(cl_mem mem, std::size_t bytes) noexcept {
        if (api && api->clReleaseMemObject) api->clReleaseMemObject(mem);
        if (counters.buffers_live) --counters.buffers_live;
        counters.bytes_live = bytes <= counters.bytes_live ? counters.bytes_live - bytes : 0;
    }

    Mem MakeBuffer(cl_mem_flags flags, std::size_t bytes, void* host, const char* stage,
                   bool output) {
        if (output) {
            // Deterministic device-side padding: the buffer is created from a
            // zeroed host image. Only active elements are ever copied back, so
            // this is not observable, but it keeps a full-buffer read defined.
            std::vector<int16_t> zeros(bytes / sizeof(int16_t) + 1, 0);
            ClCheckAlloc(bytes, stage);
            cl_int status = CL_SUCCESS;
            cl_mem mem = api->clCreateBuffer(context, flags | CL_MEM_COPY_HOST_PTR, bytes,
                                             zeros.data(), &status);
            if (status != CL_SUCCESS || !mem) {
                throw std::runtime_error(std::string("OpenCL ") + stage +
                                         " buffer allocation failed: " +
                                         detail::ErrorName(status));
            }
            TrackAllocation(bytes);
            return Mem(this, mem, bytes);
        }
        ClCheckAlloc(bytes, stage);
        cl_int status = CL_SUCCESS;
        cl_mem mem = api->clCreateBuffer(context, flags, bytes, host, &status);
        if (status != CL_SUCCESS || !mem) {
            throw std::runtime_error(std::string("OpenCL ") + stage +
                                     " buffer allocation failed: " +
                                     detail::ErrorName(status));
        }
        TrackAllocation(bytes);
        return Mem(this, mem, bytes);
    }

    void ClCheckAlloc(std::size_t bytes, const char* stage) const {
        CheckDeviceAlloc(bytes, max_alloc_bytes, stage);
    }

    void TrackAllocation(std::size_t bytes) {
        ++counters.buffers_live;
        ++counters.buffers_created;
        counters.bytes_live += bytes;
        counters.peak_bytes = std::max(counters.peak_bytes, counters.bytes_live);
    }

    void SetMem(cl_kernel kernel, cl_uint index, cl_mem mem, const char* stage) {
        Check(api->clSetKernelArg(kernel, index, sizeof(cl_mem), &mem), stage);
    }

    void SetInt(cl_kernel kernel, cl_uint index, cl_int value, const char* stage) {
        Check(api->clSetKernelArg(kernel, index, sizeof(cl_int), &value), stage);
    }

    void Enqueue2D(cl_kernel kernel, std::size_t width, std::size_t height, const char* stage) {
        const std::size_t global[2] = {width, height};
        Check(api->clEnqueueNDRangeKernel(queue, kernel, 2, nullptr, global, nullptr, 0,
                                          nullptr, nullptr),
              stage);
        ++counters.dispatches;
    }

    void ReadBack(cl_mem mem, std::vector<int16_t>* destination, int stride, int rows,
                  const char* stage) {
        destination->assign(static_cast<std::size_t>(stride) * static_cast<std::size_t>(rows), 0);
        Check(api->clEnqueueReadBuffer(queue, mem, CL_TRUE, 0,
                                       destination->size() * sizeof(int16_t),
                                       destination->data(), 0, nullptr, nullptr),
              stage);
        ++counters.reads;
    }
};

OpenClFrontend::OpenClFrontend() : OpenClFrontend(DevicePolicy::PreferGpu) {}

OpenClFrontend::OpenClFrontend(DevicePolicy policy) {
    std::string error;
    cl_device_id device = nullptr;
    if (!FindDevice(policy, &info_, nullptr, &device, &error)) {
        info_.available = false;
        info_.notes = error;
        throw std::runtime_error("OpenCL unavailable: " + error);
    }
    auto impl = std::unique_ptr<Impl>(new Impl());
    impl->api = detail::LoadApi(&error);
    if (!impl->api) {
        throw std::runtime_error("OpenCL unavailable: " + error);
    }
    impl->device = device;
    impl->max_alloc_bytes = static_cast<std::size_t>(info_.max_alloc_bytes);

    cl_int status = CL_SUCCESS;
    impl->context = impl->api->clCreateContext(nullptr, 1, &device, nullptr, nullptr, &status);
    if (status != CL_SUCCESS || !impl->context) {
        throw std::runtime_error("OpenCL context creation failed: " + detail::ErrorName(status));
    }
    try {
        if (impl->api->clCreateCommandQueueWithProperties) {
            const cl_queue_properties properties = 0;
            impl->queue = impl->api->clCreateCommandQueueWithProperties(
                impl->context, device, &properties, &status);
        } else {
            impl->queue = impl->api->clCreateCommandQueue(impl->context, device, 0, &status);
        }
        if (status != CL_SUCCESS || !impl->queue) {
            throw std::runtime_error("OpenCL command-queue creation failed: " +
                                     detail::ErrorName(status));
        }

        const char* source = kKernelSource;
        const std::size_t length = std::strlen(source);
        impl->program = impl->api->clCreateProgramWithSource(impl->context, 1, &source, &length,
                                                             &status);
        if (status != CL_SUCCESS || !impl->program) {
            throw std::runtime_error("OpenCL program creation failed: " +
                                     detail::ErrorName(status));
        }
        status = impl->api->clBuildProgram(impl->program, 1, &device, kBuildOptions, nullptr,
                                           nullptr);
        std::size_t log_size = 0;
        if (impl->api->clGetProgramBuildInfo(impl->program, device, CL_PROGRAM_BUILD_LOG, 0,
                                              nullptr, &log_size) == CL_SUCCESS &&
            log_size > 1) {
            std::string log(log_size, '\0');
            if (impl->api->clGetProgramBuildInfo(impl->program, device, CL_PROGRAM_BUILD_LOG,
                                                  log_size, &log[0], nullptr) == CL_SUCCESS) {
                impl->build_log = Trim(log.substr(0, log.find('\0')));
            }
        }
        if (status != CL_SUCCESS) {
            throw std::runtime_error("OpenCL kernel build failed: " +
                                     detail::ErrorName(status) +
                                     (impl->build_log.empty() ? "" : "\n" + impl->build_log));
        }

        struct KernelSlot { const char* name; cl_kernel* slot; };
        const KernelSlot slots[] = {
            {"hc_convert_bgra", &impl->convert_kernel},
            {"hc_forward_h26", &impl->horiz_kernel},
            {"hc_forward_v26", &impl->vert_kernel},
        };
        for (const KernelSlot& slot : slots) {
            *slot.slot = impl->api->clCreateKernel(impl->program, slot.name, &status);
            if (status != CL_SUCCESS || !*slot.slot) {
                throw std::runtime_error(std::string("OpenCL kernel '") + slot.name +
                                         "' creation failed: " + detail::ErrorName(status));
            }
        }

        const std::uint64_t hash = Fnv1a64(kKernelSource, std::strlen(kKernelSource));
        std::ostringstream fingerprint;
        fingerprint << "opencl kernels fnv1a64 " << std::hex << hash << std::dec
                    << " source_bytes=" << std::strlen(kKernelSource)
                    << " device=\"" << info_.device_name << "\""
                    << " type=" << info_.device_type
                    << " driver=\"" << info_.driver_version << "\""
                    << " options=\"" << kBuildOptions << "\"";
        impl->fingerprint = fingerprint.str();
        impl->counters = ResourceCounters{};
    } catch (...) {
        if (impl->convert_kernel) impl->api->clReleaseKernel(impl->convert_kernel);
        if (impl->horiz_kernel) impl->api->clReleaseKernel(impl->horiz_kernel);
        if (impl->vert_kernel) impl->api->clReleaseKernel(impl->vert_kernel);
        if (impl->program) impl->api->clReleaseProgram(impl->program);
        if (impl->queue) impl->api->clReleaseCommandQueue(impl->queue);
        if (impl->context) impl->api->clReleaseContext(impl->context);
        throw;
    }
    impl_ = impl.release();
}

OpenClFrontend::~OpenClFrontend() {
    if (!impl_) return;
    if (impl_->convert_kernel) impl_->api->clReleaseKernel(impl_->convert_kernel);
    if (impl_->horiz_kernel) impl_->api->clReleaseKernel(impl_->horiz_kernel);
    if (impl_->vert_kernel) impl_->api->clReleaseKernel(impl_->vert_kernel);
    if (impl_->program) impl_->api->clReleaseProgram(impl_->program);
    if (impl_->queue) impl_->api->clReleaseCommandQueue(impl_->queue);
    if (impl_->context) impl_->api->clReleaseContext(impl_->context);
    delete impl_;
}

std::string OpenClFrontend::KernelFingerprint() const {
    return impl_ ? impl_->fingerprint : std::string();
}

std::string OpenClFrontend::BuildLog() const {
    return impl_ ? impl_->build_log : std::string();
}

ResourceCounters OpenClFrontend::resources() const noexcept {
    return impl_ ? impl_->counters : ResourceCounters{};
}

void OpenClFrontend::ConvertBgra(const uint8_t* data, std::size_t bytes, int width, int height,
                                 std::size_t stride, int16_t* y, int y_stride,
                                 int16_t* cr, int16_t* cb, int c_stride) {
    if (!impl_) throw std::logic_error("OpenCL frontend is not initialized");
    if (!y || !cr || !cb) throw std::invalid_argument("BGRA output plane is null");
    ValidateColorArgs(data, bytes, width, height, stride);
    const std::size_t y_bytes = CheckedBytes(y_stride, height, "BGRA Y output");
    const std::size_t c_bytes = CheckedBytes(c_stride, height, "BGRA chroma output");
    CheckDeviceAlloc(y_bytes, impl_->max_alloc_bytes, "BGRA Y output");
    CheckDeviceAlloc(c_bytes, impl_->max_alloc_bytes, "BGRA chroma output");

    const std::size_t in_bytes = static_cast<std::size_t>(height - 1) * stride +
                                 static_cast<std::size_t>(width) * 4;
    Impl::Mem in = impl_->MakeBuffer(
        CL_MEM_READ_ONLY | CL_MEM_COPY_HOST_PTR, in_bytes,
        const_cast<uint8_t*>(static_cast<const uint8_t*>(data)), "convert input", false);
    Impl::Mem y_mem = impl_->MakeBuffer(CL_MEM_READ_WRITE, y_bytes, nullptr, "convert Y", true);
    Impl::Mem cr_mem = impl_->MakeBuffer(CL_MEM_READ_WRITE, c_bytes, nullptr, "convert Cr", true);
    Impl::Mem cb_mem = impl_->MakeBuffer(CL_MEM_READ_WRITE, c_bytes, nullptr, "convert Cb", true);

    const cl_int in_stride_bytes = static_cast<cl_int>(stride);
    const cl_int w = width, h = height;
    impl_->SetMem(impl_->convert_kernel, 0, in.mem, "convert argument 0");
    impl_->SetInt(impl_->convert_kernel, 1, w, "convert argument 1");
    impl_->SetInt(impl_->convert_kernel, 2, h, "convert argument 2");
    impl_->SetInt(impl_->convert_kernel, 3, in_stride_bytes, "convert argument 3");
    impl_->SetMem(impl_->convert_kernel, 4, y_mem.mem, "convert argument 4");
    impl_->SetInt(impl_->convert_kernel, 5, y_stride, "convert argument 5");
    impl_->SetMem(impl_->convert_kernel, 6, cr_mem.mem, "convert argument 6");
    impl_->SetMem(impl_->convert_kernel, 7, cb_mem.mem, "convert argument 7");
    impl_->SetInt(impl_->convert_kernel, 8, c_stride, "convert argument 8");
    impl_->Enqueue2D(impl_->convert_kernel, static_cast<std::size_t>(width),
                     static_cast<std::size_t>(height), "convert dispatch");

    // Read back into staging buffers before touching any caller output, so a
    // failed readback cannot leave one plane updated and another stale.
    std::vector<int16_t> y_stage, cr_stage, cb_stage;
    impl_->ReadBack(y_mem.mem, &y_stage, y_stride, height, "convert Y readback");
    impl_->ReadBack(cr_mem.mem, &cr_stage, c_stride, height, "convert Cr readback");
    impl_->ReadBack(cb_mem.mem, &cb_stage, c_stride, height, "convert Cb readback");

    CopyActive(y_stage, y_stride, y, y_stride, width, height);
    CopyActive(cr_stage, c_stride, cr, c_stride, width / 2, height);
    CopyActive(cb_stage, c_stride, cb, c_stride, width / 2, height);
}

void OpenClFrontend::ForwardHorizontal26(const int16_t* src, int width, int height,
                                         int src_stride, int16_t* low, int low_stride,
                                         int16_t* high, int high_stride) {
    if (!impl_) throw std::logic_error("OpenCL frontend is not initialized");
    if (!low || !high) throw std::invalid_argument("horizontal-wavelet output is null");
    ValidatePlaneArgs(src, width, height, src_stride, "horizontal-wavelet");
    const std::size_t in_bytes = CheckedBytes(src_stride, height, "horizontal-wavelet input");
    const std::size_t out_bytes = CheckedBytes(low_stride, height, "horizontal-wavelet output");
    CheckDeviceAlloc(in_bytes, impl_->max_alloc_bytes, "horizontal-wavelet input");
    CheckDeviceAlloc(out_bytes, impl_->max_alloc_bytes, "horizontal-wavelet output");
    if (low_stride < width / 2 || high_stride < width / 2) {
        throw std::invalid_argument("horizontal-wavelet output stride is smaller than width/2");
    }

    Impl::Mem in = impl_->MakeBuffer(CL_MEM_READ_ONLY | CL_MEM_COPY_HOST_PTR, in_bytes,
                                      const_cast<int16_t*>(src), "horizontal input", false);
    Impl::Mem low_mem = impl_->MakeBuffer(CL_MEM_READ_WRITE, out_bytes, nullptr,
                                          "horizontal low", true);
    Impl::Mem high_mem = impl_->MakeBuffer(CL_MEM_READ_WRITE, out_bytes, nullptr,
                                           "horizontal high", true);

    impl_->SetMem(impl_->horiz_kernel, 0, in.mem, "horizontal argument 0");
    impl_->SetInt(impl_->horiz_kernel, 1, width, "horizontal argument 1");
    impl_->SetInt(impl_->horiz_kernel, 2, height, "horizontal argument 2");
    impl_->SetInt(impl_->horiz_kernel, 3, src_stride, "horizontal argument 3");
    impl_->SetMem(impl_->horiz_kernel, 4, low_mem.mem, "horizontal argument 4");
    impl_->SetInt(impl_->horiz_kernel, 5, low_stride, "horizontal argument 5");
    impl_->SetMem(impl_->horiz_kernel, 6, high_mem.mem, "horizontal argument 6");
    impl_->SetInt(impl_->horiz_kernel, 7, high_stride, "horizontal argument 7");
    impl_->Enqueue2D(impl_->horiz_kernel, static_cast<std::size_t>(width / 2),
                     static_cast<std::size_t>(height), "horizontal dispatch");

    std::vector<int16_t> low_stage, high_stage;
    impl_->ReadBack(low_mem.mem, &low_stage, low_stride, height, "horizontal low readback");
    impl_->ReadBack(high_mem.mem, &high_stage, high_stride, height, "horizontal high readback");
    CopyActive(low_stage, low_stride, low, low_stride, width / 2, height);
    CopyActive(high_stage, high_stride, high, high_stride, width / 2, height);
}

void OpenClFrontend::ForwardVertical26(const int16_t* src, int width, int height,
                                        int src_stride, int16_t* low, int low_stride,
                                        int16_t* high, int high_stride) {
    if (!impl_) throw std::logic_error("OpenCL frontend is not initialized");
    if (!low || !high) throw std::invalid_argument("vertical-wavelet output is null");
    ValidateVerticalArgs(src, width, height, src_stride);
    const std::size_t in_bytes = CheckedBytes(src_stride, height, "vertical-wavelet input");
    const std::size_t out_bytes = CheckedBytes(low_stride, height / 2, "vertical-wavelet output");
    CheckDeviceAlloc(in_bytes, impl_->max_alloc_bytes, "vertical-wavelet input");
    CheckDeviceAlloc(out_bytes, impl_->max_alloc_bytes, "vertical-wavelet output");
    if (low_stride < width || high_stride < width) {
        throw std::invalid_argument("vertical-wavelet output stride is smaller than width");
    }

    Impl::Mem in = impl_->MakeBuffer(CL_MEM_READ_ONLY | CL_MEM_COPY_HOST_PTR, in_bytes,
                                      const_cast<int16_t*>(src), "vertical input", false);
    Impl::Mem low_mem = impl_->MakeBuffer(CL_MEM_READ_WRITE, out_bytes, nullptr,
                                          "vertical low", true);
    Impl::Mem high_mem = impl_->MakeBuffer(CL_MEM_READ_WRITE, out_bytes, nullptr,
                                           "vertical high", true);

    impl_->SetMem(impl_->vert_kernel, 0, in.mem, "vertical argument 0");
    impl_->SetInt(impl_->vert_kernel, 1, width, "vertical argument 1");
    impl_->SetInt(impl_->vert_kernel, 2, height, "vertical argument 2");
    impl_->SetInt(impl_->vert_kernel, 3, src_stride, "vertical argument 3");
    impl_->SetMem(impl_->vert_kernel, 4, low_mem.mem, "vertical argument 4");
    impl_->SetInt(impl_->vert_kernel, 5, low_stride, "vertical argument 5");
    impl_->SetMem(impl_->vert_kernel, 6, high_mem.mem, "vertical argument 6");
    impl_->SetInt(impl_->vert_kernel, 7, high_stride, "vertical argument 7");
    impl_->Enqueue2D(impl_->vert_kernel, static_cast<std::size_t>(width),
                     static_cast<std::size_t>(height / 2), "vertical dispatch");

    std::vector<int16_t> low_stage, high_stage;
    impl_->ReadBack(low_mem.mem, &low_stage, low_stride, height / 2, "vertical low readback");
    impl_->ReadBack(high_mem.mem, &high_stage, high_stride, height / 2, "vertical high readback");
    CopyActive(low_stage, low_stride, low, low_stride, width, height / 2);
    CopyActive(high_stage, high_stride, high, high_stride, width, height / 2);
}

} // namespace opencl
} // namespace hypercine
