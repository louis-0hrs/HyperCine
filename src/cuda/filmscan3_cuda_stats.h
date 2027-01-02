// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once
#include "hypercine/filmscan3.h"
#include <cstdint>
#include <memory>
#include <stdexcept>

namespace hypercine { namespace standalone {
namespace detail {
// Test seams on the real CUDA spatial-launch path. Not production controls.
//
// Every seam below takes the frontend it applies to. Fault injection used to be
// process-global, which meant one session arming a failure could trip a concurrent
// unrelated session's kernel launch -- a test-only hazard that is indistinguishable
// from a real isolation defect when it fires. The state now lives in the session.
//
// Launches counted are only those that actually call the CUDA wavelet. On default
// frontends the prescale-2 middle level stays on the scalar CPU path and must not
// increment it; on an explicit opt-in Level-2 CUDA frontend it increments both
// CudaSpatialDispatchCount and CudaLevel2SpatialDispatchCount.
std::uint64_t CudaSpatialDispatchCount(const Frontend& frontend) noexcept;

// Monotonic per-frontend and process-wide counts of successful CUDA Level-2
// (prescale-2) spatial launches (#259 C2). Zero on default sessions.
std::uint64_t CudaLevel2SpatialDispatchCount(const Frontend& frontend) noexcept;

// Monotonic process-wide totals of successful spatial launches. Accounting only:
// nothing reads them to decide a failure, so they cannot leak state between sessions.
std::uint64_t ProcessCudaSpatialDispatchTotal() noexcept;
std::uint64_t ProcessCudaLevel2SpatialDispatchTotal() noexcept;

// Private opt-in CUDA frontend that executes Level-2 signed prescale-2 spatial
// wavelet on GPU (9 CUDA spatial dispatches/frame: 6 L1/L3 + 3 L2). Not wired into
// SelectBackend, EncoderSession or CheckEncoderCapability; default 6-launch sessions
// and capability admission remain unchanged.
std::shared_ptr<Frontend> CudaLevel2OptInFrontend(FilmScan3Geometry geometry);

// Arms this session only. 0 disarms. The next spatial launch whose success count is
// already >= successful_dispatches throws before that kernel, after a real failing
// CUDA allocation. The runtime's sticky last-error is cleared before the exception
// leaves, so a later frame is not diagnosed with this failure.
// Throws std::invalid_argument when the frontend is not a CUDA frontend.
void ArmCudaMidframeFailureAfter(Frontend& frontend, std::uint64_t successful_dispatches);

// True when this session's own injection is armed and due. Never consults another
// session's counters.
bool CudaSpatialLaunchShouldFail(const Frontend& frontend) noexcept;
}}}
