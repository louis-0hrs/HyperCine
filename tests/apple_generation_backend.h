// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

// Opt-in measurement variants of the CPU probe. Keep only the device frontend
// alive between pictures. The caller still creates a fresh encoder every time.
#include "../src/core/filmscan3_backend.h"
#include <ostream>

#if defined(HYPERCINE_TEST_METAL_GENERATIONS) == defined(HYPERCINE_TEST_OPENCL_GENERATIONS)
#error "Select exactly one generation probe backend"
#endif
#ifdef HYPERCINE_TEST_OPENCL_GENERATIONS
#include "../src/opencl/filmscan3_opencl.h"
#endif

namespace apple_generation {
namespace hc = hypercine::standalone;

#ifdef HYPERCINE_TEST_METAL_GENERATIONS
using Device = std::shared_ptr<hc::detail::Frontend>;

inline Device Open(hc::FilmScan3Geometry geometry) {
    auto device = hc::detail::MetalNativePlaneFrontend(geometry);
    if (!device || device->Backend() != hc::detail::FrontendBackend::Metal)
        throw std::runtime_error("native Metal unavailable");
    return device;
}

inline void Trace(std::ostream& out, const Device& device, unsigned n) {
    const auto t = hc::detail::ReadMetalTiming(*device);
    if (t.command_buffers != n || t.waits != n || t.wavelet_dispatches != 27 * n)
        throw std::runtime_error("incomplete Metal generation");
    out << ",\"device\":{\"backend\":\"metal\",\"dispatches\":" << t.wavelet_dispatches
        << ",\"commands\":" << t.command_buffers << ",\"waits\":" << t.waits
        << ",\"color\":" << t.color_dispatches << ",\"uploads\":" << t.upload_copies
        << ",\"uploaded_bytes\":" << t.uploaded_bytes << ",\"overlap\":" << t.overlapped_upload_copies
        << ",\"readbacks\":" << t.readback_copies << ",\"readback_bytes\":" << t.readback_bytes
        << ",\"buffers\":" << t.buffer_allocations << ",\"workspace\":" << t.workspace_generation
        << ",\"peak_bytes\":" << t.peak_buffer_bytes << '}';
}
#else
using Device = std::shared_ptr<hypercine::opencl::FilmScanFrontend>;

inline Device Open(hc::FilmScan3Geometry geometry) {
    return std::make_shared<hypercine::opencl::FilmScanFrontend>(
        geometry, hypercine::opencl::DevicePolicy::GpuOnly);
}

inline void Trace(std::ostream& out, const Device& device, unsigned n) {
    const auto& stages = device->stages();
    const auto t = stages.resources();
    if (!stages.info().is_gpu || stages.poisoned() || t.dispatches != 27 * n)
        throw std::runtime_error("incomplete OpenCL GPU generation");
    out << ",\"device\":{\"backend\":\"opencl\",\"dispatches\":" << t.dispatches
        << ",\"reads\":" << t.reads << ",\"buffers\":" << t.buffers_created
        << ",\"buffers_live\":" << t.buffers_live << ",\"bytes_live\":" << t.bytes_live
        << ",\"peak_bytes\":" << t.peak_bytes << '}';
}
#endif
} // namespace apple_generation
