// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include "../core/filmscan3_backend.h"
#include "opencl_frontend.h"

namespace hypercine { namespace opencl {

// Internal qualification only. The shared writer binds this adapter through
// FrontendAccess. There is no public session selector or scalar fallback.
class FilmScanFrontend final : public standalone::detail::Frontend {
public:
    explicit FilmScanFrontend(standalone::FilmScan3Geometry geometry,
                              DevicePolicy policy = DevicePolicy::GpuOnly);
    standalone::FilmScan3Geometry Geometry() const noexcept override { return geometry_; }
    std::string DeviceName() const override { return stages_.info().device_name; }

    standalone::Planes Convert(const std::uint8_t*, std::size_t bytes, int width,
                               int height, std::size_t stride) override;
    standalone::WaveletLevel Forward(const standalone::Plane&, int prescale) override;
    standalone::detail::FrontendFrame TransformPlanes(const standalone::Planes&,
                                                      bool audit = false) override;
    const OpenCLFrontend& stages() const noexcept { return stages_; }
    void fail_next_final_read_for_testing() { stages_.fail_next_final_read_for_testing(); }
#if defined(__APPLE__)
    void fail_next_final_unmap_for_testing() { stages_.fail_next_final_unmap_for_testing(); }
#endif

private:
    const standalone::FilmScan3Geometry geometry_;
    OpenCLFrontend stages_;
};

}}
