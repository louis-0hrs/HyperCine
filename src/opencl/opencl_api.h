// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Private, SDK-free OpenCL ABI declarations (issue #421).
//
// This is deliberately NOT a copy of the Khronos headers and it is not a
// reimplementation of the API. It declares exactly the subset of the stable
// C ABI this frontend calls, with the opaque handle types from the public
// specification. Two consequences matter and are both checked by
// tests/test_opencl_sdk_free.py:
//
//   * the OpenCL SDK is not a build dependency: no <CL/*.h> header is
//     included anywhere in this tree and no OpenCL library is linked, so a
//     host without the SDK still builds with HYPERCINE_ENABLE_OPENCL=ON;
//   * the ICD loader is resolved at runtime (dlopen/LoadLibrary), so a host
//     without any OpenCL implementation links and runs the binary and gets an
//     explicit "no device" refusal instead of a loader failure.
//
// The constant values are the ones published in the OpenCL 1.2/3.0 headers
// (cl.h / cl_platform.h). They are part of the binary interface, not an
// implementation detail that may be renumbered.

#ifndef HYPERCINE_OPENCL_API_H
#define HYPERCINE_OPENCL_API_H

#include <cstddef>
#include <cstdint>
#include <string>

#if defined(_WIN32)
#define HYPERCINE_CL_CALL __stdcall
#else
#define HYPERCINE_CL_CALL
#endif

namespace hypercine {
namespace opencl {
namespace detail {

// Opaque handles. The loader owns their layout; this code only passes them
// back and never dereferences them.
struct _cl_platform_id;
struct _cl_device_id;
struct _cl_context;
struct _cl_command_queue;
struct _cl_mem;
struct _cl_program;
struct _cl_kernel;

using cl_platform_id = _cl_platform_id*;
using cl_device_id = _cl_device_id*;
using cl_context = _cl_context*;
using cl_command_queue = _cl_command_queue*;
using cl_mem = _cl_mem*;
using cl_program = _cl_program*;
using cl_kernel = _cl_kernel*;

using cl_int = std::int32_t;
using cl_uint = std::uint32_t;
using cl_ulong = std::uint64_t;
using cl_bool = cl_uint;
using cl_bitfield = cl_ulong;
using cl_device_type = cl_bitfield;
using cl_mem_flags = cl_bitfield;
using cl_map_flags = cl_bitfield;
using cl_context_properties = std::intptr_t;
using cl_queue_properties = std::intptr_t;
using cl_device_info = cl_uint;
using cl_platform_info = cl_uint;
using cl_program_info = cl_uint;
using cl_kernel_info = cl_uint;
using cl_program_build_info = cl_uint;

// Return/error codes (CL_SUCCESS and the subset reported by this frontend).
constexpr cl_int CL_SUCCESS = 0;
constexpr cl_int CL_DEVICE_NOT_FOUND = -1;
constexpr cl_int CL_DEVICE_NOT_AVAILABLE = -2;
constexpr cl_int CL_MEM_OBJECT_ALLOCATION_FAILURE = -4;
constexpr cl_int CL_OUT_OF_RESOURCES = -5;
constexpr cl_int CL_OUT_OF_HOST_MEMORY = -6;
constexpr cl_int CL_BUILD_PROGRAM_FAILURE = -11;
constexpr cl_int CL_MAP_FAILURE = -12;
constexpr cl_int CL_INVALID_VALUE = -30;
constexpr cl_int CL_INVALID_DEVICE_TYPE = -31;
constexpr cl_int CL_INVALID_DEVICE = -33;
constexpr cl_int CL_INVALID_CONTEXT = -34;
constexpr cl_int CL_INVALID_COMMAND_QUEUE = -36;
constexpr cl_int CL_INVALID_MEM_OBJECT = -38;
constexpr cl_int CL_INVALID_PROGRAM = -44;
constexpr cl_int CL_INVALID_KERNEL_NAME = -46;
constexpr cl_int CL_INVALID_KERNEL = -48;
constexpr cl_int CL_INVALID_ARG_INDEX = -49;
constexpr cl_int CL_INVALID_ARG_VALUE = -50;
constexpr cl_int CL_INVALID_ARG_SIZE = -51;
constexpr cl_int CL_INVALID_KERNEL_ARGS = -52;
constexpr cl_int CL_INVALID_WORK_DIMENSION = -53;
constexpr cl_int CL_INVALID_WORK_GROUP_SIZE = -54;
constexpr cl_int CL_INVALID_WORK_ITEM_SIZE = -55;
constexpr cl_int CL_INVALID_GLOBAL_WORK_SIZE = -57;
constexpr cl_int CL_INVALID_PROPERTY = -58;
constexpr cl_int CL_INVALID_BUFFER_SIZE = -61;

// Flag bits.
constexpr cl_device_type CL_DEVICE_TYPE_DEFAULT = 1u << 0;
constexpr cl_device_type CL_DEVICE_TYPE_CPU = 1u << 1;
constexpr cl_device_type CL_DEVICE_TYPE_GPU = 1u << 2;
constexpr cl_device_type CL_DEVICE_TYPE_ACCELERATOR = 1u << 3;

constexpr cl_mem_flags CL_MEM_READ_WRITE = 1u << 0;
constexpr cl_mem_flags CL_MEM_WRITE_ONLY = 1u << 1;
constexpr cl_mem_flags CL_MEM_READ_ONLY = 1u << 2;
constexpr cl_mem_flags CL_MEM_COPY_HOST_PTR = 1u << 5;
constexpr cl_map_flags CL_MAP_READ = 1u << 0;

constexpr cl_bool CL_FALSE = 0;
constexpr cl_bool CL_TRUE = 1;

// Device/platform query selectors.
constexpr cl_device_info CL_DEVICE_TYPE_INFO = 0x1000;
constexpr cl_device_info CL_DEVICE_VENDOR_ID = 0x1001;
constexpr cl_device_info CL_DEVICE_MAX_COMPUTE_UNITS = 0x1002;
constexpr cl_device_info CL_DEVICE_MAX_WORK_GROUP_SIZE = 0x1004;
constexpr cl_device_info CL_DEVICE_MAX_MEM_ALLOC_SIZE = 0x1010;
constexpr cl_device_info CL_DEVICE_GLOBAL_MEM_SIZE = 0x101F;
constexpr cl_device_info CL_DEVICE_LOCAL_MEM_SIZE = 0x1023;
constexpr cl_device_info CL_DEVICE_AVAILABLE = 0x1027;
constexpr cl_device_info CL_DEVICE_COMPILER_AVAILABLE = 0x1028;
constexpr cl_device_info CL_DEVICE_NAME_INFO = 0x102B;
constexpr cl_device_info CL_DEVICE_VENDOR = 0x102C;
constexpr cl_device_info CL_DRIVER_VERSION = 0x102D;
constexpr cl_device_info CL_DEVICE_VERSION_INFO = 0x102F;
constexpr cl_device_info CL_DEVICE_OPENCL_C_VERSION = 0x103D;

constexpr cl_platform_info CL_PLATFORM_PROFILE = 0x0900;
constexpr cl_platform_info CL_PLATFORM_VERSION = 0x0901;
constexpr cl_platform_info CL_PLATFORM_NAME_INFO = 0x0902;
constexpr cl_platform_info CL_PLATFORM_VENDOR = 0x0903;

constexpr cl_program_build_info CL_PROGRAM_BUILD_LOG = 0x1183;

using cl_context_notify = void (HYPERCINE_CL_CALL*)(const char*, const void*, std::size_t, void*);
using cl_program_notify = void (HYPERCINE_CL_CALL*)(cl_program, void*);
using cl_event = void*;

// The complete resolved entry point table. A null member means the loader did
// not export it; every call site checks that before calling.
struct Api {
    void* handle = nullptr;

    cl_int (HYPERCINE_CL_CALL *clGetPlatformIDs)(cl_uint, cl_platform_id*, cl_uint*) = nullptr;
    cl_int (HYPERCINE_CL_CALL *clGetPlatformInfo)(cl_platform_id, cl_platform_info, std::size_t, void*, std::size_t*) = nullptr;
    cl_int (HYPERCINE_CL_CALL *clGetDeviceIDs)(cl_platform_id, cl_device_type, cl_uint, cl_device_id*, cl_uint*) = nullptr;
    cl_int (HYPERCINE_CL_CALL *clGetDeviceInfo)(cl_device_id, cl_device_info, std::size_t, void*, std::size_t*) = nullptr;

    cl_context (HYPERCINE_CL_CALL *clCreateContext)(const cl_context_properties*, cl_uint, const cl_device_id*,
                                  cl_context_notify, void*, cl_int*) = nullptr;
    cl_int (HYPERCINE_CL_CALL *clReleaseContext)(cl_context) = nullptr;

    cl_command_queue (HYPERCINE_CL_CALL *clCreateCommandQueue)(cl_context, cl_device_id, cl_bitfield, cl_int*) = nullptr;
    cl_command_queue (HYPERCINE_CL_CALL *clCreateCommandQueueWithProperties)(cl_context, cl_device_id,
                                                           const cl_queue_properties*, cl_int*) = nullptr;
    cl_int (HYPERCINE_CL_CALL *clReleaseCommandQueue)(cl_command_queue) = nullptr;
    cl_int (HYPERCINE_CL_CALL *clFinish)(cl_command_queue) = nullptr;

    cl_mem (HYPERCINE_CL_CALL *clCreateBuffer)(cl_context, cl_mem_flags, std::size_t, void*, cl_int*) = nullptr;
    cl_int (HYPERCINE_CL_CALL *clReleaseMemObject)(cl_mem) = nullptr;

    cl_program (HYPERCINE_CL_CALL *clCreateProgramWithSource)(cl_context, cl_uint, const char**, const std::size_t*, cl_int*) = nullptr;
    cl_int (HYPERCINE_CL_CALL *clBuildProgram)(cl_program, cl_uint, const cl_device_id*, const char*,
                             cl_program_notify, void*) = nullptr;
    cl_int (HYPERCINE_CL_CALL *clGetProgramBuildInfo)(cl_program, cl_device_id, cl_program_build_info,
                                    std::size_t, void*, std::size_t*) = nullptr;
    cl_int (HYPERCINE_CL_CALL *clReleaseProgram)(cl_program) = nullptr;

    cl_kernel (HYPERCINE_CL_CALL *clCreateKernel)(cl_program, const char*, cl_int*) = nullptr;
    cl_int (HYPERCINE_CL_CALL *clReleaseKernel)(cl_kernel) = nullptr;
    cl_int (HYPERCINE_CL_CALL *clSetKernelArg)(cl_kernel, cl_uint, std::size_t, const void*) = nullptr;

    cl_int (HYPERCINE_CL_CALL *clEnqueueNDRangeKernel)(cl_command_queue, cl_kernel, cl_uint, const std::size_t*,
                                     const std::size_t*, const std::size_t*, cl_uint,
                                     const cl_event*, cl_event*) = nullptr;
    cl_int (HYPERCINE_CL_CALL *clEnqueueReadBuffer)(cl_command_queue, cl_mem, cl_bool, std::size_t, std::size_t,
                                  void*, cl_uint, const cl_event*, cl_event*) = nullptr;
#if defined(__APPLE__)
    void* (HYPERCINE_CL_CALL *clEnqueueMapBuffer)(cl_command_queue, cl_mem, cl_bool, cl_map_flags,
                                  std::size_t, std::size_t, cl_uint, const cl_event*, cl_event*, cl_int*) = nullptr;
    cl_int (HYPERCINE_CL_CALL *clEnqueueUnmapMemObject)(cl_command_queue, cl_mem, void*,
                                  cl_uint, const cl_event*, cl_event*) = nullptr;
#endif
};

// Runtime ICD-loader resolution, once per process.
//
// Returns nullptr when no OpenCL loader library can be loaded at all and fills
// `error` with the attempted names. Never throws: discovery has to be able to
// report "unavailable" instead of aborting the caller.
const Api* LoadApi(std::string* error);

// Name of a CL error code, e.g. "CL_OUT_OF_RESOURCES (-5)".
std::string ErrorName(cl_int status);

} // namespace detail
} // namespace opencl
} // namespace hypercine

#endif // HYPERCINE_OPENCL_API_H
